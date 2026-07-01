from __future__ import annotations

from typing import Any


def _num(value: Any) -> float:
    return float(value)


def _trend_strength(trend: str, spread: float, config: dict[str, Any]) -> str:
    sample_cfg = config.get("sample_generation", {})
    strong = float(sample_cfg.get("trend_strong_spread", 0.025))
    steady = float(sample_cfg.get("trend_steady_spread", 0.012))
    abs_spread = abs(spread)
    if trend == "range":
        return "flat"
    if abs_spread >= strong:
        return "strong"
    if abs_spread >= steady:
        return "steady"
    return "weak"


def _build_state_bucket(context: dict[str, Any], config: dict[str, Any]) -> str:
    sample_cfg = config.get("sample_generation", {})
    components = sample_cfg.get("state_bucket_components", ["trend", "position"])
    return ".".join(str(context[item]) for item in components)


def build_context_from_bars(bars: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    if not bars:
        raise ValueError("bars cannot be empty")

    sample_cfg = config.get("sample_generation", {})
    fast = int(sample_cfg.get("trend_fast_bars", 96))
    slow = int(sample_cfg.get("trend_slow_bars", 384))
    position_window = int(sample_cfg.get("position_window_bars", 1920))
    low_threshold = float(sample_cfg.get("position_low_threshold", 0.2))
    high_threshold = float(sample_cfg.get("position_high_threshold", 0.8))

    current = bars[-1]
    current_price = _num(current["close"])
    closes = [_num(row["close"]) for row in bars]

    fast_ma = current_price
    slow_ma = current_price
    trend_spread = 0.0
    if len(closes) >= slow:
        fast_ma = sum(closes[-fast:]) / fast
        slow_ma = sum(closes[-slow:]) / slow
        trend_spread = (fast_ma / slow_ma) - 1.0 if slow_ma > 0 else 0.0
        if trend_spread > 0.005:
            trend = "uptrend"
        elif trend_spread < -0.005:
            trend = "downtrend"
        else:
            trend = "range"
    else:
        trend = "range"

    window = bars[-position_window:] if len(bars) >= position_window else bars
    phase_high = max(_num(row["high"]) for row in window)
    phase_low = min(_num(row["low"]) for row in window)
    if phase_high <= phase_low:
        position_ratio = 0.5
        position = "mid"
    else:
        position_ratio = (current_price - phase_low) / (phase_high - phase_low)
        if position_ratio <= low_threshold:
            position = "low"
        elif position_ratio >= high_threshold:
            position = "high"
        else:
            position = "mid"

    context = {
        "current_price": current_price,
        "trend": trend,
        "trend_strength": _trend_strength(trend, trend_spread, config),
        "trend_spread": trend_spread,
        "fast_ma": fast_ma,
        "slow_ma": slow_ma,
        "position": position,
        "position_ratio": position_ratio,
        "phase_high": phase_high,
        "phase_low": phase_low,
    }
    context["state_bucket"] = _build_state_bucket(context, config)
    return context
