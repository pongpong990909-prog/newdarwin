#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def render_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item) for item in row) + " |")
    return "\n".join(lines)


def max_drawdown_segment(trades: list[dict[str, Any]]) -> dict[str, Any]:
    if not trades:
        return {"peak_index": None, "trough_index": None, "drawdown_pct": 0.0, "segment": []}

    peak_equity = 1.0
    peak_index = -1
    best_peak_index = -1
    best_trough_index = -1
    max_dd = 0.0

    for idx, trade in enumerate(trades):
        equity = float(trade.get("equity_after", 1.0))
        if equity > peak_equity:
            peak_equity = equity
            peak_index = idx
        drawdown = (peak_equity - equity) / peak_equity if peak_equity > 0 else 0.0
        if drawdown > max_dd:
            max_dd = drawdown
            best_peak_index = peak_index
            best_trough_index = idx

    start = max(best_peak_index + 1, 0)
    end = best_trough_index + 1 if best_trough_index >= 0 else 0
    return {
        "peak_index": best_peak_index,
        "trough_index": best_trough_index,
        "drawdown_pct": round(max_dd * 100.0, 6),
        "segment": trades[start:end],
    }


def summarize_segment(segment: list[dict[str, Any]]) -> dict[str, Any]:
    by_bucket = defaultdict(float)
    by_horizon_direction = defaultdict(float)
    by_state = defaultdict(float)
    by_signal = defaultdict(float)
    outcomes = Counter()
    total_pnl = 0.0
    losing_trades = 0
    for trade in segment:
        pnl = float(trade.get("pnl_pct", 0.0))
        total_pnl += pnl
        if pnl < 0:
            losing_trades += 1
        state = str(trade.get("state_bucket", "unknown"))
        horizon = str(trade.get("horizon", "unknown"))
        direction = str(trade.get("direction", "unknown"))
        by_bucket[f"{state}|{horizon}|{direction}"] += pnl
        by_horizon_direction[f"{horizon}.{direction}"] += pnl
        by_state[state] += pnl
        outcomes[str(trade.get("outcome", "unknown"))] += 1
        for signal in trade.get("signals", []):
            by_signal[str(signal)] += pnl
    return {
        "trades": len(segment),
        "losing_trades": losing_trades,
        "total_pnl_pct": round(total_pnl, 6),
        "outcomes": dict(outcomes),
        "by_bucket": dict(sorted(by_bucket.items(), key=lambda item: item[1])),
        "by_horizon_direction": dict(sorted(by_horizon_direction.items(), key=lambda item: item[1])),
        "by_state": dict(sorted(by_state.items(), key=lambda item: item[1])),
        "by_signal": dict(sorted(by_signal.items(), key=lambda item: item[1])),
    }


def analyze(report: dict[str, Any]) -> dict[str, Any]:
    rounds = []
    for row in report.get("rounds", []):
        trades = list(row.get("closed_trade_details", []))
        segment_info = max_drawdown_segment(trades)
        summary = summarize_segment(segment_info["segment"])
        rounds.append(
            {
                "round_id": row.get("round_id"),
                "round_return_pct": row.get("return_pct"),
                "round_max_drawdown_pct": row.get("max_drawdown_pct"),
                "segment_drawdown_pct": segment_info["drawdown_pct"],
                "peak_index": segment_info["peak_index"],
                "trough_index": segment_info["trough_index"],
                "segment_summary": summary,
                "segment_trades": segment_info["segment"],
            }
        )
    worst = max(rounds, key=lambda item: float(item.get("segment_drawdown_pct", 0.0)), default=None)
    return {"rounds": rounds, "worst_round": worst}


def top_items(mapping: dict[str, float], limit: int = 10) -> list[list[Any]]:
    return [[key, f"{value:.4f}%"] for key, value in list(mapping.items())[:limit]]


def render(analysis: dict[str, Any]) -> str:
    md = ["# Darwin2 Drawdown Report", ""]
    round_rows = []
    for row in analysis.get("rounds", []):
        summary = row["segment_summary"]
        round_rows.append(
            [
                row["round_id"],
                f"{float(row['round_return_pct']):.2f}%",
                f"{float(row['segment_drawdown_pct']):.2f}%",
                summary["trades"],
                summary["losing_trades"],
                f"{float(summary['total_pnl_pct']):.2f}%",
            ]
        )
    md.append("## Round Drawdowns")
    md.append(render_table(["Round", "Return", "MaxDD", "SegmentTrades", "Losing", "SegmentPnL"], round_rows))

    worst = analysis.get("worst_round")
    if worst:
        summary = worst["segment_summary"]
        md.append("\n## Worst Segment")
        md.append(render_table(["Metric", "Value"], [
            ["round", worst["round_id"]],
            ["drawdown_pct", f"{float(worst['segment_drawdown_pct']):.2f}%"],
            ["trades", summary["trades"]],
            ["losing_trades", summary["losing_trades"]],
            ["segment_pnl_pct", f"{float(summary['total_pnl_pct']):.2f}%"],
            ["outcomes", json.dumps(summary["outcomes"], ensure_ascii=False)],
        ]))
        md.append("\n### Worst Buckets")
        md.append(render_table(["Bucket", "PnL"], top_items(summary["by_bucket"])))
        md.append("\n### Worst Horizon Direction")
        md.append(render_table(["Bucket", "PnL"], top_items(summary["by_horizon_direction"])))
        md.append("\n### Worst State")
        md.append(render_table(["State", "PnL"], top_items(summary["by_state"])))
        md.append("\n### Worst Signals")
        md.append(render_table(["Signal", "PnL"], top_items(summary["by_signal"])))
        md.append("\n### Candidate Rules")
        worst_buckets = list(summary["by_bucket"].items())[:3]
        for key, pnl in worst_buckets:
            state, horizon, direction = key.split("|")
            md.append(f"- Review or throttle `{state},{horizon},{direction}` after recent loss. Segment contribution: {pnl:.2f}%.")
    return "\n".join(md) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Diagnose drawdown source from Darwin2 portfolio OOS")
    parser.add_argument("--input", default=str(Path("data") / "reports" / "365d" / "mid_bucket_filtered" / "portfolio_oos.json"))
    parser.add_argument("--out-dir", default=str(Path("data") / "reports" / "365d" / "mid_bucket_filtered"))
    args = parser.parse_args()

    analysis = analyze(load_json(Path(args.input)))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "drawdown_report.json"
    md_path = out_dir / "drawdown_report.md"
    json_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render(analysis), encoding="utf-8")
    worst = analysis.get("worst_round") or {}
    print(json.dumps({"report_json": str(json_path), "report_md": str(md_path), "worst_round": worst.get("round_id"), "worst_drawdown_pct": worst.get("segment_drawdown_pct")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

