#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.market_context import build_context_from_bars
from darwin2.core.signal_engine import detect_basic_signals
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


def _should_keep_sample(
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


def generate_samples(symbol: str, days: int, config: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sample_cfg = config.get("sample_generation", {})
    interval = str(sample_cfg.get("interval", "15m"))
    bars = fetch_klines(symbol, interval, days)
    horizons = load_horizons(config)
    warmup = int(sample_cfg.get("warmup_bars", 1920))
    min_signals = int(sample_cfg.get("min_triggered_signals", 2))
    cooldown_bars = int(sample_cfg.get("dedup_cooldown_bars", 32))
    price_move = float(sample_cfg.get("dedup_price_move", 0.01))
    max_future = _max_horizon_bars(config, interval)
    end_idx = max(0, len(bars) - max_future)
    samples: list[dict[str, Any]] = []
    last_by_cluster: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}

    for idx in range(warmup, end_idx):
        history = bars[: idx + 1]
        current = history[-1]
        context = build_context_from_bars(history, config)
        signal_ids = detect_basic_signals(history, context, config)
        if len(signal_ids) < min_signals:
            continue
        price = float(current["close"])
        state_bucket = str(context["state_bucket"])
        if not _should_keep_sample(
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


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Darwin2 labeled samples from Binance 15m klines")
    parser.add_argument("--symbol", default=None)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--config", default=None)
    parser.add_argument("--out-dir", default=str(ROOT / "data"))
    args = parser.parse_args()

    config = load_config(args.config)
    symbol = str(args.symbol or config.get("default_symbol", "ETHUSDC")).upper()
    samples, bars = generate_samples(symbol, args.days, config)
    manifest_data = build_manifest_from_labeled_samples(samples, config=config, version=f"darwin2-{symbol}-{args.days}d")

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

