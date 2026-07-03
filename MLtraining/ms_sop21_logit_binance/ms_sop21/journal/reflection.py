from __future__ import annotations

import numpy as np


def contribution_report(
    weights: np.ndarray,
    feature_names: list[str],
    z_vec: np.ndarray,
    top_n: int = 8,
) -> dict:
    contrib = weights * z_vec
    entries = [(feature_names[i], float(contrib[i])) for i in range(len(feature_names))]

    pos = sorted([x for x in entries if x[1] > 0], key=lambda x: x[1], reverse=True)[:top_n]
    neg = sorted([x for x in entries if x[1] < 0], key=lambda x: x[1])[:top_n]

    return {
        "top_positive": [{"feature": k, "contribution": v} for k, v in pos],
        "top_negative": [{"feature": k, "contribution": v} for k, v in neg],
    }
