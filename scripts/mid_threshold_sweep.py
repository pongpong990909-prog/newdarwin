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
from portfolio_oos import DAY_MS, load_jsonl, run_portfolio_test, sample_time


def run_mid_threshold(
    *,
    samples: list[dict[str, Any]],
    config: dict[str, Any],
    mid_threshold: float,
    train_days: int,
    test_days: int,
    step_days: int,
    allocation: float,
) -> dict[str, Any]:
    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_ms = train_days * DAY_MS
    test_ms = test_days * DAY_MS
    step_ms = step_days * DAY_MS
    rounds = []
    train_start = start
    round_id = 1
    while True:
        train_end = train_start + train_ms
        test_start = train_end
        test_end = test_start + test_ms
        if test_end > end:
            break
        train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
        test_samples = [row for row in samples if test_start <= sample_time(row) < test_end]
        if train_samples and test_samples:
            rounds.append(
                run_portfolio_test(
                    train_samples=train_samples,
                    test_samples=test_samples,
                    config=config,
                    round_id=round_id,
                    train_start=train_start,
                    train_end=train_end,
                    test_start=test_start,
                    test_end=test_end,
                    min_decision="strong",
                    max_open_positions=3,
                    max_daily_entries=3,
                    allocation=allocation,
                    round_trip_fee_pct=0.0,
                    dedup_hours=8.0,
                    dedup_price_move=0.01,
                    prevent_same_horizon_direction=True,
                    max_open_per_direction=0,
                    max_open_per_horizon=0,
                    allowed_horizons=None,
                    allowed_directions=None,
                    min_abs_score_by_horizon={"mid": mid_threshold},
                    blocked_combos=set(),
                    bucket_loss_streak=0,
                    bucket_cooldown_hours=24.0,
                    equity_guard_drawdown_pct=0.0,
                    equity_guard_daily_entries=1,
                    equity_guard_cooldown_hours=48.0,
                )
            )
        round_id += 1
        train_start += step_ms

    compounded = 1.0
    closed = 0
    positive = 0
    worst_dd = 0.0
    horizon: dict[str, int] = {}
    direction: dict[str, int] = {}
    horizon_direction: dict[str, int] = {}
    for row in rounds:
        compounded *= float(row["ending_equity"])
        closed += int(row["closed_positions"])
        positive += 1 if float(row["return_pct"]) > 0 else 0
        worst_dd = max(worst_dd, float(row["max_drawdown_pct"]))
        for key, value in row.get("by_horizon", {}).items():
            horizon[key] = horizon.get(key, 0) + int(value)
        for key, value in row.get("by_direction", {}).items():
            direction[key] = direction.get(key, 0) + int(value)
        for key, value in row.get("by_horizon_direction", {}).items():
            horizon_direction[key] = horizon_direction.get(key, 0) + int(value)
    mid_share = horizon.get("mid", 0) / closed * 100.0 if closed else 0.0
    short_share = direction.get("short", 0) / closed * 100.0 if closed else 0.0
    top_bucket, top_count = max(horizon_direction.items(), key=lambda item: item[1], default=("", 0))
    top_share = top_count / closed * 100.0 if closed else 0.0
    return {
        "mid_threshold": mid_threshold,
        "rounds": len(rounds),
        "closed_positions": closed,
        "positive_rounds": positive,
        "compounded_return_pct": round((compounded - 1.0) * 100.0, 6),
        "worst_round_drawdown_pct": round(worst_dd, 6),
        "mid_share_pct": round(mid_share, 2),
        "short_direction_share_pct": round(short_share, 2),
        "top_horizon_direction": top_bucket,
        "top_horizon_direction_share_pct": round(top_share, 2),
        "round_results": rounds,
    }


def render(results: list[dict[str, Any]]) -> str:
    lines = ["# Darwin2 Mid Threshold Sweep", ""]
    lines.append("| MidThreshold | Closed | Positive | Return | WorstDD | MidShare | ShortShare | Top Bucket | Top Share |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in results:
        lines.append(
            f"| {row['mid_threshold']:.2f} | {row['closed_positions']} | {row['positive_rounds']}/{row['rounds']} "
            f"| {row['compounded_return_pct']:.2f}% | {row['worst_round_drawdown_pct']:.2f}% "
            f"| {row['mid_share_pct']:.1f}% | {row['short_direction_share_pct']:.1f}% "
            f"| {row['top_horizon_direction']} | {row['top_horizon_direction_share_pct']:.1f}% |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Sweep minimum abs score required for mid-horizon trades")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_365d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--thresholds", default="0,0.75,1.0,1.25,1.5")
    parser.add_argument("--train-days", type=int, default=180)
    parser.add_argument("--test-days", type=int, default=30)
    parser.add_argument("--step-days", type=int, default=30)
    parser.add_argument("--allocation", type=float, default=0.25)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "365d"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    thresholds = [float(item.strip()) for item in args.thresholds.split(",") if item.strip()]
    results = [
        run_mid_threshold(
            samples=samples,
            config=config,
            mid_threshold=threshold,
            train_days=args.train_days,
            test_days=args.test_days,
            step_days=args.step_days,
            allocation=args.allocation,
        )
        for threshold in thresholds
    ]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "mid_threshold_sweep.json"
    md_path = out_dir / "mid_threshold_sweep.md"
    json_path.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render(results), encoding="utf-8")
    best = sorted(results, key=lambda row: (row["compounded_return_pct"], -row["worst_round_drawdown_pct"]), reverse=True)[0]
    print(json.dumps({"thresholds": thresholds, "best_threshold": best["mid_threshold"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
