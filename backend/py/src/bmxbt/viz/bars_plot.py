from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import polars as pl


def _draw_candles(ax, bars: pl.DataFrame) -> None:
    bars = bars.sort("bar_ts")
    ts_vals = bars.get_column("bar_ts").to_list()
    dt_vals = [datetime.utcfromtimestamp(ts / 1000) for ts in ts_vals]
    x_vals = mdates.date2num(dt_vals)
    if len(x_vals) > 1:
        step = float(np.median(np.diff(x_vals)))
    else:
        step = 1.0 / 1440.0
    width = step * 0.7
    for idx, row in enumerate(bars.iter_rows(named=True)):
        open_px = float(row["open"])
        close_px = float(row["close"])
        high_px = float(row["high"])
        low_px = float(row["low"])
        color = "#26a69a" if close_px >= open_px else "#ef5350"
        x = x_vals[idx]
        ax.plot([x, x], [low_px, high_px], color=color, linewidth=1.0)
        body_low = min(open_px, close_px)
        body_height = max(abs(close_px - open_px), 0.0001)
        rect = Rectangle(
            (x - width / 2.0, body_low),
            width,
            body_height,
            facecolor=color,
            edgecolor=color,
            linewidth=0.5,
        )
        ax.add_patch(rect)
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))


def _format_time_axis(ax) -> None:
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))


def plot_bars(bars: pl.DataFrame, output_path: Optional[Path] = None) -> None:
    if bars.is_empty():
        raise ValueError("Bars data is empty")
    fig, ax = plt.subplots(figsize=(12, 6))
    _draw_candles(ax, bars)
    ax.set_title("Price Bars")
    ax.set_xlabel("Time")
    ax.set_ylabel("Price")
    fig.autofmt_xdate()
    fig.tight_layout()
    if output_path:
        fig.savefig(output_path)
    else:
        plt.show()


def plot_multi_bars(
    bars_by_tf: dict[str, pl.DataFrame],
    output_path: Optional[Path] = None,
) -> None:
    if not bars_by_tf:
        raise ValueError("No bars to plot")
    items = list(bars_by_tf.items())
    fig, axes = plt.subplots(len(items), 1, figsize=(12, 3 * len(items)))
    if len(items) == 1:
        axes = [axes]
    for ax, (tf, bars) in zip(axes, items):
        if bars.is_empty():
            raise ValueError(f"Bars data is empty for tf={tf}")
        _draw_candles(ax, bars)
        ax.set_title(f"Price Bars ({tf})")
        ax.set_ylabel("Price")
        _format_time_axis(ax)
    axes[-1].set_xlabel("Time")
    fig.autofmt_xdate()
    fig.tight_layout()
    if output_path:
        fig.savefig(output_path)
    else:
        plt.show()
