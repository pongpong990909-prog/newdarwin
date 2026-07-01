#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyze_latest import (
    DECISION_RANK,
    choose_profile_preferred,
    iso_from_ms,
    profile_allowed_set,
    profile_min_abs_score,
)
from darwin2.core.config import load_config
from darwin2.core.horizons import Horizon, load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.market_context import build_context_from_bars
from darwin2.core.outcome import DirectionalOutcome, settle_symmetric_outcome
from darwin2.core.profile import blocked_combos_from_profile, load_profile, portfolio_settings, resolve_path
from darwin2.core.scoring import analyze_opportunity
from darwin2.core.signal_engine import detect_basic_signals
from darwin2.data.binance import fetch_klines


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows_by_open_time = {}
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                rows_by_open_time[int(row["open_time"])] = row
    return [rows_by_open_time[key] for key in sorted(rows_by_open_time)]


def now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def day_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def load_state(path: Path, symbol: str, profile_name: str | None) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "symbol": symbol,
        "profile_name": profile_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None,
        "equity": 1.0,
        "peak_equity": 1.0,
        "max_drawdown_pct": 0.0,
        "open_positions": [],
        "closed_trades": [],
        "events": [],
        "last_entries": {},
    }


def write_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def closed_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cutoff = now_ms()
    return [row for row in bars if int(row.get("close_time", 0)) <= cutoff]


def horizon_by_name(horizons: list[Horizon], name: str) -> Horizon:
    for horizon in horizons:
        if horizon.name == name:
            return horizon
    raise KeyError(f"unknown horizon: {name}")


def future_bars_for_position(bars: list[dict[str, Any]], position: dict[str, Any]) -> list[dict[str, Any]]:
    open_time = int(position["open_time_ms"])
    return [row for row in bars if int(row["open_time"]) > open_time]


def should_close_timeout(position: dict[str, Any], latest_close_ms: int) -> bool:
    return latest_close_ms >= int(position["open_time_ms"]) + int(position["max_minutes"]) * 60_000


def settle_position_if_ready(
    *,
    position: dict[str, Any],
    bars: list[dict[str, Any]],
    horizon: Horizon,
    latest_close_ms: int,
) -> DirectionalOutcome | None:
    future = future_bars_for_position(bars, position)
    if not future:
        return None
    outcome = settle_symmetric_outcome(
        direction=position["direction"],
        entry_price=float(position["entry_price"]),
        future_bars=future,
        horizon=horizon,
        entry_time_ms=int(position["open_time_ms"]),
    )
    if outcome.outcome != "timeout":
        return outcome
    if should_close_timeout(position, latest_close_ms):
        return outcome
    return None


def close_positions(state: dict[str, Any], bars: list[dict[str, Any]], horizons: list[Horizon]) -> list[dict[str, Any]]:
    if not bars:
        return []
    latest_close_ms = int(bars[-1]["close_time"])
    still_open = []
    closed = []
    equity = float(state.get("equity", 1.0))
    peak = float(state.get("peak_equity", equity))
    max_dd = float(state.get("max_drawdown_pct", 0.0))
    for position in state.get("open_positions", []):
        horizon = horizon_by_name(horizons, str(position["horizon"]))
        outcome = settle_position_if_ready(
            position=position,
            bars=bars,
            horizon=horizon,
            latest_close_ms=latest_close_ms,
        )
        if outcome is None:
            still_open.append(position)
            continue
        pnl_fraction = outcome.return_pct * float(position["allocation"])
        equity *= 1.0 + pnl_fraction
        peak = max(peak, equity)
        drawdown = (peak - equity) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, drawdown * 100.0)
        trade = {
            **position,
            "status": "closed",
            "closed_at": datetime.now(timezone.utc).isoformat(),
            "outcome": outcome.to_dict(),
            "return_pct": outcome.return_pct,
            "pnl_fraction": pnl_fraction,
            "pnl_pct": pnl_fraction * 100.0,
            "equity_after": equity,
            "peak_after": peak,
            "drawdown_after_pct": drawdown * 100.0,
        }
        closed.append(trade)
    state["open_positions"] = still_open
    state.setdefault("closed_trades", []).extend(closed)
    state["equity"] = equity
    state["peak_equity"] = peak
    state["max_drawdown_pct"] = max_dd
    return closed


