"""Nothing in the engine may see the future: one test for each way it could, before 24 Dec 2026."""

from __future__ import annotations

import numpy as np
import pandas as pd
import polars as pl
import pytest

from bmxbt.backtest.engine import Order, TradeFill, run_bar_backtest
from bmxbt.backtest.strategies import run_ma_crossover
from bmxbt.engine.optimization import _run_ma_crossover_metrics
from bmxbt.engine.replay.engine import MarketReplayEngine
from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.models import FillModel, OrderStatus, OrderType, ReplayConfig, TradeEvent
from bmxbt.features.bars import _bars_from_trades
from bmxbt.http.backtest_utils import asof_price, equity_and_positions, fills_from_price
from bmxbt.research.future_blind import Frame, FutureUsed, assert_blind

MINUTE = 60_000


def bars(n: int = 300, seed: int = 1) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, n)))
    opened = np.append(100.0, close[:-1]) * np.exp(rng.normal(0, 0.001, n))
    return pl.DataFrame(
        {
            "bar_ts": np.arange(n, dtype=np.int64) * MINUTE,
            "open": opened,
            "high": np.maximum(opened, close) * 1.001,
            "low": np.minimum(opened, close) * 0.999,
            "close": close,
            "volume": np.ones(n),
            "trade_count": np.ones(n, dtype=np.int64),
        }
    )


def book(b: pl.DataFrame) -> pl.DataFrame:
    """A quote at every open and every close."""
    ts = b["bar_ts"].to_numpy()
    price = np.concatenate([b["open"].to_numpy(), b["close"].to_numpy()])
    at = np.concatenate([ts, ts + MINUTE - 1])
    order = np.argsort(at)
    p = price[order]
    return pl.DataFrame(
        {
            "ts": at[order],
            "bid_px_1": p * 0.9999,
            "bid_qty_1": np.full(len(p), 1e6),
            "ask_px_1": p * 1.0001,
            "ask_qty_1": np.full(len(p), 1e6),
        }
    )


# --- the check itself ---------------------------------------------------------


def frame(n: int = 200) -> dict[str, Frame]:
    b = bars(n).to_pandas()
    return {"bars": Frame(b, b["bar_ts"].to_numpy() + MINUTE)}


def test_the_check_passes_the_past_and_catches_four_ways_to_the_future() -> None:
    def rule(level, stamp=MINUTE):  # type: ignore[no-untyped-def]
        def decide(frames):  # type: ignore[no-untyped-def]
            b = frames["bars"]
            return pd.DataFrame({"ts": b["bar_ts"] + stamp, "long": b["close"] > level(b["close"])})

        return decide

    assert_blind(rule(lambda c: c.expanding().mean()), frame())
    for peek in (
        rule(lambda c: c.median()),
        rule(lambda c: c.shift(-1).fillna(0)),
        rule(lambda c: c.rolling(5, center=True, min_periods=1).mean()),
        rule(lambda c: c.expanding().mean(), stamp=0),  # stamped when the bar opens
    ):
        with pytest.raises(FutureUsed):
            assert_blind(peek, frame())


def test_the_check_refuses_bad_input() -> None:
    b = frame()["bars"]
    with pytest.raises(ValueError, match="known_at"):
        Frame(b.data, b.known_at[:-1])
    with pytest.raises(ValueError, match="order"):
        Frame(b.data, b.known_at[::-1])
    with pytest.raises(ValueError, match="cuts"):
        assert_blind(lambda f: f["bars"], frame(), cuts=0)
    with pytest.raises(ValueError, match="two moments"):
        assert_blind(lambda f: pd.DataFrame({"ts": []}), {"b": Frame(b.data[:1], b.known_at[:1])})
    with pytest.raises(ValueError, match="column ts"):
        assert_blind(lambda f: pd.DataFrame({"x": [1]}), frame())


# --- bars ---------------------------------------------------------------------


def test_bars_do_not_borrow_a_price_from_later_trades() -> None:
    trades = pl.DataFrame({"ts": [2500, 4500], "price": [100.0, 105.0], "qty": [1.0, 1.0]})
    fresh = _bars_from_trades(trades, 1000, 0, 4999)
    assert fresh["bar_ts"].to_list() == [2000, 3000, 4000]  # no price yet, so no bar
    carried = _bars_from_trades(trades, 1000, 0, 4999, previous_close=90.0)
    assert carried["close"].to_list() == [90.0, 90.0, 100.0, 100.0, 105.0]
    assert carried["open"].to_list()[:2] == [90.0, 90.0]


