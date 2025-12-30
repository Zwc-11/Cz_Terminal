from __future__ import annotations

from typing import Dict, List
import polars as pl


TRADES_SCHEMA: Dict[str, pl.DataType] = {
    "ts": pl.Int64,
    "price": pl.Float64,
    "qty": pl.Float64,
    "side": pl.Int8,
}


def book_depth_schema(depth_levels: int) -> Dict[str, pl.DataType]:
    schema: Dict[str, pl.DataType] = {"ts": pl.Int64}
    for level in range(1, depth_levels + 1):
        schema[f"bid_px_{level}"] = pl.Float64
        schema[f"bid_qty_{level}"] = pl.Float64
        schema[f"ask_px_{level}"] = pl.Float64
        schema[f"ask_qty_{level}"] = pl.Float64
    return schema


def book_depth_columns(depth_levels: int) -> List[str]:
    columns = ["ts"]
    for level in range(1, depth_levels + 1):
        columns.extend(
            [
                f"bid_px_{level}",
                f"bid_qty_{level}",
                f"ask_px_{level}",
                f"ask_qty_{level}",
            ]
        )
    return columns
