#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def row_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    return (str(row["state_bucket"]), str(row["signal_id"]), str(row["horizon"]), str(row["direction"]))


def aggregate_by(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in rows:
        key = tuple(str(row[field]) for field in fields)
        item = groups.setdefault(
            key,
            {
                **{field: value for field, value in zip(fields, key)},
                "samples": 0,
                "tp_count": 0,
                "sl_count": 0,
                "timeout_count": 0,
                "weighted_edge": 0.0,
            },
        )
        samples = int(row["samples"])
        item["samples"] += samples
        item["tp_count"] += int(row["tp_count"])
        item["sl_count"] += int(row["sl_count"])
        item["timeout_count"] += int(row["timeout_count"])
        item["weighted_edge"] += float(row["edge"]) * samples

    out = []
    for item in groups.values():
        samples = max(int(item["samples"]), 1)
        out.append(
            {
                **{field: item[field] for field in fields},
                "samples": item["samples"],
                "tp_prob": round(item["tp_count"] / samples, 6),
                "sl_prob": round(item["sl_count"] / samples, 6),
                "timeout_prob": round(item["timeout_count"] / samples, 6),
                "edge": round(item["weighted_edge"] / samples, 6),
            }
        )
    return sorted(out, key=lambda item: (item.get("horizon", ""), item.get("direction", ""), -abs(float(item["edge"]))))


def conflict_rows(rows: list[dict[str, Any]], min_samples: int) -> list[dict[str, Any]]:
    by_pair: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in rows:
        if str(row.get("status")) != "active" or int(row.get("samples", 0)) < min_samples:
            continue
        by_pair[(str(row["state_bucket"]), str(row["signal_id"]), str(row["horizon"]))][str(row["direction"])] = row

    conflicts = []
    for (state_bucket, signal_id, horizon), pair in by_pair.items():
        long_row = pair.get("long")
        short_row = pair.get("short")
        if not long_row or not short_row:
            continue
        long_edge = float(long_row["edge"])
        short_edge = float(short_row["edge"])
        signed = long_edge - short_edge
        max_edge = max(abs(long_edge), abs(short_edge))
        if max_edge >= 0.18 and abs(signed) <= 0.08:
            conflicts.append(
                {
                    "state_bucket": state_bucket,
                    "signal_id": signal_id,
                    "horizon": horizon,
                    "long_edge": long_edge,
                    "short_edge": short_edge,
                    "signed_score": round(signed, 6),
                    "samples": min(int(long_row["samples"]), int(short_row["samples"])),
                }
            )
    return sorted(conflicts, key=lambda item: (-item["samples"], abs(item["signed_score"])))


def risk_rows(rows: list[dict[str, Any]], min_samples: int) -> list[dict[str, Any]]:
    risks = []
    for row in rows:
        samples = int(row["samples"])
        timeout_prob = float(row["timeout_prob"])
        edge = float(row["edge"])
        if samples < min_samples or timeout_prob >= 0.55 or abs(edge) >= 0.7:
            reason = []
            if samples < min_samples:
                reason.append("low_sample")
            if timeout_prob >= 0.55:
                reason.append("high_timeout")
            if abs(edge) >= 0.7 and samples < min_samples * 2:
                reason.append("extreme_edge_needs_more_samples")
            if reason:
                risks.append({**row, "reason": ",".join(reason)})
    return sorted(risks, key=lambda item: (item["reason"], int(item["samples"])))


def render_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return "\n".join(lines)


def build_report(samples: list[dict[str, Any]], manifest: dict[str, Any], min_samples: int) -> tuple[dict[str, Any], str]:
    rows = list(manifest.get("weights", []))
    active_rows = [row for row in rows if str(row.get("status")) == "active"]
    state_counts = Counter(str(sample["state_bucket"]) for sample in samples)
    signal_counts = Counter(signal for sample in samples for signal in sample.get("triggered_signals", []))
    horizon_direction = aggregate_by(rows, ("horizon", "direction"))
    top_edges = sorted(active_rows, key=lambda row: float(row["edge"]), reverse=True)[:20]
    bottom_edges = sorted(active_rows, key=lambda row: float(row["edge"]))[:20]
    conflicts = conflict_rows(rows, min_samples)
    risks = risk_rows(rows, min_samples)

    report_json = {
        "summary": {
            "samples": len(samples),
            "manifest": manifest.get("summary", {}),
            "state_buckets": len(state_counts),
            "signals": len(signal_counts),
        },
        "top_states": state_counts.most_common(20),
        "top_signals": signal_counts.most_common(20),
        "horizon_direction": horizon_direction,
        "top_long_like_edges": top_edges,
        "top_short_like_edges": bottom_edges,
        "conflicts": conflicts[:50],
        "risks": risks[:100],
    }

    md = ["# Darwin2 Manifest Report", ""]
    md.append("## Summary")
    md.append(render_table(["Metric", "Value"], [
        ["samples", len(samples)],
        ["manifest_rows", manifest.get("summary", {}).get("rows", 0)],
        ["status_counts", json.dumps(manifest.get("summary", {}).get("status_counts", {}), ensure_ascii=False)],
        ["state_buckets", len(state_counts)],
        ["signals", len(signal_counts)],
    ]))
    md.append("\n## Horizon / Direction")
    md.append(render_table(
        ["Horizon", "Direction", "Samples", "TP", "SL", "Timeout", "Edge"],
        [
            [row["horizon"], row["direction"], row["samples"], pct(row["tp_prob"]), pct(row["sl_prob"]), pct(row["timeout_prob"]), row["edge"]]
            for row in horizon_direction
        ],
    ))
    md.append("\n## Top States")
    md.append(render_table(["State", "Samples"], state_counts.most_common(12)))
    md.append("\n## Top Signals")
    md.append(render_table(["Signal", "Samples"], signal_counts.most_common(15)))
    md.append("\n## Strong Positive Edges")
    md.append(render_table(
        ["State", "Signal", "Horizon", "Dir", "Samples", "TP", "SL", "Timeout", "Edge"],
        [
            [row["state_bucket"], row["signal_id"], row["horizon"], row["direction"], row["samples"], pct(row["tp_prob"]), pct(row["sl_prob"]), pct(row["timeout_prob"]), row["edge"]]
            for row in top_edges[:15]
        ],
    ))
    md.append("\n## Strong Negative Edges")
    md.append(render_table(
        ["State", "Signal", "Horizon", "Dir", "Samples", "TP", "SL", "Timeout", "Edge"],
        [
            [row["state_bucket"], row["signal_id"], row["horizon"], row["direction"], row["samples"], pct(row["tp_prob"]), pct(row["sl_prob"]), pct(row["timeout_prob"]), row["edge"]]
            for row in bottom_edges[:15]
        ],
    ))
    md.append("\n## Direction Conflicts")
    if conflicts:
        md.append(render_table(
            ["State", "Signal", "Horizon", "LongEdge", "ShortEdge", "Signed", "Samples"],
            [
                [row["state_bucket"], row["signal_id"], row["horizon"], row["long_edge"], row["short_edge"], row["signed_score"], row["samples"]]
                for row in conflicts[:20]
            ],
        ))
    else:
        md.append("No major direction conflicts found.")
    md.append("\n## Risk Rows")
    md.append(render_table(
        ["State", "Signal", "Horizon", "Dir", "Samples", "Timeout", "Edge", "Reason"],
        [
            [row["state_bucket"], row["signal_id"], row["horizon"], row["direction"], row["samples"], pct(row["timeout_prob"]), row["edge"], row["reason"]]
            for row in risks[:25]
        ],
    ))
    md.append("\n## Initial Suggestions")
    md.append("- Treat `low_sample` rows as reference only; do not use them for current decisions.")
    md.append("- Review any high-timeout rows before increasing holding windows.")
    md.append("- Strong positive and negative edges are directional references; final analysis should use signed score from long minus short.")
    md.append("- Re-run this report after changing signal rules or TP/SL percentages.")
    return report_json, "\n".join(md) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Darwin2 manifest diagnostics")
    parser.add_argument("--samples", default=str(ROOT / "data" / "samples" / "ETHUSDC_samples_90d.jsonl"))
    parser.add_argument("--manifest", default=str(ROOT / "data" / "manifests" / "ETHUSDC_manifest_90d.json"))
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports"))
    parser.add_argument("--min-samples", type=int, default=20)
    args = parser.parse_args()

    sample_path = Path(args.samples)
    manifest_path = Path(args.manifest)
    out_dir = Path(args.out_dir)
    samples = load_jsonl(sample_path)
    manifest = load_json(manifest_path)
    report_json, report_md = build_report(samples, manifest, args.min_samples)

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "manifest_report.json"
    md_path = out_dir / "manifest_report.md"
    json_path.write_text(json.dumps(report_json, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(report_md, encoding="utf-8")
    print(json.dumps({
        "samples": len(samples),
        "manifest_rows": manifest.get("summary", {}).get("rows", 0),
        "report_json": str(json_path),
        "report_md": str(md_path),
        "conflict_count": len(report_json["conflicts"]),
        "risk_count": len(report_json["risks"]),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

