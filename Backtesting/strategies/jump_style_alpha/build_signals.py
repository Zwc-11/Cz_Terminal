from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import json
import sys

import numpy as np
import polars as pl
from catboost import CatBoostClassifier, CatBoostRegressor


def _find_repo_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "backend" / "py" / "src").exists():
            return parent
    return current.parents[2]


REPO_ROOT = _find_repo_root()
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))
BACKTESTING_ROOT = Path(__file__).resolve().parents[2]
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from bmxbt.config import load_settings  # noqa: E402
from bmxbt.io.scan import scan_lake_ts  # noqa: E402
from common.schedule import decided_changes  # noqa: E402


TRADE_BUCKET_MS = 5_000
EDGE_HORIZONS = (2, 10, 30)


@dataclass
class SignalBuildResult:
    strategy_params: Dict[str, Any]
    metadata: Dict[str, Any]


def _day_bounds_ms(day: str) -> Tuple[int, int]:
    start_dt = datetime.fromisoformat(day)
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(days=1) - timedelta(milliseconds=1)
    return int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)


def _tf_to_ms(tf: str) -> int:
    if tf.endswith("m"):
        return int(tf[:-1]) * 60 * 1000
    if tf.endswith("h"):
        return int(tf[:-1]) * 60 * 60 * 1000
    raise ValueError(f"Unsupported timeframe: {tf}")


def _safe_div(num: pl.Expr, den: pl.Expr, default: float | None = 0.0) -> pl.Expr:
    return pl.when(den.abs() > 1e-12).then(num / den).otherwise(default)


def _qty_sum_expr(prefix: str, levels: int) -> pl.Expr:
    return pl.sum_horizontal([pl.col(f"{prefix}_qty_{level}") for level in range(1, levels + 1)])


def _weighted_px_expr(px_prefix: str, qty_prefix: str, levels: int) -> pl.Expr:
    return pl.sum_horizontal(
        [pl.col(f"{px_prefix}_px_{level}") * pl.col(f"{qty_prefix}_qty_{level}") for level in range(1, levels + 1)]
    )


