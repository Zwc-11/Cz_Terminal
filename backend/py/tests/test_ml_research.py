"""Tests for the Stage 5 anti-leakage ML primitives (AUDIT.md Phase 8)."""

from __future__ import annotations

import numpy as np
import pytest

from bmxbt.research.ml.baselines import (
    always_flat_prediction,
    beats_baselines,
    logistic_baseline,
    random_prediction,
)
from bmxbt.research.ml.cv import purged_kfold_indices
from bmxbt.research.ml.labels import forward_return_labels, triple_barrier_labels
from bmxbt.research.ml.leakage import (
    assert_no_leakage,
    binary_auc,
    check_feature_leakage,
    shuffled_label_auc,
)


# --------------------------------------------------------------------------- #
# Labels carry resolve_ts
# --------------------------------------------------------------------------- #

def test_forward_return_labels_resolve_ts() -> None:
    ts = np.array([0, 1000, 2000, 3000], dtype=np.int64)
    close = np.array([100.0, 110.0, 90.0, 95.0])
    labels = forward_return_labels(ts, close, horizon=1)
    assert labels.label[0] == 1.0 and labels.resolve_ts[0] == 1000  # up next bar
    assert labels.label[1] == -1.0 and labels.resolve_ts[1] == 2000  # down next bar
    assert labels.resolve_ts[3] == -1  # last bar unresolved
    assert not labels.resolved_mask()[3]


def test_triple_barrier_resolves_at_touch() -> None:
    ts = np.arange(6, dtype=np.int64) * 1000
    # From 100: rises to 106 (>+5%) at index 2 -> up barrier, resolve_ts = ts[2].
    close = np.array([100.0, 103.0, 106.0, 100.0, 100.0, 100.0])
    labels = triple_barrier_labels(ts, close, up_pct=0.05, down_pct=0.05, max_horizon=5)
    assert labels.label[0] == 1.0
    assert labels.resolve_ts[0] == 2000


def test_triple_barrier_timeout_is_zero() -> None:
    ts = np.arange(4, dtype=np.int64) * 1000
    close = np.array([100.0, 100.5, 99.5, 100.2])  # never hits +/-5%
    labels = triple_barrier_labels(ts, close, up_pct=0.05, down_pct=0.05, max_horizon=3)
    assert labels.label[0] == 0.0
    assert labels.resolve_ts[0] == 3000  # timeout bar


# --------------------------------------------------------------------------- #
# Purged K-fold CV
# --------------------------------------------------------------------------- #

def _labelled_series(n: int = 30, horizon: int = 3):
    ts = np.arange(n, dtype=np.int64) * 1000
    rng = np.random.default_rng(1)
    close = 100.0 + np.cumsum(rng.normal(0, 1, size=n))
    labels = forward_return_labels(ts, close, horizon=horizon)
    return ts, labels


def test_purged_kfold_has_no_resolve_ts_overlap() -> None:
    ts, labels = _labelled_series()
    folds = purged_kfold_indices(ts, labels.resolve_ts, n_splits=3, embargo_ms=0)
    assert len(folds) == 3
    for train_idx, test_idx in folds:
        test_start = int(ts[test_idx].min())
        test_end = int(labels.resolve_ts[test_idx].max())
        for i in train_idx:
            ev = int(ts[i])
            rs = int(labels.resolve_ts[i])
            # No train sample's [event, resolve] interval overlaps the test span.
            assert not (ev <= test_end and rs >= test_start)


def test_purged_kfold_test_folds_partition_resolved() -> None:
    ts, labels = _labelled_series()
    folds = purged_kfold_indices(ts, labels.resolve_ts, n_splits=3)
    resolved = set(int(i) for i in np.where(labels.resolve_ts >= 0)[0])
    covered = set()
    for _, test_idx in folds:
        test_set = set(int(i) for i in test_idx)
        assert covered.isdisjoint(test_set)  # folds are disjoint
        covered |= test_set
    assert covered == resolved  # every resolved sample is tested exactly once


def test_embargo_does_not_grow_train() -> None:
    ts, labels = _labelled_series()
    no_embargo = purged_kfold_indices(ts, labels.resolve_ts, n_splits=3, embargo_ms=0)
    with_embargo = purged_kfold_indices(ts, labels.resolve_ts, n_splits=3, embargo_ms=5000)
    for (train_a, _), (train_b, _) in zip(no_embargo, with_embargo):
        assert len(train_b) <= len(train_a)


# --------------------------------------------------------------------------- #
# Leakage checker + canary
# --------------------------------------------------------------------------- #

def test_leakage_canary_is_caught() -> None:
    rng = np.random.default_rng(2)
    n = 200
    fr = rng.normal(0, 0.01, size=n)
    clean = rng.normal(0, 1, size=n)
    leaky = fr.copy()  # canary: a feature that IS the forward return
    features = np.column_stack([clean, leaky])
    report = check_feature_leakage(features, ["clean", "leaky"], fr, threshold=0.95)
    assert "leaky" in report.leaky_features
    assert "clean" not in report.leaky_features
    assert not report.passed
    with pytest.raises(ValueError, match="leaky"):
        assert_no_leakage(report)


def test_clean_features_pass_leakage_check() -> None:
    rng = np.random.default_rng(3)
    n = 300
    fr = rng.normal(0, 0.01, size=n)
    features = rng.normal(0, 1, size=(n, 3))  # independent of fr
    report = check_feature_leakage(features, ["a", "b", "c"], fr)
    assert report.passed


def test_binary_auc_perfect_and_reversed() -> None:
    labels = np.array([0, 0, 1, 1])
    assert binary_auc(np.array([0.1, 0.2, 0.8, 0.9]), labels) == 1.0
    assert binary_auc(np.array([0.9, 0.8, 0.2, 0.1]), labels) == 0.0


def test_shuffled_label_auc_near_half() -> None:
    rng = np.random.default_rng(4)
    n = 600
    scores = rng.random(n)
    labels = (rng.random(n) > 0.5).astype(int)
    auc = shuffled_label_auc(scores, labels, seed=7)
    assert 0.42 < auc < 0.58  # no real signal -> near 0.5


# --------------------------------------------------------------------------- #
# Baseline gauntlet
# --------------------------------------------------------------------------- #

def test_always_flat_auc_is_half() -> None:
    labels = np.array([0, 1, 0, 1, 1, 0])
    assert binary_auc(always_flat_prediction(len(labels)), labels) == 0.5


def test_random_prediction_reproducible() -> None:
    assert np.allclose(random_prediction(10, seed=1), random_prediction(10, seed=1))


def test_logistic_baseline_learns_separable_signal() -> None:
    rng = np.random.default_rng(5)
    n = 200
    signal = rng.normal(size=n)
    noise = rng.normal(size=n)
    y = (signal > 0).astype(float)
    x = np.column_stack([signal, noise])
    scores = logistic_baseline(x[:100], y[:100], x[100:])
    assert binary_auc(scores, y[100:]) > 0.9  # learns the separable feature


def test_beats_baselines_gauntlet() -> None:
    baselines = {"always_flat": 0.5, "random": 0.5, "logistic": 0.6}
    assert beats_baselines(0.7, baselines) is True  # beats all three
    assert beats_baselines(0.55, baselines) is False  # loses to logistic 0.6
    assert beats_baselines(0.5, baselines) is False  # ties always-flat
    assert beats_baselines(0.9, {}) is False  # no baselines to clear
