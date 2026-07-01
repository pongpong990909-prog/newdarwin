#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.scoring import analyze_opportunity
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples


DAY_MS = 86_400_000
DECISION_RANK = {"ignore": 0, "watch": 1, "announce": 2, "strong": 3}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def sample_time(sample: dict[str, Any]) -> int:
    extra = sample.get("extra", {})
    return int(extra.get("close_time") or sample.get("entry_time_ms") or 0)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def matching_outcome(sample: dict[str, Any], horizon: str, direction: str) -> dict[str, Any] | None:
    for outcome in sample.get("outcomes", []):
        if outcome.get("horizon") == horizon and outcome.get("direction") == direction:
            return outcome
    return None


def core_signal_key(signals: list[str]) -> tuple[str, ...]:
    return tuple(sorted(str(item) for item in signals))


def should_select(
    *,
    last_selected: dict[tuple[str, str, str, tuple[str, ...]], dict[str, Any]],
    sample: dict[str, Any],
    horizon: str,
    direction: str,
    dedup_hours: float,
    dedup_price_move: float,
) -> bool:
    key = (
        str(sample["state_bucket"]),
        horizon,
        direction,
        core_signal_key([str(item) for item in sample.get("triggered_signals", [])]),
    )
    now_ms = sample_time(sample)
    price = float(sample.get("trigger_price", 0.0))
    last = last_selected.get(key)
    if last is None:
        last_selected[key] = {"time_ms": now_ms, "price": price}
        return True
    hours = (now_ms - int(last["time_ms"])) / 3_600_000
    last_price = float(last["price"])
    moved = abs(price - last_price) / last_price if last_price > 0 else 1.0
    if hours >= dedup_hours or moved >= dedup_price_move:
        last_selected[key] = {"time_ms": now_ms, "price": price}
        return True
    return False


def evaluate_round(
    *,
    train_samples: list[dict[str, Any]],
    test_samples: list[dict[str, Any]],
    config: dict[str, Any],
    round_id: int,
    train_start: int,
    train_end: int,
    test_start: int,
    test_end: int,
    min_decision: str,
    dedup_hours: float,
    dedup_price_move: float,
) -> dict[str, Any]:
    manifest_data = build_manifest_from_labeled_samples(train_samples, config=config, version=f"oos-round-{round_id}")
    manifest = Manifest(manifest_data)
    horizons = load_horizons(config)
    trades = []
    skipped = Counter()
    last_selected: dict[tuple[str, str, str, tuple[str, ...]], dict[str, Any]] = {}
    min_rank = DECISION_RANK.get(min_decision, DECISION_RANK["announce"])

    for sample in test_samples:
        analysis = analyze_opportunity(
            state_bucket=str(sample["state_bucket"]),
            triggered_signals=[str(item) for item in sample.get("triggered_signals", [])],
            manifest=manifest,
            horizons=horizons,
            config=config,
        )
        preferred = analysis.get("preferred")
        if not preferred or preferred.get("direction") == "none":
            skipped["ignore"] += 1
            continue
        decision = str(preferred.get("decision", "ignore"))
        if DECISION_RANK.get(decision, 0) < min_rank:
            skipped["below_threshold"] += 1
            continue
        if not should_select(
            last_selected=last_selected,
            sample=sample,
            horizon=str(preferred["horizon"]),
            direction=str(preferred["direction"]),
            dedup_hours=dedup_hours,
            dedup_price_move=dedup_price_move,
        ):
            skipped["dedup"] += 1
            continue
        outcome = matching_outcome(sample, str(preferred["horizon"]), str(preferred["direction"]))
        if not outcome:
            skipped["missing_outcome"] += 1
            continue
        trades.append(
            {
                "state_bucket": sample["state_bucket"],
                "horizon": preferred["horizon"],
                "direction": preferred["direction"],
                "decision": preferred["decision"],
                "signed_score": preferred["signed_score"],
                "outcome": outcome["outcome"],
                "return_pct": outcome["return_pct"],
            }
        )

    total_return = sum(float(item["return_pct"]) for item in trades)
    by_outcome = Counter(str(item["outcome"]) for item in trades)
    by_horizon = Counter(str(item["horizon"]) for item in trades)
    by_direction = Counter(str(item["direction"]) for item in trades)
    trade_count = len(trades)
    return {
        "round_id": round_id,
        "train_period": {"start": iso(train_start), "end": iso(train_end)},
        "test_period": {"start": iso(test_start), "end": iso(test_end)},
        "train_samples": len(train_samples),
        "test_samples": len(test_samples),
        "manifest_summary": manifest_data.get("summary", {}),
        "selected_trades": trade_count,
        "skipped": dict(skipped),
        "outcomes": dict(by_outcome),
        "by_horizon": dict(by_horizon),
        "by_direction": dict(by_direction),
        "tp_rate": round(by_outcome.get("tp_hit", 0) / trade_count, 6) if trade_count else 0.0,
        "sl_rate": round(by_outcome.get("sl_hit", 0) / trade_count, 6) if trade_count else 0.0,
        "timeout_rate": round(by_outcome.get("timeout", 0) / trade_count, 6) if trade_count else 0.0,
        "total_return_pct": round(total_return * 100, 6),
        "avg_return_pct": round((total_return / trade_count) * 100, 6) if trade_count else 0.0,
    }


