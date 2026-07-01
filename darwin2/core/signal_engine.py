from __future__ import annotations

from typing import Any


def _num(value: Any) -> float:
    return float(value)


def _rsi(closes: list[float], period: int) -> float | None:
    if len(closes) < period + 1:
        return None
    gains = []
    losses = []
    for idx in range(len(closes) - period, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def detect_basic_signals(
    bars: list[dict[str, Any]],
    context: dict[str, Any],
    config: dict[str, Any],
) -> list[str]:
    if len(bars) < 2:
        return []

    sample_cfg = config.get("sample_generation", {})
    current = bars[-1]
    prev = bars[-2]
    open_price = _num(current["open"])
    close_price = _num(current["close"])
    high = _num(current["high"])
    low = _num(current["low"])
    volume = _num(current.get("volume", 0.0))
    candle_range = high - low
    signals: list[str] = []

    position_ratio = float(context.get("position_ratio", 0.5))
    if position_ratio <= float(sample_cfg.get("position_low_threshold", 0.2)):
        signals.append("near_range_low")
    if position_ratio >= float(sample_cfg.get("position_high_threshold", 0.8)):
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

    swing_window = int(sample_cfg.get("swing_window_bars", 96))
    if len(bars) > swing_window + 1:
        prior = bars[-(swing_window + 1):-1]
        prev_high = max(_num(row["high"]) for row in prior)
        prev_low = min(_num(row["low"]) for row in prior)
        prev_close = _num(prev["close"])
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
    if len(bars) > volume_window:
        prior_volume = [_num(row.get("volume", 0.0)) for row in bars[-(volume_window + 1):-1]]
        avg_volume = sum(prior_volume) / len(prior_volume) if prior_volume else 0.0
        if avg_volume > 0:
            ratio = volume / avg_volume
            if ratio >= float(sample_cfg.get("volume_expand_ratio", 1.5)):
                signals.append("volume_expand")
            if ratio <= float(sample_cfg.get("volume_contract_ratio", 0.7)):
                signals.append("volume_contract")
            persist_window = int(sample_cfg.get("volume_persist_window", 3))
            persist_min_hits = int(sample_cfg.get("volume_persist_min_hits", 2))
            recent_ratios = [
                _num(row.get("volume", 0.0)) / avg_volume
                for row in bars[-persist_window:]
            ]
            expand_hits = sum(1 for item in recent_ratios if item >= float(sample_cfg.get("volume_expand_ratio", 1.5)))
            contract_hits = sum(1 for item in recent_ratios if item <= float(sample_cfg.get("volume_contract_ratio", 0.7)))
            if expand_hits >= persist_min_hits:
                signals.append("volume_expand_persist")
            if contract_hits >= persist_min_hits:
                signals.append("volume_contract_persist")
            if candle_range > 0:
                if (
                    position_ratio <= float(sample_cfg.get("position_low_threshold", 0.2))
                    and ratio >= float(sample_cfg.get("volume_expand_ratio", 1.5))
                    and close_price >= low + candle_range * 0.5
                ):
                    signals.append("volume_climax_reversal_long")
                if (
                    position_ratio >= float(sample_cfg.get("position_high_threshold", 0.8))
                    and ratio >= float(sample_cfg.get("volume_expand_ratio", 1.5))
                    and close_price <= high - candle_range * 0.5
                ):
                    signals.append("volume_climax_reversal_short")

    closes = [_num(row["close"]) for row in bars]
    rsi = _rsi(closes, int(sample_cfg.get("rsi_period", 14)))
    prev_rsi = _rsi(closes[:-1], int(sample_cfg.get("rsi_period", 14))) if len(closes) > int(sample_cfg.get("rsi_period", 14)) + 1 else None
    if rsi is not None:
        if rsi <= float(sample_cfg.get("rsi_oversold", 30)):
            signals.append("rsi_oversold")
        if rsi >= float(sample_cfg.get("rsi_overbought", 70)):
            signals.append("rsi_overbought")
    if rsi is not None and prev_rsi is not None:
        if prev_rsi <= float(sample_cfg.get("rsi_oversold", 30)) and rsi > prev_rsi:
            signals.append("rsi_oversold_rebound")
        if prev_rsi >= float(sample_cfg.get("rsi_overbought", 70)) and rsi < prev_rsi:
            signals.append("rsi_overbought_fall")

    return sorted(set(signals))
