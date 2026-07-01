from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Literal

from darwin2.core.outcome import DirectionalOutcome


Direction = Literal["long", "short"]


@dataclass
class StatBucket:
    state_bucket: str
    signal_id: str
    horizon: str
    direction: Direction
    samples: int = 0
    tp_count: int = 0
    sl_count: int = 0
    timeout_count: int = 0
    return_sum: float = 0.0
    mfe_sum: float = 0.0
    mae_sum: float = 0.0

    def add(self, outcome: DirectionalOutcome) -> None:
        self.samples += 1
        if outcome.outcome == "tp_hit":
            self.tp_count += 1
        elif outcome.outcome == "sl_hit":
            self.sl_count += 1
        else:
            self.timeout_count += 1
        self.return_sum += outcome.return_pct
        self.mfe_sum += outcome.mfe_pct
        self.mae_sum += outcome.mae_pct

    def to_manifest_row(self, *, min_samples: int, timeout_penalty: float) -> dict[str, Any]:
        samples = max(self.samples, 1)
        tp_prob = self.tp_count / samples
        sl_prob = self.sl_count / samples
        timeout_prob = self.timeout_count / samples
        edge = tp_prob - sl_prob - timeout_prob * timeout_penalty
        status = "active" if self.samples >= min_samples else "low_sample"
        return {
            "state_bucket": self.state_bucket,
            "signal_id": self.signal_id,
            "horizon": self.horizon,
            "direction": self.direction,
            "samples": self.samples,
            "tp_count": self.tp_count,
            "sl_count": self.sl_count,
            "timeout_count": self.timeout_count,
            "tp_prob": round(tp_prob, 6),
            "sl_prob": round(sl_prob, 6),
            "timeout_prob": round(timeout_prob, 6),
            "avg_return_pct": round(self.return_sum / samples, 6),
            "avg_mfe_pct": round(self.mfe_sum / samples, 6),
            "avg_mae_pct": round(self.mae_sum / samples, 6),
            "edge": round(edge, 6),
            "status": status,
        }


def build_manifest_from_labeled_samples(
    samples: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    version: str = "darwin2-v0",
) -> dict[str, Any]:
    """Build a direction/horizon manifest from pre-labeled samples.

    Expected sample shape:
    {
      "state_bucket": "uptrend.mid",
      "triggered_signals": ["volume_expand"],
      "outcomes": [DirectionalOutcome dicts...]
    }
    """

    buckets: dict[tuple[str, str, str, Direction], StatBucket] = {}
    for sample in samples:
        state_bucket = str(sample["state_bucket"])
        signal_ids = [str(x) for x in sample.get("triggered_signals", [])]
        outcomes = [DirectionalOutcome(**row) for row in sample.get("outcomes", [])]
        for signal_id in signal_ids:
            for outcome in outcomes:
                key = (state_bucket, signal_id, outcome.horizon, outcome.direction)
                if key not in buckets:
                    buckets[key] = StatBucket(
                        state_bucket=state_bucket,
                        signal_id=signal_id,
                        horizon=outcome.horizon,
                        direction=outcome.direction,
                    )
                buckets[key].add(outcome)

    scoring = config.get("scoring", {})
    min_samples = int(scoring.get("min_samples", 20))
    timeout_penalty = float(scoring.get("timeout_penalty", 0.15))
    rows = [
        bucket.to_manifest_row(min_samples=min_samples, timeout_penalty=timeout_penalty)
        for bucket in buckets.values()
    ]
    rows.sort(key=lambda row: (row["state_bucket"], row["signal_id"], row["horizon"], row["direction"]))
    by_status: dict[str, int] = defaultdict(int)
    for row in rows:
        by_status[str(row["status"])] += 1

    return {
        "manifest_version": version,
        "model": "symmetric_tp_sl_by_horizon_direction",
        "summary": {
            "input_samples": len(samples),
            "rows": len(rows),
            "status_counts": dict(sorted(by_status.items())),
        },
        "weights": rows,
    }

