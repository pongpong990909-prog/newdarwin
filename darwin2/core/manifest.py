from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal


Direction = Literal["long", "short"]


@dataclass(frozen=True)
class ManifestRow:
    state_bucket: str
    signal_id: str
    horizon: str
    direction: Direction
    samples: int
    tp_count: int
    sl_count: int
    timeout_count: int
    tp_prob: float
    sl_prob: float
    timeout_prob: float
    avg_return_pct: float
    avg_mfe_pct: float
    avg_mae_pct: float
    edge: float
    status: str

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "ManifestRow":
        return cls(
            state_bucket=str(row["state_bucket"]),
            signal_id=str(row["signal_id"]),
            horizon=str(row["horizon"]),
            direction=str(row["direction"]),  # type: ignore[arg-type]
            samples=int(row["samples"]),
            tp_count=int(row["tp_count"]),
            sl_count=int(row["sl_count"]),
            timeout_count=int(row["timeout_count"]),
            tp_prob=float(row["tp_prob"]),
            sl_prob=float(row["sl_prob"]),
            timeout_prob=float(row["timeout_prob"]),
            avg_return_pct=float(row["avg_return_pct"]),
            avg_mfe_pct=float(row["avg_mfe_pct"]),
            avg_mae_pct=float(row["avg_mae_pct"]),
            edge=float(row["edge"]),
            status=str(row.get("status", "active")),
        )


class Manifest:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.rows = [ManifestRow.from_dict(row) for row in data.get("weights", [])]
        self._lookup: dict[tuple[str, str, str, Direction], ManifestRow] = {
            (row.state_bucket, row.signal_id, row.horizon, row.direction): row
            for row in self.rows
        }

    def get(self, state_bucket: str, signal_id: str, horizon: str, direction: Direction) -> ManifestRow | None:
        return self._lookup.get((state_bucket, signal_id, horizon, direction))

    @classmethod
    def load(cls, path: str | Path) -> "Manifest":
        with Path(path).open("r", encoding="utf-8") as f:
            return cls(json.load(f))

    def save(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

