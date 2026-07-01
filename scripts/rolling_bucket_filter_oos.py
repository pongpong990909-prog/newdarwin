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


def bucket_tuple(text: str) -> tuple[str, str, str]:
    parts = [item.strip() for item in text.replace("|", ",").split(",")]
    if len(parts) != 3:
        raise ValueError(f"invalid bucket key: {text}")
    return (parts[0], parts[1], parts[2])


def bucket_text(key: tuple[str, str, str]) -> str:
    return "|".join(key)


def choose_blocked_buckets(
    validation_round: dict[str, Any],
    *,
    min_trades: int,
    max_blocks: int,
    max_loss_pct: float,
) -> set[tuple[str, str, str]]:
    candidates = []
    for key, stats in validation_round.get("bucket_stats", {}).items():
        closed = int(stats.get("closed_positions", 0))
        pnl_pct = float(stats.get("pnl_fraction_sum", 0.0)) * 100.0
        if closed >= min_trades and pnl_pct <= max_loss_pct:
            candidates.append((pnl_pct, closed, bucket_tuple(key)))
    candidates.sort(key=lambda item: (item[0], -item[1]))
    return {key for _, _, key in candidates[:max_blocks]}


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
    lines = ["# Darwin2 Rolling Bucket Filter OOS", ""]
    lines.append("## Aggregate")
    summary = payload["summary"]
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| rounds | {summary['rounds']} |")
    lines.append(f"| closed_positions | {summary['closed_positions']} |")
    lines.append(f"| positive_rounds | {summary['positive_rounds']}/{summary['rounds']} |")
    lines.append(f"| compounded_return_pct | {summary['compounded_return_pct']:.2f}% |")
    lines.append(f"| worst_round_drawdown_pct | {summary['worst_round_drawdown_pct']:.2f}% |")
    lines.append("")
    lines.append("## Rounds")
    lines.append("| Round | Validation Return | Test Closed | Test Return | Test MaxDD | Auto Blocks |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for item in payload["rounds"]:
        test = item["test_round"]
        lines.append(
            f"| {test['round_id']} | {item['validation_return_pct']:.2f}% "
            f"| {test['closed_positions']} | {test['return_pct']:.2f}% "
            f"| {test['max_drawdown_pct']:.2f}% | {', '.join(item['blocked_combos']) or '-'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run OOS with bucket filters selected only from the training window")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_365d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=180)
    parser.add_argument("--filter-fit-days", type=int, default=120)
    parser.add_argument("--test-days", type=int, default=30)
    parser.add_argument("--step-days", type=int, default=30)
    parser.add_argument("--min-decision", default="strong", choices=["watch", "announce", "strong"])
    parser.add_argument("--max-open-positions", type=int, default=3)
    parser.add_argument("--max-daily-entries", type=int, default=3)
    parser.add_argument("--allocation", type=float, default=0.75)
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--min-bucket-trades", type=int, default=2)
    parser.add_argument("--max-blocks", type=int, default=6)
    parser.add_argument("--max-loss-pct", type=float, default=-0.01)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "365d" / "ETHUSDC" / "rolling_bucket_filter"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    if not samples:
        raise RuntimeError("no samples available")
    if args.filter_fit_days >= args.train_days:
        raise ValueError("--filter-fit-days must be smaller than --train-days")

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_ms = args.train_days * DAY_MS
    fit_ms = args.filter_fit_days * DAY_MS
    test_ms = args.test_days * DAY_MS
    step_ms = args.step_days * DAY_MS

    rounds = []
    test_rounds = []
    train_start = start
    round_id = 1
    while True:
        fit_end = train_start + fit_ms
        train_end = train_start + train_ms
        test_end = train_end + test_ms
        if test_end > end:
            break

        fit_samples = [row for row in samples if train_start <= sample_time(row) < fit_end]
        validation_samples = [row for row in samples if fit_end <= sample_time(row) < train_end]
        full_train_samples = [row for row in samples if train_start <= sample_time(row) < train_end]
        test_samples = [row for row in samples if train_end <= sample_time(row) < test_end]
        if not (fit_samples and validation_samples and full_train_samples and test_samples):
            train_start += step_ms
            round_id += 1
            continue

        validation_round = run_portfolio_test(
            train_samples=fit_samples,
            test_samples=validation_samples,
            config=config,
            round_id=round_id,
            train_start=train_start,
            train_end=fit_end,
            test_start=fit_end,
            test_end=train_end,
            min_decision=args.min_decision,
            max_open_positions=args.max_open_positions,
            max_daily_entries=args.max_daily_entries,
            allocation=args.allocation,
            round_trip_fee_pct=0.0,
            dedup_hours=args.dedup_hours,
            dedup_price_move=args.dedup_price_move,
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
        blocked = choose_blocked_buckets(
            validation_round,
            min_trades=args.min_bucket_trades,
            max_blocks=args.max_blocks,
            max_loss_pct=args.max_loss_pct,
        )
        test_round = run_portfolio_test(
            train_samples=full_train_samples,
            test_samples=test_samples,
            config=config,
            round_id=round_id,
            train_start=train_start,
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
            prevent_same_horizon_direction=True,
            max_open_per_direction=0,
            max_open_per_horizon=0,
            allowed_horizons=None,
            allowed_directions=None,
            min_abs_score_by_horizon={},
            blocked_combos=blocked,
            bucket_loss_streak=0,
            bucket_cooldown_hours=24.0,
            equity_guard_drawdown_pct=0.0,
            equity_guard_daily_entries=1,
            equity_guard_cooldown_hours=48.0,
        )
        blocked_list = sorted(bucket_text(item) for item in blocked)
        test_round["auto_blocked_combos"] = blocked_list
        test_rounds.append(test_round)
        rounds.append(
            {
                "round_id": round_id,
                "validation_return_pct": validation_round["return_pct"],
                "validation_closed_positions": validation_round["closed_positions"],
                "blocked_combos": blocked_list,
                "validation_round": validation_round,
                "test_round": test_round,
            }
        )
        train_start += step_ms
        round_id += 1

    payload = {
        "settings": vars(args),
        "summary": aggregate(test_rounds),
        "rounds": rounds,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "rolling_bucket_filter_oos.json"
    md_path = out_dir / "rolling_bucket_filter_oos.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    print(json.dumps({"summary": payload["summary"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
