#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.data.binance import fetch_klines
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples
from darwin2.training.sample_labeler import label_sample_outcomes


INTERVAL_MINUTES = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}


def _max_horizon_bars(config: dict[str, Any], interval: str) -> int:
    interval_minutes = INTERVAL_MINUTES[interval]
    max_minutes = max(int(row["max_minutes"]) for row in config.get("horizons", []))
    return int(max_minutes / interval_minutes) + 2


def rolling_max(values: list[float], window: int) -> list[float]:
    out = [0.0] * len(values)
    q: deque[int] = deque()
    for idx, value in enumerate(values):
        while q and q[0] <= idx - window:
            q.popleft()
        while q and values[q[-1]] <= value:
            q.pop()
        q.append(idx)
        out[idx] = values[q[0]]
    return out


def rolling_min(values: list[float], window: int) -> list[float]:
    out = [0.0] * len(values)
    q: deque[int] = deque()
    for idx, value in enumerate(values):
        while q and q[0] <= idx - window:
            q.popleft()
        while q and values[q[-1]] >= value:
            q.pop()
        q.append(idx)
        out[idx] = values[q[0]]
    return out


def rolling_sum(values: list[float], window: int) -> list[float]:
    out = [0.0] * len(values)
    total = 0.0
    for idx, value in enumerate(values):
        total += value
        if idx >= window:
            total -= values[idx - window]
        out[idx] = total
    return out


