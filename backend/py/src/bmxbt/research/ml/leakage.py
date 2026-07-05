"""Pre-train leakage checks (AUDIT.md Phase 8 non-negotiable #2).

Two guards that must run before any model is trusted:
  * ``check_feature_leakage``: no feature may correlate with the forward return
    above a high threshold -- such a feature IS (a transform of) the label. A
    deliberately leaky canary feature must be caught (tested).
  * ``shuffled_label_auc``: AUC against shuffled labels must sit near 0.5; a
    high value signals leakage in the evaluation itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence

import numpy as np


@dataclass
class LeakageReport:
    leaky_features: List[str] = field(default_factory=list)
    correlations: Dict[str, float] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.leaky_features


def check_feature_leakage(
    features: np.ndarray,
    feature_names: Sequence[str],
    forward_return: np.ndarray,
    *,
    threshold: float = 0.95,
) -> LeakageReport:
    """Flag any feature whose |correlation| with the forward return is >= threshold.
    ``features`` is a 2-D array (rows=samples, cols=features)."""
    features = np.asarray(features, dtype=float)
    fr = np.asarray(forward_return, dtype=float)
    report = LeakageReport()
    for j, name in enumerate(feature_names):
        col = features[:, j]
        mask = np.isfinite(col) & np.isfinite(fr)
        if mask.sum() < 3 or np.std(col[mask]) == 0 or np.std(fr[mask]) == 0:
            report.correlations[name] = float("nan")
            continue
        corr = float(np.corrcoef(col[mask], fr[mask])[0, 1])
        report.correlations[name] = corr
        if np.isfinite(corr) and abs(corr) >= threshold:
            report.leaky_features.append(name)
    return report


def assert_no_leakage(report: LeakageReport) -> None:
    """Refuse to proceed to training when the checker caught a leaky feature."""
    if not report.passed:
        raise ValueError(f"leakage checker caught leaky features: {report.leaky_features}")


def _rankdata(values: np.ndarray) -> np.ndarray:
    """1-based average ranks (ties share the mean rank)."""
    order = np.argsort(values, kind="stable")
    ranks = np.empty(len(values), dtype=float)
    sorted_values = values[order]
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j + 1 < n and sorted_values[j + 1] == sorted_values[i]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def binary_auc(scores: np.ndarray, labels: np.ndarray) -> float:
    """AUC via the Mann-Whitney rank statistic; labels in {0, 1}. NaN if a class
    is absent."""
    scores = np.asarray(scores, dtype=float)
    labels = np.asarray(labels)
    n_pos = int((labels == 1).sum())
    n_neg = int((labels == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = _rankdata(scores)
    return float((ranks[labels == 1].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def shuffled_label_auc(scores: np.ndarray, labels: np.ndarray, *, seed: int = 0) -> float:
    """AUC of fixed scores against a random permutation of the labels; should be
    ~0.5 for any scores (a large deviation implies evaluation leakage)."""
    rng = np.random.default_rng(seed)
    shuffled = np.asarray(labels).copy()
    rng.shuffle(shuffled)
    return binary_auc(scores, shuffled)
