#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.profile import blocked_combos_from_profile, load_profile, portfolio_settings, resolve_path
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


def day_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def core_signal_key(signals: list[str]) -> tuple[str, ...]:
    return tuple(sorted(str(item) for item in signals))


def matching_outcome(sample: dict[str, Any], horizon: str, direction: str) -> dict[str, Any] | None:
    for outcome in sample.get("outcomes", []):
        if outcome.get("horizon") == horizon and outcome.get("direction") == direction:
            return outcome
    return None


def close_ready_positions(
    open_positions: list[dict[str, Any]],
    now_ms: int,
    equity: float,
    peak: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float, float]:
    still_open = []
    closed = []
    for pos in open_positions:
        if int(pos["exit_time_ms"]) <= now_ms:
            gross_return_pct = float(pos["return_pct"])
            fee_pct = float(pos.get("round_trip_fee_pct", 0.0))
            net_return_pct = gross_return_pct - fee_pct
            pnl_fraction = net_return_pct * float(pos["allocation"])
            equity *= 1.0 + pnl_fraction
            peak = max(peak, equity)
            drawdown_after = (peak - equity) / peak if peak > 0 else 0.0
            closed_pos = {
                **pos,
                "gross_return_pct": gross_return_pct,
                "round_trip_fee_pct": fee_pct,
                "net_return_pct": net_return_pct,
                "pnl_fraction": pnl_fraction,
                "pnl_pct": pnl_fraction * 100.0,
                "equity_after": equity,
                "peak_after": peak,
                "drawdown_after_pct": drawdown_after * 100.0,
                "closed_at": iso(int(pos["exit_time_ms"])),
            }
            closed.append(closed_pos)
        else:
            still_open.append(pos)
    return still_open, closed, equity, peak


def has_overlap(open_positions: list[dict[str, Any]], horizon: str, direction: str) -> bool:
    return any(pos["horizon"] == horizon and pos["direction"] == direction for pos in open_positions)


def combo_key(state_bucket: str, horizon: str, direction: str) -> tuple[str, str, str]:
    return (state_bucket, horizon, direction)


def combo_key_text(key: tuple[str, str, str]) -> str:
    return "|".join(key)


def count_open(open_positions: list[dict[str, Any]], field: str, value: str) -> int:
    return sum(1 for pos in open_positions if str(pos.get(field)) == value)


def update_bucket_cooldowns(
    closed_positions: list[dict[str, Any]],
    bucket_state: dict[tuple[str, str, str], dict[str, Any]],
    *,
    loss_streak_threshold: int,
    cooldown_hours: float,
) -> list[dict[str, Any]]:
    if loss_streak_threshold <= 0 or cooldown_hours <= 0:
        return []
    events = []
    cooldown_ms = int(cooldown_hours * 3_600_000)
    for trade in closed_positions:
        key = combo_key(str(trade["state_bucket"]), str(trade["horizon"]), str(trade["direction"]))
        state = bucket_state.setdefault(key, {"loss_streak": 0, "cooldown_until_ms": 0, "cooldown_count": 0})
        pnl_fraction = float(trade.get("pnl_fraction", 0.0))
        if pnl_fraction < 0:
            state["loss_streak"] = int(state.get("loss_streak", 0)) + 1
        else:
            state["loss_streak"] = 0
        if int(state["loss_streak"]) >= loss_streak_threshold:
            exit_time_ms = int(trade["exit_time_ms"])
            cooldown_until_ms = exit_time_ms + cooldown_ms
            state["cooldown_until_ms"] = max(int(state.get("cooldown_until_ms", 0)), cooldown_until_ms)
            state["cooldown_count"] = int(state.get("cooldown_count", 0)) + 1
            state["loss_streak"] = 0
            events.append(
                {
                    "bucket": combo_key_text(key),
                    "triggered_at": iso(exit_time_ms),
                    "cooldown_until": iso(int(state["cooldown_until_ms"])),
                    "loss_streak_threshold": loss_streak_threshold,
                    "cooldown_hours": cooldown_hours,
                }
            )
    return events


def bucket_in_cooldown(
    bucket_state: dict[tuple[str, str, str], dict[str, Any]],
    key: tuple[str, str, str],
    now_ms: int,
) -> bool:
    state = bucket_state.get(key)
    return bool(state and int(state.get("cooldown_until_ms", 0)) > now_ms)


