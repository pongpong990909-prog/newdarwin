#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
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
from portfolio_oos import DAY_MS, load_jsonl, run_portfolio_test, sample_time


def aggregate(rounds: list[dict[str, Any]]) -> dict[str, Any]:
    compounded = 1.0
    closed = 0
    positive = 0
    worst_dd = 0.0
    for row in rounds:
        compounded *= float(row["ending_equity"])
        closed += int(row["closed_positions"])
        positive += 1 if float(row["return_pct"]) > 0 else 0
        worst_dd = max(worst_dd, float(row["max_drawdown_pct"]))
    return {
        "rounds": len(rounds),
        "closed_positions": closed,
        "positive_rounds": positive,
        "compounded_return_pct": round((compounded - 1.0) * 100.0, 6),
        "worst_round_drawdown_pct": round(worst_dd, 6),
    }


def render_markdown(payload: dict[str, Any]) -> str:
    summary = payload["summary"]
    lines = ["# Darwin2 Anchored Regime OOS", ""]
    lines.append("## Aggregate")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| rounds | {summary['rounds']} |")
    lines.append(f"| closed_positions | {summary['closed_positions']} |")
    lines.append(f"| positive_rounds | {summary['positive_rounds']}/{summary['rounds']} |")
    lines.append(f"| compounded_return_pct | {summary['compounded_return_pct']:.2f}% |")
    lines.append(f"| worst_round_drawdown_pct | {summary['worst_round_drawdown_pct']:.2f}% |")
    lines.append("")
    lines.append("## Rounds")
    lines.append("| Round | Train Samples | Recent Samples | Test Samples | Closed | Return | MaxDD | Active | Weak |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for item in payload["round_details"]:
        result = item["test_round"]
        status = item["manifest_summary"].get("status_counts", {})
        lines.append(
            f"| {result['round_id']} | {item['train_samples']} | {item['recent_samples']} | {item['test_samples']} "
            f"| {result['closed_positions']} | {result['return_pct']:.2f}% | {result['max_drawdown_pct']:.2f}% "
            f"| {status.get('active', 0)} | {status.get('regime_weak', 0)} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run anchored static stability + recent regime OOS validation")
    parser.add_argument("--samples", default=str(ROOT / "data" / "long" / "samples" / "ETHUSDC_samples_730d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=365)
    parser.add_argument("--segment-days", type=int, default=90)
    parser.add_argument("--recent-days", type=int, default=120)
    parser.add_argument("--test-days", type=int, default=60)
    parser.add_argument("--step-days", type=int, default=60)
    parser.add_argument("--min-decision", default="strong", choices=["watch", "announce", "strong"])
    parser.add_argument("--max-open-positions", type=int, default=3)
    parser.add_argument("--max-open-per-direction", type=int, default=0)
    parser.add_argument("--max-open-per-horizon", type=int, default=0)
    parser.add_argument("--max-daily-entries", type=int, default=3)
    parser.add_argument("--allow-same-horizon-direction", action="store_true")
    parser.add_argument("--allocation", type=float, default=0.75)
    parser.add_argument("--round-trip-fee-pct", type=float, default=0.0)
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--allowed-horizons", default="")
    parser.add_argument("--allowed-directions", default="")
    parser.add_argument(
        "--min-abs-score",
        action="append",
        default=[],
        help="Per-horizon minimum abs score, for example short=0.4. Can be repeated.",
    )
    parser.add_argument(
        "--block-combo",
        action="append",
        default=[],
        help="Block one state,horizon,direction combo, for example uptrend.high.steady,short,long. Can be repeated.",
    )
    parser.add_argument("--bucket-loss-streak", type=int, default=0)
    parser.add_argument("--bucket-cooldown-hours", type=float, default=24.0)
    parser.add_argument("--equity-guard-drawdown-pct", type=float, default=0.0)
    parser.add_argument("--equity-guard-daily-entries", type=int, default=1)
    parser.add_argument("--equity-guard-cooldown-hours", type=float, default=48.0)
    parser.add_argument("--min-segment-samples", type=int, default=12)
    parser.add_argument("--min-positive-segments", type=int, default=3)
    parser.add_argument("--max-negative-segments", type=int, default=1)
    parser.add_argument("--stability-neutral-edge", type=float, default=0.03)
    parser.add_argument("--stability-recent-segments", type=int, default=2)
    parser.add_argument("--stability-recent-min-edge", type=float, default=-0.02)
    parser.add_argument("--unstable-mode", choices=["disable", "scale"], default="scale")
    parser.add_argument("--unstable-multiplier", type=float, default=0.25)
    parser.add_argument("--regime-neutral-edge", type=float, default=0.03)
    parser.add_argument("--min-recent-samples", type=int, default=12)
    parser.add_argument("--boost-factor", type=float, default=1.2)
    parser.add_argument("--agree-factor", type=float, default=1.0)
    parser.add_argument("--weak-factor", type=float, default=0.6)
    parser.add_argument("--oppose-factor", type=float, default=0.25)
    parser.add_argument("--missing-factor", type=float, default=0.5)
    parser.add_argument("--disable-below-abs-edge", type=float, default=0.04)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "anchored_regime_365_120_60"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    if not samples:
        raise RuntimeError("no samples available")
    if args.recent_days >= args.train_days:
        raise ValueError("--recent-days must be smaller than --train-days")

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_ms = args.train_days * DAY_MS
    recent_ms = args.recent_days * DAY_MS
    test_ms = args.test_days * DAY_MS
    step_ms = args.step_days * DAY_MS

    rounds = []
    details = []
    train_start = start
    round_id = 1
    allowed_horizons = {item.strip() for item in args.allowed_horizons.split(",") if item.strip()} or None
    allowed_directions = {item.strip() for item in args.allowed_directions.split(",") if item.strip()} or None
    min_abs_score_by_horizon: dict[str, float] = {}
    for spec in args.min_abs_score:
        if "=" not in spec:
            raise ValueError(f"invalid --min-abs-score value: {spec}")
        horizon_name, raw_value = spec.split("=", 1)
        min_abs_score_by_horizon[horizon_name.strip()] = float(raw_value)
    blocked_combos: set[tuple[str, str, str]] = set()
    for spec in args.block_combo:
        parts = [item.strip() for item in spec.split(",")]
        if len(parts) != 3:
            raise ValueError(f"invalid --block-combo value: {spec}")
        blocked_combos.add((parts[0], parts[1], parts[2]))
    while True:
        train_end = train_start + train_ms
        test_end = train_end + test_ms
        if test_end > end:
            break

        train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
        recent_samples = [row for row in samples if train_end - recent_ms <= sample_time(row) < train_end]
        test_samples = [row for row in samples if train_end <= sample_time(row) < test_end]
        if not (train_samples and recent_samples and test_samples):
            train_start += step_ms
            round_id += 1
            continue

        base_manifest = build_manifest_from_labeled_samples(
            train_samples,
            config=config,
            version=f"anchored-base-round-{round_id}",
        )
        segment_maps = build_segment_manifests(train_samples, config=config, segment_days=args.segment_days)
        stability_manifest = apply_stability(
            base_manifest,
            segment_maps,
            min_segment_samples=args.min_segment_samples,
            min_positive_segments=args.min_positive_segments,
            max_negative_segments=args.max_negative_segments,
            neutral_edge=args.stability_neutral_edge,
            recent_segments=args.stability_recent_segments,
            recent_min_edge=args.stability_recent_min_edge,
            unstable_mode=args.unstable_mode,
            unstable_multiplier=args.unstable_multiplier,
        )
        recent_manifest = build_manifest_from_labeled_samples(
            recent_samples,
            config=config,
            version=f"anchored-recent-round-{round_id}",
        )
        regime_manifest = apply_regime_adjustment(
            base_manifest=stability_manifest,
            recent_manifest=recent_manifest,
            neutral_edge=args.regime_neutral_edge,
            min_recent_samples=args.min_recent_samples,
            boost_factor=args.boost_factor,
            agree_factor=args.agree_factor,
            weak_factor=args.weak_factor,
            oppose_factor=args.oppose_factor,
            missing_factor=args.missing_factor,
            disable_below_abs_edge=args.disable_below_abs_edge,
        )
        result = run_portfolio_test(
            train_samples=train_samples,
            test_samples=test_samples,
            config=config,
            manifest_data_override=regime_manifest,
            round_id=round_id,
            train_start=train_start,
            train_end=train_end,
            test_start=train_end,
            test_end=test_end,
            min_decision=args.min_decision,
            max_open_positions=args.max_open_positions,
            max_daily_entries=args.max_daily_entries,
            allocation=args.allocation,
            round_trip_fee_pct=args.round_trip_fee_pct / 100.0,
            dedup_hours=args.dedup_hours,
            dedup_price_move=args.dedup_price_move,
            prevent_same_horizon_direction=not args.allow_same_horizon_direction,
            max_open_per_direction=args.max_open_per_direction,
            max_open_per_horizon=args.max_open_per_horizon,
            allowed_horizons=allowed_horizons,
            allowed_directions=allowed_directions,
            min_abs_score_by_horizon=min_abs_score_by_horizon,
            blocked_combos=blocked_combos,
            bucket_loss_streak=args.bucket_loss_streak,
            bucket_cooldown_hours=args.bucket_cooldown_hours,
            equity_guard_drawdown_pct=args.equity_guard_drawdown_pct / 100.0,
            equity_guard_daily_entries=args.equity_guard_daily_entries,
            equity_guard_cooldown_hours=args.equity_guard_cooldown_hours,
        )
        result["manifest_summary"] = regime_manifest.get("summary", {})
        rounds.append(result)
        details.append(
            {
                "round_id": round_id,
                "train_samples": len(train_samples),
                "recent_samples": len(recent_samples),
                "test_samples": len(test_samples),
                "manifest_summary": regime_manifest.get("summary", {}),
                "test_round": result,
            }
        )
        train_start += step_ms
        round_id += 1

    payload = {
        "settings": vars(args),
        "summary": aggregate(rounds),
        "rounds": rounds,
        "round_details": details,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "anchored_regime_oos.json"
    md_path = out_dir / "anchored_regime_oos.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
