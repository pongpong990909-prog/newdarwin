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


def build_segment_manifests(
    samples: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    segment_days: int,
) -> list[dict[tuple[str, str, str, str], dict[str, Any]]]:
    start = sample_time(samples[0])
    end = sample_time(samples[-1])
    segment_ms = segment_days * DAY_MS
    out = []
    segment_start = start
    segment_id = 1
    while segment_start < end:
        segment_end = segment_start + segment_ms
        segment_samples = [row for row in samples if segment_start <= sample_time(row) < segment_end]
        if segment_samples:
            manifest = build_manifest_from_labeled_samples(
                segment_samples,
                config=config,
                version=f"stability-segment-{segment_id}",
            )
            out.append({row_key(row): row for row in manifest.get("weights", [])})
        segment_start = segment_end
        segment_id += 1
    return out


def apply_stability(
    base_manifest: dict[str, Any],
    segment_maps: list[dict[tuple[str, str, str, str], dict[str, Any]]],
    *,
    min_segment_samples: int,
    min_positive_segments: int,
    max_negative_segments: int,
    neutral_edge: float,
    recent_segments: int,
    recent_min_edge: float,
    unstable_mode: str,
    unstable_multiplier: float,
) -> dict[str, Any]:
    rows = []
    status_counts: dict[str, int] = defaultdict(int)
    for row in base_manifest.get("weights", []):
        key = row_key(row)
        base_edge = float(row.get("edge", 0.0))
        base_sign = sign(base_edge, neutral_edge)
        segment_stats = []
        aligned = 0
        opposite = 0
        usable = 0
        for segment in segment_maps:
            seg = segment.get(key)
            if not seg or int(seg.get("samples", 0)) < min_segment_samples:
                continue
            seg_edge = float(seg.get("edge", 0.0))
            seg_sign = sign(seg_edge, neutral_edge)
            usable += 1
            if base_sign != 0 and seg_sign == base_sign:
                aligned += 1
            elif base_sign != 0 and seg_sign == -base_sign:
                opposite += 1
            segment_stats.append(
                {
                    "samples": int(seg.get("samples", 0)),
                    "edge": round(seg_edge, 6),
                    "sign": seg_sign,
                    "status": seg.get("status", "active"),
                }
            )

        recent_ok = True
        recent_used = segment_stats[-recent_segments:] if recent_segments > 0 else []
        if recent_used and base_sign != 0:
            recent_edges = [float(item["edge"]) * base_sign for item in recent_used]
            recent_ok = sum(edge >= recent_min_edge for edge in recent_edges) >= 1

        stable = (
            base_sign != 0
            and aligned >= min_positive_segments
            and opposite <= max_negative_segments
            and recent_ok
        )
        adjusted = dict(row)
        adjusted["base_edge"] = row.get("edge")
        adjusted["stability"] = {
            "stable": stable,
            "usable_segments": usable,
            "aligned_segments": aligned,
            "opposite_segments": opposite,
            "base_sign": base_sign,
            "recent_ok": recent_ok,
            "segments": segment_stats,
        }
        if not stable:
            adjusted["stability_original_status"] = adjusted.get("status", "active")
            if unstable_mode == "disable":
                adjusted["status"] = "unstable"
            elif unstable_mode == "scale":
                adjusted["edge"] = round(base_edge * unstable_multiplier, 6)
                if abs(float(adjusted["edge"])) < neutral_edge:
                    adjusted["status"] = "unstable"
            else:
                raise ValueError(f"unsupported unstable mode: {unstable_mode}")
        rows.append(adjusted)
        status_counts[str(adjusted.get("status", "active"))] += 1

    output = dict(base_manifest)
    output["manifest_version"] = f"{base_manifest.get('manifest_version', 'manifest')}-stability"
    output["model"] = f"{base_manifest.get('model', 'unknown')}+stability_filter"
    output["summary"] = {
        **base_manifest.get("summary", {}),
        "rows": len(rows),
        "status_counts": dict(sorted(status_counts.items())),
        "stability": {
            "segments": len(segment_maps),
            "min_segment_samples": min_segment_samples,
            "min_positive_segments": min_positive_segments,
            "max_negative_segments": max_negative_segments,
            "neutral_edge": neutral_edge,
            "recent_segments": recent_segments,
            "recent_min_edge": recent_min_edge,
            "unstable_mode": unstable_mode,
            "unstable_multiplier": unstable_multiplier,
        },
    }
    output["weights"] = rows
    return output


