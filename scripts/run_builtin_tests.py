#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import Horizon, load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.outcome import settle_symmetric_outcome
from darwin2.core.scoring import analyze_opportunity
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples
from darwin2.training.sample_labeler import label_sample_outcomes


def _horizon() -> Horizon:
    return Horizon(
        name="ultra",
        label="超短线",
        min_minutes=15,
        max_minutes=120,
        take_profit_pct=0.01,
        stop_loss_pct=0.01,
    )


def test_long_tp_hit() -> None:
    result = settle_symmetric_outcome(
        direction="long",
        entry_price=100.0,
        future_bars=[{"open_time": 0, "close_time": 899999, "high": 101.2, "low": 99.5, "close": 101.0}],
        horizon=_horizon(),
        entry_time_ms=0,
    )
    assert result.outcome == "tp_hit"
    assert round(result.return_pct, 4) == 0.01
    assert result.elapsed_minutes == 14


def test_short_tp_hit() -> None:
    result = settle_symmetric_outcome(
        direction="short",
        entry_price=100.0,
        future_bars=[{"high": 100.4, "low": 98.8, "close": 99.0}],
        horizon=_horizon(),
    )
    assert result.outcome == "tp_hit"
    assert round(result.return_pct, 4) == 0.01


def test_same_bar_is_conservative() -> None:
    result = settle_symmetric_outcome(
        direction="long",
        entry_price=100.0,
        future_bars=[{"high": 101.5, "low": 98.5, "close": 100.5}],
        horizon=_horizon(),
    )
    assert result.outcome == "sl_hit"


def test_manifest_tracks_both_directions_and_scores_signed() -> None:
    config = load_config()
    config["scoring"]["min_samples"] = 1
    horizons = load_horizons(config)
    sample = label_sample_outcomes(
        state_bucket="uptrend.mid",
        triggered_signals=["volume_expand"],
        trigger_price=100.0,
        future_bars=[
            {"high": 102.0, "low": 99.7, "close": 101.0},
            {"high": 102.2, "low": 99.9, "close": 101.5},
        ],
        horizons=horizons[:1],
    )
    data = build_manifest_from_labeled_samples([sample], config=config)
    manifest = Manifest(data)
    result = analyze_opportunity(
        state_bucket="uptrend.mid",
        triggered_signals=["volume_expand"],
        manifest=manifest,
        horizons=horizons[:1],
        config=config,
    )
    ultra = result["horizons"]["ultra"]
    assert ultra["long"]["edge"] > ultra["short"]["edge"]
    assert ultra["direction"] == "long"
    assert ultra["signed_score"] > 0


def test_scoring_rejects_less_bad_direction_when_both_edges_are_negative() -> None:
    config = load_config()
    config["scoring"]["min_samples"] = 1
    horizons = load_horizons(config)
    manifest = Manifest(
        {
            "weights": [
                {
                    "state_bucket": "range.mid",
                    "signal_id": "weak_signal",
                    "horizon": "ultra",
                    "direction": "long",
                    "samples": 10,
                    "tp_count": 3,
                    "sl_count": 7,
                    "timeout_count": 0,
                    "tp_prob": 0.3,
                    "sl_prob": 0.7,
                    "timeout_prob": 0.0,
                    "avg_return_pct": -0.0024,
                    "avg_mfe_pct": 0.0,
                    "avg_mae_pct": 0.0,
                    "edge": -0.4,
                    "status": "active",
                },
                {
                    "state_bucket": "range.mid",
                    "signal_id": "weak_signal",
                    "horizon": "ultra",
                    "direction": "short",
                    "samples": 10,
                    "tp_count": 1,
                    "sl_count": 9,
                    "timeout_count": 0,
                    "tp_prob": 0.1,
                    "sl_prob": 0.9,
                    "timeout_prob": 0.0,
                    "avg_return_pct": -0.0048,
                    "avg_mfe_pct": 0.0,
                    "avg_mae_pct": 0.0,
                    "edge": -0.8,
                    "status": "active",
                },
            ]
        }
    )
    result = analyze_opportunity(
        state_bucket="range.mid",
        triggered_signals=["weak_signal"],
        manifest=manifest,
        horizons=horizons[:1],
        config=config,
    )
    ultra = result["horizons"]["ultra"]
    assert ultra["direction"] == "none"
    assert ultra["signed_score"] == 0.0


def main() -> None:
    tests = [
        test_long_tp_hit,
        test_short_tp_hit,
        test_same_bar_is_conservative,
        test_manifest_tracks_both_directions_and_scores_signed,
        test_scoring_rejects_less_bad_direction_when_both_edges_are_negative,
    ]
    for test in tests:
        test()
        print(f"ok - {test.__name__}")
    print(f"{len(tests)} tests passed")


if __name__ == "__main__":
    main()
