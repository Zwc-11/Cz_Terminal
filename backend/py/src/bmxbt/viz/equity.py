from __future__ import annotations

from pathlib import Path
from typing import Optional

import matplotlib.pyplot as plt
import polars as pl


def plot_equity(
    equity: pl.DataFrame, output_path: Optional[Path] = None
) -> None:
    if equity.is_empty():
        raise ValueError("Equity curve is empty")
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    ax1.plot(equity.get_column("ts"), equity.get_column("equity"))
    ax1.set_title("Equity Curve")
    ax1.set_ylabel("Equity")
    ax2.plot(equity.get_column("ts"), equity.get_column("drawdown"))
    ax2.set_title("Drawdown")
    ax2.set_ylabel("Drawdown")
    ax2.set_xlabel("Timestamp (ms)")
    fig.tight_layout()
    if output_path:
        fig.savefig(output_path)
    else:
        plt.show()
