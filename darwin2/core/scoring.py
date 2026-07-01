from __future__ import annotations

from typing import Any, Literal

from darwin2.core.horizons import Horizon
from darwin2.core.manifest import Direction, Manifest, ManifestRow


def _weighted_mean(rows: list[ManifestRow]) -> float:
    total = sum(max(row.samples, 0) for row in rows)
    if total <= 0:
        return 0.0
    return sum(row.edge * row.samples for row in rows) / total


def _decision(abs_score: float, config: dict[str, Any]) -> str:
    scoring = config.get("scoring", {})
    if abs_score >= float(scoring.get("strong_edge", 0.32)):
        return "strong"
    if abs_score >= float(scoring.get("announce_edge", 0.18)):
        return "announce"
    if abs_score >= float(scoring.get("weak_edge", 0.05)):
        return "watch"
    return "ignore"


def _direction_scores(long_edge: float, short_edge: float, config: dict[str, Any]) -> tuple[float, float]:
    scoring = config.get("scoring", {})
    require_positive = bool(scoring.get("require_positive_direction_edge", True))
    opposite_penalty = float(scoring.get("opposite_edge_penalty", 1.0))

    long_base = long_edge if (long_edge > 0 or not require_positive) else 0.0
    short_base = short_edge if (short_edge > 0 or not require_positive) else 0.0
    long_score = long_base - max(short_edge, 0.0) * opposite_penalty
    short_score = short_base - max(long_edge, 0.0) * opposite_penalty
    return long_score, short_score


def analyze_opportunity(
    *,
    state_bucket: str,
    triggered_signals: list[str],
    manifest: Manifest,
    horizons: list[Horizon],
    config: dict[str, Any],
) -> dict[str, Any]:
    min_samples = int(config.get("scoring", {}).get("min_samples", 20))
    horizon_results: dict[str, Any] = {}

    for horizon in horizons:
        per_direction: dict[Direction, dict[str, Any]] = {}
        for direction in ("long", "short"):
            rows = [
                row
                for signal_id in triggered_signals
                if (row := manifest.get(state_bucket, signal_id, horizon.name, direction)) is not None
                and row.status == "active"
                and row.samples >= min_samples
            ]
            edge = _weighted_mean(rows)
            per_direction[direction] = {
                "edge": round(edge, 6),
                "usable_signal_count": len(rows),
                "sample_count": sum(row.samples for row in rows),
                "signals": [
                    {
                        "signal_id": row.signal_id,
                        "samples": row.samples,
                        "tp_prob": row.tp_prob,
                        "sl_prob": row.sl_prob,
                        "timeout_prob": row.timeout_prob,
                        "edge": row.edge,
                    }
                    for row in sorted(rows, key=lambda item: abs(item.edge), reverse=True)
                ],
            }

        long_edge = float(per_direction["long"]["edge"])
        short_edge = float(per_direction["short"]["edge"])
        long_score, short_score = _direction_scores(long_edge, short_edge, config)
        direction: Literal["long", "short", "none"]
        if long_score > short_score and long_score > 0:
            direction = "long"
            signed_score = long_score
        elif short_score > long_score and short_score > 0:
            direction = "short"
            signed_score = -short_score
        else:
            direction = "none"
            signed_score = 0.0
        horizon_results[horizon.name] = {
            "label": horizon.label,
            "long": per_direction["long"],
            "short": per_direction["short"],
            "long_direction_score": round(long_score, 6),
            "short_direction_score": round(short_score, 6),
            "signed_score": round(signed_score, 6),
            "abs_score": round(abs(signed_score), 6),
            "direction": direction,
            "decision": _decision(abs(signed_score), config),
        }

    preferred = max(horizon_results.items(), key=lambda item: item[1]["abs_score"], default=(None, None))
    preferred_payload = None
    if preferred[0] is not None:
        result = preferred[1]
        preferred_payload = {
            "horizon": preferred[0],
            "direction": result["direction"],
            "signed_score": result["signed_score"],
            "decision": result["decision"],
        }

    return {
        "state_bucket": state_bucket,
        "triggered_signals": triggered_signals,
        "horizons": horizon_results,
        "preferred": preferred_payload,
    }
