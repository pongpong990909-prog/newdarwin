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

from darwin2.core.config import load_config
from darwin2.core.profile import blocked_combos_from_profile, load_profile, portfolio_settings, resolve_path
from portfolio_oos import DAY_MS, load_jsonl, render_markdown, run_portfolio_test, sample_time


def parse_combo(spec: str) -> tuple[str, str, str]:
    parts = [item.strip() for item in spec.split(",")]
    if len(parts) != 3:
        raise ValueError(f"invalid combo value: {spec}")
    return (parts[0], parts[1], parts[2])


def parse_min_abs_score(values: list[str]) -> dict[str, float]:
    parsed: dict[str, float] = {}
    for spec in values:
        if "=" not in spec:
            raise ValueError(f"invalid --min-abs-score value: {spec}")
        horizon, raw_value = spec.split("=", 1)
        parsed[horizon.strip()] = float(raw_value)
    return parsed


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


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one static long-window manifest OOS validation")
    parser.add_argument("--profile", default=None, help="Strategy profile JSON path")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_365d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--manifest", default=None, help="Use an existing manifest instead of training one from the train split")
    parser.add_argument("--train-days", type=int, default=240)
    parser.add_argument("--test-days", type=int, default=0, help="Use 0 to test all remaining samples")
    parser.add_argument("--min-decision", default="strong", choices=["watch", "announce", "strong"])
    parser.add_argument("--max-open-positions", type=int, default=3)
    parser.add_argument("--max-open-per-direction", type=int, default=0)
    parser.add_argument("--max-open-per-horizon", type=int, default=0)
    parser.add_argument("--max-daily-entries", type=int, default=3)
    parser.add_argument("--allocation", type=float, default=0.75)
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--allow-same-horizon-direction", action="store_true")
    parser.add_argument("--allowed-horizons", default="")
    parser.add_argument("--allowed-directions", default="")
    parser.add_argument("--min-abs-score", action="append", default=[])
    parser.add_argument("--block-combo", action="append", default=[])
    parser.add_argument("--bucket-loss-streak", type=int, default=0)
    parser.add_argument("--bucket-cooldown-hours", type=float, default=24.0)
    parser.add_argument("--equity-guard-drawdown-pct", type=float, default=0.0)
    parser.add_argument("--equity-guard-daily-entries", type=int, default=1)
    parser.add_argument("--equity-guard-cooldown-hours", type=float, default=48.0)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "365d" / "ETHUSDC" / "static_manifest_oos"))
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
        args.block_combo.extend(blocked_combos_from_profile(profile))

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    if not samples:
        raise RuntimeError("no samples available")

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_end = start + args.train_days * DAY_MS
    if args.test_days > 0:
        test_end = min(end, train_end + args.test_days * DAY_MS)
    else:
        test_end = end
    train_samples = [row for row in samples if start <= sample_time(row) < train_end]
    test_samples = [row for row in samples if train_end <= sample_time(row) <= test_end]
    if not train_samples or not test_samples:
        raise RuntimeError("not enough samples for requested train/test split")

    allowed_horizons = {item.strip() for item in args.allowed_horizons.split(",") if item.strip()} or None
    allowed_directions = {item.strip() for item in args.allowed_directions.split(",") if item.strip()} or None
    blocked_combos = {parse_combo(spec) for spec in args.block_combo}
    min_abs_score_by_horizon = parse_min_abs_score(args.min_abs_score)

    round_result = run_portfolio_test(
        train_samples=train_samples,
        test_samples=test_samples,
        config=config,
        manifest_data_override=json.loads(Path(args.manifest).read_text(encoding="utf-8")) if args.manifest else None,
        round_id=1,
        train_start=start,
        train_end=train_end,
        test_start=train_end,
        test_end=test_end,
        min_decision=args.min_decision,
        max_open_positions=args.max_open_positions,
        max_daily_entries=args.max_daily_entries,
        allocation=args.allocation,
        round_trip_fee_pct=0.0,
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
    payload = {
        "profile": {
            "name": profile.get("name"),
            "path": profile.get("_profile_path"),
        }
        if profile
        else None,
        "settings": vars(args),
        "summary": aggregate([round_result]),
        "rounds": [round_result],
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "static_manifest_oos.json"
    md_path = out_dir / "static_manifest_oos.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown([round_result]), encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