def render_markdown(rounds: list[dict[str, Any]]) -> str:
    lines = ["# Darwin2 Rolling OOS", ""]
    lines.append("| Round | Train Samples | Test Samples | Trades | TP | SL | Timeout | Total Return | Avg Return |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rounds:
        lines.append(
            f"| {row['round_id']} | {row['train_samples']} | {row['test_samples']} | {row['selected_trades']} "
            f"| {row['tp_rate'] * 100:.1f}% | {row['sl_rate'] * 100:.1f}% | {row['timeout_rate'] * 100:.1f}% "
            f"| {row['total_return_pct']:.2f}% | {row['avg_return_pct']:.3f}% |"
        )
    if rounds:
        total_trades = sum(int(row["selected_trades"]) for row in rounds)
        total_return = sum(float(row["total_return_pct"]) for row in rounds)
        avg_return = total_return / total_trades if total_trades else 0.0
        lines.extend([
            "",
            "## Aggregate",
            f"- rounds: {len(rounds)}",
            f"- selected_trades: {total_trades}",
            f"- summed_return_pct: {total_return:.2f}%",
            f"- avg_return_per_trade_pct: {avg_return:.4f}%",
        ])
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run rolling OOS validation on generated Darwin2 samples")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_90d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=45)
    parser.add_argument("--test-days", type=int, default=15)
    parser.add_argument("--step-days", type=int, default=15)
    parser.add_argument("--min-decision", default="announce", choices=["watch", "announce", "strong"])
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    if not samples:
        raise RuntimeError("no samples available")

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_days_ms = args.train_days * DAY_MS
    test_days_ms = args.test_days * DAY_MS
    step_days_ms = args.step_days * DAY_MS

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
                evaluate_round(
                    train_samples=train_samples,
                    test_samples=test_samples,
                    config=config,
                    round_id=round_id,
                    train_start=train_start,
                    train_end=train_end,
                    test_start=test_start,
                    test_end=test_end,
                    min_decision=args.min_decision,
                    dedup_hours=args.dedup_hours,
                    dedup_price_move=args.dedup_price_move,
                )
            )
        round_id += 1
        train_start += step_days_ms

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "rolling_oos.json"
    md_path = out_dir / "rolling_oos.md"
    json_path.write_text(json.dumps({"rounds": rounds}, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(rounds), encoding="utf-8")
    print(json.dumps({
        "rounds": len(rounds),
        "report_json": str(json_path),
        "report_md": str(md_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
