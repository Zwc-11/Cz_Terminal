from __future__ import annotations

from ms_sop21.execution.fill_model import FillModel
from ms_sop21.execution.paper_broker import ClosedTrade, PaperBroker
from ms_sop21.execution.risk import RiskManager
from ms_sop21.strategy.decision import Decision
from ms_sop21.strategy.sop_state_machine import SOPState, SOPStateMachine


def _decision(ts_ms: int, can_trade: bool = True) -> Decision:
    return Decision(
        ts_ms=ts_ms,
        can_trade=can_trade,
        direction=1,
        p60=0.6,
        p300=0.58,
        p_final=0.59,
        ev=0.001,
        p_min=0.55,
        ev_min=0.0005,
        u=0.01,
        d=0.007,
        arm_idx=0,
        reason="ok",
    )


def test_state_machine_entry_and_cooldown_transition() -> None:
    broker = PaperBroker(fill_model=FillModel(), notional=1000.0)
    risk = RiskManager(daily_loss_u_limit=1000.0, daily_kill_consecutive_fails=10)
    sm = SOPStateMachine(
        broker=broker,
        risk_manager=risk,
        stable_direction_seconds=3,
        judgment_seconds=10,
        cooldown_seconds=60,
    )

    market_ctx = {
        "bid": 100.0,
        "ask": 100.1,
        "mid": 100.05,
        "mark": 100.05,
        "spread_frac": 0.001,
        "depth_near": 1000.0,
    }

    for i in range(3):
        events = sm.step(ts_ms=1_000 + i * 1_000, decision=_decision(1_000 + i * 1_000), features={}, market_ctx=market_ctx)

    assert sm.state in (SOPState.JUDGMENT, SOPState.HARVEST)
    assert broker.position is not None

    loss_trade = ClosedTrade(
        trade_id="t1",
        direction=1,
        entry_ts_ms=1_000,
        exit_ts_ms=5_000,
        entry_price=100.1,
        exit_price=99.0,
        qty=1.0,
        gross_pnl=-1.1,
        realized_pnl=-1.2,
        fees=0.1,
        mae=-0.01,
        mfe=0.0,
        reason="stop",
        arm_idx=0,
        p60=0.6,
        p300=0.58,
        p_final=0.59,
        u=0.01,
        d=0.007,
        u_ref_notional=10.0,
    )

    sm.on_trade_closed(ts_ms=5_000, closed_trade=loss_trade)
    sm.on_trade_closed(ts_ms=6_000, closed_trade=loss_trade)

    assert sm.state == SOPState.COOLDOWN
