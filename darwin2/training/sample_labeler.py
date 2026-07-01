from __future__ import annotations

from typing import Any

from darwin2.core.horizons import Horizon
from darwin2.core.outcome import settle_all_horizons


def label_sample_outcomes(
    *,
    state_bucket: str,
    triggered_signals: list[str],
    trigger_price: float,
    future_bars: list[dict[str, Any]],
    horizons: list[Horizon],
    entry_time_ms: int | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outcomes = settle_all_horizons(
        entry_price=trigger_price,
        future_bars=future_bars,
        horizons=horizons,
        entry_time_ms=entry_time_ms,
    )
    return {
        "state_bucket": state_bucket,
        "triggered_signals": triggered_signals,
        "trigger_price": trigger_price,
        "entry_time_ms": entry_time_ms,
        "outcomes": [row.to_dict() for row in outcomes],
        "extra": extra or {},
    }

