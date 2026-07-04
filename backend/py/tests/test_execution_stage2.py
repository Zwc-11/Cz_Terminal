"""Stage 2 execution realism: cancel latency + participation cap (AUDIT Phase 3/4)."""

from __future__ import annotations

import pytest

from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.models import FillModel, OrderStatus, OrderType, ReplayConfig


def _market(bid_qty: float = 5.0) -> MarketState:
    market = MarketState(ts=0)
    market.update_snapshot(
        0, bids=[BookLevel(price=100.0, qty=bid_qty)], asks=[BookLevel(price=101.0, qty=5.0)]
    )
    return market


def _open_buy_limit(config: ReplayConfig, qty: float, market: MarketState):
    ex = ExecutionEngine(config, market)
    order = ex.place_order(side=1, qty=qty, order_type=OrderType.LIMIT, price=100.0, ts=0)
    ex.on_snapshot(ts=1)  # activate -> OPEN
    return ex, order


# --------------------------------------------------------------------------- #
# Cancel latency
# --------------------------------------------------------------------------- #

def test_cancel_immediate_when_no_latency() -> None:
    config = ReplayConfig(symbol="X", start_ts=0, end_ts=1000, cancel_latency_ms=0)
    ex, order = _open_buy_limit(config, 1.0, _market())
    assert ex.cancel_order(order.order_id, ts=10) is True
    assert order.status == OrderStatus.CANCELLED


def test_cancel_latency_order_still_fills_before_effect() -> None:
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=1000, cancel_latency_ms=100, fill_model=FillModel.OPTIMISTIC
    )
    ex, order = _open_buy_limit(config, 1.0, _market())
    ex.cancel_order(order.order_id, ts=10)  # takes effect at ts=110
    report = ex.on_trade(trade_price=100.0, trade_qty=1.0, trade_side=-1, ts=50)  # before 110
    assert report.fills
    assert order.status == OrderStatus.FILLED


def test_cancel_latency_prevents_fill_after_effect() -> None:
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=1000, cancel_latency_ms=100, fill_model=FillModel.OPTIMISTIC
    )
    ex, order = _open_buy_limit(config, 1.0, _market())
    ex.cancel_order(order.order_id, ts=10)  # takes effect at ts=110
    report = ex.on_trade(trade_price=100.0, trade_qty=1.0, trade_side=-1, ts=200)  # after 110
    assert not report.fills
    assert order.status == OrderStatus.CANCELLED


# --------------------------------------------------------------------------- #
# Participation cap
# --------------------------------------------------------------------------- #

def test_no_participation_cap_by_default() -> None:
    config = ReplayConfig(symbol="X", start_ts=0, end_ts=1000, fill_model=FillModel.OPTIMISTIC)
    ex, order = _open_buy_limit(config, 100.0, _market())
    report = ex.on_trade(trade_price=100.0, trade_qty=40.0, trade_side=-1, ts=2)
    assert report.fills[0].qty == pytest.approx(40.0)  # min(remaining=100, trade=40)


def test_participation_cap_limits_fill() -> None:
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=1000, fill_model=FillModel.OPTIMISTIC, participation_cap=0.25
    )
    ex, order = _open_buy_limit(config, 100.0, _market())
    report = ex.on_trade(trade_price=100.0, trade_qty=40.0, trade_side=-1, ts=2)
    assert report.fills[0].qty == pytest.approx(10.0)  # 0.25 * 40
    assert order.status == OrderStatus.PARTIAL


def test_participation_cap_paces_conservative_fill() -> None:
    # Conservative fills the whole remaining once the queue clears; the cap paces
    # it to a fraction of the crossing trade instead (AUDIT Phase 3 #5).
    config = ReplayConfig(
        symbol="X",
        start_ts=0,
        end_ts=1000,
        fill_model=FillModel.CONSERVATIVE,
        queue_alpha=0.6,
        participation_cap=0.5,
    )
    ex, order = _open_buy_limit(config, 4.0, _market(bid_qty=1.0))  # queue_qty=1 -> target 4.6
    report = ex.on_trade(trade_price=100.0, trade_qty=5.0, trade_side=-1, ts=2)
    assert report.fills[0].qty == pytest.approx(2.5)  # 0.5 * 5, not the full 4.0
    assert order.status == OrderStatus.PARTIAL


# --------------------------------------------------------------------------- #
# Causality invariant: a fill must not precede the order's arrival
# --------------------------------------------------------------------------- #

def test_fill_before_arrival_raises_causality_error() -> None:
    config = ReplayConfig(symbol="X", start_ts=0, end_ts=1000, fill_model=FillModel.OPTIMISTIC)
    ex, order = _open_buy_limit(config, 1.0, _market())
    order.arrival_ts = 100  # pretend the order only arrives at ts=100
    with pytest.raises(ValueError, match="causality"):
        ex._apply_limit_fill(order, 1.0, ts=50)  # fill before arrival is a lookahead
    # A fill at/after arrival is allowed.
    fills = ex._apply_limit_fill(order, 1.0, ts=100)
    assert fills and fills[0].qty == pytest.approx(1.0)
