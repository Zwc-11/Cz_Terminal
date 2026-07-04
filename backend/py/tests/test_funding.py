"""Perpetual funding accrual tests (AUDIT.md Phase 4 #10 / Phase 18 Stage 2)."""

from __future__ import annotations

import pytest

from bmxbt.engine.replay.engine import MarketReplayEngine, load_python_strategy
from bmxbt.engine.replay.event_stream import merge_funding_events
from bmxbt.engine.replay.models import FundingEvent, ReplayConfig, SnapshotEvent, TradeEvent
from bmxbt.engine.replay.portfolio import PortfolioState


# --------------------------------------------------------------------------- #
# Accounting primitive
# --------------------------------------------------------------------------- #

def test_apply_funding_long_pays_positive_rate() -> None:
    p = PortfolioState(cash=1000.0)
    p.position.qty = 2.0
    payment = p.apply_funding(rate=0.001, mark_price=100.0)
    assert payment == pytest.approx(0.2)
    assert p.cash == pytest.approx(999.8)
    assert p.funding_paid == pytest.approx(0.2)


def test_apply_funding_short_receives_positive_rate() -> None:
    p = PortfolioState(cash=1000.0)
    p.position.qty = -2.0
    payment = p.apply_funding(rate=0.001, mark_price=100.0)
    assert payment == pytest.approx(-0.2)
    assert p.cash == pytest.approx(1000.2)
    assert p.funding_paid == pytest.approx(-0.2)


def test_apply_funding_negative_rate_long_receives() -> None:
    p = PortfolioState(cash=1000.0)
    p.position.qty = 1.0
    payment = p.apply_funding(rate=-0.001, mark_price=100.0)
    assert payment == pytest.approx(-0.1)
    assert p.cash == pytest.approx(1000.1)


def test_apply_funding_flat_or_zero_rate_is_noop() -> None:
    p = PortfolioState(cash=1000.0)
    assert p.apply_funding(0.001, 100.0) == 0.0  # flat position
    p.position.qty = 1.0
    assert p.apply_funding(0.0, 100.0) == 0.0  # zero rate
    assert p.cash == 1000.0
    assert p.funding_paid == 0.0


# --------------------------------------------------------------------------- #
# Stream merge ordering
# --------------------------------------------------------------------------- #

def test_merge_funding_after_market_at_equal_ts() -> None:
    events = iter([SnapshotEvent(ts=5, bids=[], asks=[]), TradeEvent(ts=5, price=1.0, qty=1.0, side=1)])
    funding = iter([FundingEvent(ts=5, rate=0.001)])
    merged = list(merge_funding_events(events, funding))
    assert [type(e).__name__ for e in merged] == ["SnapshotEvent", "TradeEvent", "FundingEvent"]


def test_merge_funding_ordered_by_ts() -> None:
    events = iter([TradeEvent(ts=1, price=1.0, qty=1.0, side=1), TradeEvent(ts=10, price=1.0, qty=1.0, side=1)])
    funding = iter([FundingEvent(ts=5, rate=0.001)])
    merged = list(merge_funding_events(events, funding))
    assert [e.ts for e in merged] == [1, 5, 10]


# --------------------------------------------------------------------------- #
# Engine golden: hold a long across 3 funding events
# --------------------------------------------------------------------------- #

_BUY_ONCE = (
    'state = {"bought": False}\n'
    "def on_trade(event, market, portfolio, orders):\n"
    '    if not state["bought"]:\n'
    "        orders.buy_market(1.0)\n"
    '        state["bought"] = True\n'
)


def _run(funding):
    snapshots = iter(
        [
            SnapshotEvent(ts=0, bids=[(99.0, 10.0)], asks=[(100.0, 10.0)]),
            SnapshotEvent(ts=20, bids=[(99.0, 10.0)], asks=[(100.0, 10.0)]),
        ]
    )
    trades = iter(
        [
            TradeEvent(ts=10, price=100.0, qty=1.0, side=1),
            TradeEvent(ts=350, price=100.0, qty=1.0, side=1),
        ]
    )
    config = ReplayConfig(symbol="BTCUSDT", start_ts=0, end_ts=400)
    engine = MarketReplayEngine(
        config, trades, snapshots, strategy=load_python_strategy(_BUY_ONCE), funding=funding
    )
    result = engine.run()
    return engine, result


def test_engine_funding_accrual_exact() -> None:
    fund = iter(
        [
            FundingEvent(ts=100, rate=0.001),
            FundingEvent(ts=200, rate=0.001),
            FundingEvent(ts=300, rate=0.001),
        ]
    )
    engine, result = _run(fund)
    assert engine.portfolio.position.qty == pytest.approx(1.0)
    # 3 events x (1.0 qty * 100 mark * 0.001 rate) = 0.3 paid out.
    assert engine.portfolio.funding_paid == pytest.approx(0.3)
    # ...and surfaced in the reported metrics.
    assert result.metrics["funding_paid"] == pytest.approx(0.3)
    # default market_fill is depth-walk => L2 realism, recorded per run.
    assert result.metrics["fill_model_level"] == "L2_depth_walk"


def test_engine_funding_changes_equity_by_exact_amount() -> None:
    engine_no, _ = _run(iter([]))
    engine_yes, _ = _run(
        iter(
            [
                FundingEvent(ts=100, rate=0.001),
                FundingEvent(ts=200, rate=0.001),
                FundingEvent(ts=300, rate=0.001),
            ]
        )
    )
    assert engine_no.portfolio.funding_paid == 0.0
    # Fills are identical between the two runs; only funding differs, so the cash
    # gap must equal the accrued funding exactly.
    assert engine_no.portfolio.cash - engine_yes.portfolio.cash == pytest.approx(0.3)
