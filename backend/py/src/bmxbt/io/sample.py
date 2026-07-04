from __future__ import annotations

from datetime import date, datetime, timezone
import random
from typing import List

import polars as pl


def _day_start_ms(day: date) -> int:
    dt = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def sample_trades(day: date, rows: int = 1440) -> pl.DataFrame:
    base = _day_start_ms(day)
    rng = random.Random(int(base))
    ts: List[int] = []
    price: List[float] = []
    qty: List[float] = []
    side: List[int] = []
    px = 30_000.0 + rng.random() * 200.0
    step_ms = max(1, 86_400_000 // max(rows, 1))
    for i in range(rows):
        px += rng.uniform(-2, 2)
        ts.append(base + i * step_ms)
        price.append(round(px, 2))
        qty.append(round(rng.uniform(0.01, 0.5), 4))
        side.append(1 if rng.random() > 0.5 else -1)
    return pl.DataFrame(
        {"ts": ts, "price": price, "qty": qty, "side": side}
    ).sort("ts")


def sample_book_depth(
    day: date, depth_levels: int, rows: int = 1440
) -> pl.DataFrame:
    base = _day_start_ms(day)
    rng = random.Random(int(base) + 7)
    ts: List[int] = []
    columns = {f"bid_px_{i}": [] for i in range(1, depth_levels + 1)}
    columns.update({f"bid_qty_{i}": [] for i in range(1, depth_levels + 1)})
    columns.update({f"ask_px_{i}": [] for i in range(1, depth_levels + 1)})
    columns.update({f"ask_qty_{i}": [] for i in range(1, depth_levels + 1)})
    mid = 30_000.0 + rng.random() * 200.0
    step_ms = max(1, 86_400_000 // max(rows, 1))
    for i in range(rows):
        mid += rng.uniform(-1.5, 1.5)
        ts.append(base + i * step_ms)
        for level in range(1, depth_levels + 1):
            spread = 0.5 + level * 0.1
            bid_px = mid - spread
            ask_px = mid + spread
            columns[f"bid_px_{level}"].append(round(bid_px, 2))
            columns[f"ask_px_{level}"].append(round(ask_px, 2))
            columns[f"bid_qty_{level}"].append(round(rng.uniform(0.5, 3.0), 4))
            columns[f"ask_qty_{level}"].append(round(rng.uniform(0.5, 3.0), 4))
    data = {"ts": ts}
    data.update(columns)
    return pl.DataFrame(data).sort("ts")



def sample_index_price_klines(day: date, rows: int = 1440, interval: str = "1m") -> pl.DataFrame:
    base = _day_start_ms(day)
    rng = random.Random(int(base) + 13)
    ts: List[int] = []
    opens: List[float] = []
    highs: List[float] = []
    lows: List[float] = []
    closes: List[float] = []
    volumes: List[float] = []
    px = 30_000.0 + rng.random() * 200.0
    step_ms = max(1, 86_400_000 // max(rows, 1))
    for i in range(rows):
        drift = rng.uniform(-2, 2)
        open_px = px + drift
        high_px = open_px + rng.uniform(0.0, 5.0)
        low_px = open_px - rng.uniform(0.0, 5.0)
        close_px = low_px + rng.random() * (high_px - low_px)
        ts.append(base + i * step_ms)
        opens.append(round(open_px, 2))
        highs.append(round(high_px, 2))
        lows.append(round(low_px, 2))
        closes.append(round(close_px, 2))
        volumes.append(round(rng.uniform(1.0, 25.0), 4))
        px = close_px
    return pl.DataFrame(
        {
            "ts": ts,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
            "interval": [interval] * len(ts),
        }
    ).sort("ts")


def sample_funding_rate(day: date) -> pl.DataFrame:
    """Three funding settlements per day (00:00 / 08:00 / 16:00 UTC), matching the
    Binance UM 8h funding cadence. Rates are small and may be negative."""
    base = _day_start_ms(day)
    rng = random.Random(int(base) + 21)
    eight_h_ms = 8 * 3_600_000
    ts = [base + i * eight_h_ms for i in range(3)]
    rate = [round(rng.uniform(-0.0002, 0.0002), 8) for _ in range(3)]
    return pl.DataFrame({"ts": ts, "rate": rate}).sort("ts")



def sample_open_interest(day: date, rows: int = 24) -> pl.DataFrame:
    """Hourly open-interest series (notional + USD value) for the day."""
    base = _day_start_ms(day)
    rng = random.Random(int(base) + 33)
    step_ms = max(1, 86_400_000 // max(rows, 1))
    ts: List[int] = []
    oi: List[float] = []
    oi_value: List[float] = []
    for i in range(rows):
        contracts = round(rng.uniform(10_000.0, 50_000.0), 2)
        ts.append(base + i * step_ms)
        oi.append(contracts)
        oi_value.append(round(contracts * (30_000.0 + rng.uniform(-200.0, 200.0)), 2))
    return pl.DataFrame(
        {"ts": ts, "open_interest": oi, "open_interest_value": oi_value}
    ).sort("ts")



def sample_liquidation_snapshot(day: date, rows: int = 12) -> pl.DataFrame:
    """A handful of liquidation prints across the day (ts, side, price, qty)."""
    base = _day_start_ms(day)
    rng = random.Random(int(base) + 41)
    step_ms = max(1, 86_400_000 // max(rows, 1))
    ts: List[int] = []
    side: List[int] = []
    price: List[float] = []
    qty: List[float] = []
    mid = 30_000.0 + rng.random() * 200.0
    for i in range(rows):
        mid += rng.uniform(-5.0, 5.0)
        ts.append(base + i * step_ms)
        side.append(1 if rng.random() > 0.5 else -1)
        price.append(round(mid, 2))
        qty.append(round(rng.uniform(0.05, 5.0), 4))
    return pl.DataFrame({"ts": ts, "side": side, "price": price, "qty": qty}).sort("ts")
