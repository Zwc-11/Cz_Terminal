from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import polars as pl


def _select_bar_ts(df: pl.DataFrame, bars: int) -> list[int]:
    bar_ts = df.get_column("bar_ts").unique().sort()
    if bars > 0 and bar_ts.len() > bars:
        bar_ts = bar_ts.tail(bars)
    return [int(val) for val in bar_ts.to_list()]


def _plot_candles(ax, bars: pl.DataFrame, bar_ts: list[int]) -> None:
    bars = bars.filter(pl.col("bar_ts").is_in(bar_ts)).sort("bar_ts")
    ts_to_idx = {ts: idx for idx, ts in enumerate(bar_ts)}
    for row in bars.iter_rows(named=True):
        idx = ts_to_idx.get(int(row["bar_ts"]))
        if idx is None:
            continue
        open_px = float(row["open"])
        close_px = float(row["close"])
        high_px = float(row["high"])
        low_px = float(row["low"])
        color = "#26a69a" if close_px >= open_px else "#ef5350"
        ax.plot([idx, idx], [low_px, high_px], color=color, linewidth=1.0)
        body_low = min(open_px, close_px)
        body_height = max(abs(close_px - open_px), 0.0001)
        rect = Rectangle(
            (idx - 0.3, body_low),
            0.6,
            body_height,
            facecolor=color,
            edgecolor=color,
            linewidth=0.5,
        )
        ax.add_patch(rect)
    ax.set_xlim(-0.5, len(bar_ts) - 0.5)
    ax.set_xlabel("Bars")
    ax.set_title("Price Bars")
    if bar_ts:
        step = max(1, len(bar_ts) // 6)
        ticks = list(range(0, len(bar_ts), step))
        labels = [
            datetime.utcfromtimestamp(bar_ts[i] / 1000).strftime("%m-%d %H:%M")
            for i in ticks
        ]
        ax.set_xticks(ticks)
        ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=7)


def _build_footprint_grid(
    df: pl.DataFrame, bar_ts: list[int]
) -> tuple[np.ndarray, list[float]]:
    df = df.filter(pl.col("bar_ts").is_in(bar_ts)).sort(["bar_ts", "price_level"])
    price_levels = sorted(df.get_column("price_level").unique().to_list())
    level_to_idx = {lvl: idx for idx, lvl in enumerate(price_levels)}
    ts_to_idx = {ts: idx for idx, ts in enumerate(bar_ts)}
    grid = np.zeros((len(price_levels), len(bar_ts)), dtype=float)
    for row in df.iter_rows(named=True):
        r_idx = level_to_idx[float(row["price_level"])]
        c_idx = ts_to_idx[int(row["bar_ts"])]
        grid[r_idx, c_idx] = float(row["ask_vol"]) - float(row["bid_vol"])
    return grid, price_levels


def _annotate_cells(
    ax,
    df: pl.DataFrame,
    bar_ts: list[int],
    price_levels: list[float],
    mode: str,
) -> None:
    ts_to_idx = {ts: idx for idx, ts in enumerate(bar_ts)}
    level_to_idx = {lvl: idx for idx, lvl in enumerate(price_levels)}
    has_counts = "bid_count" in df.columns and "ask_count" in df.columns
    for row in df.iter_rows(named=True):
        r_idx = level_to_idx[float(row["price_level"])]
        c_idx = ts_to_idx[int(row["bar_ts"])]
        if mode == "count" and has_counts:
            text = f"{row['ask_count']}\n{row['bid_count']}"
        elif mode == "both" and has_counts:
            text = f"{row['ask_count']}|{row['ask_vol']:.0f}\n{row['bid_count']}|{row['bid_vol']:.0f}"
        else:
            text = f"{row['ask_vol']:.0f}\n{row['bid_vol']:.0f}"
        ax.text(
            c_idx,
            price_levels[r_idx],
            text,
            ha="center",
            va="center",
            fontsize=6,
            color="white",
        )


def plot_footprint(
    footprint: pl.DataFrame,
    bars: int = 100,
    output_path: Optional[Path] = None,
    bars_df: Optional[pl.DataFrame] = None,
    annotate: bool = True,
    annotate_mode: str = "count",
) -> None:
    if footprint.is_empty():
        raise ValueError("Footprint data is empty")
    bar_ts = _select_bar_ts(footprint, bars)
    df = footprint.filter(pl.col("bar_ts").is_in(bar_ts)).sort(
        ["bar_ts", "price_level"]
    )
    mode = annotate_mode.lower()
    if annotate and mode in {"count", "both"}:
        if "bid_count" not in df.columns or "ask_count" not in df.columns:
            raise ValueError("Footprint cache missing trade counts; rebuild footprint cache.")
    grid, price_levels = _build_footprint_grid(df, bar_ts)
    if bars_df is not None and not bars_df.is_empty():
        fig, (ax_left, ax_right) = plt.subplots(
            1,
            2,
            figsize=(14, 7),
            sharey=True,
            gridspec_kw={"width_ratios": [1, 4]},
        )
        _plot_candles(ax_left, bars_df, bar_ts)
    else:
        fig, ax_right = plt.subplots(figsize=(12, 6))
        ax_left = None
    extent = [0, len(bar_ts), price_levels[0], price_levels[-1]]
    im = ax_right.imshow(
        grid,
        aspect="auto",
        origin="lower",
        cmap="coolwarm",
        interpolation="nearest",
        extent=extent,
    )
    ax_right.set_title("Footprint Delta (Ask - Bid)")
    ax_right.set_xlabel("Bars")
    ax_right.set_ylabel("Price Level")
    fig.colorbar(im, ax=ax_right, fraction=0.02, pad=0.04)
    if annotate and len(bar_ts) * len(price_levels) <= 2500:
        _annotate_cells(ax_right, df, bar_ts, price_levels, mode)
    fig.tight_layout()
    if output_path:
        fig.savefig(output_path)
    else:
        plt.show()
