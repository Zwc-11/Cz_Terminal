"""Nested walk-forward selection + test-only reporting (AUDIT.md Phase 10).

The only defensible optimizer numbers are out-of-sample: split the period into
contiguous, purged train/val/test folds; inside each fold search on train, select
on val, and report on test. ``select_and_report`` picks the best-on-val parameter
and reports its test metric; ``assert_test_split_only`` is the guard that makes the
report generator refuse any non-test-split number.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional


@dataclass(frozen=True)
class Split:
    start: int
    end: int


@dataclass(frozen=True)
class WalkForwardFold:
    index: int
    train: Split
    val: Split
    test: Split


def make_walkforward_folds(
    start_ms: int,
    end_ms: int,
    n_folds: int,
    *,
    train_frac: float = 0.6,
    val_frac: float = 0.2,
    embargo_ms: int = 0,
) -> List[WalkForwardFold]:
    """Tile [start, end] into ``n_folds`` contiguous folds; within each fold lay
    out train | (embargo) | val | (embargo) | test in strict time order so a test
    window never precedes its own train/val (no lookahead). The embargo purges
    overlap between splits. Raises if a fold is too small for the requested layout.
    """
    if n_folds < 1:
        raise ValueError("n_folds must be >= 1")
    if train_frac <= 0 or val_frac <= 0 or train_frac + val_frac >= 1.0:
        raise ValueError("train_frac and val_frac must be > 0 and leave room for test")
    total = end_ms - start_ms
    if total <= 0:
        raise ValueError("end_ms must be after start_ms")
    if embargo_ms < 0:
        raise ValueError("embargo_ms must be >= 0")

    fold_span = total // n_folds
    folds: List[WalkForwardFold] = []
    for i in range(n_folds):
        fold_start = start_ms + i * fold_span
        fold_end = fold_start + fold_span if i < n_folds - 1 else end_ms
        span = fold_end - fold_start
        train_end = fold_start + int(span * train_frac)
        val_start = train_end + embargo_ms
        val_end = val_start + int(span * val_frac)
        test_start = val_end + embargo_ms
        test_end = fold_end
        if not (fold_start < train_end <= val_start < val_end <= test_start < test_end):
            raise ValueError(
                f"fold {i} too small for train_frac/val_frac/embargo "
                f"(span={span}, embargo={embargo_ms})"
            )
        folds.append(
            WalkForwardFold(
                index=i,
                train=Split(fold_start, train_end),
                val=Split(val_start, val_end),
                test=Split(test_start, test_end),
            )
        )
    return folds


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def select_and_report(
    fold_results: List[Dict[str, Dict[str, float]]],
    *,
    direction: str = "max",
) -> Dict[str, Any]:
    """For each fold pick the parameter with the best VALIDATION metric and report
    its TEST metric -- selection never peeks at test.

    ``fold_results`` is one dict per fold mapping ``param_id -> {"val": .., "test": ..}``.
    Returns per-fold selections plus ``robust_test`` (fold-min, the conservative
    out-of-sample estimate) and ``mean_test``.
    """
    per_fold: List[Dict[str, Any]] = []
    for i, params in enumerate(fold_results):
        best_pid: Optional[str] = None
        best_val: Optional[float] = None
        for pid, splits in params.items():
            val = splits.get("val")
            if not _is_number(val):
                continue
            if best_val is None:
                best_val = float(val)
                best_pid = pid
                continue
            better = (val > best_val) if direction == "max" else (val < best_val)
            if better:
                best_val = float(val)
                best_pid = pid
        if best_pid is None:
            continue
        test = params[best_pid].get("test")
        per_fold.append({"fold": i, "param_id": best_pid, "test": test})

    tests = [row["test"] for row in per_fold if _is_number(row["test"])]
    return {
        "per_fold": per_fold,
        "robust_test": min(tests) if tests else float("nan"),
        "mean_test": (sum(tests) / len(tests)) if tests else float("nan"),
        "folds_reported": len(per_fold),
    }


def assert_test_split_only(records: Iterable[Dict[str, Any]]) -> None:
    """Guard for the report generator: raise if any record is not a test-split
    result. Enforces that only out-of-sample numbers reach a report."""
    for record in records:
        split = record.get("split")
        if split != "test":
            raise ValueError(
                f"report generator refuses non-test-split result (split={split!r})"
            )


def filter_test_split(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return only the test-split records (the reportable subset)."""
    return [record for record in records if record.get("split") == "test"]
