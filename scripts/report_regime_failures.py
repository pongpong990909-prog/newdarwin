#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def trade_pnl_pct(trade: dict[str, Any]) -> float:
    if "pnl_pct" in trade:
        return float(trade["pnl_pct"])
    return float(trade.get("pnl_fraction", 0.0)) * 100.0


def trade_key(trade: dict[str, Any]) -> str:
    return f"{trade.get('state_bucket')}|{trade.get('horizon')}|{trade.get('direction')}"


def signal_combo(trade: dict[str, Any]) -> str:
    signals = sorted(str(item) for item in trade.get("signals", []))
    return "+".join(signals) if signals else "none"


def iter_rounds(payload: dict[str, Any]) -> Iterable[dict[str, Any]]:
    if isinstance(payload.get("rounds"), list):
        yield from payload["rounds"]


def flatten_trades(payload: dict[str, Any]) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    for round_item in iter_rounds(payload):
        round_id = round_item.get("round_id")
        for trade in round_item.get("closed_trade_details", []):
            trades.append(
                {
                    **trade,
                    "_round_id": round_id,
                    "_round_return_pct": round_item.get("return_pct"),
                    "_round_max_drawdown_pct": round_item.get("max_drawdown_pct"),
                    "_test_period": round_item.get("test_period", {}),
                }
            )
    return trades


def update_stats(stats: dict[str, Any], trade: dict[str, Any]) -> None:
    pnl = trade_pnl_pct(trade)
    stats["closed"] += 1
    stats["pnl_pct"] += pnl
    stats["raw_return_pct"] += float(trade.get("return_pct", 0.0)) * 100.0
    stats["wins"] += 1 if pnl > 0 else 0
    stats["losses"] += 1 if pnl < 0 else 0
    stats["tp_hit"] += 1 if trade.get("outcome") == "tp_hit" else 0
    stats["sl_hit"] += 1 if trade.get("outcome") == "sl_hit" else 0
    stats["timeout"] += 1 if trade.get("outcome") == "timeout" else 0
    stats["worst_trade_pct"] = min(float(stats.get("worst_trade_pct", 0.0)), pnl)
    stats["best_trade_pct"] = max(float(stats.get("best_trade_pct", 0.0)), pnl)
    stats["max_drawdown_after_pct"] = max(
        float(stats.get("max_drawdown_after_pct", 0.0)),
        float(trade.get("drawdown_after_pct", 0.0)),
    )


def finalize_stats(label: str, stats: dict[str, Any]) -> dict[str, Any]:
    closed = max(int(stats["closed"]), 1)
    return {
        "label": label,
        "closed": int(stats["closed"]),
        "pnl_pct": round(float(stats["pnl_pct"]), 6),
        "avg_pnl_pct": round(float(stats["pnl_pct"]) / closed, 6),
        "avg_raw_return_pct": round(float(stats["raw_return_pct"]) / closed, 6),
        "win_rate": round(float(stats["wins"]) / closed, 6),
        "tp_rate": round(float(stats["tp_hit"]) / closed, 6),
        "sl_rate": round(float(stats["sl_hit"]) / closed, 6),
        "timeout_rate": round(float(stats["timeout"]) / closed, 6),
        "worst_trade_pct": round(float(stats["worst_trade_pct"]), 6),
        "best_trade_pct": round(float(stats["best_trade_pct"]), 6),
        "max_drawdown_after_pct": round(float(stats["max_drawdown_after_pct"]), 6),
    }


def aggregate(trades: list[dict[str, Any]], key_fn) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "closed": 0,
            "pnl_pct": 0.0,
            "raw_return_pct": 0.0,
            "wins": 0,
            "losses": 0,
            "tp_hit": 0,
            "sl_hit": 0,
            "timeout": 0,
            "worst_trade_pct": 0.0,
            "best_trade_pct": 0.0,
            "max_drawdown_after_pct": 0.0,
        }
    )
    for trade in trades:
        key = str(key_fn(trade))
        update_stats(groups[key], trade)
    return [finalize_stats(label, stats) for label, stats in groups.items()]


