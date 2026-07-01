from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]


def load_profile(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    profile_path = resolve_path(path)
    with profile_path.open("r", encoding="utf-8") as f:
        profile = json.load(f)
    profile["_profile_path"] = str(profile_path)
    return profile


def resolve_path(path: str | Path | None) -> Path | None:
    if path is None:
        return None
    resolved = Path(path)
    if resolved.is_absolute():
        return resolved
    return ROOT / resolved


def blocked_combos_from_profile(profile: dict[str, Any]) -> list[str]:
    combos = []
    for raw in profile.get("blocked_combos", []):
        if isinstance(raw, str):
            combos.append(raw)
            continue
        if isinstance(raw, (list, tuple)) and len(raw) == 3:
            combos.append(",".join(str(item) for item in raw))
            continue
        raise ValueError(f"invalid blocked combo in profile: {raw!r}")
    return combos


def portfolio_settings(profile: dict[str, Any]) -> dict[str, Any]:
    settings = dict(profile.get("portfolio", {}))
    guard = profile.get("equity_guard", {})
    if guard:
        settings["equity_guard_drawdown_pct"] = guard.get("drawdown_pct", settings.get("equity_guard_drawdown_pct"))
        settings["equity_guard_daily_entries"] = guard.get("daily_entries", settings.get("equity_guard_daily_entries"))
        settings["equity_guard_cooldown_hours"] = guard.get("cooldown_hours", settings.get("equity_guard_cooldown_hours"))
    return settings
