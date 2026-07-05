"""Purged, embargoed K-fold cross-validation (AUDIT.md Phase 8 non-negotiable #1).

Standard K-fold leaks in time-series ML: a training sample whose label resolves
inside a test fold has seen the future. Here each test fold is a contiguous slice
of (time-ordered, resolved) samples, and any training sample whose label interval
[event_ts, resolve_ts] overlaps the test fold's span -- plus an embargo after it --
is purged. Only resolved samples (with a real label) participate.
"""

from __future__ import annotations

from typing import List, Tuple

import numpy as np


def purged_kfold_indices(
    event_ts: np.ndarray,
    resolve_ts: np.ndarray,
    n_splits: int,
    *,
    embargo_ms: int = 0,
) -> List[Tuple[np.ndarray, np.ndarray]]:
    """Return ``[(train_idx, test_idx), ...]`` for each fold. train_idx excludes any
    sample whose [event_ts, resolve_ts] interval overlaps the test span + embargo."""
    if n_splits < 2:
        raise ValueError("n_splits must be >= 2")
    if embargo_ms < 0:
        raise ValueError("embargo_ms must be >= 0")
    event_ts = np.asarray(event_ts, dtype=np.int64)
    resolve_ts = np.asarray(resolve_ts, dtype=np.int64)

    resolved = np.where(resolve_ts >= 0)[0]
    if len(resolved) < n_splits:
        raise ValueError("not enough resolved samples for the requested n_splits")

    order = resolved[np.argsort(event_ts[resolved], kind="stable")]
    folds: List[Tuple[np.ndarray, np.ndarray]] = []
    for test_order in np.array_split(order, n_splits):
        if len(test_order) == 0:
            continue
        test_set = {int(i) for i in test_order}
        test_start = int(event_ts[test_order].min())
        test_end = int(resolve_ts[test_order].max())  # resolved -> always >= 0
        embargo_end = test_end + embargo_ms

        train_idx: List[int] = []
        for raw in resolved:
            i = int(raw)
            if i in test_set:
                continue
            interval_start = int(event_ts[i])
            interval_end = int(resolve_ts[i])
            # Purge if [interval_start, interval_end] overlaps [test_start, embargo_end].
            if interval_start <= embargo_end and interval_end >= test_start:
                continue
            train_idx.append(i)
        folds.append(
            (
                np.array(sorted(train_idx), dtype=int),
                np.array(sorted(test_set), dtype=int),
            )
        )
    return folds
