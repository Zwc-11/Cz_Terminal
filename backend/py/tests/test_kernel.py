"""Schedule-replay kernel tests (AUDIT.md Phase 7 / Stage 6)."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bmxbt.kernel import (
    assert_parity,
    replay_schedule,
    replay_schedule_reference,
    run_schedule_replay,
)


def test_golden_schedule() -> None:
    trade_ts = np.array([0, 1, 2, 3], dtype=np.int64)
    trade_price = np.array([100.0, 110.0, 120.0, 90.0])
    schedule_ts = np.array([0, 2], dtype=np.int64)  # long 1.0 at ts0, flat at ts2
    schedule_target = np.array([1.0, 0.0])
    result = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=0.0)

    assert list(result.position) == [1.0, 1.0, 0.0, 0.0]
    assert list(result.equity) == [100000.0, 100010.0, 100020.0, 100020.0]
    assert list(result.fills_ts) == [0, 2]
    assert list(result.fills_qty) == [1.0, -1.0]
    assert result.total_return == 0.02
    assert result.fees_paid == 0.0


def test_fees_reduce_equity() -> None:
    trade_ts = np.array([0, 1, 2], dtype=np.int64)
    trade_price = np.array([100.0, 110.0, 100.0])
    schedule_ts = np.array([0, 2], dtype=np.int64)
    schedule_target = np.array([1.0, 0.0])
    no_fee = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=0.0)
    with_fee = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=10.0)
    assert with_fee.fees_paid > 0
    assert with_fee.equity[-1] < no_fee.equity[-1]


def test_empty_trades() -> None:
    result = replay_schedule(
        np.array([], dtype=np.int64), np.array([]), np.array([0], dtype=np.int64), np.array([1.0])
    )
    assert result.equity.size == 0
    assert result.total_return == 0.0


def test_reference_matches_vectorized_golden() -> None:
    trade_ts = np.arange(50, dtype=np.int64)
    rng = np.random.default_rng(0)
    trade_price = 100.0 + np.cumsum(rng.normal(0, 1, size=50))
    schedule_ts = np.array([0, 10, 25, 40], dtype=np.int64)
    schedule_target = np.array([1.0, -1.0, 2.0, 0.0])
    ref = replay_schedule_reference(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=5.0)
    vec = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=5.0)
    assert_parity(ref, vec, tol=1e-9)


@settings(max_examples=200, deadline=None)
@given(
    n=st.integers(min_value=1, max_value=60),
    seed=st.integers(min_value=0, max_value=10_000),
    n_changes=st.integers(min_value=0, max_value=6),
    fees_bps=st.floats(min_value=0.0, max_value=20.0),
)
def test_reference_vectorized_parity_property(n, seed, n_changes, fees_bps) -> None:
    rng = np.random.default_rng(seed)
    trade_ts = np.arange(n, dtype=np.int64)
    trade_price = 50.0 + np.cumsum(rng.normal(0, 1.5, size=n))
    trade_price = np.clip(trade_price, 1.0, None)  # keep prices positive
    if n_changes > 0:
        change_idx = np.unique(rng.integers(0, n, size=n_changes))
        schedule_ts = trade_ts[change_idx]
        schedule_target = rng.integers(-2, 3, size=len(change_idx)).astype(float)
    else:
        schedule_ts = np.array([], dtype=np.int64)
        schedule_target = np.array([])
    ref = replay_schedule_reference(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=fees_bps)
    vec = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=fees_bps)
    assert_parity(ref, vec, tol=1e-9)


def test_dispatch_python_path_matches_kernel() -> None:
    # use_rust=False always takes the Python vectorized kernel (identical output);
    # this exercises the dispatch's fallback branch deterministically regardless of
    # whether the Rust extension is installed.
    trade_ts = np.arange(20, dtype=np.int64)
    trade_price = 100.0 + np.arange(20, dtype=float)
    schedule_ts = np.array([0, 5, 15], dtype=np.int64)
    schedule_target = np.array([1.0, 0.0, -1.0])
    dispatched = run_schedule_replay(
        trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=3.0, use_rust=False
    )
    python = replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=3.0)
    assert_parity(python, dispatched, tol=1e-12)


def _rust_available() -> bool:
    try:
        import bmxbt_rs
    except ImportError:
        return False
    return hasattr(bmxbt_rs, "replay_schedule")


@pytest.mark.skipif(not _rust_available(), reason="bmxbt_rs Rust kernel not built")
def test_rust_matches_python_reference() -> None:
    # Parity gate (AUDIT Phase 7 stage 4): the Rust kernel must match the Python
    # reference blotter/equity to 1e-9 before it may become the default.
    rng = np.random.default_rng(11)
    for _ in range(25):
        n = int(rng.integers(1, 80))
        trade_ts = np.arange(n, dtype=np.int64)
        trade_price = np.clip(50.0 + np.cumsum(rng.normal(0, 1.5, size=n)), 1.0, None)
        k = int(rng.integers(0, 6))
        if k:
            change_idx = np.unique(rng.integers(0, n, size=k))
            schedule_ts = trade_ts[change_idx]
            schedule_target = rng.integers(-2, 3, size=len(change_idx)).astype(float)
        else:
            schedule_ts = np.array([], dtype=np.int64)
            schedule_target = np.array([])
        rust = run_schedule_replay(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=5.0, use_rust=True)
        reference = replay_schedule_reference(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps=5.0)
        assert_parity(reference, rust, tol=1e-9)
