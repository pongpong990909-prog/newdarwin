from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen


BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
INTERVAL_MS = {
    "1m": 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000,
    "1d": 24 * 60 * 60_000,
}


def fetch_klines(symbol: str, interval: str, days: int, *, pause_seconds: float = 0.15) -> list[dict[str, Any]]:
    if interval not in INTERVAL_MS:
        raise ValueError(f"unsupported interval: {interval}")

    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp() * 1000)
    current = start_ms
    rows: list[dict[str, Any]] = []
    seen_open_times: set[int] = set()

    while current < end_ms:
        params = {
            "symbol": symbol.upper(),
            "interval": interval,
            "startTime": current,
            "endTime": end_ms,
            "limit": 1000,
        }
        url = f"{BINANCE_KLINES_URL}?{urlencode(params)}"
        with urlopen(url, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not payload:
            break
        for row in payload:
            open_time = int(row[0])
            if open_time in seen_open_times:
                continue
            seen_open_times.add(open_time)
            rows.append(
                {
                    "open_time": open_time,
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "close_time": int(row[6]),
                }
            )
        next_time = int(payload[-1][0]) + INTERVAL_MS[interval]
        if next_time <= current:
            break
        current = next_time
        if len(payload) < 1000:
            break
        time.sleep(pause_seconds)

    return sorted(rows, key=lambda row: int(row["open_time"]))