def update_equity_guard(
    *,
    now_ms: int,
    equity: float,
    peak: float,
    guard_active_until_ms: int,
    guard_drawdown_pct: float,
    guard_cooldown_hours: float,
    guard_events: list[dict[str, Any]],
) -> int:
    if guard_drawdown_pct <= 0 or guard_cooldown_hours <= 0:
        return 0
    if equity >= peak:
        return 0
    current_drawdown = (peak - equity) / peak if peak > 0 else 0.0
    if guard_active_until_ms > now_ms:
        return guard_active_until_ms
    if current_drawdown >= guard_drawdown_pct:
        until_ms = now_ms + int(guard_cooldown_hours * 3_600_000)
        guard_events.append(
            {
                "triggered_at": iso(now_ms),
                "cooldown_until": iso(until_ms),
                "drawdown_pct": round(current_drawdown * 100.0, 6),
                "threshold_pct": round(guard_drawdown_pct * 100.0, 6),
                "cooldown_hours": guard_cooldown_hours,
            }
        )
        return until_ms
    return guard_active_until_ms


def should_pass_dedup(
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


def choose_preferred(
    analysis: dict[str, Any],
    *,
    allowed_horizons: set[str] | None,
    allowed_directions: set[str] | None,
    min_abs_score_by_horizon: dict[str, float],
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for horizon_name, result in analysis.get("horizons", {}).items():
        direction = str(result.get("direction", "none"))
        if direction == "none":
            continue
        if allowed_horizons is not None and str(horizon_name) not in allowed_horizons:
            continue
        if allowed_directions is not None and direction not in allowed_directions:
            continue
        abs_score = float(result.get("abs_score", 0.0))
        if abs_score < float(min_abs_score_by_horizon.get(str(horizon_name), 0.0)):
            continue
        candidate = {
            "horizon": str(horizon_name),
            "direction": direction,
            "signed_score": result.get("signed_score", 0.0),
            "decision": result.get("decision", "ignore"),
            "abs_score": abs_score,
        }
        if best is None or float(candidate["abs_score"]) > float(best["abs_score"]):
            best = candidate
    return best


def run_portfolio_test(
    *,
    train_samples: list[dict[str, Any]],
    test_samples: list[dict[str, Any]],
    config: dict[str, Any],
    manifest_data_override: dict[str, Any] | None = None,
    round_id: int,
    train_start: int,
    train_end: int,
    test_start: int,
    test_end: int,
    min_decision: str,
    max_open_positions: int,
    max_daily_entries: int,
    allocation: float,
    round_trip_fee_pct: float,
    dedup_hours: float,
    dedup_price_move: float,
    prevent_same_horizon_direction: bool,
    max_open_per_direction: int,
    max_open_per_horizon: int,
    allowed_horizons: set[str] | None,
    allowed_directions: set[str] | None,
    min_abs_score_by_horizon: dict[str, float],
    blocked_combos: set[tuple[str, str, str]],
    bucket_loss_streak: int,
    bucket_cooldown_hours: float,
    equity_guard_drawdown_pct: float,
    equity_guard_daily_entries: int,
    equity_guard_cooldown_hours: float,
) -> dict[str, Any]:
    manifest_data = manifest_data_override or build_manifest_from_labeled_samples(train_samples, config=config, version=f"portfolio-oos-round-{round_id}")
    manifest = Manifest(manifest_data)
    horizons = load_horizons(config)
    min_rank = DECISION_RANK.get(min_decision, DECISION_RANK["announce"])
    skipped = Counter()
    daily_entries = Counter()
    last_selected: dict[tuple[str, str, str, tuple[str, ...]], dict[str, Any]] = {}
    open_positions: list[dict[str, Any]] = []
    closed_positions: list[dict[str, Any]] = []
    bucket_state: dict[tuple[str, str, str], dict[str, Any]] = {}
    cooldown_events: list[dict[str, Any]] = []
    equity_guard_events: list[dict[str, Any]] = []
    equity_guard_until_ms = 0
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0

    for sample in test_samples:
        now_ms = sample_time(sample)
        open_positions, just_closed, equity, peak = close_ready_positions(open_positions, now_ms, equity, peak)
        closed_positions.extend(just_closed)
        cooldown_events.extend(
            update_bucket_cooldowns(
                just_closed,
                bucket_state,
                loss_streak_threshold=bucket_loss_streak,
                cooldown_hours=bucket_cooldown_hours,
            )
        )
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
        equity_guard_until_ms = update_equity_guard(
            now_ms=now_ms,
            equity=equity,
            peak=peak,
            guard_active_until_ms=equity_guard_until_ms,
            guard_drawdown_pct=equity_guard_drawdown_pct,
            guard_cooldown_hours=equity_guard_cooldown_hours,
            guard_events=equity_guard_events,
        )

        if len(open_positions) >= max_open_positions:
            skipped["max_open_positions"] += 1
            continue
        effective_max_daily_entries = max_daily_entries
        if equity_guard_until_ms > now_ms:
            skipped["equity_guard_active"] += 1
            if equity_guard_daily_entries <= 0:
                skipped["equity_guard_paused"] += 1
                continue
            else:
                effective_max_daily_entries = min(max_daily_entries, equity_guard_daily_entries)
        if daily_entries[day_key(now_ms)] >= effective_max_daily_entries:
            skipped["max_daily_entries"] += 1
            continue

        analysis = analyze_opportunity(
            state_bucket=str(sample["state_bucket"]),
            triggered_signals=[str(item) for item in sample.get("triggered_signals", [])],
            manifest=manifest,
            horizons=horizons,
            config=config,
        )
        preferred = choose_preferred(
            analysis,
            allowed_horizons=allowed_horizons,
            allowed_directions=allowed_directions,
            min_abs_score_by_horizon=min_abs_score_by_horizon,
        )
        if not preferred or preferred.get("direction") == "none":
            skipped["ignore"] += 1
            continue
        decision = str(preferred.get("decision", "ignore"))
        if DECISION_RANK.get(decision, 0) < min_rank:
            skipped["below_threshold"] += 1
            continue

        horizon = str(preferred["horizon"])
        direction = str(preferred["direction"])
        state_bucket = str(sample["state_bucket"])
        current_combo = combo_key(state_bucket, horizon, direction)
        if current_combo in blocked_combos:
            skipped["blocked_combo"] += 1
            continue
        if bucket_in_cooldown(bucket_state, current_combo, now_ms):
            skipped["bucket_cooldown"] += 1
            continue
        if max_open_per_direction > 0 and count_open(open_positions, "direction", direction) >= max_open_per_direction:
            skipped["max_open_per_direction"] += 1
            continue
        if max_open_per_horizon > 0 and count_open(open_positions, "horizon", horizon) >= max_open_per_horizon:
            skipped["max_open_per_horizon"] += 1
            continue
        if prevent_same_horizon_direction and has_overlap(open_positions, horizon, direction):
            skipped["same_horizon_direction_open"] += 1
            continue
        if not should_pass_dedup(
            last_selected=last_selected,
            sample=sample,
            horizon=horizon,
            direction=direction,
            dedup_hours=dedup_hours,
            dedup_price_move=dedup_price_move,
        ):
            skipped["dedup"] += 1
            continue
        outcome = matching_outcome(sample, horizon, direction)
        if not outcome:
            skipped["missing_outcome"] += 1
            continue

        elapsed_minutes = int(outcome.get("elapsed_minutes") or 0)
        if elapsed_minutes <= 0:
            elapsed_minutes = next((h.max_minutes for h in horizons if h.name == horizon), 0)
        open_positions.append(
            {
                "opened_at": iso(now_ms),
                "open_time_ms": now_ms,
                "exit_time_ms": now_ms + elapsed_minutes * 60_000,
                "state_bucket": sample["state_bucket"],
                "horizon": horizon,
                "direction": direction,
                "decision": decision,
                "signed_score": preferred["signed_score"],
                "signals": sample.get("triggered_signals", []),
                "outcome": outcome["outcome"],
                "return_pct": float(outcome["return_pct"]),
                "allocation": allocation,
                "round_trip_fee_pct": round_trip_fee_pct,
            }
        )
        daily_entries[day_key(now_ms)] += 1

    open_positions, just_closed, equity, peak = close_ready_positions(open_positions, test_end + 30 * DAY_MS, equity, peak)
    closed_positions.extend(just_closed)
    cooldown_events.extend(
        update_bucket_cooldowns(
            just_closed,
            bucket_state,
            loss_streak_threshold=bucket_loss_streak,
            cooldown_hours=bucket_cooldown_hours,
        )
    )
    for pos in open_positions:
        gross_return_pct = float(pos["return_pct"])
        fee_pct = float(pos.get("round_trip_fee_pct", 0.0))
        net_return_pct = gross_return_pct - fee_pct
        pnl_fraction = net_return_pct * float(pos["allocation"])
        equity *= 1.0 + pnl_fraction
        peak = max(peak, equity)
        drawdown_after = (peak - equity) / peak if peak > 0 else 0.0
        closed_positions.append(
            {
                **pos,
                "forced_close": True,
                "gross_return_pct": gross_return_pct,
                "round_trip_fee_pct": fee_pct,
                "net_return_pct": net_return_pct,
                "pnl_fraction": pnl_fraction,
                "pnl_pct": pnl_fraction * 100.0,
                "equity_after": equity,
                "peak_after": peak,
                "drawdown_after_pct": drawdown_after * 100.0,
                "closed_at": iso(int(pos["exit_time_ms"])),
            }
        )

    trade_count = len(closed_positions)
    by_outcome = Counter(str(pos["outcome"]) for pos in closed_positions)
    by_horizon = Counter(str(pos["horizon"]) for pos in closed_positions)
    by_direction = Counter(str(pos["direction"]) for pos in closed_positions)
    by_horizon_direction = Counter(f"{pos['horizon']}.{pos['direction']}" for pos in closed_positions)
    by_state_bucket = Counter(str(pos["state_bucket"]) for pos in closed_positions)
    bucket_stats: dict[str, dict[str, Any]] = {}
    for pos in closed_positions:
        key = f"{pos['state_bucket']}|{pos['horizon']}|{pos['direction']}"
        item = bucket_stats.setdefault(
            key,
            {
                "state_bucket": pos["state_bucket"],
                "horizon": pos["horizon"],
                "direction": pos["direction"],
                "closed_positions": 0,
                "tp_hit": 0,
                "sl_hit": 0,
                "timeout": 0,
                "return_pct_sum": 0.0,
                "pnl_fraction_sum": 0.0,
            },
        )
        item["closed_positions"] += 1
        outcome = str(pos["outcome"])
        if outcome in ("tp_hit", "sl_hit", "timeout"):
            item[outcome] += 1
        item["return_pct_sum"] += float(pos["return_pct"])
        item["pnl_fraction_sum"] += float(pos.get("pnl_fraction", 0.0))
    for item in bucket_stats.values():
        count = max(int(item["closed_positions"]), 1)
        item["tp_rate"] = round(int(item["tp_hit"]) / count, 6)
        item["sl_rate"] = round(int(item["sl_hit"]) / count, 6)
        item["timeout_rate"] = round(int(item["timeout"]) / count, 6)
        item["avg_return_pct"] = round(float(item["return_pct_sum"]) / count * 100.0, 6)
        item["total_return_pct"] = round(float(item["return_pct_sum"]) * 100.0, 6)
        item["pnl_fraction_pct"] = round(float(item["pnl_fraction_sum"]) * 100.0, 6)
    avg_signed_score = (
        sum(float(pos["signed_score"]) for pos in closed_positions) / trade_count
        if trade_count
        else 0.0
    )
    return {
        "round_id": round_id,
        "train_period": {"start": iso(train_start), "end": iso(train_end)},
        "test_period": {"start": iso(test_start), "end": iso(test_end)},
        "train_samples": len(train_samples),
        "test_samples": len(test_samples),
        "manifest_summary": manifest_data.get("summary", {}),
        "closed_positions": trade_count,
        "skipped": dict(skipped),
        "outcomes": dict(by_outcome),
        "by_horizon": dict(by_horizon),
        "by_direction": dict(by_direction),
        "by_horizon_direction": dict(by_horizon_direction),
        "by_state_bucket": dict(by_state_bucket),
        "bucket_stats": dict(sorted(bucket_stats.items())),
        "closed_trade_details": closed_positions,
        "cooldown_events": cooldown_events,
        "equity_guard_events": equity_guard_events,
        "bucket_risk_state": {
            combo_key_text(key): value for key, value in sorted(bucket_state.items())
        },
        "tp_rate": round(by_outcome.get("tp_hit", 0) / trade_count, 6) if trade_count else 0.0,
        "sl_rate": round(by_outcome.get("sl_hit", 0) / trade_count, 6) if trade_count else 0.0,
        "timeout_rate": round(by_outcome.get("timeout", 0) / trade_count, 6) if trade_count else 0.0,
        "avg_signed_score": round(avg_signed_score, 6),
        "ending_equity": round(equity, 6),
        "return_pct": round((equity - 1.0) * 100, 6),
        "max_drawdown_pct": round(max_drawdown * 100, 6),
    }


def render_markdown(rounds: list[dict[str, Any]]) -> str:
    lines = ["# Darwin2 Portfolio OOS", ""]
    lines.append("| Round | Train | Test | Closed | TP | SL | Timeout | Return | MaxDD | Equity |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rounds:
        lines.append(
            f"| {row['round_id']} | {row['train_samples']} | {row['test_samples']} | {row['closed_positions']} "
            f"| {row['tp_rate'] * 100:.1f}% | {row['sl_rate'] * 100:.1f}% | {row['timeout_rate'] * 100:.1f}% "
            f"| {row['return_pct']:.2f}% | {row['max_drawdown_pct']:.2f}% | {row['ending_equity']:.4f} |"
        )
    if rounds:
        compounded = 1.0
        for row in rounds:
            compounded *= float(row["ending_equity"])
        lines.extend([
            "",
            "## Aggregate",
            f"- rounds: {len(rounds)}",
            f"- closed_positions: {sum(int(row['closed_positions']) for row in rounds)}",
            f"- compounded_return_pct: {(compounded - 1.0) * 100:.2f}%",
            f"- worst_round_drawdown_pct: {max(float(row['max_drawdown_pct']) for row in rounds):.2f}%",
        ])
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run constrained portfolio OOS validation on Darwin2 samples")
    parser.add_argument("--profile", default=None, help="Strategy profile JSON path")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_365d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=180)
    parser.add_argument("--test-days", type=int, default=30)
    parser.add_argument("--step-days", type=int, default=30)
    parser.add_argument("--min-decision", default="announce", choices=["watch", "announce", "strong"])
    parser.add_argument("--max-open-positions", type=int, default=3)
    parser.add_argument("--max-open-per-direction", type=int, default=0)
    parser.add_argument("--max-open-per-horizon", type=int, default=0)
    parser.add_argument("--max-daily-entries", type=int, default=3)
    parser.add_argument("--allocation", type=float, default=0.25)
    parser.add_argument("--round-trip-fee-pct", type=float, default=0.0)
    parser.add_argument("--dedup-hours", type=float, default=8.0)
    parser.add_argument("--dedup-price-move", type=float, default=0.01)
    parser.add_argument("--bucket-loss-streak", type=int, default=0)
    parser.add_argument("--bucket-cooldown-hours", type=float, default=24.0)
    parser.add_argument("--equity-guard-drawdown-pct", type=float, default=0.0)
    parser.add_argument("--equity-guard-daily-entries", type=int, default=1)
    parser.add_argument("--equity-guard-cooldown-hours", type=float, default=48.0)
    parser.add_argument("--allow-same-horizon-direction", action="store_true")
    parser.add_argument("--allowed-horizons", default="")
    parser.add_argument("--allowed-directions", default="")
    parser.add_argument(
        "--min-abs-score",
        action="append",
        default=[],
        help="Per-horizon minimum abs score, for example mid=1.0. Can be repeated.",
    )
    parser.add_argument(
        "--block-combo",
        action="append",
        default=[],
        help="Block one state,horizon,direction combo, for example downtrend.low,mid,short. Can be repeated.",
    )
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "365d"))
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

    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    train_days_ms = args.train_days * DAY_MS
    test_days_ms = args.test_days * DAY_MS
    step_days_ms = args.step_days * DAY_MS
    rounds = []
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
            )
        round_id += 1
        train_start += step_days_ms

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "portfolio_oos.json"
    md_path = out_dir / "portfolio_oos.md"
    json_path.write_text(
        json.dumps(
            {
                "profile": {
                    "name": profile.get("name"),
                    "path": profile.get("_profile_path"),
                }
                if profile
                else None,
                "rounds": rounds,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    md_path.write_text(render_markdown(rounds), encoding="utf-8")
    print(json.dumps({"rounds": len(rounds), "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
