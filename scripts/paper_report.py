#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def pct(value: float | int | None) -> str:
    return f"{float(value or 0.0):.2f}%"


def money(value: float | int | None) -> str:
    return f"{float(value or 0.0):.4f}"


def trade_open_date(trade: dict[str, Any]) -> str:
    value = trade.get("opened_at")
    if value:
        return str(value)[:10]
    open_ms = trade.get("open_time_ms")
    if open_ms is None:
        return ""
    return datetime.fromtimestamp(int(open_ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def day_events(events: list[dict[str, Any]], date_text: str) -> list[dict[str, Any]]:
    return [row for row in events if str(row.get("ran_at", "")).startswith(date_text)]


def day_trades(trades: list[dict[str, Any]], date_text: str) -> list[dict[str, Any]]:
    return [row for row in trades if trade_open_date(row) == date_text or str(row.get("closed_at", "")).startswith(date_text)]


def current_unrealized_pct(position: dict[str, Any], latest_close: float | None) -> float | None:
    if latest_close is None:
        return None
    entry = float(position.get("entry_price", 0.0))
    if entry <= 0:
        return None
    if position.get("direction") == "short":
        return (entry - latest_close) / entry * 100.0
    return (latest_close - entry) / entry * 100.0


def latest_close_from_tick(tick: dict[str, Any]) -> float | None:
    latest = tick.get("latest_bar") or {}
    close = latest.get("close")
    if close is not None:
        return float(close)
    return None


def latest_close_from_cache(path: Path) -> float | None:
    if not path.exists():
        return None
    last = None
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                last = json.loads(line)
    if last is None:
        return None
    return float(last.get("close", 0.0))


def fmt_time(value: str | None) -> str:
    if not value:
        return "-"
    parsed = parse_time(value)
    if parsed is not None:
        return parsed.strftime("%Y-%m-%d %H:%M UTC")
    text = str(value).replace("T", " ").replace("+00:00", " UTC")
    return text[:16] + " UTC" if len(text) >= 16 else text


def fmt_time_ms(value: int | float | None) -> str:
    if value is None:
        return "-"
    return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def direction_cn(value: str | None) -> str:
    if value == "long":
        return "做多"
    if value == "short":
        return "做空"
    return str(value or "-")


def outcome_cn(value: str | None) -> str:
    mapping = {"tp_hit": "止盈", "sl_hit": "止损", "timeout": "到期"}
    return mapping.get(str(value), str(value or "-"))


def tp_price(position: dict[str, Any]) -> float:
    entry = float(position.get("entry_price", 0.0))
    pct_value = float(position.get("take_profit_pct", 0.0))
    if position.get("direction") == "short":
        return entry * (1.0 - pct_value)
    return entry * (1.0 + pct_value)


def sl_price(position: dict[str, Any]) -> float:
    entry = float(position.get("entry_price", 0.0))
    pct_value = float(position.get("stop_loss_pct", 0.0))
    if position.get("direction") == "short":
        return entry * (1.0 + pct_value)
    return entry * (1.0 - pct_value)


def expiry_time_ms(position: dict[str, Any]) -> int:
    return int(position.get("open_time_ms", 0)) + int(position.get("max_minutes", 0)) * 60_000


def trade_exit_time_ms(trade: dict[str, Any]) -> int | None:
    outcome = trade.get("outcome", {})
    elapsed = outcome.get("elapsed_minutes")
    if elapsed is None:
        return None
    return int(trade.get("open_time_ms", 0)) + int(elapsed) * 60_000


def build_metrics(state: dict[str, Any], events: list[dict[str, Any]], tick: dict[str, Any], date_text: str, latest_close: float | None) -> dict[str, Any]:
    closed = list(state.get("closed_trades", []))
    open_positions = list(state.get("open_positions", []))
    today_events = day_events(events, date_text)
    today_trades = day_trades(closed + open_positions, date_text)
    today_closed = [row for row in closed if str(row.get("closed_at", "")).startswith(date_text)]
    wins = [row for row in closed if float(row.get("pnl_pct", 0.0)) > 0]
    losses = [row for row in closed if float(row.get("pnl_pct", 0.0)) < 0]
    today_pnl = sum(float(row.get("pnl_pct", 0.0)) for row in today_closed)
    total_pnl = (float(state.get("equity", 1.0)) - 1.0) * 100.0
    reason_counts = Counter(str(row.get("check", {}).get("reason", "")) for row in today_events)
    actionable = sum(1 for row in today_events if row.get("check", {}).get("actionable"))
    latest_tick_time = tick.get("latest_bar_close_time")
    stale_minutes = None
    parsed_latest = parse_time(latest_tick_time)
    if parsed_latest is not None:
        stale_minutes = (datetime.now(timezone.utc) - parsed_latest).total_seconds() / 60.0
    return {
        "date": date_text,
        "symbol": state.get("symbol"),
        "profile": state.get("profile_name") or tick.get("profile"),
        "equity": float(state.get("equity", 1.0)),
        "peak_equity": float(state.get("peak_equity", 1.0)),
        "total_pnl_pct": total_pnl,
        "today_pnl_pct": today_pnl,
        "max_drawdown_pct": float(state.get("max_drawdown_pct", 0.0)),
        "open_positions": len(open_positions),
        "closed_trades": len(closed),
        "today_trades": len(today_trades),
        "today_closed_trades": len(today_closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": len(wins) / len(closed) * 100.0 if closed else 0.0,
        "latest_tick_time": latest_tick_time,
        "latest_close": latest_close,
        "stale_minutes": stale_minutes,
        "today_ticks": len(today_events),
        "today_actionable": actionable,
        "reason_counts": dict(reason_counts),
        "latest_reason": tick.get("check", {}).get("reason"),
        "latest_state_bucket": tick.get("check", {}).get("state_bucket"),
        "latest_signals": tick.get("check", {}).get("signals", []),
    }


def trade_rows_md(trades: list[dict[str, Any]], latest_close: float | None) -> list[str]:
    lines = [
        "| 状态 | 开仓时间 | 方向 | 入场价 | 当前/平仓收益 | 状态桶 | 信号 |",
        "| --- | --- | --- | ---: | ---: | --- | --- |",
    ]
    if not trades:
        lines.append("| - | - | - | - | - | - | - |")
        return lines
    for row in trades:
        status = str(row.get("status", "closed"))
        pnl = row.get("pnl_pct")
        if pnl is None and status == "open":
            pnl = current_unrealized_pct(row, latest_close)
        signals = ", ".join(str(item) for item in row.get("signals", []))
        lines.append(
            f"| {status} | {fmt_time(row.get('opened_at'))} | {direction_cn(row.get('direction'))} | "
            f"{float(row.get('entry_price', 0.0)):.2f} | {pct(pnl)} | {row.get('state_bucket', '')} | {signals} |"
        )
    return lines


def render_markdown(metrics: dict[str, Any], state: dict[str, Any], events: list[dict[str, Any]], tick: dict[str, Any]) -> str:
    closed = list(state.get("closed_trades", []))
    open_positions = list(state.get("open_positions", []))
    latest_close = metrics.get("latest_close")
    lines = [
        "# ETHUSDC 高收益模拟盘日报",
        "",
        f"- 日期: {metrics['date']} UTC",
        f"- 策略: `{metrics['profile']}`",
        f"- 最新K线收盘: {fmt_time(metrics.get('latest_tick_time'))}",
        f"- 最新价格: {metrics.get('latest_close')}",
        "",
        "## 概览",
        "",
        "| 指标 | 数值 |",
        "| --- | ---: |",
        f"| 虚拟权益 | {money(metrics['equity'])} |",
        f"| 总收益 | {pct(metrics['total_pnl_pct'])} |",
        f"| 今日已平收益 | {pct(metrics['today_pnl_pct'])} |",
        f"| 最大回撤 | {pct(metrics['max_drawdown_pct'])} |",
        f"| 当前持仓 | {metrics['open_positions']} |",
        f"| 已平仓 | {metrics['closed_trades']} |",
        f"| 胜率 | {pct(metrics['win_rate'])} |",
        f"| 今日tick | {metrics['today_ticks']} |",
        f"| 今日可执行信号 | {metrics['today_actionable']} |",
        "",
        "## 最新信号",
        "",
        f"- state_bucket: `{metrics.get('latest_state_bucket')}`",
        f"- 未开仓原因: `{metrics.get('latest_reason')}`",
        f"- signals: {', '.join(metrics.get('latest_signals') or []) or '-'}",
        "",
        "## 今日过滤原因统计",
        "",
        "| 原因 | 次数 |",
        "| --- | ---: |",
    ]
    for reason, count in sorted(metrics.get("reason_counts", {}).items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| {reason or '-'} | {count} |")
    lines.extend(["", "## 当前持仓", ""])
    lines.extend(open_positions_md(open_positions, latest_close))
    lines.extend(["", "## 全部已平仓", ""])
    lines.extend(closed_trades_md(closed))
    return "\n".join(lines) + "\n"


def open_positions_md(open_positions: list[dict[str, Any]], latest_close: float | None) -> list[str]:
    lines = [
        "| 开仓时间 | 方向 | 入场价 | 最新价 | 浮动收益 | 止盈价 | 止损价 | 到期时间 | 分数 | 状态桶 | 信号 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- |",
    ]
    if not open_positions:
        lines.append("| - | - | - | - | - | - | - | - | - | - | - |")
        return lines
    for pos in open_positions:
        signals = ", ".join(str(item) for item in pos.get("signals", []))
        lines.append(
            f"| {fmt_time(pos.get('opened_at'))} | {direction_cn(pos.get('direction'))} | "
            f"{float(pos.get('entry_price', 0.0)):.2f} | {float(latest_close or 0.0):.2f} | "
            f"{pct(current_unrealized_pct(pos, latest_close))} | {tp_price(pos):.2f} | {sl_price(pos):.2f} | "
            f"{fmt_time_ms(expiry_time_ms(pos))} | {float(pos.get('abs_score', 0.0)):.3f} | "
            f"{pos.get('state_bucket', '')} | {signals} |"
        )
    return lines


def closed_trades_md(closed: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 开仓时间 | 平仓记录时间 | 事件时间 | 方向 | 入场价 | 出场价 | 结果 | 收益 | MFE | MAE | 分数 | 状态桶 | 信号 |",
        "| --- | --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | --- | --- |",
    ]
    if not closed:
        lines.append("| - | - | - | - | - | - | - | - | - | - | - | - | - |")
        return lines
    for trade in closed:
        outcome = trade.get("outcome", {})
        signals = ", ".join(str(item) for item in trade.get("signals", []))
        lines.append(
            f"| {fmt_time(trade.get('opened_at'))} | {fmt_time(trade.get('closed_at'))} | {fmt_time_ms(trade_exit_time_ms(trade))} | "
            f"{direction_cn(trade.get('direction'))} | {float(trade.get('entry_price', 0.0)):.2f} | "
            f"{float(outcome.get('exit_price', 0.0)):.2f} | {outcome_cn(outcome.get('outcome'))} | "
            f"{pct(trade.get('pnl_pct'))} | {pct(float(outcome.get('mfe_pct', 0.0)) * 100.0)} | "
            f"{pct(float(outcome.get('mae_pct', 0.0)) * 100.0)} | {float(trade.get('abs_score', 0.0)):.3f} | "
            f"{trade.get('state_bucket', '')} | {signals} |"
        )
    return lines


def chart_points(state: dict[str, Any]) -> list[dict[str, Any]]:
    points = [{"label": "start", "equity": 1.0}]
    for idx, trade in enumerate(state.get("closed_trades", []), start=1):
        points.append({"label": str(idx), "equity": float(trade.get("equity_after", 1.0))})
    return points


def chart_window_bars(bars: list[dict[str, Any]], state: dict[str, Any], *, max_bars: int = 180) -> list[dict[str, Any]]:
    if not bars:
        return []
    times = []
    for trade in state.get("closed_trades", []):
        if trade.get("open_time_ms"):
            times.append(int(trade["open_time_ms"]))
        exit_ms = trade_exit_time_ms(trade)
        if exit_ms is not None:
            times.append(exit_ms)
    for pos in state.get("open_positions", []):
        if pos.get("open_time_ms"):
            times.append(int(pos["open_time_ms"]))
    if not times:
        return bars[-max_bars:]
    start = min(times) - 12 * 60 * 60_000
    end = max(max(times) + 12 * 60 * 60_000, int(bars[-1]["close_time"]))
    selected = [row for row in bars if start <= int(row["open_time"]) <= end]
    if len(selected) > max_bars:
        return selected[-max_bars:]
    return selected


def nearest_bar_index(bars: list[dict[str, Any]], time_ms: int | None) -> int | None:
    if time_ms is None or not bars:
        return None
    best_idx = min(range(len(bars)), key=lambda idx: abs(int(bars[idx]["open_time"]) - int(time_ms)))
    return best_idx


def build_trade_markers(bars: list[dict[str, Any]], state: dict[str, Any]) -> list[dict[str, Any]]:
    markers = []
    for idx, trade in enumerate(state.get("closed_trades", []), start=1):
        open_idx = nearest_bar_index(bars, int(trade.get("open_time_ms", 0)))
        if open_idx is not None:
            markers.append(
                {
                    "index": open_idx,
                    "price": float(trade.get("entry_price", 0.0)),
                    "label": f"开{idx}",
                    "kind": "open",
                    "direction": trade.get("direction"),
                }
            )
        exit_ms = trade_exit_time_ms(trade)
        close_idx = nearest_bar_index(bars, exit_ms)
        outcome = trade.get("outcome", {})
        if close_idx is not None:
            markers.append(
                {
                    "index": close_idx,
                    "price": float(outcome.get("exit_price", trade.get("entry_price", 0.0))),
                    "label": outcome_cn(outcome.get("outcome")),
                    "kind": "close",
                    "direction": trade.get("direction"),
                }
            )
    for idx, pos in enumerate(state.get("open_positions", []), start=1):
        open_idx = nearest_bar_index(bars, int(pos.get("open_time_ms", 0)))
        if open_idx is not None:
            markers.append(
                {
                    "index": open_idx,
                    "price": float(pos.get("entry_price", 0.0)),
                    "label": f"持{idx}",
                    "kind": "open_active",
                    "direction": pos.get("direction"),
                }
            )
    return markers


def render_kline_svg(bars: list[dict[str, Any]], state: dict[str, Any]) -> str:
    selected = chart_window_bars(bars, state)
    if not selected:
        return '<div class="empty">暂无K线数据</div>'
    width = 1180
    height = 460
    left = 64
    right = 24
    top = 24
    bottom = 54
    plot_w = width - left - right
    plot_h = height - top - bottom
    prices = []
    for row in selected:
        prices.extend([float(row["high"]), float(row["low"])])
    for marker in build_trade_markers(selected, state):
        prices.append(float(marker["price"]))
    min_price = min(prices)
    max_price = max(prices)
    span = max(max_price - min_price, 1.0)
    min_price -= span * 0.08
    max_price += span * 0.08
    span = max_price - min_price

    def x_of(index: int) -> float:
        if len(selected) <= 1:
            return left + plot_w / 2
        return left + index / (len(selected) - 1) * plot_w

    def y_of(price: float) -> float:
        return top + (max_price - price) / span * plot_h

    step = plot_w / max(len(selected), 1)
    body_w = max(3.0, min(9.0, step * 0.58))
    lines = [
        f'<svg class="kline" viewBox="0 0 {width} {height}" role="img" aria-label="ETHUSDC 15分钟K线与模拟开平仓标记">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f'<rect x="{left}" y="{top}" width="{plot_w}" height="{plot_h}" fill="#fbfdff" stroke="#d9e2ec"/>',
    ]
    for i in range(5):
        price = min_price + span * i / 4
        y = y_of(price)
        lines.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width-right}" y2="{y:.1f}" stroke="#edf2f7"/>')
        lines.append(f'<text x="{left-10}" y="{y+4:.1f}" text-anchor="end" class="axis">{price:.2f}</text>')
    for idx, row in enumerate(selected):
        x = x_of(idx)
        open_p = float(row["open"])
        close_p = float(row["close"])
        high_p = float(row["high"])
        low_p = float(row["low"])
        color = "#15803d" if close_p >= open_p else "#b91c1c"
        y_high = y_of(high_p)
        y_low = y_of(low_p)
        y_open = y_of(open_p)
        y_close = y_of(close_p)
        body_top = min(y_open, y_close)
        body_h = max(abs(y_open - y_close), 1.8)
        lines.append(f'<line x1="{x:.1f}" y1="{y_high:.1f}" x2="{x:.1f}" y2="{y_low:.1f}" stroke="{color}" stroke-width="1.3"/>')
        lines.append(f'<rect x="{x-body_w/2:.1f}" y="{body_top:.1f}" width="{body_w:.1f}" height="{body_h:.1f}" fill="{color}" opacity="0.82"/>')
    for marker in build_trade_markers(selected, state):
        x = x_of(int(marker["index"]))
        y = y_of(float(marker["price"]))
        if marker["kind"] == "close":
            fill = "#7c2d12"
            lines.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{fill}" stroke="#fff" stroke-width="2"/>')
        else:
            fill = "#2563eb" if marker.get("direction") == "long" else "#9333ea"
            points = f"{x:.1f},{y-11:.1f} {x-8:.1f},{y+6:.1f} {x+8:.1f},{y+6:.1f}"
            lines.append(f'<polygon points="{points}" fill="{fill}" stroke="#fff" stroke-width="2"/>')
        lines.append(f'<text x="{x+10:.1f}" y="{y-10:.1f}" class="marker">{escape(str(marker["label"]))}</text>')
    if selected:
        first = fmt_time_ms(int(selected[0]["open_time"]))
        last = fmt_time_ms(int(selected[-1]["close_time"]))
        lines.append(f'<text x="{left}" y="{height-18}" class="axis">{escape(first)}</text>')
        lines.append(f'<text x="{width-right}" y="{height-18}" text-anchor="end" class="axis">{escape(last)}</text>')
    lines.append("</svg>")
    return "\n".join(lines)


def open_rows_html(open_positions: list[dict[str, Any]], latest_close: float | None) -> str:
    rows = []
    for pos in open_positions:
        signals = ", ".join(str(item) for item in pos.get("signals", []))
        rows.append(
            "<tr>"
            f"<td>{escape(str(pos.get('id', '')))}</td>"
            f"<td>{escape(fmt_time(pos.get('opened_at')))}</td>"
            f"<td>{direction_cn(pos.get('direction'))}</td>"
            f"<td>{float(pos.get('entry_price', 0.0)):.2f}</td>"
            f"<td>{float(latest_close or 0.0):.2f}</td>"
            f"<td>{pct(current_unrealized_pct(pos, latest_close))}</td>"
            f"<td>{tp_price(pos):.2f}</td>"
            f"<td>{sl_price(pos):.2f}</td>"
            f"<td>{escape(fmt_time_ms(expiry_time_ms(pos)))}</td>"
            f"<td>{float(pos.get('abs_score', 0.0)):.3f}</td>"
            f"<td>{escape(str(pos.get('state_bucket', '')))}</td>"
            f"<td>{escape(signals)}</td>"
            "</tr>"
        )
    return "".join(rows) or '<tr><td colspan="12">当前无持仓</td></tr>'


def closed_rows_html(closed: list[dict[str, Any]]) -> str:
    rows = []
    for trade in closed:
        outcome = trade.get("outcome", {})
        signals = ", ".join(str(item) for item in trade.get("signals", []))
        rows.append(
            "<tr>"
            f"<td>{escape(str(trade.get('id', '')))}</td>"
            f"<td>{escape(fmt_time(trade.get('opened_at')))}</td>"
            f"<td>{escape(fmt_time_ms(trade_exit_time_ms(trade)))}</td>"
            f"<td>{direction_cn(trade.get('direction'))}</td>"
            f"<td>{float(trade.get('entry_price', 0.0)):.2f}</td>"
            f"<td>{float(outcome.get('exit_price', 0.0)):.2f}</td>"
            f"<td>{outcome_cn(outcome.get('outcome'))}</td>"
            f"<td>{pct(trade.get('pnl_pct'))}</td>"
            f"<td>{pct(float(outcome.get('mfe_pct', 0.0)) * 100.0)}</td>"
            f"<td>{pct(float(outcome.get('mae_pct', 0.0)) * 100.0)}</td>"
            f"<td>{float(trade.get('abs_score', 0.0)):.3f}</td>"
            f"<td>{escape(str(trade.get('state_bucket', '')))}</td>"
            f"<td>{escape(signals)}</td>"
            "</tr>"
        )
    return "".join(rows) or '<tr><td colspan="13">暂无已平仓记录</td></tr>'


def render_html(metrics: dict[str, Any], state: dict[str, Any], bars: list[dict[str, Any]]) -> str:
    points = chart_points(state)
    if len(points) == 1:
        polyline = "60,170 740,170"
    else:
        min_eq = min(p["equity"] for p in points)
        max_eq = max(p["equity"] for p in points)
        span = max(max_eq - min_eq, 0.01)
        coords = []
        for idx, point in enumerate(points):
            x = 60 + idx / max(len(points) - 1, 1) * 680
            y = 210 - (point["equity"] - min_eq) / span * 130
            coords.append(f"{x:.1f},{y:.1f}")
        polyline = " ".join(coords)
    open_rows = []
    latest_close = metrics.get("latest_close")
    reason_rows = []
    for reason, count in sorted(metrics.get("reason_counts", {}).items(), key=lambda item: (-item[1], item[0])):
        reason_rows.append(f"<tr><td>{escape(reason or '-')}</td><td>{count}</td></tr>")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>ETHUSDC 高收益模拟盘看板</title>
  <style>
    body {{ font-family: "Microsoft YaHei", Arial, sans-serif; margin: 0; color: #1f2933; background: #f6f8fa; }}
    header {{ background: #18324a; color: white; padding: 22px 32px; }}
    main {{ padding: 24px 32px; }}
    .grid {{ display: grid; grid-template-columns: repeat(4, minmax(160px, 1fr)); gap: 14px; }}
    .card {{ background: white; border: 1px solid #d9e2ec; border-radius: 8px; padding: 16px; }}
    .value {{ font-size: 26px; font-weight: 700; margin-top: 8px; }}
    .muted {{ color: #627d98; font-size: 13px; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
    th, td {{ border-bottom: 1px solid #e6edf3; padding: 8px; text-align: left; font-size: 14px; }}
    th {{ color: #52606d; }}
    section {{ margin-top: 20px; }}
    .chart {{ width: 100%; height: 260px; }}
    .kline {{ width: 100%; height: 520px; }}
    .axis {{ font-size: 13px; fill: #52606d; }}
    .marker {{ font-size: 13px; fill: #102a43; font-weight: 700; }}
    .table-wrap {{ overflow-x: auto; }}
    .empty {{ padding: 24px; color: #627d98; }}
  </style>
</head>
<body>
  <header>
    <h1>ETHUSDC 高收益模拟盘看板</h1>
    <div>{escape(str(metrics.get('profile')))} | 最新K线 {escape(fmt_time(metrics.get('latest_tick_time')))}</div>
  </header>
  <main>
    <div class="grid">
      <div class="card"><div class="muted">虚拟权益</div><div class="value">{money(metrics['equity'])}</div></div>
      <div class="card"><div class="muted">总收益</div><div class="value">{pct(metrics['total_pnl_pct'])}</div></div>
      <div class="card"><div class="muted">最大回撤</div><div class="value">{pct(metrics['max_drawdown_pct'])}</div></div>
      <div class="card"><div class="muted">当前持仓</div><div class="value">{metrics['open_positions']}</div></div>
    </div>
    <section class="card">
      <h2>15分钟K线与开平仓标记</h2>
      {render_kline_svg(bars, state)}
    </section>
    <section class="card">
      <h2>净值曲线</h2>
      <svg class="chart" viewBox="0 0 800 260">
        <rect x="45" y="35" width="710" height="190" fill="#fff" stroke="#d9e2ec"/>
        <line x1="45" y1="170" x2="755" y2="170" stroke="#bcccdc" stroke-dasharray="5 5"/>
        <polyline points="{polyline}" fill="none" stroke="#1266a8" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"/>
      </svg>
    </section>
    <section class="card">
      <h2>完整当前持仓</h2>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>开仓时间</th><th>方向</th><th>入场价</th><th>最新价</th><th>浮动收益</th><th>止盈价</th><th>止损价</th><th>到期时间</th><th>分数</th><th>状态桶</th><th>信号</th></tr></thead><tbody>
      {open_rows_html(list(state.get('open_positions', [])), latest_close)}
      </tbody></table>
      </div>
    </section>
    <section class="card">
      <h2>完整已平仓记录</h2>
      <div class="table-wrap"><table><thead><tr><th>ID</th><th>开仓时间</th><th>事件时间</th><th>方向</th><th>入场价</th><th>出场价</th><th>结果</th><th>收益</th><th>MFE</th><th>MAE</th><th>分数</th><th>状态桶</th><th>信号</th></tr></thead><tbody>
      {closed_rows_html(list(state.get('closed_trades', [])))}
      </tbody></table>
      </div>
    </section>
    <section class="card">
      <h2>今日信号过滤原因</h2>
      <table><thead><tr><th>原因</th><th>次数</th></tr></thead><tbody>
      {''.join(reason_rows) or '<tr><td colspan="2">今天暂无事件</td></tr>'}
      </tbody></table>
    </section>
  </main>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Darwin2 paper-trading daily report and dashboard")
    parser.add_argument("--paper-dir", default=str(ROOT / "data" / "paper" / "ETHUSDC_high_return"))
    parser.add_argument("--bars-file", default=str(ROOT / "data" / "cache" / "ETHUSDC" / "15m.jsonl"))
    parser.add_argument("--date", default=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    args = parser.parse_args()

    paper_dir = Path(args.paper_dir)
    state = load_json(paper_dir / "paper_state.json")
    tick = load_json(paper_dir / "latest_paper_tick.json")
    events = load_jsonl(paper_dir / "paper_events.jsonl")
    bars = load_jsonl(Path(args.bars_file))
    latest_close = latest_close_from_tick(tick)
    if latest_close is None:
        latest_close = latest_close_from_cache(Path(args.bars_file))
    metrics = build_metrics(state, events, tick, args.date, latest_close)

    paper_dir.mkdir(parents=True, exist_ok=True)
    md_path = paper_dir / f"daily_report_{args.date}.md"
    html_path = paper_dir / "dashboard.html"
    snapshot_path = paper_dir / f"dashboard_{args.date}.html"
    json_path = paper_dir / f"daily_report_{args.date}.json"
    md_path.write_text(render_markdown(metrics, state, events, tick), encoding="utf-8")
    html = render_html(metrics, state, bars)
    html_path.write_text(html, encoding="utf-8")
    snapshot_path.write_text(html, encoding="utf-8")
    json_path.write_text(json.dumps({"metrics": metrics}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"daily_report": str(md_path), "dashboard": str(html_path), "metrics": metrics}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
