from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.scoring import analyze_opportunity
from darwin2.training.sample_labeler import label_sample_outcomes
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples


def test_manifest_tracks_both_directions_and_scores_signed():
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


def test_scoring_rejects_less_bad_direction_when_both_edges_are_negative():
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
