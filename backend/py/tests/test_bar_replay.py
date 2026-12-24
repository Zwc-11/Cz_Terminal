"""Bar replay, single prices and yearly ratios: nothing from the future, nothing that was not traded.

Found by a second, separate repair of December 2026. Each test fails on the code before it.
"""

from __future__ import annotations

import numpy as np
import polars as pl
import pytest

from bmxbt.backtest.engine import Order, run_event_backtest
from bmxbt.backtest.metrics import daily_returns_of
from bmxbt.backtest.strategies import run_ma_crossover
from bmxbt.engine.optimization import iter_grid_rows
from bmxbt.engine.replay.engine import MarketReplayEngine, load_python_strategy
from bmxbt.engine.replay.models import ReplayConfig, SnapshotEvent, TradeEvent
from bmxbt.http.backtest_utils import build_orders, fill_price_at, fills_from_price
from bmxbt.http.replay_bar import run_bar_strategy
from bmxbt.research.future_blind import FutureUsed

MINUTE = 60_000


def bars(rows: int = 400, seed: int = 4) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, rows)))
    opened = np.r_[100.0, close[:-1]] * (1 + rng.normal(0, 0.001, rows))
    return pl.DataFrame(
        {
            "bar_ts": np.arange(rows) * MINUTE,
            "open": opened,
            "high": np.maximum(opened, close) * 1.002,
            "low": np.minimum(opened, close) * 0.998,
            "close": close,
            "volume": np.ones(rows),
        }
    )


def book(frame: pl.DataFrame) -> pl.DataFrame:
    mid = frame.get_column("open").to_numpy()
    size = np.full(len(mid), 100.0)
    return pl.DataFrame(
        {
            "ts": frame.get_column("bar_ts"),
            "bid_px_1": mid * 0.9999,
            "bid_qty_1": size,
            "ask_px_1": mid * 1.0001,
            "ask_qty_1": size,
        }
    )


def test_event_strategy_may_use_its_own_event_but_not_the_next() -> None:
    frame = bars().select(pl.col("bar_ts").alias("ts"), pl.col("close").alias("price"))

    def follow(reach: int):
        def strategy(events: pl.DataFrame, qty: float) -> list[Order]:
            ts, price = events.get_column("ts").to_numpy(), events.get_column("price").to_numpy()
            last = len(ts) - reach
            return [
                Order(int(ts[i]), 1 if price[i + reach] > price[i - 1] else -1, qty)
                for i in range(1, last)
            ]

        return strategy

    run_event_backtest(frame, book(bars()), 1, 0.0, 1.0, follow(0), use_rust=False)
    with pytest.raises(FutureUsed):
        run_event_backtest(frame, book(bars()), 1, 0.0, 1.0, follow(1), use_rust=False)


def test_grid_and_single_run_agree() -> None:
    frame = bars().rename({"bar_ts": "ts"})
    row = next(
        iter(
            iter_grid_rows(
                ["fast_period", "slow_period", "allow_short"],
                [[5], [20], [True]],
                frame.get_column("ts").to_list(),
                frame.get_column("open").to_list(),
                frame.get_column("close").to_list(),
                None,
                "full",
                0.0,
                max_workers=1,
            )
        )
    )
    trades = run_ma_crossover(frame, 5, 20, allow_short=True).trades
    assert row["total_return"] == pytest.approx(sum(t["pnl"] for t in trades) / 1000.0, abs=1e-3)


