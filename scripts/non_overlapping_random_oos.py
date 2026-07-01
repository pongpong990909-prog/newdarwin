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
from random_period_oos import parse_blocked_combos, parse_min_abs_score, pct, render_markdown


def overlaps(candidate: tuple[int, int], existing: list[tuple[int, int]]) -> bool:
    start, end = candidate
    return any(start < old_end and end > old_start for old_start, old_end in existing)


def random_non_overlapping_windows(
    *,
    rng: random.Random,
    earliest_start: int,
    latest_end: int,
    min_days: int,
    max_days: int,
    target_windows: int,
    max_attempts: int,
) -> list[tuple[int, int, int]]:
    windows: list[tuple[int, int, int]] = []
    ranges: list[tuple[int, int]] = []
    for _ in range(max_attempts):
        if len(windows) >= target_windows:
            break
        days = rng.randint(min_days, max_days)
        length = days * DAY_MS
        latest_start = latest_end - length
        if latest_start <= earliest_start:
            continue
        start = rng.randint(earliest_start, latest_start)
        end = start + length
        if overlaps((start, end), ranges):
            continue
        ranges.append((start, end))
        windows.append((start, end, days))
    return sorted(windows, key=lambda item: item[0])


def summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(row["return_pct"]) for row in results]
    dds = [float(row["max_drawdown_pct"]) for row in results]
    closed = [int(row["closed_positions"]) for row in results]
    positive = sum(1 for item in returns if item > 0)
    return {
        "windows": len(results),
        "positive_windows": positive,
        "negative_windows": sum(1 for item in returns if item < 0),
        "no_trade_windows": sum(1 for item in closed if item == 0),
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


def summarize_sets(sets: list[dict[str, Any]]) -> dict[str, Any]:
    if not sets:
        return {
            "sets": 0,
            "positive_sets": 0,
            "positive_set_rate": 0.0,
            "avg_set_return_pct": 0.0,
            "median_set_return_pct": 0.0,
            "worst_set_return_pct": 0.0,
            "best_set_return_pct": 0.0,
            "worst_set_drawdown_pct": 0.0,
        }
    returns = [float(item["compounded_return_pct"]) for item in sets]
    dds = [float(item["worst_drawdown_pct"]) for item in sets]
    positive = sum(1 for item in returns if item > 0)
    return {
        "sets": len(sets),
        "positive_sets": positive,
        "positive_set_rate": round(positive / len(sets), 6),
        "avg_set_return_pct": round(statistics.mean(returns), 6),
        "median_set_return_pct": round(statistics.median(returns), 6),
        "p10_set_return_pct": round(pct(returns, 0.10), 6),
        "worst_set_return_pct": round(min(returns), 6),
        "best_set_return_pct": round(max(returns), 6),
        "worst_set_drawdown_pct": round(max(dds), 6),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run random OOS validation with non-overlapping test windows inside each set")
    parser.add_argument("--profile", default=None)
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
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "state_v2" / "non_overlap_random"))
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
    if not samples:
        raise RuntimeError("no samples available")
    if args.recent_days >= args.train_days:
        raise ValueError("--recent-days must be smaller than --train-days")

    data_start = sample_time(samples[0])
    data_end = sample_time(samples[-1])
    train_ms = args.train_days * DAY_MS
    recent_ms = args.recent_days * DAY_MS
    earliest_test_start = data_start + train_ms
    if data_end - earliest_test_start < args.test_days_min * DAY_MS:
        raise RuntimeError("not enough data for requested non-overlapping windows")

    allowed_horizons = {item.strip() for item in args.allowed_horizons.split(",") if item.strip()} or None
    allowed_directions = {item.strip() for item in args.allowed_directions.split(",") if item.strip()} or None
    min_abs_score_by_horizon = parse_min_abs_score(args.min_abs_score)
    blocked_combos = parse_blocked_combos(args.block_combo)

    rng = random.Random(args.seed)
    all_results: list[dict[str, Any]] = []
    set_results: list[dict[str, Any]] = []
    global_trial_id = 1
    for set_id in range(1, args.sets + 1):
        windows = random_non_overlapping_windows(
            rng=rng,
            earliest_start=earliest_test_start,
            latest_end=data_end,
            min_days=args.test_days_min,
            max_days=args.test_days_max,
            target_windows=args.windows_per_set,
            max_attempts=args.max_window_attempts,
        )
        current_set_results: list[dict[str, Any]] = []
        compounded = 1.0
        worst_dd = 0.0
        for test_start, test_end, test_days in windows:
            train_start = test_start - train_ms
            train_end = test_start
            train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
            recent_samples = [row for row in samples if train_end - recent_ms <= sample_time(row) < train_end]
            test_samples = [row for row in samples if test_start <= sample_time(row) < test_end]
            if not (train_samples and recent_samples and test_samples):
                continue

            base_manifest = build_manifest_from_labeled_samples(
                train_samples,
                config=config,
                version=f"non-overlap-base-set-{set_id}-trial-{global_trial_id}",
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
                version=f"non-overlap-recent-set-{set_id}-trial-{global_trial_id}",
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
                round_id=global_trial_id,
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
            result["set_id"] = set_id
            result["trial_id"] = global_trial_id
            result["test_days"] = test_days
            result["train_samples"] = len(train_samples)
            result["recent_samples"] = len(recent_samples)
            result["test_samples"] = len(test_samples)
            all_results.append(result)
            current_set_results.append(result)
            compounded *= float(result["ending_equity"])
            worst_dd = max(worst_dd, float(result["max_drawdown_pct"]))
            global_trial_id += 1

        set_results.append(
            {
                "set_id": set_id,
                "windows": len(current_set_results),
                "compounded_return_pct": round((compounded - 1.0) * 100.0, 6),
                "worst_drawdown_pct": round(worst_dd, 6),
                "positive_windows": sum(1 for item in current_set_results if float(item["return_pct"]) > 0),
            }
        )

    payload = {
        "settings": vars(args),
        "profile": {
            "name": profile.get("name"),
            "path": profile.get("_profile_path"),
        } if profile else None,
        "summary": summarize_results(all_results),
        "set_summary": summarize_sets(set_results),
        "sets": set_results,
        "results": all_results,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "non_overlapping_random_oos.json"
    md_path = out_dir / "non_overlapping_random_oos.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown({"summary": payload["summary"], "results": all_results}), encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "set_summary": payload["set_summary"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