def render_report(manifest: dict[str, Any]) -> str:
    summary = manifest.get("summary", {})
    status_counts = summary.get("status_counts", {})
    stable_rows = [row for row in manifest.get("weights", []) if row.get("stability", {}).get("stable")]
    unstable_rows = [row for row in manifest.get("weights", []) if not row.get("stability", {}).get("stable")]
    lines = ["# Darwin2 Stability Manifest", ""]
    lines.append("## Summary")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| rows | {summary.get('rows')} |")
    lines.append(f"| status_counts | {json.dumps(status_counts, ensure_ascii=False)} |")
    lines.append(f"| stable_rows | {len(stable_rows)} |")
    lines.append(f"| unstable_rows | {len(unstable_rows)} |")
    lines.append("")
    lines.append("## Strong Stable Rows")
    lines.append("| State | Signal | Horizon | Direction | Samples | Edge | Aligned | Opposite |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in sorted(stable_rows, key=lambda item: abs(float(item.get("edge", 0.0))), reverse=True)[:25]:
        stability = row.get("stability", {})
        lines.append(
            f"| {row['state_bucket']} | {row['signal_id']} | {row['horizon']} | {row['direction']} "
            f"| {row['samples']} | {row['edge']} | {stability.get('aligned_segments')} | {stability.get('opposite_segments')} |"
        )
    lines.append("")
    lines.append("## Disabled Or Scaled Rows")
    lines.append("| State | Signal | Horizon | Direction | Samples | BaseEdge | Edge | Aligned | Opposite |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in sorted(unstable_rows, key=lambda item: abs(float(item.get("base_edge", item.get("edge", 0.0)))), reverse=True)[:25]:
        stability = row.get("stability", {})
        lines.append(
            f"| {row['state_bucket']} | {row['signal_id']} | {row['horizon']} | {row['direction']} "
            f"| {row['samples']} | {row.get('base_edge')} | {row['edge']} "
            f"| {stability.get('aligned_segments')} | {stability.get('opposite_segments')} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a manifest with sub-period stability penalties")
    parser.add_argument("--samples", default=str(ROOT / "data" / "long" / "samples" / "ETHUSDC_samples_730d.jsonl"))
    parser.add_argument("--config", default=None)
    parser.add_argument("--train-days", type=int, default=540)
    parser.add_argument("--segment-days", type=int, default=90)
    parser.add_argument("--min-segment-samples", type=int, default=12)
    parser.add_argument("--min-positive-segments", type=int, default=3)
    parser.add_argument("--max-negative-segments", type=int, default=1)
    parser.add_argument("--neutral-edge", type=float, default=0.03)
    parser.add_argument("--recent-segments", type=int, default=2)
    parser.add_argument("--recent-min-edge", type=float, default=-0.02)
    parser.add_argument("--unstable-mode", choices=["disable", "scale"], default="scale")
    parser.add_argument("--unstable-multiplier", type=float, default=0.25)
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "long" / "stability"))
    args = parser.parse_args()

    samples = sorted(load_jsonl(Path(args.samples)), key=sample_time)
    config = load_config(args.config)
    if not samples:
        raise RuntimeError("no samples available")
    start = sample_time(samples[0])
    train_end = start + args.train_days * DAY_MS
    train_samples = [row for row in samples if start <= sample_time(row) < train_end]
    if not train_samples:
        raise RuntimeError("no training samples available")

    base_manifest = build_manifest_from_labeled_samples(train_samples, config=config, version=f"stability-base-{args.train_days}d")
    segment_maps = build_segment_manifests(train_samples, config=config, segment_days=args.segment_days)
    stability_manifest = apply_stability(
        base_manifest,
        segment_maps,
        min_segment_samples=args.min_segment_samples,
        min_positive_segments=args.min_positive_segments,
        max_negative_segments=args.max_negative_segments,
        neutral_edge=args.neutral_edge,
        recent_segments=args.recent_segments,
        recent_min_edge=args.recent_min_edge,
        unstable_mode=args.unstable_mode,
        unstable_multiplier=args.unstable_multiplier,
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / f"ETHUSDC_stability_manifest_{args.train_days}d.json"
    report_path = out_dir / f"ETHUSDC_stability_manifest_{args.train_days}d.md"
    manifest_path.write_text(json.dumps(stability_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(render_report(stability_manifest), encoding="utf-8")
    print(json.dumps({
        "train_days": args.train_days,
        "train_samples": len(train_samples),
        "segments": len(segment_maps),
        "summary": stability_manifest.get("summary", {}),
        "manifest_path": str(manifest_path),
        "report_path": str(report_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
