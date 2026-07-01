#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def summarize(name: str, path: Path) -> dict[str, Any]:
    report = load_json(path)
    rounds = report.get("rounds", [])
    compounded = 1.0
    closed = 0
    worst_dd = 0.0
    positive = 0
    horizon: dict[str, int] = {}
    direction: dict[str, int] = {}
    horizon_direction: dict[str, int] = {}
    for row in rounds:
        compounded *= float(row.get("ending_equity", 1.0))
        closed += int(row.get("closed_positions", 0))
        worst_dd = max(worst_dd, float(row.get("max_drawdown_pct", 0.0)))
        if float(row.get("return_pct", 0.0)) > 0:
            positive += 1
        for key, value in row.get("by_horizon", {}).items():
            horizon[key] = horizon.get(key, 0) + int(value)
        for key, value in row.get("by_direction", {}).items():
            direction[key] = direction.get(key, 0) + int(value)
        for key, value in row.get("by_horizon_direction", {}).items():
            horizon_direction[key] = horizon_direction.get(key, 0) + int(value)
    top_bucket = max(horizon_direction.items(), key=lambda item: item[1], default=("", 0))
    top_bucket_share = (top_bucket[1] / closed * 100.0) if closed else 0.0
    short_share = (direction.get("short", 0) / closed * 100.0) if closed else 0.0
    mid_share = (horizon.get("mid", 0) / closed * 100.0) if closed else 0.0
    return {
        "name": name,
        "rounds": len(rounds),
        "closed_positions": closed,
        "positive_rounds": positive,
        "compounded_return_pct": round((compounded - 1.0) * 100.0, 6),
        "worst_round_drawdown_pct": round(worst_dd, 6),
        "mid_share_pct": round(mid_share, 2),
        "short_direction_share_pct": round(short_share, 2),
        "top_horizon_direction": top_bucket[0],
        "top_horizon_direction_share_pct": round(top_bucket_share, 2),
    }


def render(rows: list[dict[str, Any]]) -> str:
    lines = ["# Darwin2 Portfolio Variant Comparison", ""]
    lines.append("| Variant | Closed | Positive | Return | WorstDD | MidShare | ShortShare | Top Bucket | Top Share |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        lines.append(
            f"| {row['name']} | {row['closed_positions']} | {row['positive_rounds']}/{row['rounds']} "
            f"| {row['compounded_return_pct']:.2f}% | {row['worst_round_drawdown_pct']:.2f}% "
            f"| {row['mid_share_pct']:.1f}% | {row['short_direction_share_pct']:.1f}% "
            f"| {row['top_horizon_direction']} | {row['top_horizon_direction_share_pct']:.1f}% |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Darwin2 portfolio OOS variants")
    parser.add_argument(
        "--variant",
        action="append",
        default=[],
        help="Variant in name=path form. Can be repeated.",
    )
    parser.add_argument("--out", default=str(Path("data") / "reports" / "365d" / "portfolio_variant_comparison.md"))
    args = parser.parse_args()

    variants = args.variant or [
        "strong=data/reports/365d/strong/portfolio_oos.json",
        "strong_balanced=data/reports/365d/strong_balanced/portfolio_oos.json",
        "strong_diverse=data/reports/365d/strong_diverse/portfolio_oos.json",
        "strong_no_mid=data/reports/365d/strong_no_mid/portfolio_oos.json",
    ]
    rows = []
    for spec in variants:
        name, raw_path = spec.split("=", 1)
        rows.append(summarize(name, Path(raw_path)))
    rows.sort(key=lambda row: row["compounded_return_pct"], reverse=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(rows), encoding="utf-8")
    print(json.dumps({"variants": len(rows), "output": str(out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

