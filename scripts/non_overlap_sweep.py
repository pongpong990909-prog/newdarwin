#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_regime_adjusted_manifest import apply_regime_adjustment
from build_stability_manifest import apply_stability, build_segment_manifests
from darwin2.core.config import load_config
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples
from non_overlapping_random_oos import random_non_overlapping_windows, summarize_results, summarize_sets
from portfolio_oos import DAY_MS, load_jsonl, run_portfolio_test, sample_time
from random_period_oos import pct


VARIANTS: list[dict[str, Any]] = [
    {
        "name": "stable_score04_alloc75",
        "allocation": 0.75,
        "min_abs_score": {"short": 0.4},
    },
    {
        "name": "stable_score04_alloc75_block_bad2",
        "allocation": 0.75,
        "min_abs_score": {"short": 0.4},
        "blocked_combos": {
            ("uptrend.high.steady", "short", "long"),
            ("uptrend.mid.strong", "short", "short"),
        },
    },
    {
        "name": "stable_score04_alloc100",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.4},
    },
    {
        "name": "stable_score04_alloc100_block_bad2",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.4},
        "blocked_combos": {
            ("uptrend.high.steady", "short", "long"),
            ("uptrend.mid.strong", "short", "short"),
        },
    },
    {
        "name": "stable_score04_alloc100_guard6",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.4},
        "equity_guard_drawdown_pct": 6.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 120.0,
    },
    {
        "name": "aggressive_score035_alloc100",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
    },
    {
        "name": "aggressive_score035_alloc100_guard4",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
        "equity_guard_drawdown_pct": 4.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 120.0,
    },
    {
        "name": "aggressive_score035_alloc100_guard4_block_highsteady_long",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
        "blocked_combos": {
            ("uptrend.high.steady", "short", "long"),
        },
        "equity_guard_drawdown_pct": 4.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 120.0,
    },
    {
        "name": "aggressive_score035_alloc100_guard5",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
        "equity_guard_drawdown_pct": 5.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 168.0,
    },
    {
        "name": "strict_score045_alloc100",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.45},
    },
    {
        "name": "aggressive_score035_long_only_guard4",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
        "allowed_directions": {"long"},
        "equity_guard_drawdown_pct": 4.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 120.0,
    },
    {
        "name": "aggressive_score035_short_only_guard4",
        "allocation": 1.0,
        "min_abs_score": {"short": 0.35},
        "allowed_directions": {"short"},
        "equity_guard_drawdown_pct": 4.0,
        "equity_guard_daily_entries": 0,
        "equity_guard_cooldown_hours": 120.0,
    },
]


def jsonable(value: Any) -> Any:
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    return value


def compound_return(results: list[dict[str, Any]]) -> float:
    equity = 1.0
    for row in results:
        equity *= float(row["ending_equity"])
    return (equity - 1.0) * 100.0