def top_rows(rows: list[dict[str, Any]], *, min_trades: int, reverse: bool, limit: int) -> list[dict[str, Any]]:
    filtered = [row for row in rows if int(row["closed"]) >= min_trades]
    return sorted(filtered, key=lambda row: (float(row["pnl_pct"]), int(row["closed"])), reverse=reverse)[:limit]


def round_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for row in iter_rounds(payload):
        rows.append(
            {
                "round_id": row.get("round_id"),
                "closed": row.get("closed_positions", 0),
                "return_pct": row.get("return_pct", 0.0),
                "max_drawdown_pct": row.get("max_drawdown_pct", 0.0),
                "test_period": row.get("test_period", {}),
            }
        )
    return rows


def render_table(rows: list[dict[str, Any]], columns: list[tuple[str, str]], *, pct_fields: set[str] | None = None) -> list[str]:
    pct_fields = pct_fields or set()
    lines = [
        "| " + " | ".join(title for title, _ in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        values = []
        for _, field in columns:
            value = row.get(field, "")
            if field in pct_fields:
                values.append(f"{float(value):.2f}%")
            elif isinstance(value, float):
                values.append(f"{value:.4f}")
            else:
                values.append(str(value))
        lines.append("| " + " | ".join(values) + " |")
    return lines


def build_report(payload: dict[str, Any], source: Path, *, min_trades: int, limit: int) -> dict[str, Any]:
    trades = flatten_trades(payload)
    combos = aggregate(trades, trade_key)
    states = aggregate(trades, lambda t: t.get("state_bucket"))
    horizons = aggregate(trades, lambda t: t.get("horizon"))
    directions = aggregate(trades, lambda t: t.get("direction"))
    horizon_directions = aggregate(trades, lambda t: f"{t.get('horizon')}|{t.get('direction')}")
    signal_combos = aggregate(trades, signal_combo)
    individual_signals: list[dict[str, Any]] = []
    signal_expanded = []
    for trade in trades:
        signals = trade.get("signals", []) or ["none"]
        for signal in signals:
            signal_expanded.append({**trade, "_signal": str(signal)})
    individual_signals = aggregate(signal_expanded, lambda t: t.get("_signal"))

    worst_trades = sorted(trades, key=trade_pnl_pct)[:limit]
    best_trades = sorted(trades, key=trade_pnl_pct, reverse=True)[:limit]
    rounds = round_rows(payload)
    return {
        "source": str(source),
        "summary": payload.get("summary", {}),
        "rounds": rounds,
        "trade_count": len(trades),
        "worst_combos": top_rows(combos, min_trades=min_trades, reverse=False, limit=limit),
        "best_combos": top_rows(combos, min_trades=min_trades, reverse=True, limit=limit),
        "by_state": sorted(states, key=lambda row: float(row["pnl_pct"])),
        "by_horizon": sorted(horizons, key=lambda row: float(row["pnl_pct"])),
        "by_direction": sorted(directions, key=lambda row: float(row["pnl_pct"])),
        "by_horizon_direction": sorted(horizon_directions, key=lambda row: float(row["pnl_pct"])),
        "worst_signal_combos": top_rows(signal_combos, min_trades=min_trades, reverse=False, limit=limit),
        "worst_individual_signals": top_rows(individual_signals, min_trades=min_trades, reverse=False, limit=limit),
        "best_individual_signals": top_rows(individual_signals, min_trades=min_trades, reverse=True, limit=limit),
        "worst_trades": [
            {
                "round_id": row.get("_round_id"),
                "opened_at": row.get("opened_at"),
                "combo": trade_key(row),
                "outcome": row.get("outcome"),
                "pnl_pct": round(trade_pnl_pct(row), 6),
                "signals": signal_combo(row),
            }
            for row in worst_trades
        ],
        "best_trades": [
            {
                "round_id": row.get("_round_id"),
                "opened_at": row.get("opened_at"),
                "combo": trade_key(row),
                "outcome": row.get("outcome"),
                "pnl_pct": round(trade_pnl_pct(row), 6),
                "signals": signal_combo(row),
            }
            for row in best_trades
        ],
    }


def render_markdown(report: dict[str, Any], *, min_trades: int) -> str:
    summary = report.get("summary", {})
    lines = [
        "# Darwin2 Regime Failure Report",
        "",
        f"- source: `{report['source']}`",
        f"- trades: {report['trade_count']}",
        f"- min_trades_for_rankings: {min_trades}",
    ]
    if summary:
        lines.extend(
            [
                f"- compounded_return_pct: {float(summary.get('compounded_return_pct', 0.0)):.2f}%",
                f"- worst_round_drawdown_pct: {float(summary.get('worst_round_drawdown_pct', 0.0)):.2f}%",
                f"- positive_rounds: {summary.get('positive_rounds')}/{summary.get('rounds')}",
            ]
        )

    stat_columns = [
        ("Label", "label"),
        ("Closed", "closed"),
        ("PnL", "pnl_pct"),
        ("Avg", "avg_pnl_pct"),
        ("Win", "win_rate"),
        ("TP", "tp_rate"),
        ("SL", "sl_rate"),
        ("Worst", "worst_trade_pct"),
        ("DD After", "max_drawdown_after_pct"),
    ]
    pct_fields = {"pnl_pct", "avg_pnl_pct", "win_rate", "tp_rate", "sl_rate", "worst_trade_pct", "max_drawdown_after_pct"}

    sections = [
        ("Rounds", report["rounds"], [("Round", "round_id"), ("Closed", "closed"), ("Return", "return_pct"), ("MaxDD", "max_drawdown_pct")], {"return_pct", "max_drawdown_pct"}),
        ("Worst State Horizon Direction Combos", report["worst_combos"], stat_columns, pct_fields),
        ("Best State Horizon Direction Combos", report["best_combos"], stat_columns, pct_fields),
        ("By State", report["by_state"], stat_columns, pct_fields),
        ("By Horizon Direction", report["by_horizon_direction"], stat_columns, pct_fields),
        ("By Horizon", report["by_horizon"], stat_columns, pct_fields),
        ("By Direction", report["by_direction"], stat_columns, pct_fields),
        ("Worst Signal Combos", report["worst_signal_combos"], stat_columns, pct_fields),
        ("Worst Individual Signals", report["worst_individual_signals"], stat_columns, pct_fields),
        ("Best Individual Signals", report["best_individual_signals"], stat_columns, pct_fields),
    ]
    for title, rows, columns, fields in sections:
        lines.extend(["", f"## {title}"])
        if rows:
            lines.extend(render_table(rows, columns, pct_fields=fields))
        else:
            lines.append("No rows.")

    trade_columns = [
        ("Round", "round_id"),
        ("Opened", "opened_at"),
        ("Combo", "combo"),
        ("Outcome", "outcome"),
        ("PnL", "pnl_pct"),
        ("Signals", "signals"),
    ]
    lines.extend(["", "## Worst Trades"])
    lines.extend(render_table(report["worst_trades"], trade_columns, pct_fields={"pnl_pct"}))
    lines.extend(["", "## Best Trades"])
    lines.extend(render_table(report["best_trades"], trade_columns, pct_fields={"pnl_pct"}))
    lines.extend(
        [
            "",
            "## Interpretation",
            "This report is diagnostic only. A bad bucket is not automatically a production filter; it must survive anchored out-of-sample validation before becoming strategy logic.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Diagnose where OOS portfolio losses come from")
    parser.add_argument(
        "--input",
        default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "anchored_regime_365_120_60_alloc75" / "anchored_regime_oos.json"),
    )
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "reports" / "730d" / "ETHUSDC" / "failure_analysis"))
    parser.add_argument("--min-trades", type=int, default=5)
    parser.add_argument("--limit", type=int, default=12)
    args = parser.parse_args()

    source = Path(args.input)
    payload = load_json(source)
    report = build_report(payload, source, min_trades=args.min_trades, limit=args.limit)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "regime_failure_report.json"
    md_path = out_dir / "regime_failure_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report, min_trades=args.min_trades), encoding="utf-8")
    print(json.dumps({"report_json": str(json_path), "report_md": str(md_path)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