def _normalize_snapshot_frame(df: pl.DataFrame) -> pl.DataFrame:
    df = df.sort("ts").unique(subset=["ts"], keep="last").sort("ts")
    df = df.filter(
        (pl.col("bid_px_1") > 0.0)
        & (pl.col("ask_px_1") > 0.0)
        & (pl.col("ask_px_1") > pl.col("bid_px_1"))
    )
    bid_depth_5 = _qty_sum_expr("bid", 5)
    ask_depth_5 = _qty_sum_expr("ask", 5)
    bid_depth_10 = _qty_sum_expr("bid", 10)
    ask_depth_10 = _qty_sum_expr("ask", 10)
    micro_num = (pl.col("ask_px_1") * pl.col("bid_qty_1")) + (pl.col("bid_px_1") * pl.col("ask_qty_1"))
    micro_den = pl.col("bid_qty_1") + pl.col("ask_qty_1")
    vamp_num = _weighted_px_expr("ask", "bid", 5) + _weighted_px_expr("bid", "ask", 5)
    vamp_den = bid_depth_5 + ask_depth_5

    df = df.with_columns(
        [
            ((pl.col("bid_px_1") + pl.col("ask_px_1")) / 2.0).alias("mid"),
            (pl.col("ask_px_1") - pl.col("bid_px_1")).alias("spread"),
            _safe_div((pl.col("ask_px_1") - pl.col("bid_px_1")) * 1e4, (pl.col("bid_px_1") + pl.col("ask_px_1")) / 2.0).alias(
                "spread_bps"
            ),
            bid_depth_5.alias("bid_depth_5"),
            ask_depth_5.alias("ask_depth_5"),
            bid_depth_10.alias("bid_depth_10"),
            ask_depth_10.alias("ask_depth_10"),
            _safe_div(pl.col("bid_qty_1") - pl.col("ask_qty_1"), pl.col("bid_qty_1") + pl.col("ask_qty_1")).alias("imbalance_l1"),
            _safe_div(bid_depth_5 - ask_depth_5, bid_depth_5 + ask_depth_5).alias("imbalance_l5"),
            _safe_div(bid_depth_10 - ask_depth_10, bid_depth_10 + ask_depth_10).alias("imbalance_l10"),
            _safe_div(micro_num, micro_den, default=None).alias("microprice"),
            _safe_div(vamp_num, vamp_den, default=None).alias("vamp5"),
            _safe_div(pl.col("bid_qty_1"), bid_depth_10).alias("bid_l1_share_10"),
            _safe_div(pl.col("ask_qty_1"), ask_depth_10).alias("ask_l1_share_10"),
        ]
    )
    df = df.with_columns(
        [
            _safe_div((pl.col("bid_px_1") - pl.col("bid_px_5")) * 1e4, pl.col("mid")).alias("bid_curve_bps_5"),
            _safe_div((pl.col("ask_px_5") - pl.col("ask_px_1")) * 1e4, pl.col("mid")).alias("ask_curve_bps_5"),
        ]
    )
    df = df.with_columns(
        [
            _safe_div((pl.col("microprice") - pl.col("mid")) * 1e4, pl.col("mid")).fill_null(0.0).alias("micro_gap_bps"),
            _safe_div((pl.col("vamp5") - pl.col("mid")) * 1e4, pl.col("mid")).fill_null(0.0).alias("vamp_gap_bps"),
            pl.col("mid").log().diff().fill_null(0.0).alias("mid_ret_1"),
            ((pl.col("mid").log() - pl.col("mid").shift(3).log()) * 1e4).fill_null(0.0).alias("mid_momentum_3"),
            ((pl.col("mid").log() - pl.col("mid").shift(10).log()) * 1e4).fill_null(0.0).alias("mid_momentum_10"),
            pl.col("spread_bps").diff().fill_null(0.0).alias("spread_bps_delta"),
            pl.col("imbalance_l1").diff().fill_null(0.0).alias("imbalance_l1_delta"),
            pl.col("imbalance_l5").diff().fill_null(0.0).alias("imbalance_l5_delta"),
            _safe_div(pl.col("bid_qty_1") - pl.col("bid_qty_1").shift(1), pl.col("bid_qty_1").shift(1)).fill_null(0.0).alias(
                "bid_qty_1_pct"
            ),
            _safe_div(pl.col("ask_qty_1") - pl.col("ask_qty_1").shift(1), pl.col("ask_qty_1").shift(1)).fill_null(0.0).alias(
                "ask_qty_1_pct"
            ),
        ]
    )
    df = df.with_columns(
        [
            pl.col("mid_ret_1").rolling_std(window_size=5).fill_null(0.0).alias("mid_vol_5"),
            pl.col("mid_ret_1").rolling_std(window_size=20).fill_null(0.0).alias("mid_vol_20"),
        ]
    )
    return df


