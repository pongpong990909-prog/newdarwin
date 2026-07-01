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
from darwin2.core.profile import blocked_combos_from_profile, load_profile, portfolio_settings, resolve_path
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples
from portfolio_oos import DAY_MS, load_jsonl, run_portfolio_test, sample_time


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return ordered[low] * (1.0 - frac) + ordered[high] * frac


def parse_min_abs_score(specs: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for spec in specs:
        if "=" not in spec:
            raise ValueError(f"invalid --min-abs-score value: {spec}")
        horizon_name, raw_value = spec.split("=", 1)
        out[horizon_name.strip()] = float(raw_value)
    return out


def parse_blocked_combos(specs: list[str]) -> set[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    for spec in specs:
        parts = [item.strip() for item in spec.split(",")]
        if len(parts) != 3:
            raise ValueError(f"invalid --block-combo value: {spec}")
        out.add((parts[0], parts[1], parts[2]))
    return out


def iso_range(row: dict[str, Any]) -> str:
    period = row.get("test_period", {})
    return f"{period.get('start')} -> {period.get('end')}"


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(row["return_pct"]) for row in results]
    dds = [float(row["max_drawdown_pct"]) for row in results]
    closed = [int(row["closed_positions"]) for row in results]
    positive = sum(1 for item in returns if item > 0)
    negative = sum(1 for item in returns if item < 0)
    no_trade = sum(1 for item in closed if item == 0)
    return {
        "trials": len(results),
        "positive_trials": positive,
        "negative_trials": negative,
        "no_trade_trials": no_trade,
        "positive_rate": round(positive / len(results), 6) if results else 0.0,
        "avg_return_pct": round(statistics.mean(returns), 6) if returns else 0.0,
        "median_return_pct": round(statistics.median(returns), 6) if returns else 0.0,
        "p10_return_pct": round(pct(returns, 0.10), 6),
        "p25_return_pct": round(pct(returns, 0.25), 6),
        "p75_return_pct": round(pct(returns, 0.75), 6),
        "p90_return_pct": round(pct(returns, 0.90), 6),
        "worst_return_pct": round(min(returns), 6) if returns else 0.0,
        "best_return_pct": round(max(returns), 6) if returns else 0.0,
        "avg_drawdown_pct": round(statistics.mean(dds), 6) if dds else 0.0,
        "median_drawdown_pct": round(statistics.median(dds), 6) if dds else 0.0,
        "p90_drawdown_pct": round(pct(dds, 0.90), 6),
        "worst_drawdown_pct": round(max(dds), 6) if dds else 0.0,
        "avg_closed_positions": round(statistics.mean(closed), 6) if closed else 0.0,
        "median_closed_positions": round(statistics.median(closed), 6) if closed else 0.0,
    }


def render_markdown(payload: dict[str, Any]) -> str:
    summary = payload["summary"]
    lines = ["# Darwin2 Random Period OOS", ""]
    lines.append("## Summary")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    for key, value in summary.items():
        if key.endswith("_pct") or key == "positive_rate":
            if key == "positive_rate":
                lines.append(f"| {key} | {float(value) * 100:.2f}% |")
            else:
                lines.append(f"| {key} | {float(value):.2f}% |")
        else:
            lines.append(f"| {key} | {value} |")

    lines.extend([
        "",
        "## Worst Return Trials",
        "| Trial | Test Days | Period | Closed | Return | MaxDD | Guard Events |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    for row in sorted(payload["results"], key=lambda item: float(item["return_pct"]))[:15]:
        lines.append(
            f"| {row['trial_id']} | {row['test_days']} | {iso_range(row)} | {row['closed_positions']} "
            f"| {row['return_pct']:.2f}% | {row['max_drawdown_pct']:.2f}% "
            f"| {len(row.get('equity_guard_events', []))} |"
        )

    lines.extend([
        "",
        "## Worst Drawdown Trials",
        "| Trial | Test Days | Period | Closed | Return | MaxDD | Guard Events |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    for row in sorted(payload["results"], key=lambda item: float(item["max_drawdown_pct"]), reverse=True)[:15]:
        lines.append(
            f"| {row['trial_id']} | {row['test_days']} | {iso_range(row)} | {row['closed_positions']} "
            f"| {row['return_pct']:.2f}% | {row['max_drawdown_pct']:.2f}% "
            f"| {len(row.get('equity_guard_events', []))} |"
        )

    lines.extend([
        "",
        "## All Trials",
        "| Trial | Test Days | Period | Closed | Return | MaxDD |",
        "| --- | ---: | --- | ---: | ---: | ---: |",
    ])
    for row in payload["results"]:
        lines.append(
            f"| {row['trial_id']} | {row['test_days']} | {iso_range(row)} | {row['closed_positions']} "
            f"| {row['return_pct']:.2f}% | {row['max_drawdown_pct']:.2f}% |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run random-period anchored OOS validation")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--samples", default=str(ROOT / "data" / "experiments" / "state_v2" / "samples" / "ETHUSDC_samples_730d.jsonl"))
    parser.add_argument("--config", default=str(ROOT / "config" / "ethusdc_state_v2.json"))
    parser.add_argument("--trials", type=int, default=60)
    parser.add_argument("--seed", type=int, default=20260630)
    parser.add_argument("--train-days", type=int, default=365)
    parser.add_argument("--recent-days", type=int, default=120)
    parser.add_argument("--test-days-min", type=int, default=30)
    parser.add_argument("--test-days-max", type=int, default=90)
    parser.add_argument("--segment-days", type=int, default=90)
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
    parser.add_argument("--min-abs-score", action="append", default=[])
    parser.add_argument("--block-combo", action="append", default=[])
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
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "state_v2" / "random_period"))
    args = parser.parse_args()

    profile = load_profile(args.profile)
    if profile:
        profile_samples = resolve_path(profile.get("samples"))
        if profile_samples is not None:
            args.samples = str(profile_samples)
        profile_config = resolve_path(profile.get("config"))
        if profile_config is not None:
            args.config = str(profile_config)
        if profile.get("min_decision"):
            args.min_decision = str(profile["min_decision"])
        for name, value in portfolio_settings(profile).items():
            if value is not None and hasattr(args, name):
                setattr(args, name, value)
        if profile.get("allowed_horizons"):
            args.allowed_horizons = ",".join(profile["allowed_horizons"]) if isinstance(profile["allowed_horizons"], list) else str(profile["allowed_horizons"])
        if profile.get("allowed_directions"):
            args.allowed_directions = ",".join(profile["allowed_directions"]) if isinstance(profile["allowed_directions"], list) else str(profile["allowed_directions"])
        if isinstance(profile.get("min_abs_score"), dict):
            args.min_abs_score.extend(f"{key}={value}" for key, value in profile["min_abs_score"].items())
        args.block_combo.extend(blocked_combos_from_profile(profile))

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    rng = random.Random(args.seed)
    if not samples:
        raise RuntimeError("no samples available")
    if args.recent_days >= args.train_days:
        raise ValueError("--recent-days must be smaller than --train-days")
    if args.test_days_min <= 0 or args.test_days_max < args.test_days_min:
        raise ValueError("invalid test-days range")

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_ms = args.train_days * DAY_MS
    recent_ms = args.recent_days * DAY_MS
    min_test_ms = args.test_days_min * DAY_MS
    max_test_ms = args.test_days_max * DAY_MS
    earliest_test_start = start + train_ms
    latest_test_start = end - min_test_ms
    if latest_test_start <= earliest_test_start:
        raise RuntimeError("not enough data for requested random windows")

    allowed_horizons = {item.strip() for item in args.allowed_horizons.split(",") if item.strip()} or None
    allowed_directions = {item.strip() for item in args.allowed_directions.split(",") if item.strip()} or None
    min_abs_score_by_horizon = parse_min_abs_score(args.min_abs_score)
    blocked_combos = parse_blocked_combos(args.block_combo)

    results = []
    for trial_id in range(1, args.trials + 1):
        test_days = rng.randint(args.test_days_min, args.test_days_max)
        test_ms = test_days * DAY_MS
        test_start = rng.randint(earliest_test_start, end - test_ms)
        train_start = test_start - train_ms
        train_end = test_start
        test_end = test_start + test_ms

        train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
        recent_samples = [row for row in samples if train_end - recent_ms <= sample_time(row) < train_end]
        test_samples = [row for row in samples if test_start <= sample_time(row) < test_end]
        if not (train_samples and recent_samples and test_samples):
            continue

        base_manifest = build_manifest_from_labeled_samples(
            train_samples,
            config=config,
            version=f"random-base-trial-{trial_id}",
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
            version=f"random-recent-trial-{trial_id}",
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
            round_id=trial_id,
            train_start=train_start,
            train_end=train_end,
            test_start=test_start,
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
        result["trial_id"] = trial_id
        result["test_days"] = test_days
        result["train_samples"] = len(train_samples)
        result["recent_samples"] = len(recent_samples)
        result["test_samples"] = len(test_samples)
        results.append(result)

    payload = {
        "settings": vars(args),
        "profile": {
            "name": profile.get("name"),
            "path": profile.get("_profile_path"),
        } if profile else None,
        "summary": summarize(results),
        "results": results,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "random_period_oos.json"
    md_path = out_dir / "random_period_oos.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
