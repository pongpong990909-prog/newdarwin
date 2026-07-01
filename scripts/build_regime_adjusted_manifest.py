#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from darwin2.core.config import load_config
from darwin2.training.manifest_builder import build_manifest_from_labeled_samples


DAY_MS = 86_400_000


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def sample_time(sample: dict[str, Any]) -> int:
    extra = sample.get("extra", {})
    return int(extra.get("close_time") or sample.get("entry_time_ms") or 0)


def row_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    return (str(row["state_bucket"]), str(row["signal_id"]), str(row["horizon"]), str(row["direction"]))


def sign(value: float, neutral: float) -> int:
    if value > neutral:
        return 1
    if value < -neutral:
        return -1
    return 0


def adjustment_factor(
    *,
    base_edge: float,
    recent_row: dict[str, Any] | None,
    neutral_edge: float,
    min_recent_samples: int,
    boost_factor: float,
    agree_factor: float,
    weak_factor: float,
    oppose_factor: float,
    missing_factor: float,
) -> tuple[float, dict[str, Any]]:
    base_sign = sign(base_edge, neutral_edge)
    if base_sign == 0:
        return weak_factor, {
            "reason": "neutral_base",
            "base_sign": base_sign,
            "recent_samples": 0,
            "recent_edge": None,
            "agreement_edge": None,
        }
    if recent_row is None or int(recent_row.get("samples", 0)) < min_recent_samples:
        return missing_factor, {
            "reason": "missing_recent",
            "base_sign": base_sign,
            "recent_samples": int(recent_row.get("samples", 0)) if recent_row else 0,
            "recent_edge": float(recent_row.get("edge", 0.0)) if recent_row else None,
            "agreement_edge": None,
        }

    recent_edge = float(recent_row.get("edge", 0.0))
    agreement_edge = recent_edge * base_sign
    if agreement_edge >= neutral_edge * 3:
        reason = "strong_agree"
        factor = boost_factor
    elif agreement_edge >= neutral_edge:
        reason = "agree"
        factor = agree_factor
    elif agreement_edge >= -neutral_edge:
        reason = "weak_or_neutral"
        factor = weak_factor
    else:
        reason = "opposes_recent"
        factor = oppose_factor
    return factor, {
        "reason": reason,
        "base_sign": base_sign,
        "recent_samples": int(recent_row.get("samples", 0)),
        "recent_edge": round(recent_edge, 6),
        "agreement_edge": round(agreement_edge, 6),
    }


def apply_regime_adjustment(
    *,
    base_manifest: dict[str, Any],
    recent_manifest: dict[str, Any],
    neutral_edge: float,
    min_recent_samples: int,
    boost_factor: float,
    agree_factor: float,
    weak_factor: float,
    oppose_factor: float,
    missing_factor: float,
    disable_below_abs_edge: float,
) -> dict[str, Any]:
    recent_rows = {row_key(row): row for row in recent_manifest.get("weights", [])}
    rows = []
    status_counts: dict[str, int] = defaultdict(int)
    reason_counts: dict[str, int] = defaultdict(int)
    factor_sums: dict[str, float] = defaultdict(float)

    for row in base_manifest.get("weights", []):
        key = row_key(row)
        base_edge = float(row.get("edge", 0.0))
        factor, detail = adjustment_factor(
            base_edge=base_edge,
            recent_row=recent_rows.get(key),
            neutral_edge=neutral_edge,
            min_recent_samples=min_recent_samples,
            boost_factor=boost_factor,
            agree_factor=agree_factor,
            weak_factor=weak_factor,
            oppose_factor=oppose_factor,
            missing_factor=missing_factor,
        )
        adjusted = dict(row)
        adjusted["base_edge"] = row.get("edge")
        adjusted["regime_adjustment"] = {
            **detail,
            "factor": factor,
        }
        adjusted["edge"] = round(base_edge * factor, 6)
        if abs(float(adjusted["edge"])) < disable_below_abs_edge:
            adjusted["regime_original_status"] = adjusted.get("status", "active")
            adjusted["status"] = "regime_weak"
        reason = str(detail["reason"])
        reason_counts[reason] += 1
        factor_sums[reason] += factor
        status_counts[str(adjusted.get("status", "active"))] += 1
        rows.append(adjusted)

    reason_summary = {
        reason: {
            "rows": count,
            "avg_factor": round(factor_sums[reason] / count, 6) if count else 0.0,
        }
        for reason, count in sorted(reason_counts.items())
    }
    output = dict(base_manifest)
    output["manifest_version"] = f"{base_manifest.get('manifest_version', 'manifest')}-regime-adjusted"
    output["model"] = f"{base_manifest.get('model', 'unknown')}+recent_regime_adjustment"
    output["summary"] = {
        **base_manifest.get("summary", {}),
        "rows": len(rows),
        "status_counts": dict(sorted(status_counts.items())),
        "regime_adjustment": {
            "neutral_edge": neutral_edge,
            "min_recent_samples": min_recent_samples,
            "boost_factor": boost_factor,
            "agree_factor": agree_factor,
            "weak_factor": weak_factor,
            "oppose_factor": oppose_factor,
            "missing_factor": missing_factor,
            "disable_below_abs_edge": disable_below_abs_edge,
            "reason_summary": reason_summary,
        },
    }
    output["weights"] = rows
    return output


