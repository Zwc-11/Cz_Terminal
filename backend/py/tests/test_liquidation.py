"""Liquidation model v1 tests (AUDIT.md Phase 4 #12 / Phase 18 Stage 2)."""

from __future__ import annotations

import pytest

from bmxbt.engine.replay.engine import MarketReplayEngine, load_python_strategy
from bmxbt.engine.replay.models import ReplayConfig, SnapshotEvent, TradeEvent

# 10x long of 10,000 @ 100 => cash -900,000, equity 100,000. When price falls to
# 90, equity -> 0 while maintenance (5% * 10,000 * 90 = 45,000) is breached.
_BUY_10K = (
    'state = {"bought": False}\n'
    "def on_trade(event, market, portfolio, orders):\n"
    '    if not state["bought"]:\n'
    "        orders.buy_market(10000.0)\n"
    '        state["bought"] = True\n'
)


def _run(**config_kwargs):
    snapshots = iter(
        [
            SnapshotEvent(ts=0, bids=[(99.0, 50000.0)], asks=[(100.0, 50000.0)]),
            SnapshotEvent(ts=20, bids=[(99.0, 50000.0)], asks=[(100.0, 50000.0)]),
        ]
    )
    trades = iter(
        [
            TradeEvent(ts=10, price=100.0, qty=1.0, side=1),
            TradeEvent(ts=100, price=90.0, qty=1.0, side=-1),
        ]
    )
    config = ReplayConfig(
        symbol="X", start_ts=0, end_ts=200, max_leverage=10.0, fees_bps=0.0, **config_kwargs
    )
    engine = MarketReplayEngine(config, trades, snapshots, strategy=load_python_strategy(_BUY_10K))
    return engine, engine.run()


def test_liquidation_forces_close_on_margin_breach() -> None:
    engine, result = _run(maintenance_margin_rate=0.05)
    assert engine.portfolio.position.qty == pytest.approx(0.0)
    liqs = [e for e in result.risk_events if e.get("type") == "liquidation"]
    assert len(liqs) == 1
    assert liqs[0]["closed_qty"] == pytest.approx(10000.0)
    assert result.metrics["liquidations"] == 1


def test_no_liquidation_when_disabled() -> None:
    engine, result = _run()  # maintenance_margin_rate defaults to 0 (disabled)
    assert engine.portfolio.position.qty == pytest.approx(10000.0)  # position held
    assert not [e for e in result.risk_events if e.get("type") == "liquidation"]


def test_liquidation_penalty_worsens_exit() -> None:
    engine_no, _ = _run(maintenance_margin_rate=0.05, liquidation_penalty_bps=0.0)
    engine_pen, _ = _run(maintenance_margin_rate=0.05, liquidation_penalty_bps=100.0)  # 1%
    # Both liquidate flat, but the penalty forces a worse exit price => less cash.
    assert engine_no.portfolio.position.qty == pytest.approx(0.0)
    assert engine_pen.portfolio.position.qty == pytest.approx(0.0)
    assert engine_pen.portfolio.cash < engine_no.portfolio.cash
    # Selling 10,000 at 90*(1-0.01)=89.1 vs 90 loses 0.9 * 10,000 = 9,000.
    assert engine_no.portfolio.cash - engine_pen.portfolio.cash == pytest.approx(9000.0)
