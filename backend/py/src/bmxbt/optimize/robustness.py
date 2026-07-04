"""Parameter-space robustness scoring (AUDIT.md Phase 10).

Ranking a parameter sweep by raw in-sample metric rewards spiky, overfit points.
A point's *robustness* is the median of its metric over itself plus its immediate
grid neighbours (points differing by one adjacent step in exactly one parameter):
a spike surrounded by poor neighbours scores low, while a broad plateau scores
high. Rank by ``robust_<metric>`` to favour stable regions over in-sample spikes.
"""

from __future__ import annotations

from statistics import median
from typing import Any, Dict, List, Sequence


def _is_number(value: Any) -> bool:
    # Exclude bools and NaN (NaN != NaN).
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def annotate_neighbor_robustness(
    rows: List[Dict[str, Any]],
    param_names: Sequence[str],
    metric_keys: Sequence[str],
) -> List[Dict[str, Any]]:
    """Annotate each grid row in-place with ``robust_<metric>`` = the median of
    that metric over the row and its immediate grid neighbours. NaN metric values
    are excluded from the median; a point with no numeric samples gets NaN."""
    params = list(param_names)
    if not rows or not params:
        return rows

    axes = {p: sorted({row[p] for row in rows if p in row}) for p in params}
    positions = {p: {value: idx for idx, value in enumerate(axes[p])} for p in params}

    def grid_key(row: Dict[str, Any]) -> tuple:
        return tuple(row.get(p) for p in params)

    by_key = {grid_key(row): row for row in rows}

    for row in rows:
        neighbours = [row]
        base = grid_key(row)
        for param_index, param in enumerate(params):
            values = axes[param]
            current = row.get(param)
            if current not in positions[param]:
                continue
            idx = positions[param][current]
            for step in (-1, 1):
                neighbour_idx = idx + step
                if 0 <= neighbour_idx < len(values):
                    candidate = list(base)
                    candidate[param_index] = values[neighbour_idx]
                    neighbour = by_key.get(tuple(candidate))
                    if neighbour is not None:
                        neighbours.append(neighbour)
        for metric in metric_keys:
            samples = [float(n[metric]) for n in neighbours if _is_number(n.get(metric))]
            row[f"robust_{metric}"] = float(median(samples)) if samples else float("nan")
    return rows