def render_report(manifest: dict[str, Any]) -> str:
    summary = manifest.get("summary", {})
    regime = summary.get("regime_adjustment", {})
    rows = manifest.get("weights", [])
    lines = ["# Darwin2 Regime Adjusted Manifest", ""]
    lines.append("## Summary")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| rows | {summary.get('rows')} |")
    lines.append(f"| status_counts | {json.dumps(summary.get('status_counts', {}), ensure_ascii=False)} |")
    lines.append(f"| reason_summary | {json.dumps(regime.get('reason_summary', {}), ensure_ascii=False)} |")
    lines.append("")
    lines.append("## Strong Adjusted Rows")
    lines.append("| State | Signal | Horizon | Direction | Samples | BaseEdge | Factor | Edge | Reason | RecentEdge |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in sorted(rows, key=lambda item: abs(float(item.get("edge", 0.0))), reverse=True)[:30]:
        detail = row.get("regime_adjustment", {})
        lines.append(
            f"| {row['state_bucket']} | {row['signal_id']} | {row['horizon']} | {row['direction']} "
            f"| {row['samples']} | {row.get('base_edge')} | {detail.get('factor')} | {row['edge']} "
            f"| {detail.get('reason')} | {detail.get('recent_edge')} |"
        )
    lines.append("")
    lines.append("## Recent Opposition Rows")
    lines.append("| State | Signal | Horizon | Direction | Samples | BaseEdge | Factor | Edge | RecentEdge | Agreement |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    opposed = [row for row in rows if row.get("regime_adjustment", {}).get("reason") == "opposes_recent"]
    for row in sorted(opposed, key=lambda item: abs(float(item.get("base_edge", item.get("edge", 0.0)))), reverse=True)[:30]:
        detail = row.get("regime_adjustment", {})
        lines.append(
            f"| {row['state_bucket']} | {row['signal_id']} | {row['horizon']} | {row['direction']} "
            f"| {row['samples']} | {row.get('base_edge')} | {detail.get('factor')} | {row['edge']} "
            f"| {detail.get('recent_edge')} | {detail.get('agreement_edge')} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a static manifest adjusted by recent train-window regime agreement")
    parser.add_argument("--samples", default=str(ROOT / "data" / "long" / "samples" / "ETHUSDC_samples_730d.jsonl"))
    parser.add_argument("--base-manifest", required=True)
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=540)
    parser.add_argument("--recent-days", type=int, default=120)
    parser.add_argument("--neutral-edge", type=float, default=0.03)
    parser.add_argument("--min-recent-samples", type=int, default=12)
    parser.add_argument("--boost-factor", type=float, default=1.2)
    parser.add_argument("--agree-factor", type=float, default=1.0)
    parser.add_argument("--weak-factor", type=float, default=0.6)
    parser.add_argument("--oppose-factor", type=float, default=0.25)
    parser.add_argument("--missing-factor", type=float, default=0.5)
    parser.add_argument("--disable-below-abs-edge", type=float, default=0.04)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "long" / "regime_adjusted"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    base_manifest = load_json(Path(args.base_manifest))
    if not samples:
        raise RuntimeError("no samples available")

    start = sample_time(samples[0])
    train_end = start + args.train_days * DAY_MS
    recent_start = train_end - args.recent_days * DAY_MS
    recent_samples = [row for row in samples if recent_start <= sample_time(row) < train_end]
    if not recent_samples:
        raise RuntimeError("no recent samples available")
    recent_manifest = build_manifest_from_labeled_samples(recent_samples, config=config, version=f"recent-{args.recent_days}d")
    adjusted = apply_regime_adjustment(
        base_manifest=base_manifest,
        recent_manifest=recent_manifest,
        neutral_edge=args.neutral_edge,
        min_recent_samples=args.min_recent_samples,
        boost_factor=args.boost_factor,
        agree_factor=args.agree_factor,
        weak_factor=args.weak_factor,
        oppose_factor=args.oppose_factor,
        missing_factor=args.missing_factor,
        disable_below_abs_edge=args.disable_below_abs_edge,
    )
    adjusted["summary"]["regime_adjustment"]["train_days"] = args.train_days
    adjusted["summary"]["regime_adjustment"]["recent_days"] = args.recent_days
    adjusted["summary"]["regime_adjustment"]["recent_samples"] = len(recent_samples)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / f"ETHUSDC_regime_adjusted_manifest_{args.train_days}d_recent{args.recent_days}d.json"
    report_path = out_dir / f"ETHUSDC_regime_adjusted_manifest_{args.train_days}d_recent{args.recent_days}d.md"
    manifest_path.write_text(json.dumps(adjusted, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(render_report(adjusted), encoding="utf-8")
    print(json.dumps({
        "train_days": args.train_days,
        "recent_days": args.recent_days,
        "recent_samples": len(recent_samples),
        "summary": adjusted.get("summary", {}),
        "manifest_path": str(manifest_path),
        "report_path": str(report_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