def rsi_series(closes: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) < period + 1:
        return out
    gains = [0.0] * len(closes)
    losses = [0.0] * len(closes)
    for idx in range(1, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        gains[idx] = max(delta, 0.0)
        losses[idx] = max(-delta, 0.0)
    gain_sum = rolling_sum(gains, period)
    loss_sum = rolling_sum(losses, period)
    for idx in range(period, len(closes)):
        avg_gain = gain_sum[idx] / period
        avg_loss = loss_sum[idx] / period
        if avg_loss == 0:
            out[idx] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[idx] = 100.0 - (100.0 / (1.0 + rs))
    return out


def trend_strength(trend: str, spread: float, config: dict[str, Any]) -> str:
    sample_cfg = config.get("sample_generation", {})
    strong = float(sample_cfg.get("trend_strong_spread", 0.025))
    steady = float(sample_cfg.get("trend_steady_spread", 0.012))
    abs_spread = abs(spread)
    if trend == "range":
        return "flat"
    if abs_spread >= strong:
        return "strong"
    if abs_spread >= steady:
        return "steady"
    return "weak"


def build_state_bucket(context: dict[str, Any], config: dict[str, Any]) -> str:
    sample_cfg = config.get("sample_generation", {})
    components = sample_cfg.get("state_bucket_components", ["trend", "position"])
    return ".".join(str(context[item]) for item in components)


def build_prefix(values: list[float]) -> list[float]:
    prefix = [0.0]
    for value in values:
        prefix.append(prefix[-1] + value)
    return prefix


def range_sum(prefix: list[float], start: int, end_exclusive: int) -> float:
    return prefix[end_exclusive] - prefix[start]


def context_at(
    idx: int,
    *,
    closes: list[float],
    phase_highs: list[float],
    phase_lows: list[float],
    close_prefix: list[float],
    config: dict[str, Any],
) -> dict[str, Any]:
    sample_cfg = config.get("sample_generation", {})
    fast = int(sample_cfg.get("trend_fast_bars", 96))
    slow = int(sample_cfg.get("trend_slow_bars", 384))
    low_threshold = float(sample_cfg.get("position_low_threshold", 0.2))
    high_threshold = float(sample_cfg.get("position_high_threshold", 0.8))
    current_price = closes[idx]

    fast_ma = current_price
    slow_ma = current_price
    trend_spread = 0.0
    if idx + 1 >= slow:
        fast_ma = range_sum(close_prefix, idx - fast + 1, idx + 1) / fast
        slow_ma = range_sum(close_prefix, idx - slow + 1, idx + 1) / slow
        trend_spread = (fast_ma / slow_ma) - 1.0 if slow_ma > 0 else 0.0
        if trend_spread > 0.005:
            trend = "uptrend"
        elif trend_spread < -0.005:
            trend = "downtrend"
        else:
            trend = "range"
    else:
        trend = "range"

    phase_high = phase_highs[idx]
    phase_low = phase_lows[idx]
    if phase_high <= phase_low:
        position_ratio = 0.5
        position = "mid"
    else:
        position_ratio = (current_price - phase_low) / (phase_high - phase_low)
        if position_ratio <= low_threshold:
            position = "low"
        elif position_ratio >= high_threshold:
            position = "high"
        else:
            position = "mid"

    context = {
        "current_price": current_price,
        "trend": trend,
        "trend_strength": trend_strength(trend, trend_spread, config),
        "trend_spread": trend_spread,
        "fast_ma": fast_ma,
        "slow_ma": slow_ma,
        "position": position,
        "position_ratio": position_ratio,
        "phase_high": phase_high,
        "phase_low": phase_low,
    }
    context["state_bucket"] = build_state_bucket(context, config)
    return context


def signals_at(
    idx: int,
    *,
    bars: list[dict[str, Any]],
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    volume_prefix: list[float],
    swing_highs_prev: list[float | None],
    swing_lows_prev: list[float | None],
    rsi_values: list[float | None],
    context: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    if idx < 1:
        return []
    sample_cfg = config.get("sample_generation", {})
    open_price = opens[idx]
    close_price = closes[idx]
    high = highs[idx]
    low = lows[idx]
    volume = volumes[idx]
    candle_range = high - low
    signals: list[str] = []
    position_ratio = float(context.get("position_ratio", 0.5))
    low_threshold = float(sample_cfg.get("position_low_threshold", 0.2))
    high_threshold = float(sample_cfg.get("position_high_threshold", 0.8))

    if position_ratio <= low_threshold:
        signals.append("near_range_low")
    if position_ratio >= high_threshold:
        signals.append("near_range_high")

    if candle_range > 0:
        lower_wick = min(open_price, close_price) - low
        upper_wick = high - max(open_price, close_price)
        body = abs(close_price - open_price)
        if lower_wick / candle_range >= 0.5:
            signals.append("long_lower_wick")
        if upper_wick / candle_range >= 0.5:
            signals.append("long_upper_wick")
        if close_price > open_price and body / candle_range >= 0.55:
            signals.append("bullish_body")
        if close_price < open_price and body / candle_range >= 0.55:
            signals.append("bearish_body")

    prev_close = closes[idx - 1]
    prev_high = swing_highs_prev[idx]
    prev_low = swing_lows_prev[idx]
    if prev_high is not None and prev_low is not None:
        if close_price > prev_high:
            signals.append("break_prev_high")
        if close_price < prev_low:
            signals.append("break_prev_low")
        if low < prev_low and close_price > prev_low:
            signals.append("reclaim_prev_low")
        if high > prev_high and close_price < prev_high:
            signals.append("reclaim_prev_high")
        if prev_close < prev_low and close_price > prev_low:
            signals.append("close_back_above_prev_low")
        if prev_close > prev_high and close_price < prev_high:
            signals.append("close_back_below_prev_high")

    volume_window = int(sample_cfg.get("volume_window_bars", 96))
    avg_volume = 0.0
    if idx >= volume_window:
        avg_volume = range_sum(volume_prefix, idx - volume_window, idx) / volume_window
    if avg_volume > 0:
        expand_ratio = float(sample_cfg.get("volume_expand_ratio", 1.5))
        contract_ratio = float(sample_cfg.get("volume_contract_ratio", 0.7))
        ratio = volume / avg_volume
        if ratio >= expand_ratio:
            signals.append("volume_expand")
        if ratio <= contract_ratio:
            signals.append("volume_contract")
        persist_window = int(sample_cfg.get("volume_persist_window", 3))
        persist_min_hits = int(sample_cfg.get("volume_persist_min_hits", 2))
        recent = volumes[max(0, idx - persist_window + 1): idx + 1]
        expand_hits = sum(1 for item in recent if item / avg_volume >= expand_ratio)
        contract_hits = sum(1 for item in recent if item / avg_volume <= contract_ratio)
        if expand_hits >= persist_min_hits:
            signals.append("volume_expand_persist")
        if contract_hits >= persist_min_hits:
            signals.append("volume_contract_persist")
        if candle_range > 0:
            if position_ratio <= low_threshold and ratio >= expand_ratio and close_price >= low + candle_range * 0.5:
                signals.append("volume_climax_reversal_long")
            if position_ratio >= high_threshold and ratio >= expand_ratio and close_price <= high - candle_range * 0.5:
                signals.append("volume_climax_reversal_short")

    rsi = rsi_values[idx]
    prev_rsi = rsi_values[idx - 1] if idx > 0 else None
    oversold = float(sample_cfg.get("rsi_oversold", 30))
    overbought = float(sample_cfg.get("rsi_overbought", 70))
    if rsi is not None:
        if rsi <= oversold:
            signals.append("rsi_oversold")
        if rsi >= overbought:
            signals.append("rsi_overbought")
    if rsi is not None and prev_rsi is not None:
        if prev_rsi <= oversold and rsi > prev_rsi:
            signals.append("rsi_oversold_rebound")
        if prev_rsi >= overbought and rsi < prev_rsi:
            signals.append("rsi_overbought_fall")

    return sorted(set(signals))


def should_keep_sample(
    *,
    last_by_cluster: dict[tuple[str, tuple[str, ...]], dict[str, Any]],
    state_bucket: str,
    signal_ids: list[str],
    price: float,
    idx: int,
    cooldown_bars: int,
    price_move: float,
) -> bool:
    cluster = (state_bucket, tuple(signal_ids))
    last = last_by_cluster.get(cluster)
    if last is None:
        last_by_cluster[cluster] = {"idx": idx, "price": price}
        return True
    bars_since = idx - int(last["idx"])
    last_price = float(last["price"])
    moved = abs(price - last_price) / last_price if last_price > 0 else 1.0
    if bars_since >= cooldown_bars or moved >= price_move:
        last_by_cluster[cluster] = {"idx": idx, "price": price}
        return True
    return False


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def generate_samples_fast(symbol: str, days: int, config: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sample_cfg = config.get("sample_generation", {})
    interval = str(sample_cfg.get("interval", "15m"))
    bars = fetch_klines(symbol, interval, days)
    horizons = load_horizons(config)
    warmup = int(sample_cfg.get("warmup_bars", 1920))
    min_signals = int(sample_cfg.get("min_triggered_signals", 2))
    cooldown_bars = int(sample_cfg.get("dedup_cooldown_bars", 32))
    price_move = float(sample_cfg.get("dedup_price_move", 0.01))
    position_window = int(sample_cfg.get("position_window_bars", 1920))
    swing_window = int(sample_cfg.get("swing_window_bars", 96))
    rsi_period = int(sample_cfg.get("rsi_period", 14))
    max_future = _max_horizon_bars(config, interval)
    end_idx = max(0, len(bars) - max_future)

    opens = [float(row["open"]) for row in bars]
    highs = [float(row["high"]) for row in bars]
    lows = [float(row["low"]) for row in bars]
    closes = [float(row["close"]) for row in bars]
    volumes = [float(row.get("volume", 0.0)) for row in bars]
    close_prefix = build_prefix(closes)
    volume_prefix = build_prefix(volumes)
    phase_highs = rolling_max(highs, position_window)
    phase_lows = rolling_min(lows, position_window)
    swing_high_current = rolling_max(highs, swing_window)
    swing_low_current = rolling_min(lows, swing_window)
    swing_highs_prev: list[float | None] = [None] * len(bars)
    swing_lows_prev: list[float | None] = [None] * len(bars)
    for idx in range(len(bars)):
        if idx > swing_window:
            swing_highs_prev[idx] = swing_high_current[idx - 1]
            swing_lows_prev[idx] = swing_low_current[idx - 1]
    rsi_values = rsi_series(closes, rsi_period)

    samples: list[dict[str, Any]] = []
    last_by_cluster: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for idx in range(warmup, end_idx):
        current = bars[idx]
        context = context_at(
            idx,
            closes=closes,
            phase_highs=phase_highs,
            phase_lows=phase_lows,
            close_prefix=close_prefix,
            config=config,
        )
        signal_ids = signals_at(
            idx,
            bars=bars,
            opens=opens,
            highs=highs,
            lows=lows,
            closes=closes,
            volumes=volumes,
            volume_prefix=volume_prefix,
            swing_highs_prev=swing_highs_prev,
            swing_lows_prev=swing_lows_prev,
            rsi_values=rsi_values,
            context=context,
            config=config,
        )
        if len(signal_ids) < min_signals:
            continue
        price = closes[idx]
        state_bucket = str(context["state_bucket"])
        if not should_keep_sample(
            last_by_cluster=last_by_cluster,
            state_bucket=state_bucket,
            signal_ids=signal_ids,
            price=price,
            idx=idx,
            cooldown_bars=cooldown_bars,
            price_move=price_move,
        ):
            continue
        future_bars = bars[idx + 1: idx + 1 + max_future]
        if len(future_bars) < max_future // 2:
            continue
        samples.append(
            label_sample_outcomes(
                state_bucket=state_bucket,
                triggered_signals=signal_ids,
                trigger_price=price,
                future_bars=future_bars,
                horizons=horizons,
                entry_time_ms=int(current.get("close_time", current.get("open_time", 0))),
                extra={
                    "symbol": symbol.upper(),
                    "interval": interval,
                    "open_time": int(current["open_time"]),
                    "close_time": int(current["close_time"]),
                    "context": context,
                },
            )
        )
    return samples, bars


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Darwin2 samples with optimized rolling indicators")
    parser.add_argument("--symbol", default=None)
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--config", default=None)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "long"))
    args = parser.parse_args()

    config = load_config(args.config)
    symbol = str(args.symbol or config.get("default_symbol", "ETHUSDC")).upper()
    samples, bars = generate_samples_fast(symbol, args.days, config)
    manifest_data = build_manifest_from_labeled_samples(samples, config=config, version=f"darwin2-fast-{symbol}-{args.days}d")

    out_dir = Path(args.out_dir)
    sample_path = out_dir / "samples" / f"{symbol}_samples_{args.days}d.jsonl"
    manifest_path = out_dir / "manifests" / f"{symbol}_manifest_{args.days}d.json"
    cache_path = out_dir / "cache" / symbol / "15m.jsonl"
    write_jsonl(sample_path, samples)
    write_jsonl(cache_path, bars)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "symbol": symbol,
        "days": args.days,
        "bars": len(bars),
        "samples": len(samples),
        "manifest_rows": manifest_data["summary"]["rows"],
        "status_counts": manifest_data["summary"]["status_counts"],
        "sample_path": str(sample_path),
        "manifest_path": str(manifest_path),
        "cache_path": str(cache_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
