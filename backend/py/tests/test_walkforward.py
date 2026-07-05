"""Tests for nested walk-forward + test-only reporting (AUDIT.md Phase 10 / Stage 4)."""

from __future__ import annotations

import pytest

from bmxbt.optimize.walkforward import (
    assert_test_split_only,
    filter_test_split,
    make_walkforward_folds,
    select_and_report,
)


def test_folds_are_ordered_purged_and_in_bounds() -> None:
    folds = make_walkforward_folds(0, 300_000, n_folds=3, train_frac=0.6, val_frac=0.2, embargo_ms=1000)
    assert len(folds) == 3
    for fold in folds:
        # Strict time order: train < val < test, no lookahead.
        assert fold.train.start < fold.train.end
        assert fold.train.end <= fold.val.start  # embargo gap
        assert fold.val.end <= fold.test.start  # embargo gap
        assert fold.test.start < fold.test.end
        assert fold.train.start >= 0 and fold.test.end <= 300_000
    # Folds tile the period without their test windows overlapping.
    for a, b in zip(folds, folds[1:]):
        assert a.test.end <= b.train.start


def test_embargo_creates_gaps() -> None:
    fold = make_walkforward_folds(0, 100_000, n_folds=1, train_frac=0.5, val_frac=0.25, embargo_ms=5000)[0]
    assert fold.val.start - fold.train.end == 5000
    assert fold.test.start - fold.val.end == 5000


def test_invalid_fractions_raise() -> None:
    with pytest.raises(ValueError):
        make_walkforward_folds(0, 100_000, n_folds=1, train_frac=0.8, val_frac=0.3)  # no room for test
    with pytest.raises(ValueError):
        make_walkforward_folds(100, 100, n_folds=1)  # empty period


def test_selection_uses_val_not_test() -> None:
    # Param A wins on validation but is mediocre on test; param B is the reverse.
    # Selection must pick A (by val) and report A's test -- never peek at test.
    fold_results = [
        {
            "A": {"val": 2.0, "test": 0.5},
            "B": {"val": 1.0, "test": 9.0},
        }
    ]
    report = select_and_report(fold_results, direction="max")
    assert report["per_fold"][0]["param_id"] == "A"
    assert report["per_fold"][0]["test"] == 0.5
    assert report["robust_test"] == 0.5


def test_robust_test_is_fold_min() -> None:
    fold_results = [
        {"A": {"val": 1.0, "test": 3.0}},
        {"A": {"val": 1.0, "test": 1.0}},  # worst fold
        {"A": {"val": 1.0, "test": 2.0}},
    ]
    report = select_and_report(fold_results)
    assert report["robust_test"] == 1.0  # min across folds
    assert report["mean_test"] == pytest.approx(2.0)
    assert report["folds_reported"] == 3


def test_report_generator_refuses_non_test_split() -> None:
    with pytest.raises(ValueError, match="non-test-split"):
        assert_test_split_only([{"split": "test", "sharpe": 1.0}, {"split": "val", "sharpe": 5.0}])
    # test-only passes
    assert_test_split_only([{"split": "test", "sharpe": 1.0}])


def test_filter_test_split() -> None:
    records = [
        {"split": "train", "x": 1},
        {"split": "val", "x": 2},
        {"split": "test", "x": 3},
    ]
    kept = filter_test_split(records)
    assert len(kept) == 1
    assert kept[0]["x"] == 3
