#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def merge_bucket_stats(report: dict[str, Any], horizon: str) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for round_row in report.get("rounds", []):
        for key, row in round_row.get("bucket_stats", {}).items():
            if str(row.get("horizon")) != horizon:
                continue
            item = buckets.setdefault(
                key,
                {
                    "state_bucket": row["state_bucket"],
                    "horizon": row["horizon"],
                    "direction": row["direction"],
                    "closed_positions": 0,
                    "tp_hit": 0,
                    "sl_hit": 0,
                    "timeout": 0,
                    "return_pct_sum": 0.0,
                    "pnl_fraction_sum": 0.0,
                },
            )
            item["closed_positions"] += int(row.get("closed_positions", 0))
            item["tp_hit"] += int(row.get("tp_hit", 0))
            item["sl_hit"] += int(row.get("sl_hit", 0))
            item["timeout"] += int(row.get("timeout", 0))
            item["return_pct_sum"] += float(row.get("return_pct_sum", 0.0))
            item["pnl_fraction_sum"] += float(row.get("pnl_fraction_sum", 0.0))

    out = []
    for item in buckets.values():
        count = max(int(item["closed_positions"]), 1)
        item["tp_rate"] = round(int(item["tp_hit"]) / count, 6)
        item["sl_rate"] = round(int(item["sl_hit"]) / count, 6)
        item["timeout_rate"] = round(int(item["timeout"]) / count, 6)
        item["avg_return_pct"] = round(float(item["return_pct_sum"]) / count * 100.0, 6)
        item["total_return_pct"] = round(float(item["return_pct_sum"]) * 100.0, 6)
        item["pnl_fraction_pct"] = round(float(item["pnl_fraction_sum"]) * 100.0, 6)
        if int(item["closed_positions"]) >= 5 and item["avg_return_pct"] < 0:
            item["suggestion"] = f"{item['state_bucket']},{item['horizon']},{item['direction']}"
        else:
            item["suggestion"] = ""
        out.append(item)
    return sorted(out, key=lambda row: (float(row["avg_return_pct"]), float(row["total_return_pct"])))


def render_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item) for item in row) + " |")
    return "\n".join(lines)


def render(rows: list[dict[str, Any]], horizon: str) -> str:
    bad = [row for row in rows if row["suggestion"]]
    good = sorted(rows, key=lambda row: float(row["avg_return_pct"]), reverse=True)
    md = [f"# Darwin2 {horizon} Bucket Diagnostics", ""]
    md.append("## Weak Buckets")
    md.append(
        render_table(
            ["State", "Dir", "Trades", "TP", "SL", "Timeout", "AvgReturn", "TotalReturn", "BlockCombo"],
            [
                [
                    row["state_bucket"],
                    row["direction"],
                    row["closed_positions"],
                    f"{row['tp_rate'] * 100:.1f}%",
                    f"{row['sl_rate'] * 100:.1f}%",
                    f"{row['timeout_rate'] * 100:.1f}%",
                    f"{row['avg_return_pct']:.3f}%",
                    f"{row['total_return_pct']:.2f}%",
                    row["suggestion"],
                ]
                for row in bad
            ],
        )
        if bad
        else "No weak buckets found."
    )
    md.append("\n## Strong Buckets")
    md.append(
        render_table(
            ["State", "Dir", "Trades", "TP", "SL", "Timeout", "AvgReturn", "TotalReturn"],
            [
                [
                    row["state_bucket"],
                    row["direction"],
                    row["closed_positions"],
                    f"{row['tp_rate'] * 100:.1f}%",
                    f"{row['sl_rate'] * 100:.1f}%",
                    f"{row['timeout_rate'] * 100:.1f}%",
                    f"{row['avg_return_pct']:.3f}%",
                    f"{row['total_return_pct']:.2f}%",
                ]
                for row in good[:20]
            ],
        )
    )
    md.append("\n## Suggested Block Arguments")
    if bad:
        for row in bad:
            md.append(f"- `--block-combo {row['suggestion']}`")
    else:
        md.append("- none")
    return "\n".join(md) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Diagnose mid bucket contribution from portfolio OOS")
    parser.add_argument("--input", default=str(Path("data") / "reports" / "365d" / "strong" / "portfolio_oos.json"))
    parser.add_argument("--horizon", default="mid")
    parser.add_argument("--out-dir", default=str(Path("data") / "reports" / "365d" / "strong"))
    args = parser.parse_args()

    rows = merge_bucket_stats(load_json(Path(args.input)), args.horizon)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{args.horizon}_bucket_diagnostics.json"
    md_path = out_dir / f"{args.horizon}_bucket_diagnostics.md"
    json_path.write_text(json.dumps({"buckets": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render(rows, args.horizon), encoding="utf-8")
    print(json.dumps({"buckets": len(rows), "report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

