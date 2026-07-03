from __future__ import annotations

import numpy as np

from ms_sop21.model.online_logistic import OnlineLogisticFTRL


def test_online_logistic_probability_improves_for_positive_label() -> None:
    m = OnlineLogisticFTRL(dim=3, alpha=0.2, beta=1.0, l1=0.0, l2=1e-6)
    x = np.array([1.0, 0.5, -0.2], dtype=np.float64)

    p0 = m.predict_proba(x)
    for _ in range(200):
        m.update(x=x, y=1)
    p1 = m.predict_proba(x)

    assert p1 > p0
    assert p1 > 0.7


def test_online_logistic_updates_weights_nonzero() -> None:
    m = OnlineLogisticFTRL(dim=2, alpha=0.1, beta=1.0, l1=0.0, l2=1e-6)
    x = np.array([2.0, -1.0], dtype=np.float64)
    _ = m.update(x=x, y=1)

    w, b = m.get_weights()
    assert abs(float(w[0])) > 0
    assert abs(b) >= 0
