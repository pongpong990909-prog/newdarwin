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

from darwin2.core.config import load_config
from darwin2.core.horizons import load_horizons
from darwin2.core.manifest import Manifest
from darwin2.core.market_context import build_context_from_bars
from darwin2.core.profile import blocked_combos_from_profile, load_profile, resolve_path
from darwin2.core.scoring import analyze_opportunity
from darwin2.core.signal_engine import detect_basic_signals
from darwin2.data.binance import fetch_klines


DECISION_RANK = {"ignore": 0, "watch": 1, "announce": 2, "strong": 3}


def iso_from_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def load_cached_bars(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def profile_allowed_set(profile: dict[str, Any], key: str) -> set[str] | None:
    raw = profile.get(key)
    if not raw:
        return None
    if isinstance(raw, list):
        return {str(item) for item in raw}
    return {item.strip() for item in str(raw).split(",") if item.strip()}


def profile_min_abs_score(profile: dict[str, Any]) -> dict[str, float]:
    raw = profile.get("min_abs_score", {})
    if not isinstance(raw, dict):
        return {}
    return {str(key): float(value) for key, value in raw.items()}


def choose_profile_preferred(analysis: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any] | None:
    allowed_horizons = profile_allowed_set(profile, "allowed_horizons")
    allowed_directions = profile_allowed_set(profile, "allowed_directions")
    min_abs_score = profile_min_abs_score(profile)
    best: dict[str, Any] | None = None
    for horizon_name, result in analysis.get("horizons", {}).items():
        horizon = str(horizon_name)
        direction = str(result.get("direction", "none"))
        if direction == "none":
            continue
        if allowed_horizons is not None and horizon not in allowed_horizons:
            continue
        if allowed_directions is not None and direction not in allowed_directions:
            continue
        abs_score = float(result.get("abs_score", 0.0))
        if abs_score < float(min_abs_score.get(horizon, 0.0)):
            continue
        candidate = {
            "horizon": horizon,
            "direction": direction,
            "signed_score": result.get("signed_score", 0.0),
            "decision": result.get("decision", "ignore"),
            "abs_score": abs_score,
        }
        if best is None or abs_score > float(best.get("abs_score", 0.0)):
            best = candidate
    return best


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze latest Darwin2 opportunity")
    parser.add_argument("--profile", default=None, help="Strategy profile JSON path")
    parser.add_argument("--symbol", default=None)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--config", default=None)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--use-cache", action="store_true")
    parser.add_argument("--out", default=str(ROOT / "data" / "reports" / "latest_analysis.json"))
    args = parser.parse_args()

    profile = load_profile(args.profile)
    profile_config = resolve_path(profile.get("config")) if profile else None
    if profile_config is not None and args.config is None:
        args.config = str(profile_config)
    config = load_config(args.config)
    symbol = str(args.symbol or profile.get("symbol") or config.get("default_symbol", "ETHUSDC")).upper()
    profile_manifest = resolve_path(profile.get("manifest")) if profile else None
    manifest_path = Path(args.manifest) if args.manifest else profile_manifest or ROOT / "data" / "manifests" / f"{symbol}_manifest_90d.json"
    interval = str(config.get("sample_generation", {}).get("interval", "15m"))
    cache_path = ROOT / "data" / "cache" / symbol / f"{interval}.jsonl"

    if args.use_cache:
        bars = load_cached_bars(cache_path)
    else:
        bars = fetch_klines(symbol, interval, args.days)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("w", encoding="utf-8") as f:
            for row in bars:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    if not bars:
        raise RuntimeError(f"no bars available for {symbol}")
    manifest = Manifest.load(manifest_path)
    horizons = load_horizons(config)
    context = build_context_from_bars(bars, config)
    signals = detect_basic_signals(bars, context, config)
    analysis = analyze_opportunity(
        state_bucket=str(context["state_bucket"]),
        triggered_signals=signals,
        manifest=manifest,
        horizons=horizons,
        config=config,
    )
    preferred = choose_profile_preferred(analysis, profile) if profile else analysis.get("preferred")
    preferred = preferred or {}
    preferred_horizon = str(preferred.get("horizon") or "")
    preferred_direction = str(preferred.get("direction") or "")
    preferred_result = analysis.get("horizons", {}).get(preferred_horizon, {})
    blocked_combos = {
        tuple(item.strip() for item in spec.split(","))
        for spec in blocked_combos_from_profile(profile)
    } if profile else set()
    preferred_combo = (str(context["state_bucket"]), preferred_horizon, preferred_direction)
    min_decision = str(profile.get("min_decision", "watch")) if profile else None
    decision_passes = True
    if min_decision:
        decision_passes = DECISION_RANK.get(str(preferred.get("decision", "ignore")), 0) >= DECISION_RANK.get(min_decision, 0)
    profile_check = {
        "profile_name": profile.get("name") if profile else None,
        "min_decision": min_decision,
        "allowed_horizons": sorted(profile_allowed_set(profile, "allowed_horizons") or []),
        "allowed_directions": sorted(profile_allowed_set(profile, "allowed_directions") or []),
        "min_abs_score": profile_min_abs_score(profile),
        "preferred_combo": ",".join(preferred_combo),
        "preferred_abs_score": preferred_result.get("abs_score"),
        "blocked_combo": preferred_combo in blocked_combos,
        "decision_passes": decision_passes,
        "actionable": bool(profile) and bool(preferred_horizon) and preferred_combo not in blocked_combos and decision_passes,
    } if profile else None

    latest = bars[-1]
    output = {
        "symbol": symbol,
        "interval": interval,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "latest_bar": {
            "open_time": iso_from_ms(int(latest["open_time"])),
            "close_time": iso_from_ms(int(latest["close_time"])),
            "open": latest["open"],
            "high": latest["high"],
            "low": latest["low"],
            "close": latest["close"],
            "volume": latest.get("volume"),
        },
        "context": context,
        "triggered_signal_count": len(signals),
        "analysis": analysis,
        "profile_check": profile_check,
        "manifest_path": str(manifest_path),
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "symbol": symbol,
        "state_bucket": context["state_bucket"],
        "triggered_signals": signals,
        "preferred": preferred,
        "profile_check": profile_check,
        "output": str(out_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
