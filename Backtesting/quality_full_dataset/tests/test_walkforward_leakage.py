"""Label-quarantine + leakage canary tests (AUDIT.md Phase 19 action #8).

features.py is loaded directly by path so this test only needs numpy + pandas
(not the full pipeline, which pulls in matplotlib / bmxbt / common via __init__).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_FEATURES_PATH = Path(__file__).resolve().parents[1] / "features.py"
_spec = importlib.util.spec_from_file_location("qf_features_under_test", _FEATURES_PATH)
features = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(features)


def _synthetic_bars(n: int = 500, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, size=n)))
    return pd.DataFrame(
        {
            "ts": np.arange(n, dtype=np.int64) * 60_000,
            "open": close,
            "high": close * 1.001,
            "low": close * 0.999,
            "close": close,
            "volume": rng.uniform(1.0, 10.0, size=n),
        }
    )


def test_feature_frame_excludes_label() -> None:
    feat = features._build_feature_frame(_synthetic_bars())
    assert "ret_fwd_1" not in feat.columns


def test_build_labels_shape_and_values() -> None:
    bars = _synthetic_bars()
    labels = features._build_labels(bars)
    assert list(labels.columns) == ["ts", "ret_fwd_1"]
    assert len(labels) == len(bars)
    close = bars["close"].to_numpy()
    assert labels["ret_fwd_1"].to_numpy()[0] == pytest.approx(np.log(close[1] / close[0]))


def test_canary_passes_on_clean_features() -> None:
    bars = _synthetic_bars()
    feat = features._build_feature_frame(bars)
    labels = features._build_labels(bars)
    # ret_1 is present and equals the label shifted +1 (a PAST value); the canary
    # must NOT flag it, and no other genuine feature encodes the future.
    assert "ret_1" in feat.columns
    features._assert_no_label_leakage(feat, labels["ret_fwd_1"].to_numpy())


def test_canary_catches_injected_future_leak() -> None:
    bars = _synthetic_bars()
    feat = features._build_feature_frame(bars).copy()
    labels = features._build_labels(bars)
    fwd = labels["ret_fwd_1"]
    # AUDIT canary: inject a feature equal to ret_fwd_1 shifted -1 (further future).
    feat["leaky"] = fwd.shift(-1).fillna(0.0).to_numpy()
    with pytest.raises(ValueError, match="Label leakage"):
        features._assert_no_label_leakage(feat, fwd.to_numpy())


def test_canary_catches_exact_label_as_feature() -> None:
    bars = _synthetic_bars()
    feat = features._build_feature_frame(bars).copy()
    labels = features._build_labels(bars)
    fwd = labels["ret_fwd_1"]
    feat["leaky"] = fwd.to_numpy()  # feature == label exactly
    with pytest.raises(ValueError, match="Label leakage"):
        features._assert_no_label_leakage(feat, fwd.to_numpy())
