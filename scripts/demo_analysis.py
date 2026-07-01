#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.scoring import analyze_opportunity
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples
from darwin2.training.sample_labeler import label_sample_outcomes


def make_future_bars(*, bullish: bool) -> list[dict]:
    if bullish:
        return [
            {"open_time": 60_000, "high": 100.5, "low": 99.8, "close": 100.4},
            {"open_time": 120_000, "high": 101.1, "low": 100.2, "close": 100.9},
            {"open_time": 180_000, "high": 102.0, "low": 100.6, "close": 101.7},
        ]
    return [
        {"open_time": 60_000, "high": 100.2, "low": 99.5, "close": 99.6},
        {"open_time": 120_000, "high": 99.8, "low": 98.9, "close": 99.1},
        {"open_time": 180_000, "high": 99.4, "low": 98.0, "close": 98.3},
    ]


def main() -> None:
    config = load_config()
    config["scoring"]["min_samples"] = 1
    horizons = load_horizons(config)

    samples = []
    for _ in range(3):
        samples.append(
            label_sample_outcomes(
                state_bucket="uptrend.mid",
                triggered_signals=["volume_expand", "reclaim_prev_high"],
                trigger_price=100.0,
                future_bars=make_future_bars(bullish=True),
                horizons=horizons,
                entry_time_ms=0,
            )
        )
    for _ in range(1):
        samples.append(
            label_sample_outcomes(
                state_bucket="uptrend.mid",
                triggered_signals=["long_upper_wick"],
                trigger_price=100.0,
                future_bars=make_future_bars(bullish=False),
                horizons=horizons,
                entry_time_ms=0,
            )
        )

    manifest_data = build_manifest_from_labeled_samples(samples, config=config, version="demo")
    manifest = Manifest(manifest_data)
    analysis = analyze_opportunity(
        state_bucket="uptrend.mid",
        triggered_signals=["volume_expand", "reclaim_prev_high"],
        manifest=manifest,
        horizons=horizons,
        config=config,
    )
    print(json.dumps({"manifest_summary": manifest_data["summary"], "analysis": analysis}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