# --- vectorised backtest --------------------------------------------------------


def after_up_bars(stamp: int):  # type: ignore[no-untyped-def]
    def strategy(b: pl.DataFrame, qty: float) -> list[Order]:
        up = b.filter(pl.col("close") > pl.col("open") * 1.004)
        return [Order(ts=int(t) + stamp, side=1, qty=qty) for t in up["bar_ts"]]

    return strategy


def test_a_strategy_that_dates_its_orders_at_the_open_is_refused() -> None:
    b = bars()
    run = dict(depth_levels=1, fees_bps=0.0, qty=1.0, use_rust=False)
    fine = run_bar_backtest(b, book(b), strategy_fn=after_up_bars(MINUTE), **run)
    assert fine.summary["num_trades"] > 10
    with pytest.raises(FutureUsed):
        run_bar_backtest(b, book(b), strategy_fn=after_up_bars(0), **run)


def test_moving_averages_trade_at_the_next_open() -> None:
    b = bars().rename({"bar_ts": "ts"})
    result = run_ma_crossover(b, 5, 20)
    assert result.trades
    opens = dict(zip(b["ts"], b["open"], strict=True))
    assert all(t["entry"] == opens[t["entry_ts"]] and t["exit"] == opens[t["exit_ts"]] for t in result.trades)

    def decide(frames):  # type: ignore[no-untyped-def]
        signals = run_ma_crossover(pl.from_pandas(frames["bars"].rename(columns={"bar_ts": "ts"})), 5, 20).signals
        # Traded at the open of the next bar, that is at the close of the bar that decided it.
        return pd.DataFrame([(s.ts, s.signal_type) for s in signals], columns=["ts", "type"])

    # The bar that opens at T is known at T by its opening price alone, so the price is left out.
    assert_blind(decide, {"bars": Frame(bars().to_pandas(), bars()["bar_ts"].to_numpy() + MINUTE - 1)})


def test_the_optimizer_fills_like_the_strategy() -> None:
    b = bars()
    args = dict(
        timestamps=b["bar_ts"].to_list(), closes=b["close"].to_list(), fast_period=5,
        slow_period=20, use_ema=False, allow_short=True, fees_bps=0.0,
    )  # fmt: skip
    result = run_ma_crossover(b.rename({"bar_ts": "ts"}), 5, 20, allow_short=True)
    gained = sum(t["pnl"] for t in result.trades) / 100_000 * 100
    ours = _run_ma_crossover_metrics(opens=b["open"].to_list(), **args)
    assert ours["total_return"] == pytest.approx(gained, abs=1e-3)


def test_a_price_is_the_open_while_the_bar_runs_and_the_close_once_it_is_over() -> None:
    b = bars(3)
    first = b.row(0, named=True)
    second = b.row(1, named=True)
    assert asof_price(b, -1) == 0.0  # before any price existed
    assert asof_price(b, 0) == first["open"]
    assert asof_price(b, MINUTE - 1) == first["close"]
    assert asof_price(b, MINUTE) == second["open"]
    assert asof_price(b, MINUTE + 5) == second["open"]
    (fill,) = fills_from_price([Order(MINUTE, 1, 1.0)], b, 0.0, "none", 0.0)
    assert fill.price == second["open"]


def test_equity_counts_a_fill_in_the_bar_in_which_it_happened() -> None:
    b = bars(3)
    fill = TradeFill(ts=MINUTE + 10, side=1, qty=1.0, price=100.0, fee=0.0, levels_used=0)
    equity, positions = equity_and_positions(b, [fill])
    assert positions["position_qty"].to_list() == [0.0, 1.0, 1.0]
    assert equity["equity"][1] == pytest.approx(b["close"][1] - 100.0)


# --- replay execution ----------------------------------------------------------


def engine(latency_ms: int = 0, **extra) -> tuple[ExecutionEngine, MarketState]:  # type: ignore[no-untyped-def]
    market = MarketState()
    market.update_snapshot(0, [BookLevel(99.0, 5.0)], [BookLevel(101.0, 5.0)])
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=10_000, latency_ms=latency_ms, fees_bps=0.0,
        fill_model=FillModel.OPTIMISTIC, slippage_bps=extra.pop("slippage_bps", 0.0), **extra,
    )  # fmt: skip
    return ExecutionEngine(config, market), market


