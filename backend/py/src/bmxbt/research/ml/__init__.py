"""Offline ML research primitives (AUDIT.md Phase 8 / Phase 18 Stage 5).

Anti-leakage by construction: labels carry ``resolve_ts`` (when the outcome is
known), cross-validation purges any training sample whose label overlaps a test
fold, a leakage checker runs before training, and nothing counts as a result
unless it clears the baseline gauntlet out-of-sample.
"""

from bmxbt.research.ml.baselines import (
    always_flat_prediction,
    beats_baselines,
    logistic_baseline,
    random_prediction,
)
from bmxbt.research.ml.cv import purged_kfold_indices
from bmxbt.research.ml.labels import LabelSet, forward_return_labels, triple_barrier_labels
from bmxbt.research.ml.leakage import LeakageReport, check_feature_leakage, shuffled_label_auc

__all__ = [
    "LabelSet",
    "forward_return_labels",
    "triple_barrier_labels",
    "purged_kfold_indices",
    "LeakageReport",
    "check_feature_leakage",
    "shuffled_label_auc",
    "always_flat_prediction",
    "random_prediction",
    "logistic_baseline",
    "beats_baselines",
]
