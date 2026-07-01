#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


def load_report(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def add_counts(target: Counter[str], source: dict[str, int]) -> None:
    for key, value in source.items():
        target[str(key)] += int(value)


def share_rows(counter: Counter[str], total: int) -> list[list[Any]]:
    rows = []
    for key, value in counter.most_common():
        share = (value / total * 100.0) if total else 0.0
        rows.append([key, value, f"{share:.1f}%"])
    return rows


def render_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item) for item in row) + " |")
    return "\n".join(lines)


def build_exposure(report: dict[str, Any]) -> tuple[dict[str, Any], str]:
    rounds = report.get("rounds", [])
    horizon = Counter()
    direction = Counter()
    horizon_direction = Counter()
    state_bucket = Counter()
    skipped = Counter()
    total_closed = 0

    per_round = []
    for row in rounds:
        closed = int(row.get("closed_positions", 0))
        total_closed += closed
        add_counts(horizon, row.get("by_horizon", {}))
        add_counts(direction, row.get("by_direction", {}))
        add_counts(horizon_direction, row.get("by_horizon_direction", {}))
        add_counts(state_bucket, row.get("by_state_bucket", {}))
        add_counts(skipped, row.get("skipped", {}))
        per_round.append(
            {
                "round_id": row.get("round_id"),
                "closed_positions": closed,
                "by_horizon": row.get("by_horizon", {}),
                "by_direction": row.get("by_direction", {}),
                "by_horizon_direction": row.get("by_horizon_direction", {}),
                "return_pct": row.get("return_pct"),
                "max_drawdown_pct": row.get("max_drawdown_pct"),
            }
        )

    exposure = {
        "total_closed_positions": total_closed,
        "horizon": dict(horizon),
        "direction": dict(direction),
        "horizon_direction": dict(horizon_direction),
        "state_bucket": dict(state_bucket),
        "skipped": dict(skipped),
        "per_round": per_round,
    }

    md = ["# Darwin2 Portfolio Exposure", ""]
    md.append("## Summary")
    md.append(render_table(["Metric", "Value"], [["closed_positions", total_closed], ["rounds", len(rounds)]]))
    md.append("\n## Horizon")
    md.append(render_table(["Horizon", "Trades", "Share"], share_rows(horizon, total_closed)))
    md.append("\n## Direction")
    md.append(render_table(["Direction", "Trades", "Share"], share_rows(direction, total_closed)))
    md.append("\n## Horizon Direction")
    md.append(render_table(["Bucket", "Trades", "Share"], share_rows(horizon_direction, total_closed)))
    md.append("\n## State Bucket")
    md.append(render_table(["State", "Trades", "Share"], share_rows(state_bucket, total_closed)))
    md.append("\n## Skipped")
    skipped_total = sum(skipped.values())
    md.append(render_table(["Reason", "Count", "Share"], share_rows(skipped, skipped_total)))
    md.append("\n## Notes")
    md.append("- If one horizon-direction bucket exceeds roughly half of all trades, results may be over-concentrated.")
    md.append("- If most skipped samples come from exposure caps, loosen caps only after checking drawdown.")
    return exposure, "\n".join(md) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Report horizon/direction exposure for Darwin2 portfolio OOS")
    parser.add_argument("--input", default=str(Path("data") / "reports" / "365d" / "strong" / "portfolio_oos.json"))
    parser.add_argument("--out-dir", default=str(Path("data") / "reports" / "365d" / "strong"))
    args = parser.parse_args()

    report = load_report(Path(args.input))
    exposure, md = build_exposure(report)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "portfolio_exposure.json"
    md_path = out_dir / "portfolio_exposure.md"
    json_path.write_text(json.dumps(exposure, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(md, encoding="utf-8")
    print(json.dumps({"closed_positions": exposure["total_closed_positions"], "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