def count_entries_today(state: dict[str, Any], day: str) -> int:
    count = 0
    for position in state.get("open_positions", []):
        if day_key(int(position["open_time_ms"])) == day:
            count += 1
    for trade in state.get("closed_trades", []):
        if day_key(int(trade["open_time_ms"])) == day:
            count += 1
    return count


def same_horizon_direction_open(state: dict[str, Any], horizon: str, direction: str) -> bool:
    return any(
        str(pos.get("horizon")) == horizon and str(pos.get("direction")) == direction
        for pos in state.get("open_positions", [])
    )


def dedup_key(state_bucket: str, horizon: str, direction: str, signals: list[str]) -> str:
    return "|".join([state_bucket, horizon, direction, "+".join(sorted(str(item) for item in signals))])


def passes_dedup(
    state: dict[str, Any],
    *,
    key: str,
    now_time_ms: int,
    price: float,
    dedup_hours: float,
    dedup_price_move: float,
) -> bool:
    last = state.setdefault("last_entries", {}).get(key)
    if not last:
        return True
    hours = (now_time_ms - int(last["time_ms"])) / 3_600_000
    last_price = float(last["price"])
    moved = abs(price - last_price) / last_price if last_price > 0 else 1.0
    return hours >= dedup_hours or moved >= dedup_price_move


