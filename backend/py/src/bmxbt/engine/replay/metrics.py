from __future__ import annotations

from typing import Dict, List

import polars as pl

from bmxbt.engine.metrics import compute_metrics


def compute_replay_metrics(
    equity_points: List[Dict[str, float]],
    trades: List[Dict[str, float]],
    positions: List[Dict[str, float]],
    tf_ms: int,
) -> Dict[str, float]:
    if not equity_points:
        return {}
    equity_df = pl.DataFrame(equity_points)
    if "drawdown" in equity_df.columns:
        equity_df = equity_df.rename({"drawdown": "drawdown"})
    positions_df = pl.DataFrame(positions) if positions else pl.DataFrame(
        {"ts": [], "position_qty": [], "avg_price": [], "unrealized_pnl": []}
    )
    return compute_metrics(equity_df, trades, positions_df, tf_ms)
