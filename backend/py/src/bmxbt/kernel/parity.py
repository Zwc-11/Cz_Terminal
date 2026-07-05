"""Parity gate for replay-kernel implementations (AUDIT.md Phase 7 stage 4).

A candidate kernel (vectorized Python, or Rust) may only replace the reference
once ``assert_parity`` confirms its blotter and equity match to 1e-9. The same
harness validates the Rust kernel against the Python reference before it can
become the default.
"""

from __future__ import annotations

import numpy as np

from bmxbt.kernel.schedule_replay import ScheduleReplayResult


def _check_array(name: str, a: np.ndarray, b: np.ndarray, tol: float, *, exact: bool = False) -> None:
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        raise AssertionError(f"parity: {name} shape {a.shape} != {b.shape}")
    if a.size == 0:
        return
    if exact:
        if not np.array_equal(a, b):
            raise AssertionError(f"parity: {name} arrays differ")
        return
    max_diff = float(np.max(np.abs(a.astype(float) - b.astype(float))))
    if max_diff > tol:
        raise AssertionError(f"parity: {name} max diff {max_diff:.3e} > tol {tol:.1e}")


def assert_parity(
    reference: ScheduleReplayResult,
    candidate: ScheduleReplayResult,
    *,
    tol: float = 1e-9,
) -> None:
    """Raise AssertionError unless candidate matches reference within ``tol``."""
    _check_array("equity", reference.equity, candidate.equity, tol)
    _check_array("position", reference.position, candidate.position, tol)
    _check_array("fills_ts", reference.fills_ts, candidate.fills_ts, tol, exact=True)
    _check_array("fills_qty", reference.fills_qty, candidate.fills_qty, tol)
    _check_array("fills_price", reference.fills_price, candidate.fills_price, tol)
    _check_array("fills_fee", reference.fills_fee, candidate.fills_fee, tol)
    if abs(reference.total_return - candidate.total_return) > tol:
        raise AssertionError(
            f"parity: total_return {reference.total_return} != {candidate.total_return}"
        )
    if abs(reference.fees_paid - candidate.fees_paid) > tol:
        raise AssertionError(f"parity: fees_paid {reference.fees_paid} != {candidate.fees_paid}")