def score_variant(summary: dict[str, Any], set_summary: dict[str, Any]) -> float:
    return (
        float(summary["avg_return_pct"])
        + float(summary["median_return_pct"]) * 0.5
        + float(summary["positive_rate"]) * 8.0
        + float(set_summary["positive_set_rate"]) * 8.0
        + min(float(summary["p10_return_pct"]), 0.0)
        - float(summary["worst_drawdown_pct"]) * 0.45
    )


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# ETHUSDC Non-Overlapping Random Optimization",
        "",
        "## Setup",
        "",
        "- Fee: 0",
        "- Symbol: ETHUSDC",
        "- Horizon: short only",
        "- Train: previous 365d",
        "- Recent regime: previous 120d",
        f"- Sets: {payload['settings']['sets']}",
        f"- Non-overlapping windows per set target: {payload['settings']['windows_per_set']}",
        f"- Test window length: {payload['settings']['test_days_min']}d to {payload['settings']['test_days_max']}d",
        "",
        "## Ranking",
        "",
        "| Rank | Variant | Windows + | Sets + | Avg Ret | Median Ret | P10 Ret | Worst Ret | Worst DD | Avg Trades | Score |",
        "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    ranked = sorted(payload["variants"], key=lambda item: float(item["score"]), reverse=True)
    for idx, item in enumerate(ranked, start=1):
        s = item["summary"]
        ss = item["set_summary"]
        lines.append(
            f"| {idx} | {item['name']} | {s['positive_windows']}/{s['windows']} | "
            f"{ss['positive_sets']}/{ss['sets']} | {s['avg_return_pct']:.2f}% | "
            f"{s['median_return_pct']:.2f}% | {s['p10_return_pct']:.2f}% | "
            f"{s['worst_return_pct']:.2f}% | {s['worst_drawdown_pct']:.2f}% | "
            f"{s['avg_closed_positions']:.1f} | {item['score']:.2f} |"
        )
    lines.extend(["", "## Variant Details", ""])
    for item in ranked:
        s = item["summary"]
        ss = item["set_summary"]
        lines.extend(
            [
                f"### {item['name']}",
                "",
                f"- Window positive rate: {s['positive_windows']}/{s['windows']} ({s['positive_rate'] * 100:.2f}%)",
                f"- Set positive rate: {ss['positive_sets']}/{ss['sets']} ({ss['positive_set_rate'] * 100:.2f}%)",
                f"- Average / median window return: {s['avg_return_pct']:.2f}% / {s['median_return_pct']:.2f}%",
                f"- P10 / worst window return: {s['p10_return_pct']:.2f}% / {s['worst_return_pct']:.2f}%",
                f"- Worst window drawdown: {s['worst_drawdown_pct']:.2f}%",
                f"- Average closed positions: {s['avg_closed_positions']:.1f}",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Sweep ETHUSDC variants on non-overlapping random windows")
    parser.add_argument("--samples", default=str(ROOT / "data" / "experiments" / "state_v2" / "samples" / "ETHUSDC_samples_730d.jsonl"))
    parser.add_argument("--config", default=str(ROOT / "config" / "ethusdc_state_v2.json"))
    parser.add_argument("--sets", type=int, default=8)
    parser.add_argument("--windows-per-set", type=int, default=6)
    parser.add_argument("--seed", type=int, default=20260630)
    parser.add_argument("--train-days", type=int, default=365)
    parser.add_argument("--recent-days", type=int, default=120)
    parser.add_argument("--test-days-min", type=int, default=30)
    parser.add_argument("--test-days-max", type=int, default=75)
    parser.add_argument("--max-window-attempts", type=int, default=2000)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "state_v2" / "non_overlap_random_sweep"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    data_start = sample_time(samples[0])
    data_end = sample_time(samples[-1])
    train_ms = args.train_days * DAY_MS
    recent_ms = args.recent_days * DAY_MS
    earliest_test_start = data_start + train_ms
    rng = random.Random(args.seed)

    windows_by_set: list[list[tuple[int, int, int]]] = []
    for _ in range(args.sets):
        windows_by_set.append(
            random_non_overlapping_windows(
                rng=rng,
                earliest_start=earliest_test_start,
                latest_end=data_end,
                min_days=args.test_days_min,
                max_days=args.test_days_max,
                target_windows=args.windows_per_set,
                max_attempts=args.max_window_attempts,
            )
        )

    prepared: list[dict[str, Any]] = []
    global_id = 1
    for set_id, windows in enumerate(windows_by_set, start=1):
        for test_start, test_end, test_days in windows:
            train_start = test_start - train_ms
            train_end = test_start
            train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
            recent_samples = [row for row in samples if train_end - recent_ms <= sample_time(row) < train_end]
            test_samples = [row for row in samples if test_start <= sample_time(row) < test_end]
            if not (train_samples and recent_samples and test_samples):
                continue
            base_manifest = build_manifest_from_labeled_samples(train_samples, config=config, version=f"non-overlap-sweep-base-{global_id}")
            segment_maps = build_segment_manifests(train_samples, config=config, segment_days=90)
            stability_manifest = apply_stability(
                base_manifest,
                segment_maps,
                min_segment_samples=12,
                min_positive_segments=3,
                max_negative_segments=1,
                neutral_edge=0.03,
                recent_segments=2,
                recent_min_edge=-0.02,
                unstable_mode="scale",
                unstable_multiplier=0.25,
            )
            recent_manifest = build_manifest_from_labeled_samples(recent_samples, config=config, version=f"non-overlap-sweep-recent-{global_id}")
            regime_manifest = apply_regime_adjustment(
                base_manifest=stability_manifest,
                recent_manifest=recent_manifest,
                neutral_edge=0.03,
                min_recent_samples=12,
                boost_factor=1.2,
                agree_factor=1.0,
                weak_factor=0.6,
                oppose_factor=0.25,
                missing_factor=0.5,
                disable_below_abs_edge=0.04,
            )
            prepared.append(
                {
                    "global_id": global_id,
                    "set_id": set_id,
                    "test_start": test_start,
                    "test_end": test_end,
                    "test_days": test_days,
                    "train_start": train_start,
                    "train_end": train_end,
                    "train_samples": train_samples,
                    "test_samples": test_samples,
                    "manifest": regime_manifest,
                }
            )
            global_id += 1

    variant_payloads = []
    for variant in VARIANTS:
        results: list[dict[str, Any]] = []
        set_rows: list[dict[str, Any]] = []
        by_set: dict[int, list[dict[str, Any]]] = {}
        for item in prepared:
            result = run_portfolio_test(
                train_samples=item["train_samples"],
                test_samples=item["test_samples"],
                config=config,
                manifest_data_override=item["manifest"],
                round_id=int(item["global_id"]),
                train_start=int(item["train_start"]),
                train_end=int(item["train_end"]),
                test_start=int(item["test_start"]),
                test_end=int(item["test_end"]),
                min_decision="strong",
                max_open_positions=3,
                max_daily_entries=3,
                allocation=float(variant["allocation"]),
                round_trip_fee_pct=0.0,
                dedup_hours=8.0,
                dedup_price_move=0.01,
                prevent_same_horizon_direction=True,
                max_open_per_direction=0,
                max_open_per_horizon=0,
                allowed_horizons={"short"},
                allowed_directions=variant.get("allowed_directions"),
                min_abs_score_by_horizon=dict(variant["min_abs_score"]),
                blocked_combos=set(variant.get("blocked_combos", set())),
                bucket_loss_streak=0,
                bucket_cooldown_hours=24.0,
                equity_guard_drawdown_pct=float(variant.get("equity_guard_drawdown_pct", 0.0)) / 100.0,
                equity_guard_daily_entries=int(variant.get("equity_guard_daily_entries", 1)),
                equity_guard_cooldown_hours=float(variant.get("equity_guard_cooldown_hours", 48.0)),
            )
            result["trial_id"] = item["global_id"]
            result["set_id"] = item["set_id"]
            result["test_days"] = item["test_days"]
            results.append(result)
            by_set.setdefault(int(item["set_id"]), []).append(result)
        for set_id, rows in sorted(by_set.items()):
            set_rows.append(
                {
                    "set_id": set_id,
                    "windows": len(rows),
                    "compounded_return_pct": round(compound_return(rows), 6),
                    "worst_drawdown_pct": round(max(float(row["max_drawdown_pct"]) for row in rows), 6) if rows else 0.0,
                    "positive_windows": sum(1 for row in rows if float(row["return_pct"]) > 0),
                }
            )
        summary = summarize_results(results)
        set_summary = summarize_sets(set_rows)
        variant_payloads.append(
            {
                "name": variant["name"],
                "settings": jsonable(variant),
                "score": round(score_variant(summary, set_summary), 6),
                "summary": summary,
                "set_summary": set_summary,
                "sets": set_rows,
                "results": results,
            }
        )

    payload = {
        "settings": vars(args),
        "prepared_windows": [
            {
                "global_id": item["global_id"],
                "set_id": item["set_id"],
                "test_start": item["test_start"],
                "test_end": item["test_end"],
                "test_days": item["test_days"],
            }
            for item in prepared
        ],
        "variants": variant_payloads,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "non_overlap_sweep.json"
    md_path = out_dir / "non_overlap_sweep.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    compact = [
        {
            "name": item["name"],
            "score": item["score"],
            "summary": item["summary"],
            "set_summary": item["set_summary"],
        }
        for item in sorted(variant_payloads, key=lambda row: float(row["score"]), reverse=True)
    ]
    print(json.dumps({"report_json": str(json_path), "report_md": str(md_path), "ranking": compact}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
