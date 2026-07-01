from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from darwin2.core.horizons import Horizon


Direction = Literal["long", "short"]
OutcomeType = Literal["tp_hit", "sl_hit", "timeout"]


@dataclass(frozen=True)
class DirectionalOutcome:
    horizon: str
    direction: Direction
    outcome: OutcomeType
    entry_price: float
    exit_price: float
    end_price: float
    return_pct: float
    mfe_pct: float
    mae_pct: float
    bars_to_event: int | None
    elapsed_minutes: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bar_time(bar: dict[str, Any]) -> int | None:
    value = bar.get("open_time")
    if value is None:
        return None
    return int(value)


def _pct(direction: Direction, entry: float, price: float) -> float:
    if direction == "long":
        return (price - entry) / entry
    return (entry - price) / entry


def settle_symmetric_outcome(
    *,
    direction: Direction,
    entry_price: float,
    future_bars: list[dict[str, Any]],
    horizon: Horizon,
    entry_time_ms: int | None = None,
    conservative_same_bar: bool = True,
) -> DirectionalOutcome:
    """Settle one direction with equal take-profit and stop-loss distance.

    If TP and SL are both touched inside one bar, the default is conservative:
    count it as SL. This avoids optimistic labels on coarse bars.
    """

    if entry_price <= 0:
        raise ValueError("entry_price must be positive")

    max_ms = horizon.max_minutes * 60_000
    usable: list[dict[str, Any]] = []
    for bar in future_bars:
        if entry_time_ms is not None:
            open_time = _bar_time(bar)
            if open_time is not None and open_time - entry_time_ms > max_ms:
                break
        usable.append(bar)

    if not usable:
        return DirectionalOutcome(
            horizon=horizon.name,
            direction=direction,
            outcome="timeout",
            entry_price=entry_price,
            exit_price=entry_price,
            end_price=entry_price,
            return_pct=0.0,
            mfe_pct=0.0,
            mae_pct=0.0,
            bars_to_event=None,
            elapsed_minutes=None,
        )

    if direction == "long":
        tp_level = entry_price * (1.0 + horizon.take_profit_pct)
        sl_level = entry_price * (1.0 - horizon.stop_loss_pct)
    else:
        tp_level = entry_price * (1.0 - horizon.take_profit_pct)
        sl_level = entry_price * (1.0 + horizon.stop_loss_pct)

    mfe_pct = 0.0
    mae_pct = 0.0

    for idx, bar in enumerate(usable, start=1):
        high = float(bar["high"])
        low = float(bar["low"])

        if direction == "long":
            mfe_pct = max(mfe_pct, (high - entry_price) / entry_price)
            mae_pct = min(mae_pct, (low - entry_price) / entry_price)
            tp_touched = high >= tp_level
            sl_touched = low <= sl_level
            if tp_touched or sl_touched:
                outcome: OutcomeType
                exit_price: float
                if sl_touched and (conservative_same_bar or not tp_touched):
                    outcome = "sl_hit"
                    exit_price = sl_level
                else:
                    outcome = "tp_hit"
                    exit_price = tp_level
                elapsed = _event_elapsed_minutes(entry_time_ms, bar, idx)
                return DirectionalOutcome(
                    horizon=horizon.name,
                    direction=direction,
                    outcome=outcome,
                    entry_price=entry_price,
                    exit_price=exit_price,
                    end_price=float(bar.get("close", exit_price)),
                    return_pct=_pct(direction, entry_price, exit_price),
                    mfe_pct=mfe_pct,
                    mae_pct=mae_pct,
                    bars_to_event=idx,
                    elapsed_minutes=elapsed,
                )
        else:
            mfe_pct = max(mfe_pct, (entry_price - low) / entry_price)
            mae_pct = min(mae_pct, (entry_price - high) / entry_price)
            tp_touched = low <= tp_level
            sl_touched = high >= sl_level
            if tp_touched or sl_touched:
                if sl_touched and (conservative_same_bar or not tp_touched):
                    outcome = "sl_hit"
                    exit_price = sl_level
                else:
                    outcome = "tp_hit"
                    exit_price = tp_level
                elapsed = _event_elapsed_minutes(entry_time_ms, bar, idx)
                return DirectionalOutcome(
                    horizon=horizon.name,
                    direction=direction,
                    outcome=outcome,
                    entry_price=entry_price,
                    exit_price=exit_price,
                    end_price=float(bar.get("close", exit_price)),
                    return_pct=_pct(direction, entry_price, exit_price),
                    mfe_pct=mfe_pct,
                    mae_pct=mae_pct,
                    bars_to_event=idx,
                    elapsed_minutes=elapsed,
                )

    end_price = float(usable[-1].get("close", entry_price))
    return DirectionalOutcome(
        horizon=horizon.name,
        direction=direction,
        outcome="timeout",
        entry_price=entry_price,
        exit_price=end_price,
        end_price=end_price,
        return_pct=_pct(direction, entry_price, end_price),
        mfe_pct=mfe_pct,
        mae_pct=mae_pct,
        bars_to_event=None,
        elapsed_minutes=horizon.max_minutes,
    )


def _event_elapsed_minutes(entry_time_ms: int | None, event_bar: dict[str, Any], bars_to_event: int) -> int | None:
    if entry_time_ms is None:
        return bars_to_event
    event_time = event_bar.get("close_time", event_bar.get("open_time"))
    if event_time is None:
        return bars_to_event
    return max(0, int((int(event_time) - entry_time_ms) / 60_000))


def settle_all_horizons(
    *,
    entry_price: float,
    future_bars: list[dict[str, Any]],
    horizons: list[Horizon],
    entry_time_ms: int | None = None,
) -> list[DirectionalOutcome]:
    outcomes: list[DirectionalOutcome] = []
    for horizon in horizons:
        for direction in ("long", "short"):
            outcomes.append(
                settle_symmetric_outcome(
                    direction=direction,
                    entry_price=entry_price,
                    future_bars=future_bars,
                    horizon=horizon,
                    entry_time_ms=entry_time_ms,
                )
            )
    return outcomes