def test_a_market_order_does_not_buy_from_a_book_older_than_the_last_trade() -> None:
    ex, _ = engine()
    ex.place_order(1, 1.0, OrderType.MARKET, None, ts=0)
    (fill,) = ex.on_trade(120.0, 1.0, 1, ts=5).fills  # the ask of 101 is long gone
    assert fill.price == 120.0
    ex, _ = engine()
    ex.place_order(-1, 1.0, OrderType.MARKET, None, ts=0)
    (fill,) = ex.on_trade(120.0, 1.0, 1, ts=5).fills
    assert fill.price == 99.0  # the worse of the two for a seller


def test_a_limit_order_never_trades_beyond_its_price() -> None:
    ex, _ = engine(slippage_bps=500.0)
    ex.place_order(1, 1.0, OrderType.LIMIT, 102.0, ts=0)
    (fill,) = ex.on_snapshot(1).fills
    assert fill.price == 102.0
    ex, _ = engine()
    ex.place_order(1, 1.0, OrderType.LIMIT, 102.0, ts=0)
    assert ex.on_trade(120.0, 1.0, 1, ts=5).fills == []  # the book that crossed is stale


def test_a_resting_order_is_filled_at_its_price_not_at_a_better_one() -> None:
    ex, market = engine()
    order = ex.place_order(1, 1.0, OrderType.LIMIT, 100.0, ts=0)
    assert ex.on_snapshot(1).fills == []
    market.update_snapshot(2, [BookLevel(89.0, 5.0)], [BookLevel(90.0, 5.0)])
    (fill,) = ex.on_snapshot(2).fills
    assert (fill.price, fill.liquidity) == (100.0, "maker")
    assert order.avg_fill_price == 100.0


def test_a_cancel_overtakes_an_order_that_has_not_arrived() -> None:
    ex, _ = engine(latency_ms=100, cancel_latency_ms=50)
    order = ex.place_order(1, 1.0, OrderType.MARKET, None, ts=0)
    ex.cancel_order(order.order_id, ts=10)
    assert ex.on_snapshot(200).fills == []
    assert order.status == OrderStatus.CANCELLED


def test_a_change_of_price_takes_as_long_as_an_order() -> None:
    ex, _ = engine(latency_ms=100)
    order = ex.place_order(1, 1.0, OrderType.LIMIT, 95.0, ts=0)
    ex.on_snapshot(100)
    ex.replace_order(order.order_id, None, 98.0, ts=200)
    assert ex.on_trade(97.0, 1.0, -1, ts=250).fills == []  # still at 95
    (fill,) = ex.on_trade(97.0, 1.0, -1, ts=300).fills
    assert fill.price == 98.0


def test_the_average_price_covers_every_part_of_a_fill() -> None:
    ex, _ = engine()
    order = ex.place_order(1, 2.0, OrderType.LIMIT, 100.0, ts=0)
    ex.on_snapshot(1)
    ex.on_trade(100.0, 0.5, -1, ts=2)
    ex.replace_order(order.order_id, None, 98.0, ts=3)
    ex.on_snapshot(3)
    ex.on_trade(98.0, 1.5, -1, ts=4)
    assert order.status == OrderStatus.FILLED
    assert order.avg_fill_price == pytest.approx((0.5 * 100 + 1.5 * 98) / 2)


def test_a_bar_after_a_gap_carries_its_own_time() -> None:
    seen: list[int] = []

    class Watch:
        def initialize(self, *a): ...  # type: ignore[no-untyped-def]
        def handle_trade(self, *a): ...  # type: ignore[no-untyped-def]
        def handle_snapshot(self, *a): ...  # type: ignore[no-untyped-def]
        def handle_bar(self, bar, *a):  # type: ignore[no-untyped-def]
            seen.append(bar["ts"])

    trades = [TradeEvent(ts=t, price=100.0, qty=1.0, side=1) for t in (0, 500, 9_100, 10_050)]
    config = ReplayConfig(symbol="X", start_ts=0, end_ts=20_000, bar_interval_ms=1_000)
    MarketReplayEngine(config, iter(trades), iter([]), strategy=Watch()).run()  # type: ignore[arg-type]
    assert seen == [0, 9_000]
