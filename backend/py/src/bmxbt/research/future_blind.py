"""Does a decision change when the future changes? If it does, it has seen the future.

The same code runs again on data in which everything after a moment T is gone, then replaced by
nonsense. Whatever was decided up to T must be identical. This needs no list of known mistakes: it
finds whole-sample statistics, back-filled gaps, bars used before they close, labels used as
features and rules that depend on where the data ends.

``known_at`` is the first moment at which a row could be used. For a bar that is its close, not the
opening time by which bars are usually stamped.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import polars as pl


class FutureUsed(ValueError):
    """A decision changed although only later data was altered."""


@dataclass(frozen=True)
class Frame:
    """Rows and the moment from which each could be used, oldest first."""

    data: pd.DataFrame
    known_at: np.ndarray

    def __post_init__(self) -> None:
        if len(self.data) != len(self.known_at):
            raise ValueError("every row needs its known_at")
        if len(self.known_at) > 1 and np.diff(self.known_at).min() < 0:
            raise ValueError("rows must be in the order in which they became known")


#: Builds decisions from the frames: one row each, with the moment of the decision in ``ts``.
Decide = Callable[[Mapping[str, pd.DataFrame]], pd.DataFrame]


def assert_blind(
    decide: Decide,
    frames: Mapping[str, Frame],
    *,
    cuts: int = 8,
    seed: int = 0,
    fixed: Sequence[str] = ("ts", "bar_ts", "bucket_ts"),
) -> None:
    """Raise FutureUsed if any decision up to a cut depends on what comes after it.

    ``fixed`` names columns that say when a row was: the clock runs on in every future.
    """
    if cuts < 1:
        raise ValueError("cuts must be positive")
    rng = np.random.default_rng(seed)
    full = _decisions(decide({name: frame.data for name, frame in frames.items()}))
    moments = np.unique(np.concatenate([frame.known_at for frame in frames.values()]))[:-1]
    if not len(moments):
        raise ValueError("a check needs at least two moments of data")
    decided = moments[np.isin(moments, full["ts"].to_numpy())]
    half = min(len(decided), (cuts + 1) // 2)
    chosen = set(rng.choice(decided, half, replace=False).tolist()) if half else set()
    chosen |= set(rng.choice(moments, min(len(moments), cuts - half), replace=False).tolist())
    for moment in sorted(chosen):
        for change, alter in (("removed", _cut), ("scrambled", _scramble)):
            other = {name: alter(frame, moment, fixed, rng) for name, frame in frames.items()}
            detail = _difference(full, _decisions(decide(other)), moment)
            if detail is not None:
                raise FutureUsed(
                    f"a decision up to {moment} changed when only later data was {change}: {detail}"
                )


def assert_orders_blind(
    orders_of: Callable[[pl.DataFrame], list[Any]],
    bars: pl.DataFrame,
    bar_ms: int,
    stamp: str = "bar_ts",
) -> None:
    """The same for a function that turns polars rows into orders. A row is known ``bar_ms`` after
    its ``stamp``: a bar at its close, a trade (0) at once."""
    bars = bars.sort(stamp)
    if bars.height < 2:
        return
    known_at = bars.get_column(stamp).to_numpy() + bar_ms

    def decide(frames: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
        orders = orders_of(pl.from_pandas(frames["bars"]))
        rows = [(int(order.ts), int(order.side), float(order.qty)) for order in orders]
        return pd.DataFrame(rows, columns=["ts", "side", "qty"])

    assert_blind(decide, {"bars": Frame(bars.to_pandas(), known_at)})


def _cut(frame: Frame, moment: int, fixed: Sequence[str], rng: np.random.Generator) -> pd.DataFrame:
    return frame.data.iloc[: int(np.searchsorted(frame.known_at, moment, side="right"))].copy()


def _scramble(
    frame: Frame, moment: int, fixed: Sequence[str], rng: np.random.Generator
) -> pd.DataFrame:
    """The same past; later rows in random order, their numbers scaled row by row."""
    n = int(np.searchsorted(frame.known_at, moment, side="right"))
    order = np.concatenate([np.arange(n), n + rng.permutation(len(frame.data) - n)])
    out = frame.data.iloc[order].reset_index(drop=True)
    factor = np.ones(len(out))
    factor[n:] = np.exp(rng.normal(0.0, 0.1, len(out) - n))
    for name in out.columns:
        if name in fixed:
            out[name] = frame.data[name].to_numpy()
        elif pd.api.types.is_float_dtype(out[name]):
            out[name] = out[name].to_numpy() * factor
    out.index = frame.data.index
    return out


def _decisions(table: pd.DataFrame) -> pd.DataFrame:
    if "ts" not in table.columns:
        raise ValueError("decisions need a column ts, the moment of each decision")
    return table.sort_values("ts", kind="stable").reset_index(drop=True)


def _difference(full: pd.DataFrame, other: pd.DataFrame, moment: int) -> str | None:
    before, after = (t[t["ts"] <= moment].reset_index(drop=True) for t in (full, other))
    if len(before) != len(after):
        return f"{len(before)} decisions became {len(after)}"
    for name in before.columns:
        ours, theirs = before[name].to_numpy(), after[name].to_numpy()
        if np.issubdtype(ours.dtype, np.floating):
            same = np.isclose(ours, theirs.astype(float), rtol=1e-9, atol=1e-12, equal_nan=True)
        else:
            same = ours == theirs
        if not np.all(same):
            row = int(np.flatnonzero(~same)[0])
            return f"{name} at {before['ts'].iloc[row]}: {ours[row]} became {theirs[row]}"
    return None