def maybe_open_position(
    *,
    state: dict[str, Any],
    profile: dict[str, Any],
    config: dict[str, Any],
    manifest: Manifest,
    horizons: list[Horizon],
    bars: list[dict[str, Any]],
    dry_run: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    context = build_context_from_bars(bars, config)
    signals = detect_basic_signals(bars, context, config)
    analysis = analyze_opportunity(
        state_bucket=str(context["state_bucket"]),
        triggered_signals=signals,
        manifest=manifest,
        horizons=horizons,
        config=config,
    )
    preferred = choose_profile_preferred(analysis, profile) or {}
    preferred_horizon = str(preferred.get("horizon") or "")
    preferred_direction = str(preferred.get("direction") or "")
    blocked_combos = {
        tuple(item.strip() for item in spec.split(","))
        for spec in blocked_combos_from_profile(profile)
    }
    combo = (str(context["state_bucket"]), preferred_horizon, preferred_direction)
    min_decision = str(profile.get("min_decision", "watch"))
    portfolio = portfolio_settings(profile)
    max_open = int(portfolio.get("max_open_positions", 3))
    max_daily = int(portfolio.get("max_daily_entries", 3))
    allocation = float(portfolio.get("allocation", 1.0))
    latest = bars[-1]
    latest_time_ms = int(latest["close_time"])
    price = float(latest["close"])
    today = day_key(latest_time_ms)
    check = {
        "state_bucket": context["state_bucket"],
        "signals": signals,
        "preferred": preferred,
        "combo": ",".join(combo),
        "blocked_combo": combo in blocked_combos,
        "decision_passes": DECISION_RANK.get(str(preferred.get("decision", "ignore")), 0) >= DECISION_RANK.get(min_decision, 0),
        "open_positions": len(state.get("open_positions", [])),
        "entries_today": count_entries_today(state, today),
        "actionable": False,
        "reason": "",
    }
    if not preferred_horizon or not preferred_direction:
        check["reason"] = "no_profile_preferred"
        return None, check
    if combo in blocked_combos:
        check["reason"] = "blocked_combo"
        return None, check
    if not check["decision_passes"]:
        check["reason"] = "below_min_decision"
        return None, check
    if len(state.get("open_positions", [])) >= max_open:
        check["reason"] = "max_open_positions"
        return None, check
    if count_entries_today(state, today) >= max_daily:
        check["reason"] = "max_daily_entries"
        return None, check
    if same_horizon_direction_open(state, preferred_horizon, preferred_direction):
        check["reason"] = "same_horizon_direction_open"
        return None, check
    key = dedup_key(str(context["state_bucket"]), preferred_horizon, preferred_direction, signals)
    if not passes_dedup(
        state,
        key=key,
        now_time_ms=latest_time_ms,
        price=price,
        dedup_hours=8.0,
        dedup_price_move=0.01,
    ):
        check["reason"] = "dedup"
        return None, check
    horizon = horizon_by_name(horizons, preferred_horizon)
    position = {
        "id": f"{profile.get('name', 'profile')}-{latest_time_ms}-{preferred_horizon}-{preferred_direction}",
        "status": "open",
        "opened_at": iso_from_ms(latest_time_ms),
        "open_time_ms": latest_time_ms,
        "entry_price": price,
        "state_bucket": context["state_bucket"],
        "horizon": preferred_horizon,
        "direction": preferred_direction,
        "decision": preferred.get("decision"),
        "signed_score": preferred.get("signed_score"),
        "abs_score": preferred.get("abs_score"),
        "signals": signals,
        "allocation": allocation,
        "take_profit_pct": horizon.take_profit_pct,
        "stop_loss_pct": horizon.stop_loss_pct,
        "max_minutes": horizon.max_minutes,
    }
    check["actionable"] = True
    check["reason"] = "opened" if not dry_run else "dry_run"
    if not dry_run:
        state.setdefault("open_positions", []).append(position)
        state.setdefault("last_entries", {})[key] = {"time_ms": latest_time_ms, "price": price}
    return position, check


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one Darwin2 paper-trading tick")
    parser.add_argument("--profile", default=str(ROOT / "config" / "profiles" / "ethusdc_state_v2_selected.json"))
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--state", default=str(ROOT / "data" / "paper" / "ETHUSDC" / "paper_state.json"))
    parser.add_argument("--events", default=str(ROOT / "data" / "paper" / "ETHUSDC" / "paper_events.jsonl"))
    parser.add_argument("--report", default=str(ROOT / "data" / "paper" / "ETHUSDC" / "latest_paper_tick.json"))
    parser.add_argument("--bars-file", default=None, help="Use a local JSONL bar cache instead of fetching klines")
    parser.add_argument("--skip-fetch", action="store_true", help="Do not fetch remote klines; requires --bars-file")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    profile = load_profile(args.profile)
    config_path = resolve_path(profile.get("config"))
    config = load_config(str(config_path) if config_path else None)
    symbol = str(profile.get("symbol") or config.get("default_symbol", "ETHUSDC")).upper()
    interval = str(config.get("sample_generation", {}).get("interval", "15m"))
    manifest_path = resolve_path(profile.get("manifest"))
    if manifest_path is None:
        raise RuntimeError("profile must define manifest")
    if args.bars_file:
        bars = closed_bars(sorted(load_jsonl(Path(args.bars_file)), key=lambda row: int(row["open_time"])))
        if not args.skip_fetch:
            try:
                fetched = closed_bars(fetch_klines(symbol, interval, args.days))
                if fetched:
                    by_open_time = {int(row["open_time"]): row for row in bars}
                    for row in fetched:
                        by_open_time[int(row["open_time"])] = row
                    bars = sorted(by_open_time.values(), key=lambda row: int(row["open_time"]))
            except Exception as exc:
                if not bars:
                    raise
                print(f"remote fetch failed; using local bars file: {exc}", file=sys.stderr)
    else:
        bars = closed_bars(fetch_klines(symbol, interval, args.days))
    if not bars:
        raise RuntimeError(f"no closed bars available for {symbol}")
    cache_path = ROOT / "data" / "cache" / symbol / f"{interval}.jsonl"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with cache_path.open("w", encoding="utf-8") as f:
        for row in bars:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    horizons = load_horizons(config)
    manifest = Manifest.load(manifest_path)
    state_path = Path(args.state)
    state = load_state(state_path, symbol, profile.get("name"))
    closed = close_positions(state, bars, horizons)
    opened, check = maybe_open_position(
        state=state,
        profile=profile,
        config=config,
        manifest=manifest,
        horizons=horizons,
        bars=bars,
        dry_run=args.dry_run,
    )
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["profile_name"] = profile.get("name")
    event = {
        "ran_at": state["updated_at"],
        "symbol": symbol,
        "profile": profile.get("name"),
        "latest_bar_close_time": iso_from_ms(int(bars[-1]["close_time"])),
        "closed_count": len(closed),
        "opened": opened,
        "check": check,
        "equity": state.get("equity"),
        "open_positions": len(state.get("open_positions", [])),
        "closed_trades": len(state.get("closed_trades", [])),
        "max_drawdown_pct": state.get("max_drawdown_pct"),
        "dry_run": args.dry_run,
    }
    if not args.dry_run:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        write_jsonl(Path(args.events), event)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(event, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
