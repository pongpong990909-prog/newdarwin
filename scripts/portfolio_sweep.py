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
from portfolio_oos import DAY_MS, load_jsonl, render_markdown, run_portfolio_test, sample_time


def run_one_config(
    *,
    samples: list[dict[str, Any]],
    config: dict[str, Any],
    train_days: int,
    test_days: int,
    step_days: int,
    min_decision: str,
    max_open_positions: int,
    max_daily_entries: int,
    allocation: float,
    dedup_hours: float,
    dedup_price_move: float,
) -> dict[str, Any]:
    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_days_ms = train_days * DAY_MS
    test_days_ms = test_days * DAY_MS
    step_days_ms = step_days * DAY_MS
    rounds = []
    train_start = start
    round_id = 1
    while True:
        train_end = train_start + train_days_ms
        test_start = train_end
        test_end = test_start + test_days_ms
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
                    min_decision=min_decision,
                    max_open_positions=max_open_positions,
                    max_daily_entries=max_daily_entries,
                    allocation=allocation,
                    round_trip_fee_pct=0.0,
                    dedup_hours=dedup_hours,
                    dedup_price_move=dedup_price_move,
                    prevent_same_horizon_direction=True,
                    max_open_per_direction=0,
                    max_open_per_horizon=0,
                    allowed_horizons=None,
                    allowed_directions=None,
                    min_abs_score_by_horizon={},
                    blocked_combos=set(),
                    bucket_loss_streak=0,
                    bucket_cooldown_hours=24.0,
                    equity_guard_drawdown_pct=0.0,
                    equity_guard_daily_entries=1,
                    equity_guard_cooldown_hours=48.0,
                )
            )
        round_id += 1
        train_start += step_days_ms

    compounded = 1.0
    for row in rounds:
        compounded *= float(row["ending_equity"])
    closed = sum(int(row["closed_positions"]) for row in rounds)
    worst_dd = max((float(row["max_drawdown_pct"]) for row in rounds), default=0.0)
    positive_rounds = sum(1 for row in rounds if float(row["return_pct"]) > 0)
    return {
        "params": {
            "min_decision": min_decision,
            "max_open_positions": max_open_positions,
            "max_daily_entries": max_daily_entries,
            "allocation": allocation,
        },
        "rounds": len(rounds),
        "closed_positions": closed,
        "positive_rounds": positive_rounds,
        "compounded_return_pct": round((compounded - 1.0) * 100, 6),
        "worst_round_drawdown_pct": round(worst_dd, 6),
        "avg_trades_per_round": round(closed / len(rounds), 2) if rounds else 0.0,
        "round_results": rounds,
    }


def render_sweep(results: list[dict[str, Any]]) -> str:
    lines = ["# Darwin2 Portfolio Sweep", ""]
    lines.append("| Rank | Decision | MaxOpen | MaxDaily | Closed | Positive | Return | WorstDD | AvgTrades |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for idx, row in enumerate(results, start=1):
        params = row["params"]
        lines.append(
            f"| {idx} | {params['min_decision']} | {params['max_open_positions']} | {params['max_daily_entries']} "
            f"| {row['closed_positions']} | {row['positive_rounds']}/{row['rounds']} "
            f"| {row['compounded_return_pct']:.2f}% | {row['worst_round_drawdown_pct']:.2f}% "
            f"| {row['avg_trades_per_round']:.1f} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Sweep constrained portfolio OOS parameters")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_365d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=180)
    parser.add_argument("--test-days", type=int, default=30)
    parser.add_argument("--step-days", type=int, default=30)
    parser.add_argument("--allocation", type=float, default=0.25)
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "365d"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    raw_results = []
    for min_decision in ("announce", "strong"):
        for max_open_positions in (1, 2, 3):
            for max_daily_entries in (1, 2, 3):
                raw_results.append(
                    run_one_config(
                        samples=samples,
                        config=config,
                        train_days=args.train_days,
                        test_days=args.test_days,
                        step_days=args.step_days,
                        min_decision=min_decision,
                        max_open_positions=max_open_positions,
                        max_daily_entries=max_daily_entries,
                        allocation=args.allocation,
                        dedup_hours=args.dedup_hours,
                        dedup_price_move=args.dedup_price_move,
                    )
                )
    results = sorted(
        raw_results,
        key=lambda row: (row["compounded_return_pct"], row["positive_rounds"], -row["worst_round_drawdown_pct"]),
        reverse=True,
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "portfolio_sweep.json"
    md_path = out_dir / "portfolio_sweep.md"
    json_path.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_sweep(results), encoding="utf-8")

    best = results[0] if results else None
    print(json.dumps({"configs": len(results), "best": best["params"] if best else None, "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