def test_daily_returns_do_not_depend_on_the_bar_length() -> None:
    day = 86_400_000
    ts = [0, day // 2, day - 1, day, 2 * day - 1]
    assert daily_returns_of(ts, [100, 90, 110, 100, 121]) == pytest.approx([0.1, 0.1])


def test_next_open_gets_the_open_and_same_close_the_close() -> None:
    frame = bars(5)
    opened, close = frame.get_column("open").to_list(), frame.get_column("close").to_list()
    assert fill_price_at(frame, MINUTE, MINUTE) == opened[1]
    assert fill_price_at(frame, 2 * MINUTE - 1, MINUTE) == close[1]
    assert fill_price_at(frame, MINUTE + 5, MINUTE) == opened[2]
    assert fill_price_at(frame, 9 * MINUTE, MINUTE) == 0.0
    fills = fills_from_price(
        build_orders(frame, 1.0, MINUTE, "next_open"), frame, 0.0, "none", 0.0, MINUTE
    )
    assert [fill.price for fill in fills] == [opened[1], opened[4]]


def replay(source: str, rows: list[dict], fees_bps: float = 0.0):
    return run_bar_strategy(
        strategy=load_python_strategy(source),
        bars_rows=rows,
        start_ms=0,
        fees_bps=fees_bps,
        max_leverage=10.0,
        max_equity_points=1000,
    )


ROWS = [
    {"ts": i * MINUTE, "open": o, "high": h, "low": low, "close": c}
    for i, (o, h, low, c) in enumerate(
        [(100, 101, 99, 100), (103, 104, 102, 103), (103, 104, 95, 96), (97, 98, 96, 97)]
    )
]


def test_market_order_gets_the_next_open() -> None:
    source = "def on_bar(bar, market, portfolio, orders):\n    if bar['ts'] == 0: orders.buy_market(1)"
    _, recorder = replay(source, ROWS)
    assert (recorder.blotter[0]["ts"], recorder.blotter[0]["price"]) == (MINUTE, 103)


def test_limit_order_waits_until_the_market_trades_beyond_it() -> None:
    source = (
        "def on_bar(bar, market, portfolio, orders):\n"
        "    if bar['ts'] == 0: orders.buy_limit(1, 98)"
    )
    _, recorder = replay(source, ROWS)
    assert (recorder.blotter[0]["ts"], recorder.blotter[0]["price"]) == (2 * MINUTE, 98)
    _, untouched = replay(source.replace("98)", "95)"), ROWS)
    assert untouched.blotter == []


def test_waiting_orders_can_be_cancelled() -> None:
    source = (
        "def on_bar(bar, market, portfolio, orders):\n"
        "    if bar['ts'] == 0: orders.buy_limit(1, 98)\n"
        "    else: orders.cancel_all()"
    )
    assert replay(source, ROWS)[1].blotter == []


def test_free_money_with_limit_orders_is_gone() -> None:
    """Buying 10% below the market and selling 10% above it used to fill on every bar."""
    source = (
        "def on_bar(bar, market, portfolio, orders):\n"
        "    orders.cancel_all()\n"
        "    orders.buy_limit(1, bar['close'] * 0.9)\n"
        "    orders.sell_limit(1, bar['close'] * 1.1)"
    )
    portfolio, recorder = replay(source, bars(500).rename({"bar_ts": "ts"}).to_dicts())
    assert recorder.blotter == []
    assert portfolio.cash == 100_000.0


def events_run(source: str, trades: list[TradeEvent], snapshots: list[SnapshotEvent], **changes):
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=10**9, fees_bps=0.0, max_leverage=100.0, **changes
    )
    engine = MarketReplayEngine(
        config, iter(trades), iter(snapshots), strategy=load_python_strategy(source)
    )
    engine.step(10_000)
    return engine


def snap(ts: int, mid: float) -> SnapshotEvent:
    return SnapshotEvent(ts=ts, bids=[(mid - 1, 100.0)], asks=[(mid + 1, 100.0)])


def test_an_old_book_does_not_sell_at_yesterdays_price() -> None:
    source = (
        "def on_trade(event, market, portfolio, orders):\n"
        "    if event.price > 105 and portfolio.position.qty == 0: orders.buy_market(1)"
    )
    trades = [TradeEvent(ts=t, price=p, qty=1.0, side=1) for t, p in ((10, 100), (20, 110), (21, 110))]
    engine = events_run(source, trades, [snap(0, 100)])
    assert engine.recorder.blotter[0]["price"] == 110  # not 101, the ask of the old book


def test_a_trade_after_a_quiet_spell_belongs_to_its_own_bar() -> None:
    source = "seen = []\ndef on_bar(bar, market, portfolio, orders): seen.append(bar['ts'])"
    trades = [
        TradeEvent(ts=t, price=100.0, qty=1.0, side=1)
        for t in (0, 5 * MINUTE + 1, 5 * MINUTE + 2, 6 * MINUTE)
    ]
    engine = events_run(source, trades, [snap(0, 100)], bar_interval_ms=MINUTE)
    assert [bar["ts"] for bar in engine._bars] == [0, 5 * MINUTE]


