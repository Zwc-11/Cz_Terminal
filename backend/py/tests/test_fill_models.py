"""Fill-model correctness guards for the replay ExecutionEngine.

Covers AUDIT.md Phase 3 execution.py items 1, 2, 4 and Phase 19 actions 3-4:
no infinite-liquidity fallback, no zombie market orders, and marketable limits
taking against the book (taker) instead of resting at their own price (maker).
"""

from __future__ import annotations

import math

from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.models import OrderStatus, OrderType, ReplayConfig


def _cfg(**kw) -> ReplayConfig:
    base = dict(symbol="BTCUSDT", start_ts=0, end_ts=10_000, fees_bps=2.0, latency_ms=0, seed=42)
    base.update(kw)
    return ReplayConfig(**base)


def test_empty_book_market_order_rejected_not_phantom_filled():
    market = MarketState()
    market.update_snapshot(0, bids=[], asks=[])  # empty book, no last price
    engine = ExecutionEngine(_cfg(), market)  # default on_empty_book="reject"
    order = engine.place_order(1, 5.0, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert report.fills == []
    assert order.status == OrderStatus.REJECTED


def test_market_order_partial_fills_to_depth_only():
    # Only 1.0 of depth; a 3.0 order fills 1.0 and the remainder stays OPEN --
    # never the old "fill the whole thing at last_price" behaviour.
    market = MarketState()
    market.update_snapshot(0, bids=[], asks=[BookLevel(101.0, 1.0)])
    engine = ExecutionEngine(_cfg(), market)
    order = engine.place_order(1, 3.0, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert math.isclose(sum(f.qty for f in report.fills), 1.0, rel_tol=1e-9)
    assert order.status == OrderStatus.PARTIAL
    assert math.isclose(order.remaining, 2.0, rel_tol=1e-9)


def test_market_order_no_double_dip_same_book_across_trades():
    # A partially filled market order must not re-consume the same snapshot on later trades.
    market = MarketState()
    market.update_snapshot(0, bids=[], asks=[BookLevel(101.0, 1.0)])
    engine = ExecutionEngine(_cfg(), market)
    order = engine.place_order(1, 3.0, OrderType.MARKET, None, ts=0)
    engine.on_snapshot(0)  # fills 1.0
    r1 = engine.on_trade(101.0, 0.5, 1, ts=1)
    r2 = engine.on_trade(101.0, 0.5, 1, ts=2)
    assert r1.fills == [] and r2.fills == []
    assert math.isclose(order.remaining, 2.0, rel_tol=1e-9)


def test_market_order_remainder_fills_on_fresh_snapshot():
    # The zombie fix: an OPEN remainder is retried against the next (fresh) book.
    market = MarketState()
    market.update_snapshot(0, bids=[], asks=[BookLevel(101.0, 1.0)])
    engine = ExecutionEngine(_cfg(), market)
    order = engine.place_order(1, 3.0, OrderType.MARKET, None, ts=0)
    engine.on_snapshot(0)  # fills 1.0
    market.update_snapshot(1000, bids=[], asks=[BookLevel(102.0, 5.0)])
    report = engine.on_snapshot(1000)
    assert math.isclose(sum(f.qty for f in report.fills), 2.0, rel_tol=1e-9)
    assert order.status == OrderStatus.FILLED


def test_empty_book_last_price_policy_fills_at_last_trade():
    market = MarketState()
    market.update_trade(0, 100.0, 1.0, 1)  # last_price = 100
    market.update_snapshot(0, bids=[], asks=[])
    engine = ExecutionEngine(_cfg(on_empty_book="last_price"), market)
    order = engine.place_order(1, 2.0, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert report.fills
    assert math.isclose(report.fills[0].price, 100.0, rel_tol=1e-9)
    assert order.status == OrderStatus.FILLED


def test_marketable_buy_limit_takes_ask_with_taker_fee():
    # Buy limit ABOVE the ask fills at the ASK (book price) as a taker -- not at the
    # limit price as a maker, which was both a price error and a fee error.
    market = MarketState()
    market.update_snapshot(0, bids=[BookLevel(99.0, 1.0)], asks=[BookLevel(100.0, 1.0)])
    engine = ExecutionEngine(_cfg(maker_fee_bps=1.0, taker_fee_bps=5.0), market)
    order = engine.place_order(1, 1.0, OrderType.LIMIT, 105.0, ts=0)  # 105 >= ask 100
    report = engine.on_snapshot(0)
    assert report.fills
    fill = report.fills[0]
    assert math.isclose(fill.price, 100.0, rel_tol=1e-9)  # ask, not the 105 limit
    assert fill.liquidity == "taker"
    assert math.isclose(fill.fee, 100.0 * 1.0 * 5.0 / 10_000.0, rel_tol=1e-9)
    assert order.status == OrderStatus.FILLED


def test_marketable_sell_limit_takes_bid():
    market = MarketState()
    market.update_snapshot(0, bids=[BookLevel(100.0, 1.0)], asks=[BookLevel(101.0, 1.0)])
    engine = ExecutionEngine(_cfg(), market)
    engine.place_order(-1, 1.0, OrderType.LIMIT, 95.0, ts=0)  # 95 <= bid 100
    report = engine.on_snapshot(0)
    assert report.fills
    assert math.isclose(report.fills[0].price, 100.0, rel_tol=1e-9)  # bid price
    assert report.fills[0].liquidity == "taker"


def test_non_marketable_limit_still_rests():
    market = MarketState()
    market.update_snapshot(0, bids=[BookLevel(99.0, 1.0)], asks=[BookLevel(100.0, 1.0)])
    engine = ExecutionEngine(_cfg(), market)
    order = engine.place_order(1, 1.0, OrderType.LIMIT, 99.5, ts=0)  # below ask -> not marketable
    report = engine.on_snapshot(0)
    assert report.fills == []
    assert order.status == OrderStatus.OPEN
