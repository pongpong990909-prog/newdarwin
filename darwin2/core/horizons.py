from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Horizon:
    name: str
    label: str
    min_minutes: int
    max_minutes: int
    take_profit_pct: float
    stop_loss_pct: float


def load_horizons(config: dict[str, Any]) -> list[Horizon]:
    return [
        Horizon(
            name=str(row["name"]),
            label=str(row.get("label", row["name"])),
            min_minutes=int(row.get("min_minutes", 0)),
            max_minutes=int(row["max_minutes"]),
            take_profit_pct=float(row["take_profit_pct"]),
            stop_loss_pct=float(row["stop_loss_pct"]),
        )
        for row in config.get("horizons", [])
    ]

