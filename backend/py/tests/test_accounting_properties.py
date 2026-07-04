"""Accounting invariants for PortfolioState.

Guards the reversal-fee double-count regression: for any fill sequence that ends
flat, realized PnL must equal the net cash change exactly (all PnL is realized and
every fee is counted once). See AUDIT.md Phase 3 (portfolio.py) / Phase 19 action 1.
"""

from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from bmxbt.engine.replay.models import Fill
from bmxbt.engine.replay.portfolio import PortfolioState


def _fill(side: int, qty: float, price: float, fee: float) -> Fill:
    return Fill(
        order_id="T",
        ts=0,
        side=side,
        qty=qty,
        price=price,
        fee=fee,
        liquidity="taker",
    )


def test_reversal_fee_not_double_counted():
    """The exact scenario from the audit: ends flat, true net PnL is +6.0.

    buy 1 @100 (fee 1) -> sell 2 @110 (fee 2) -> buy 1 @110 (fee 1).
    Cash ends at 100_006 (net +6). Realized PnL must also be +6.0, not +5.0.
    """
    pf = PortfolioState(cash=100_000.0)
    pf.apply_fill(_fill(+1, 1.0, 100.0, 1.0))
    pf.apply_fill(_fill(-1, 2.0, 110.0, 2.0))
    pf.apply_fill(_fill(+1, 1.0, 110.0, 1.0))

    assert pf.position.qty == 0.0
    assert math.isclose(pf.cash, 100_006.0, abs_tol=1e-9)
    assert math.isclose(pf.position.realized_pnl, 6.0, abs_tol=1e-9)
    # The load-bearing invariant, stated directly.
    assert math.isclose(
        pf.position.realized_pnl, pf.cash - 100_000.0, abs_tol=1e-9
    )


def test_simple_close_is_unaffected():
    """A plain open->close (no reversal) still nets fees correctly."""
    pf = PortfolioState(cash=0.0)
    pf.apply_fill(_fill(+1, 1.0, 100.0, 0.5))
    pf.apply_fill(_fill(-1, 1.0, 105.0, 0.5))
    # Gross +5, fees 1.0 -> realized +4.0, and cash == realized when flat.
    assert math.isclose(pf.position.realized_pnl, 4.0, abs_tol=1e-9)
    assert math.isclose(pf.position.realized_pnl, pf.cash, abs_tol=1e-9)


_leg = st.tuples(
    st.sampled_from([-1, 1]),
    st.floats(min_value=0.1, max_value=50.0, allow_nan=False, allow_infinity=False),
    st.floats(min_value=1.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
    st.floats(min_value=0.0, max_value=5.0, allow_nan=False, allow_infinity=False),
)


@settings(max_examples=1000)
@given(legs=st.lists(_leg, min_size=1, max_size=25))
def test_flat_sequence_realized_equals_cash_change(legs):
    """Property: any fill sequence forced flat -> realized == net cash change.

    We apply the random legs, then a single flattening fill so the final position
    is exactly zero. When flat there is no unrealized PnL, so realized PnL must
    equal cash - initial_cash (fees counted exactly once).
    """
    initial = 100_000.0
    pf = PortfolioState(cash=initial)
    for side, qty, price, fee in legs:
        pf.apply_fill(_fill(side, qty, price, fee))

    net = pf.position.qty
    if abs(net) > 1e-12:
        # Close whatever is left at an arbitrary price (fee 0 keeps the check clean).
        close_side = -1 if net > 0 else 1
        pf.apply_fill(_fill(close_side, abs(net), 123.45, 0.0))

    assert abs(pf.position.qty) < 1e-9
    assert math.isclose(
        pf.position.realized_pnl, pf.cash - initial, rel_tol=1e-9, abs_tol=1e-6
    )
    # fees_open must be fully drained once flat.
    assert abs(pf.position.fees_open) < 1e-6
