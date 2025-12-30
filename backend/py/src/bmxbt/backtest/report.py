from __future__ import annotations

import polars as pl


def summary_from_equity(equity: pl.DataFrame) -> dict:
    if equity.is_empty():
        return {
            "final_equity": 0.0,
            "max_drawdown": 0.0,
        }
    final_equity = float(equity.get_column("equity")[-1])
    max_dd = float(equity.get_column("drawdown").min())
    return {
        "final_equity": final_equity,
        "max_drawdown": max_dd,
    }


def merge_summary(base: dict, extra: dict) -> dict:
    merged = dict(base)
    merged.update(extra)
    return merged