def _load_trade_bucket_frame(symbol: str, start: str, end: str, bucket_ms: int) -> pl.DataFrame:
    settings = load_settings()
    trade_cols = ["ts", "price", "qty", "side"]
    trades_lf = scan_lake_ts(settings.lake_root, "aggTrades", symbol, start, end, columns=trade_cols)
    if trades_lf is None:
        trades_lf = scan_lake_ts(settings.lake_root, "trades", symbol, start, end, columns=trade_cols)
    if trades_lf is None:
        raise FileNotFoundError("No aggTrades/trades data found for requested range")

    agg = (
        trades_lf.with_columns(((pl.col("ts") // bucket_ms) * bucket_ms).alias("bucket_ts"))
        .group_by("bucket_ts")
        .agg(
            [
                (pl.col("qty") * pl.col("side")).sum().alias("signed_qty"),
                pl.col("qty").sum().alias("volume"),
                (pl.col("price") * pl.col("qty") * pl.col("side")).sum().alias("signed_notional"),
                (pl.col("price") * pl.col("qty")).sum().alias("notional"),
                pl.col("price").sort_by("ts").last().alias("last_trade_price"),
                pl.len().alias("trade_count"),
            ]
        )
        .sort("bucket_ts")
    ).collect()

    if agg.is_empty():
        raise ValueError("No trade rows found for requested range")

    start_ms = int(agg.get_column("bucket_ts").min())
    end_ms = int(agg.get_column("bucket_ts").max())
    grid = pl.DataFrame({"bucket_ts": np.arange(start_ms, end_ms + bucket_ms, bucket_ms, dtype=np.int64)})
    df = grid.join(agg, on="bucket_ts", how="left").sort("bucket_ts")
    df = df.with_columns(
        [
            pl.col("signed_qty").fill_null(0.0),
            pl.col("volume").fill_null(0.0),
            pl.col("signed_notional").fill_null(0.0),
            pl.col("notional").fill_null(0.0),
            pl.col("trade_count").fill_null(0),
            pl.col("last_trade_price").fill_null(strategy="forward"),
        ]
    )
    df = df.with_columns(_safe_div(pl.col("notional"), pl.col("volume"), default=None).alias("trade_vwap"))
    df = df.with_columns(pl.col("trade_vwap").fill_null(strategy="forward"))
    df = df.with_columns(
        [
            pl.col("trade_vwap").log().diff().fill_null(0.0).alias("trade_ret_1"),
            _safe_div(pl.col("signed_qty"), pl.col("volume")).fill_null(0.0).alias("signed_qty_ratio"),
            _safe_div(pl.col("signed_notional"), pl.col("notional")).fill_null(0.0).alias("signed_notional_ratio"),
        ]
    )

    bucket_windows = {
        "30s": max(1, 30_000 // bucket_ms),
        "90s": max(1, 90_000 // bucket_ms),
        "300s": max(1, 300_000 // bucket_ms),
    }
    exprs: List[pl.Expr] = []
    for label, window in bucket_windows.items():
        exprs.extend(
            [
                pl.col("signed_qty").rolling_sum(window_size=window).fill_null(0.0).alias(f"signed_qty_{label}"),
                pl.col("volume").rolling_sum(window_size=window).fill_null(0.0).alias(f"volume_{label}"),
                pl.col("trade_count").rolling_sum(window_size=window).fill_null(0.0).alias(f"trade_count_{label}"),
                pl.col("signed_notional").rolling_sum(window_size=window).fill_null(0.0).alias(f"signed_notional_{label}"),
                pl.col("trade_ret_1").rolling_std(window_size=window).fill_null(0.0).alias(f"trade_vol_{label}"),
            ]
        )
    df = df.with_columns(exprs)
    return df.select(
        [
            "bucket_ts",
            "trade_vwap",
            "trade_ret_1",
            "last_trade_price",
            "signed_qty_ratio",
            "signed_notional_ratio",
            "signed_qty_30s",
            "signed_qty_90s",
            "signed_qty_300s",
            "volume_30s",
            "volume_90s",
            "volume_300s",
            "trade_count_30s",
            "trade_count_90s",
            "trade_count_300s",
            "signed_notional_30s",
            "signed_notional_90s",
            "signed_notional_300s",
            "trade_vol_30s",
            "trade_vol_90s",
            "trade_vol_300s",
        ]
    )


def _attach_finished_buckets(snapshots: pl.DataFrame, buckets: pl.DataFrame, bucket_ms: int) -> pl.DataFrame:
    """To each snapshot the latest trade bucket that was over by then. ``bucket_ts`` is when a
    bucket begins; joined on it, a snapshot would get trades that came after it."""
    ended = buckets.with_columns((pl.col("bucket_ts") + bucket_ms).alias("bucket_end"))
    return snapshots.sort("ts").join_asof(
        ended.sort("bucket_end"), left_on="ts", right_on="bucket_end", strategy="backward"
    )


def _load_depth_feature_frame(symbol: str, start: str, end: str) -> Tuple[pl.DataFrame, List[str]]:
    settings = load_settings()
    book_cols = ["ts"]
    for level in range(1, 11):
        book_cols.extend([f"bid_px_{level}", f"bid_qty_{level}", f"ask_px_{level}", f"ask_qty_{level}"])
    snapshots_lf = scan_lake_ts(settings.lake_root, "bookDepth", symbol, start, end, columns=book_cols)
    if snapshots_lf is None:
        raise FileNotFoundError("No bookDepth data found for requested range")

    snapshots = _normalize_snapshot_frame(snapshots_lf.collect())
    joined = _attach_finished_buckets(
        snapshots, _load_trade_bucket_frame(symbol, start, end, TRADE_BUCKET_MS), TRADE_BUCKET_MS
    )
    joined = joined.with_columns(
        [
            _safe_div((pl.col("trade_vwap") - pl.col("mid")) * 1e4, pl.col("mid")).fill_null(0.0).alias("trade_vwap_gap_bps"),
            _safe_div((pl.col("last_trade_price") - pl.col("mid")) * 1e4, pl.col("mid")).fill_null(0.0).alias(
                "last_trade_gap_bps"
            ),
            _safe_div(pl.col("signed_qty_30s"), pl.col("volume_30s")).fill_null(0.0).alias("flow_imbalance_30s"),
            _safe_div(pl.col("signed_qty_90s"), pl.col("volume_90s")).fill_null(0.0).alias("flow_imbalance_90s"),
            _safe_div(pl.col("signed_qty_300s"), pl.col("volume_300s")).fill_null(0.0).alias("flow_imbalance_300s"),
            _safe_div(pl.col("signed_notional_30s"), pl.col("volume_30s")).fill_null(0.0).alias("signed_notional_per_qty_30s"),
            _safe_div(pl.col("signed_notional_90s"), pl.col("volume_90s")).fill_null(0.0).alias("signed_notional_per_qty_90s"),
            _safe_div(pl.col("signed_notional_300s"), pl.col("volume_300s")).fill_null(0.0).alias(
                "signed_notional_per_qty_300s"
            ),
        ]
    )

    dt = pl.from_epoch(pl.col("ts"), time_unit="ms").dt.replace_time_zone("UTC")
    joined = joined.with_columns(
        [
            dt.dt.hour().cast(pl.Float64).alias("hour_utc"),
            dt.dt.weekday().cast(pl.Float64).alias("weekday_utc"),
        ]
    )
    feature_cols = [
        "spread_bps",
        "imbalance_l1",
        "imbalance_l5",
        "imbalance_l10",
        "micro_gap_bps",
        "vamp_gap_bps",
        "bid_l1_share_10",
        "ask_l1_share_10",
        "bid_curve_bps_5",
        "ask_curve_bps_5",
        "mid_ret_1",
        "mid_momentum_3",
        "mid_momentum_10",
        "spread_bps_delta",
        "imbalance_l1_delta",
        "imbalance_l5_delta",
        "bid_qty_1_pct",
        "ask_qty_1_pct",
        "mid_vol_5",
        "mid_vol_20",
        "trade_vwap_gap_bps",
        "last_trade_gap_bps",
        "flow_imbalance_30s",
        "flow_imbalance_90s",
        "flow_imbalance_300s",
        "signed_notional_ratio",
        "signed_qty_ratio",
        "signed_notional_per_qty_30s",
        "signed_notional_per_qty_90s",
        "signed_notional_per_qty_300s",
        "trade_count_30s",
        "trade_count_90s",
        "trade_count_300s",
        "trade_vol_30s",
        "trade_vol_90s",
        "trade_vol_300s",
        "hour_utc",
        "weekday_utc",
    ]
    return joined, feature_cols


def _load_trade_only_feature_frame(symbol: str, start: str, end: str) -> Tuple[pl.DataFrame, List[str]]:
    trades = _load_trade_bucket_frame(symbol, start, end, TRADE_BUCKET_MS).sort("bucket_ts")
    df = trades.rename({"bucket_ts": "ts"}).with_columns(
        [
            pl.col("trade_vwap").alias("mid_proxy"),
            ((pl.col("trade_vwap").log() - pl.col("trade_vwap").shift(3).log()) * 1e4).fill_null(0.0).alias("momentum_3"),
            ((pl.col("trade_vwap").log() - pl.col("trade_vwap").shift(12).log()) * 1e4).fill_null(0.0).alias("momentum_12"),
            ((pl.col("trade_vwap").log() - pl.col("trade_vwap").shift(36).log()) * 1e4).fill_null(0.0).alias("momentum_36"),
            pl.col("trade_ret_1").rolling_std(window_size=12).fill_null(0.0).alias("trade_vol_12"),
            pl.col("trade_ret_1").rolling_std(window_size=36).fill_null(0.0).alias("trade_vol_36"),
            _safe_div((pl.col("last_trade_price") - pl.col("trade_vwap")) * 1e4, pl.col("trade_vwap")).fill_null(0.0).alias(
                "last_trade_gap_bps"
            ),
            _safe_div(pl.col("signed_qty_30s"), pl.col("volume_30s")).fill_null(0.0).alias("flow_imbalance_30s"),
            _safe_div(pl.col("signed_qty_90s"), pl.col("volume_90s")).fill_null(0.0).alias("flow_imbalance_90s"),
            _safe_div(pl.col("signed_qty_300s"), pl.col("volume_300s")).fill_null(0.0).alias("flow_imbalance_300s"),
            _safe_div(pl.col("signed_notional_30s"), pl.col("volume_30s")).fill_null(0.0).alias("signed_notional_per_qty_30s"),
            _safe_div(pl.col("signed_notional_90s"), pl.col("volume_90s")).fill_null(0.0).alias("signed_notional_per_qty_90s"),
            _safe_div(pl.col("signed_notional_300s"), pl.col("volume_300s")).fill_null(0.0).alias(
                "signed_notional_per_qty_300s"
            ),
        ]
    )
    dt = pl.from_epoch(pl.col("ts"), time_unit="ms").dt.replace_time_zone("UTC")
    df = df.with_columns(
        [
            dt.dt.hour().cast(pl.Float64).alias("hour_utc"),
            dt.dt.weekday().cast(pl.Float64).alias("weekday_utc"),
        ]
    )
    feature_cols = [
        "signed_qty_ratio",
        "signed_notional_ratio",
        "flow_imbalance_30s",
        "flow_imbalance_90s",
        "flow_imbalance_300s",
        "signed_notional_per_qty_30s",
        "signed_notional_per_qty_90s",
        "signed_notional_per_qty_300s",
        "trade_count_30s",
        "trade_count_90s",
        "trade_count_300s",
        "trade_vol_30s",
        "trade_vol_90s",
        "trade_vol_300s",
        "trade_vol_12",
        "trade_vol_36",
        "momentum_3",
        "momentum_12",
        "momentum_36",
        "last_trade_gap_bps",
        "hour_utc",
        "weekday_utc",
    ]
    return df, feature_cols


def _load_feature_frame(symbol: str, start: str, end: str) -> Tuple[pl.DataFrame, List[str], str]:
    settings = load_settings()
    book_cols = ["ts", "bid_px_1", "ask_px_1", "bid_qty_1", "ask_qty_1"]
    snapshots_lf = scan_lake_ts(settings.lake_root, "bookDepth", symbol, start, end, columns=book_cols)
    if snapshots_lf is not None:
        sample = snapshots_lf.select(book_cols).collect()
        valid_depth_rows = sample.filter(pl.col("bid_px_1").is_not_null() & pl.col("ask_px_1").is_not_null()).height
        if valid_depth_rows > 0:
            df, feature_cols = _load_depth_feature_frame(symbol, start, end)
            return df, feature_cols, "depth"
    df, feature_cols = _load_trade_only_feature_frame(symbol, start, end)
    return df, feature_cols, "trade_only"


def _append_edge_labels(
    df: pl.DataFrame,
    horizons: Sequence[int],
    round_trip_cost_rate: float,
    *,
    buy_entry_col: str,
    buy_exit_col: str,
    sell_entry_col: str,
    sell_exit_col: str,
) -> pl.DataFrame:
    future_exprs: List[pl.Expr] = []
    for horizon in horizons:
        future_exprs.extend(
            [
                pl.max_horizontal([pl.col(buy_exit_col).shift(-step) for step in range(1, int(horizon) + 1)]).alias(
                    f"future_max_bid_{horizon}"
                ),
                pl.min_horizontal([pl.col(sell_exit_col).shift(-step) for step in range(1, int(horizon) + 1)]).alias(
                    f"future_min_ask_{horizon}"
                ),
            ]
        )
    df = df.with_columns(future_exprs)

    buy_edge_cols: List[str] = []
    sell_edge_cols: List[str] = []
    edge_exprs: List[pl.Expr] = []
    for horizon in horizons:
        buy_col = f"buy_edge_{horizon}"
        sell_col = f"sell_edge_{horizon}"
        buy_edge_cols.append(buy_col)
        sell_edge_cols.append(sell_col)
        edge_exprs.extend(
            [
                ((pl.col(f"future_max_bid_{horizon}") / pl.col(buy_entry_col)) - 1.0 - round_trip_cost_rate).alias(buy_col),
                ((pl.col(sell_entry_col) / pl.col(f"future_min_ask_{horizon}")) - 1.0 - round_trip_cost_rate).alias(sell_col),
            ]
        )
    df = df.with_columns(edge_exprs)
    df = df.with_columns(
        [
            pl.max_horizontal([pl.col(col) for col in buy_edge_cols]).alias("buy_edge_max"),
            pl.max_horizontal([pl.col(col) for col in sell_edge_cols]).alias("sell_edge_max"),
        ]
    )
    return df


def _train_binary_model(X_train: np.ndarray, y_train: np.ndarray, seed: int) -> Tuple[Any | None, float]:
    pos_rate = float(np.mean(y_train))
    if pos_rate <= 0.0 or pos_rate >= 1.0 or int(np.sum(y_train)) < 40:
        return None, pos_rate
    neg_rate = max(1.0 - pos_rate, 1e-6)
    pos_weight = max(neg_rate / max(pos_rate, 1e-6), 1.0)
    model = CatBoostClassifier(
        iterations=180,
        depth=6,
        learning_rate=0.05,
        loss_function="Logloss",
        eval_metric="AUC",
        verbose=0,
        random_seed=seed,
        class_weights=[1.0, pos_weight],
    )
    model.fit(X_train, y_train)
    return model, pos_rate


def _train_regression_model(X_train: np.ndarray, y_train: np.ndarray, seed: int) -> Tuple[Any | None, float]:
    if y_train.size == 0:
        return None, 0.0
    base = float(np.mean(y_train))
    if y_train.size < 40:
        return None, base
    model = CatBoostRegressor(
        iterations=180,
        depth=6,
        learning_rate=0.05,
        loss_function="RMSE",
        verbose=0,
        random_seed=seed,
    )
    model.fit(X_train, y_train)
    return model, base


def _predict_binary(model: Any | None, X: np.ndarray, base_prob: float) -> np.ndarray:
    if model is None:
        return np.full(X.shape[0], float(base_prob), dtype=float)
    return model.predict_proba(X)[:, 1].astype(float)


def _predict_regression(model: Any | None, X: np.ndarray, base_value: float) -> np.ndarray:
    if model is None:
        return np.full(X.shape[0], float(base_value), dtype=float)
    pred = model.predict(X)
    return np.maximum(np.asarray(pred, dtype=float), 0.0)


def _choose_entry_thresholds(
    buy_ev: np.ndarray,
    sell_ev: np.ndarray,
    buy_realized: np.ndarray,
    sell_realized: np.ndarray,
) -> Dict[str, float]:
    if buy_ev.size == 0:
        return {"edge_threshold": 0.0, "dominance": 1.0}
    max_ev = np.maximum(buy_ev, sell_ev)
    thresholds = sorted({float(np.quantile(max_ev, q)) for q in [0.45, 0.55, 0.65, 0.75, 0.85]})
    thresholds = [max(t, 0.0) for t in thresholds] or [0.0]
    dominance_values = [1.0, 1.1, 1.25, 1.5]
    best = {"edge_threshold": thresholds[0], "dominance": 1.0, "score": -1e18}
    for edge_threshold in thresholds:
        for dominance in dominance_values:
            signal = np.zeros_like(max_ev)
            long_mask = (buy_ev >= edge_threshold) & (buy_ev >= sell_ev * dominance)
            short_mask = (sell_ev >= edge_threshold) & (sell_ev >= buy_ev * dominance)
            signal[long_mask] = 1.0
            signal[short_mask] = -1.0
            realized = np.where(signal > 0.0, buy_realized, np.where(signal < 0.0, sell_realized, 0.0))
            turnover = float(np.abs(np.diff(signal, prepend=0.0)).sum())
            score = float(np.sum(realized) - 1e-4 * turnover)
            if score > best["score"]:
                best = {"edge_threshold": float(edge_threshold), "dominance": float(dominance), "score": score}
    return {"edge_threshold": float(best["edge_threshold"]), "dominance": float(best["dominance"])}


def _signals_to_changes(
    *,
    ts_ms: np.ndarray,
    snapshot_signal: np.ndarray,
    price: np.ndarray,
    qty: float | None,
    notional_usd: float | None,
    signal_tf: str,
    bar_signal_threshold: float,
    min_hold_bars: int,
    direction: float,
    flat_at: int | None,
) -> Tuple[List[List[float]], int]:
    tf_ms = _tf_to_ms(signal_tf)
    bar_ts = (ts_ms // tf_ms) * tf_ms
    sig_df = pl.DataFrame({"bar_ts": bar_ts, "snapshot_signal": snapshot_signal.astype(float), "price": price})
    agg = (
        sig_df.group_by("bar_ts", maintain_order=True)
        .agg(pl.col("snapshot_signal").mean().alias("bar_sig_mean"), pl.col("price").last())
        .sort("bar_ts")
    )
    agg_ts = np.asarray(agg.get_column("bar_ts").to_numpy(), dtype=np.int64)
    agg_sig = np.asarray(agg.get_column("bar_sig_mean").to_numpy(), dtype=float)
    bar_sig = np.where(
        agg_sig > float(bar_signal_threshold),
        1.0,
        np.where(agg_sig < -float(bar_signal_threshold), -1.0, 0.0),
    )
    raw_targets = bar_sig * float(direction)

    smoothed = np.zeros_like(raw_targets)
    last_target = 0.0
    last_change_idx = -10**9
    hold = max(int(min_hold_bars), 1)
    for idx, target in enumerate(raw_targets):
        if target != last_target and (idx - last_change_idx) >= hold:
            last_target = float(target)
            last_change_idx = idx
        smoothed[idx] = last_target

    changes = decided_changes(
        agg_ts,
        smoothed,
        bar_ms=tf_ms,
        qty=qty,
        notional_usd=notional_usd,
        close=agg.get_column("price").to_numpy(),
        flat_at=flat_at,
    )
    return changes, int(agg_ts.size)


def build_signals(
    *,
    symbol: str,
    train_start: str,
    train_end: str,
    test_start: str,
    test_end: str,
    artifacts_dir: Path,
    qty: float = 0.15,
    notional_usd: float | None = None,
    signal_tf: str = "1m",
    taker_fee_bps: float = 5.0,
    slippage_bps: float = 0.10,
    label_horizons: Sequence[int] = EDGE_HORIZONS,
    bar_signal_threshold: float = 0.15,
    min_hold_bars: int = 1,
    stop_loss_pct: float | None = 0.012,
    direction: float = 1.0,
    flatten_at_end: bool = True,
) -> SignalBuildResult:
    train_start_ms, _ = _day_bounds_ms(train_start)
    _, train_end_ms = _day_bounds_ms(train_end)
    test_start_ms, _ = _day_bounds_ms(test_start)
    _, test_end_ms = _day_bounds_ms(test_end)

    df, feature_cols, feature_mode = _load_feature_frame(symbol, train_start, test_end)
    round_trip_cost_rate = (2.0 * (float(taker_fee_bps) + float(slippage_bps))) / 10_000.0
    if feature_mode == "depth":
        df = _append_edge_labels(
            df,
            label_horizons,
            round_trip_cost_rate=round_trip_cost_rate,
            buy_entry_col="ask_px_1",
            buy_exit_col="bid_px_1",
            sell_entry_col="bid_px_1",
            sell_exit_col="ask_px_1",
        )
    else:
        df = _append_edge_labels(
            df,
            label_horizons,
            round_trip_cost_rate=round_trip_cost_rate,
            buy_entry_col="trade_vwap",
            buy_exit_col="trade_vwap",
            sell_entry_col="trade_vwap",
            sell_exit_col="trade_vwap",
        )
    df = df.with_columns([pl.col(col).fill_nan(0.0).fill_null(0.0) for col in feature_cols])

    # A label looks up to max(label_horizons) rows ahead. Rows whose label ends in the test period
    # are not for training; a test row needs no label.
    labels = ["buy_edge_max", "sell_edge_max"]
    df = df.with_columns(pl.col("ts").shift(-max(int(h) for h in label_horizons)).alias("label_ends"))
    train_df = df.filter(
        (pl.col("ts") >= train_start_ms)
        & (pl.col("ts") <= train_end_ms)
        & (pl.col("label_ends") + TRADE_BUCKET_MS <= test_start_ms)
    ).drop_nulls(labels)
    test_df = df.filter((pl.col("ts") >= test_start_ms) & (pl.col("ts") <= test_end_ms))
    if train_df.height < 300 or test_df.height < 40:
        raise ValueError("Insufficient rows for jump_style_alpha training/testing")

    X_train = train_df.select(feature_cols).to_numpy()
    X_test = test_df.select(feature_cols).to_numpy()
    buy_y_train = np.asarray(train_df.get_column("buy_edge_max").to_numpy(), dtype=float)
    sell_y_train = np.asarray(train_df.get_column("sell_edge_max").to_numpy(), dtype=float)
    buy_y_test = np.asarray(test_df.drop_nulls(labels).get_column("buy_edge_max").to_numpy(), dtype=float)
    sell_y_test = np.asarray(test_df.drop_nulls(labels).get_column("sell_edge_max").to_numpy(), dtype=float)

    buy_cls, buy_base_prob = _train_binary_model(X_train, (buy_y_train > 0.0).astype(np.int32), seed=42)
    sell_cls, sell_base_prob = _train_binary_model(X_train, (sell_y_train > 0.0).astype(np.int32), seed=43)
    buy_reg, buy_base_mag = _train_regression_model(X_train[buy_y_train > 0.0], buy_y_train[buy_y_train > 0.0], seed=44)
    sell_reg, sell_base_mag = _train_regression_model(X_train[sell_y_train > 0.0], sell_y_train[sell_y_train > 0.0], seed=45)

    buy_ev_train = _predict_binary(buy_cls, X_train, buy_base_prob) * _predict_regression(buy_reg, X_train, buy_base_mag)
    sell_ev_train = _predict_binary(sell_cls, X_train, sell_base_prob) * _predict_regression(sell_reg, X_train, sell_base_mag)
    thresholds = _choose_entry_thresholds(buy_ev_train, sell_ev_train, buy_y_train, sell_y_train)

    buy_ev_test = _predict_binary(buy_cls, X_test, buy_base_prob) * _predict_regression(buy_reg, X_test, buy_base_mag)
    sell_ev_test = _predict_binary(sell_cls, X_test, sell_base_prob) * _predict_regression(sell_reg, X_test, sell_base_mag)

    snapshot_signal = np.zeros_like(buy_ev_test)
    edge_threshold = float(thresholds["edge_threshold"])
    dominance = float(thresholds["dominance"])
    long_mask = (buy_ev_test >= edge_threshold) & (buy_ev_test >= sell_ev_test * dominance)
    short_mask = (sell_ev_test >= edge_threshold) & (sell_ev_test >= buy_ev_test * dominance)
    snapshot_signal[long_mask] = 1.0
    snapshot_signal[short_mask] = -1.0

    test_ts = np.asarray(test_df.get_column("ts").to_numpy(), dtype=np.int64)
    changes, test_bar_rows = _signals_to_changes(
        ts_ms=test_ts,
        snapshot_signal=snapshot_signal,
        price=test_df.get_column("mid" if feature_mode == "depth" else "trade_vwap").to_numpy(),
        qty=qty if notional_usd is None else None,
        notional_usd=notional_usd,
        signal_tf=signal_tf,
        bar_signal_threshold=bar_signal_threshold,
        min_hold_bars=min_hold_bars,
        direction=direction,
        flat_at=test_end_ms + 1 - _tf_to_ms(signal_tf) if flatten_at_end else None,
    )

    metadata = {
        "paper": "jump_style_alpha_plan",
        "implementation": "book-depth-plus-trade-flow executable-edge model",
        "feature_mode": feature_mode,
        "symbol": symbol,
        "train_start": train_start,
        "train_end": train_end,
        "test_start": test_start,
        "test_end": test_end,
        "signal_tf": signal_tf,
        "feature_cols": feature_cols,
        "label_horizons": [int(x) for x in label_horizons],
        "trade_bucket_ms": int(TRADE_BUCKET_MS),
        "taker_fee_bps": float(taker_fee_bps),
        "slippage_bps": float(slippage_bps),
        "round_trip_cost_rate": float(round_trip_cost_rate),
        "bar_signal_threshold": float(bar_signal_threshold),
        "min_hold_bars": int(min_hold_bars),
        "stop_loss_pct": None if stop_loss_pct is None else float(stop_loss_pct),
        "direction": float(direction),
        "train_rows": int(train_df.height),
        "test_rows": int(test_df.height),
        "test_bar_rows": int(test_bar_rows),
        "signal_changes": int(len(changes)),
        "edge_threshold": float(edge_threshold),
        "dominance": float(dominance),
        "train_buy_pos_rate": float(np.mean(buy_y_train > 0.0)),
        "train_sell_pos_rate": float(np.mean(sell_y_train > 0.0)),
        "test_buy_edge_mean": float(np.mean(buy_y_test)),
        "test_sell_edge_mean": float(np.mean(sell_y_test)),
        "test_buy_ev_mean": float(np.mean(buy_ev_test)),
        "test_sell_ev_mean": float(np.mean(sell_ev_test)),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = artifacts_dir / f"{symbol}_{signal_tf}_{train_start}_{train_end}_{test_start}_{test_end}_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    strategy_params = {
        "signal_changes": changes,
        "stop_loss_pct": None if stop_loss_pct is None else float(stop_loss_pct),
    }
    return SignalBuildResult(strategy_params=strategy_params, metadata=metadata)
