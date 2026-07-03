from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo
import math
import time

import numpy as np
import polars as pl

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import Settings
from bmxbt.features.bars import _bars_from_trades
from bmxbt.io.scan import scan_lake_ts
from bmxbt.logging_utils import get_logger
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms


logger = get_logger(__name__)

WINDOW_MS = 15 * 60_000
MINUTE_MS = 60_000
DEFAULT_BOOTSTRAPS = 200
DEFAULT_PERMUTATIONS = 200


@dataclass
class WindowArrays:
    window_start: np.ndarray
    label: np.ndarray
    open_15m: np.ndarray
    close_15m: np.ndarray
    bar_open: np.ndarray
    bar_close: np.ndarray
    bar_volume: np.ndarray
    flags: Dict[str, np.ndarray]


def _label_direction(open_px: np.ndarray, close_px: np.ndarray) -> np.ndarray:
    out = np.zeros_like(close_px, dtype=np.int8)
    out[close_px > open_px] = 1
    out[close_px < open_px] = -1
    return out


def _wilson_ci(successes: int, n: int, z: float = 1.96) -> Optional[Tuple[float, float]]:
    if n <= 0:
        return None
    phat = successes / n
    denom = 1 + (z ** 2) / n
    center = phat + (z ** 2) / (2 * n)
    margin = z * math.sqrt((phat * (1 - phat) + (z ** 2) / (4 * n)) / n)
    low = (center - margin) / denom
    high = (center + margin) / denom
    return max(0.0, low), min(1.0, high)


def _bootstrap_uplift(
    rng: np.random.Generator,
    pred: np.ndarray,
    actual: np.ndarray,
    baseline: float,
    n_boot: int = DEFAULT_BOOTSTRAPS,
) -> Optional[Tuple[float, float]]:
    n = pred.size
    if n == 0:
        return None
    idx = rng.integers(0, n, size=(n_boot, n))
    acc = (pred[idx] == actual[idx]).mean(axis=1)
    uplift = acc - baseline
    return float(np.percentile(uplift, 2.5)), float(np.percentile(uplift, 97.5))


def _permutation_p_value(
    rng: np.random.Generator,
    pred: np.ndarray,
    actual: np.ndarray,
    observed: float,
    n_perm: int = DEFAULT_PERMUTATIONS,
) -> Optional[float]:
    n = pred.size
    if n == 0:
        return None
    count = 0
    for _ in range(n_perm):
        shuffled = rng.permutation(actual)
        acc = float((pred == shuffled).mean())
        if acc >= observed:
            count += 1
    return float((count + 1) / (n_perm + 1))


def _compute_time_flags(window_start_ms: np.ndarray) -> Dict[str, np.ndarray]:
    utc = ZoneInfo("UTC")
    ny = ZoneInfo("America/New_York")
    n = len(window_start_ms)
    utc_weekend = np.zeros(n, dtype=bool)
    ny_weekend = np.zeros(n, dtype=bool)
    cme_closed = np.zeros(n, dtype=bool)
    for idx, ts_ms in enumerate(window_start_ms):
        dt_utc = datetime.fromtimestamp(ts_ms / 1000, tz=utc)
        utc_weekend[idx] = dt_utc.weekday() >= 5
        dt_ny = dt_utc.astimezone(ny)
        ny_weekend[idx] = dt_ny.weekday() >= 5
        wd = dt_ny.weekday()
        hr = dt_ny.hour
        cme_closed[idx] = (wd == 4 and hr >= 17) or (wd == 5) or (wd == 6 and hr < 18)
    return {
        "utc_weekend": utc_weekend,
        "ny_weekend": ny_weekend,
        "cme_closed": cme_closed,
    }


def build_1m_bars(
    settings: Settings,
    symbol: str,
    start: str,
    end: str,
) -> Tuple[pl.DataFrame, Dict[str, Any]]:
    bars_df, meta = load_market_bars(
        settings.cache_root, settings.lake_root, symbol, "1m", start, end
    )
    if not bars_df.is_empty():
        return bars_df.sort("ts"), meta

    start_dt, end_dt = parse_datetime_range(start, end)
    trades_lf = scan_lake_ts(settings.lake_root, "aggTrades", symbol, start_dt, end_dt, columns=["ts", "price", "qty"])
    source = "aggTrades"
    if trades_lf is None:
        trades_lf = scan_lake_ts(settings.lake_root, "trades", symbol, start_dt, end_dt, columns=["ts", "price", "qty"])
        source = "trades"
    if trades_lf is None:
        return pl.DataFrame({"ts": [], "open": [], "high": [], "low": [], "close": [], "volume": []}), {
            "source": "empty",
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
        }
    trades_df = trades_lf.collect().sort("ts")
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    end_ms = (end_ms // MINUTE_MS) * MINUTE_MS
    bars = _bars_from_trades(trades_df, MINUTE_MS, start_ms, end_ms)
    bars = bars.select(
        [
            pl.col("bar_ts").alias("ts"),
            pl.col("open"),
            pl.col("high"),
            pl.col("low"),
            pl.col("close"),
            pl.col("volume"),
        ]
    )
    return bars.sort("ts"), {
        "source": source,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
    }


def build_15m_windows(
    bars_1m: pl.DataFrame,
    require_full_window: bool = True,
) -> pl.DataFrame:
    if bars_1m.is_empty():
        return pl.DataFrame(
            {"window_start": [], "open": [], "close": [], "high": [], "low": [], "volume": [], "count": [], "label": []}
        )
    windows = (
        bars_1m.sort("ts")
        .with_columns((pl.col("ts") // WINDOW_MS * WINDOW_MS).alias("window_start"))
        .group_by("window_start", maintain_order=True)
        .agg(
            [
                pl.col("open").first().alias("open"),
                pl.col("close").last().alias("close"),
                pl.col("high").max().alias("high"),
                pl.col("low").min().alias("low"),
                pl.col("volume").sum().alias("volume"),
                pl.len().alias("count"),
            ]
        )
        .with_columns(
            pl.when(pl.col("close") > pl.col("open"))
            .then(1)
            .when(pl.col("close") < pl.col("open"))
            .then(-1)
            .otherwise(0)
            .alias("label")
        )
        .sort("window_start")
    )
    if require_full_window:
        windows = windows.filter(pl.col("count") >= 15)
    return windows


def _prepare_window_arrays(
    bars_1m: pl.DataFrame,
    require_full_window: bool = True,
) -> WindowArrays:
    if bars_1m.is_empty():
        empty = np.array([], dtype=np.int64)
        return WindowArrays(
            window_start=empty,
            label=np.array([], dtype=np.int8),
            open_15m=np.array([], dtype=np.float64),
            close_15m=np.array([], dtype=np.float64),
            bar_open=np.empty((0, 15), dtype=np.float64),
            bar_close=np.empty((0, 15), dtype=np.float64),
            bar_volume=np.empty((0, 15), dtype=np.float64),
            flags={"utc_weekend": np.array([], dtype=bool), "ny_weekend": np.array([], dtype=bool), "cme_closed": np.array([], dtype=bool)},
        )

    bars = (
        bars_1m.sort("ts")
        .with_columns(
            [
                (pl.col("ts") // WINDOW_MS * WINDOW_MS).alias("window_start"),
                ((pl.col("ts") % WINDOW_MS) // MINUTE_MS).alias("offset"),
            ]
        )
        .filter((pl.col("offset") >= 0) & (pl.col("offset") < 15))
    )

    windows = build_15m_windows(bars_1m, require_full_window=require_full_window)
    if windows.is_empty():
        return _prepare_window_arrays(pl.DataFrame(), require_full_window=require_full_window)

    windows = windows.sort("window_start")
    bars = bars.join(windows.select(["window_start", "label", "count"]), on="window_start", how="inner")
    if require_full_window:
        bars = bars.filter(pl.col("count") >= 15)

    bars = bars.sort(["window_start", "offset"])
    if bars.height == 0:
        return _prepare_window_arrays(pl.DataFrame(), require_full_window=require_full_window)

    window_starts = windows.get_column("window_start").to_numpy()
    labels = windows.get_column("label").to_numpy().astype(np.int8)
    open_15m = windows.get_column("open").to_numpy()
    close_15m = windows.get_column("close").to_numpy()

    expected_rows = len(window_starts) * 15
    if bars.height < expected_rows:
        logger.warning("Incomplete windows detected; dropping partial windows.")
        unique_windows = bars.select("window_start").unique().sort("window_start")
        window_starts = unique_windows.get_column("window_start").to_numpy()
        window_map = set(window_starts.tolist())
        windows = windows.filter(pl.col("window_start").is_in(window_map))
        bars = bars.filter(pl.col("window_start").is_in(window_map)).sort(["window_start", "offset"])
        open_15m = windows.get_column("open").to_numpy()
        close_15m = windows.get_column("close").to_numpy()
        labels = windows.get_column("label").to_numpy().astype(np.int8)

    bar_open = bars.get_column("open").to_numpy().reshape(-1, 15)
    bar_close = bars.get_column("close").to_numpy().reshape(-1, 15)
    bar_volume = bars.get_column("volume").to_numpy().reshape(-1, 15)

    flags = _compute_time_flags(window_starts)
    return WindowArrays(
        window_start=window_starts,
        label=labels,
        open_15m=open_15m,
        close_15m=close_15m,
        bar_open=bar_open,
        bar_close=bar_close,
        bar_volume=bar_volume,
        flags=flags,
    )


def _segment_mask(flags: Dict[str, np.ndarray], weekday_mode: str) -> Dict[str, np.ndarray]:
    weekend_flag = flags.get("utc_weekend")
    if weekday_mode == "ny_weekend":
        weekend_flag = flags.get("ny_weekend")
    if weekday_mode == "cme_closed":
        weekend_flag = flags.get("cme_closed")
    weekend_flag = weekend_flag if weekend_flag is not None else np.zeros(len(next(iter(flags.values()))))
    cme_closed = flags.get("cme_closed", np.zeros_like(weekend_flag))
    return {
        "ALL": np.ones_like(weekend_flag, dtype=bool),
        "WEEKEND_ONLY": weekend_flag,
        "WEEKDAY_ONLY": ~weekend_flag,
        "CME_CLOSED_ONLY": cme_closed,
        "CME_OPEN_ONLY": ~cme_closed,
    }


def _compute_metrics(
    pred: np.ndarray,
    actual: np.ndarray,
    baseline_green: float,
    rng: np.random.Generator,
) -> Dict[str, Any]:
    n = pred.size
    if n == 0:
        return {
            "n": 0,
            "tp": 0,
            "tn": 0,
            "fp": 0,
            "fn": 0,
            "accuracy": 0.0,
            "balanced_accuracy": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "p_green_given_green": 0.0,
            "p_red_given_red": 0.0,
            "baseline_green": baseline_green,
            "accuracy_uplift": 0.0,
            "p_green_given_green_ci": None,
            "p_red_given_red_ci": None,
            "accuracy_uplift_ci": None,
            "uplift_p_value": None,
        }

    tp = int(((pred == 1) & (actual == 1)).sum())
    tn = int(((pred == -1) & (actual == -1)).sum())
    fp = int(((pred == 1) & (actual == -1)).sum())
    fn = int(((pred == -1) & (actual == 1)).sum())
    accuracy = float((tp + tn) / n)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    tpr = recall
    tnr = tn / (tn + fp) if (tn + fp) > 0 else 0.0
    balanced_accuracy = float((tpr + tnr) / 2)
    p_green_given_green = precision
    p_red_given_red = tn / (tn + fn) if (tn + fn) > 0 else 0.0
    accuracy_uplift = accuracy - baseline_green

    return {
        "n": n,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "accuracy": accuracy,
        "balanced_accuracy": balanced_accuracy,
        "precision": precision,
        "recall": recall,
        "p_green_given_green": p_green_given_green,
        "p_red_given_red": p_red_given_red,
        "baseline_green": baseline_green,
        "accuracy_uplift": accuracy_uplift,
        "p_green_given_green_ci": _wilson_ci(tp, tp + fp),
        "p_red_given_red_ci": _wilson_ci(tn, tn + fn),
        "accuracy_uplift_ci": _bootstrap_uplift(rng, pred, actual, baseline_green),
        "uplift_p_value": _permutation_p_value(rng, pred, actual, accuracy),
    }


def run_backtest(
    settings: Settings,
    symbol: str,
    start: str,
    end: str,
    k: int,
    min_body_bps: float = 0.0,
    min_volume_quantile: float = 0.0,
    weekday_mode: str = "utc_weekend",
    require_full_window: bool = True,
    seed: int = 42,
) -> Dict[str, Any]:
    start_time = time.perf_counter()
    bars_1m, meta = build_1m_bars(settings, symbol, start, end)
    prep_start = time.perf_counter()
    arrays = _prepare_window_arrays(bars_1m, require_full_window=require_full_window)
    prep_time = time.perf_counter() - prep_start

    rng = np.random.default_rng(seed)
    if arrays.window_start.size == 0:
        return {
            "config": {
                "symbol": symbol,
                "start": start,
                "end": end,
                "k": k,
                "min_body_bps": min_body_bps,
                "min_volume_quantile": min_volume_quantile,
                "weekday_mode": weekday_mode,
                "require_full_window": require_full_window,
            },
            "meta": meta,
            "segments": {},
            "timing": {"total_s": 0.0, "prep_s": prep_time},
        }

    if k < 0 or k > 14:
        raise ValueError("k must be between 0 and 14")

    bar_open = arrays.bar_open[:, k]
    bar_close = arrays.bar_close[:, k]
    bar_volume = arrays.bar_volume[:, k]
    pred_dir = _label_direction(bar_open, bar_close)
    actual_dir = arrays.label

    body_bps = np.zeros_like(bar_open, dtype=np.float64)
    valid_open = bar_open != 0
    body_bps[valid_open] = np.abs(bar_close[valid_open] - bar_open[valid_open]) / bar_open[valid_open] * 10000

    # Volume rank based on prefix up to k (no lookahead)
    prefix = arrays.bar_volume[:, : k + 1]
    vol_rank = (prefix <= bar_volume[:, None]).sum(axis=1) / (k + 1)

    base_mask = (
        (pred_dir != 0)
        & (actual_dir != 0)
        & (body_bps >= min_body_bps)
        & (vol_rank >= min_volume_quantile)
    )

    segment_masks = _segment_mask(arrays.flags, weekday_mode)
    segments: Dict[str, Any] = {}

    for segment, window_mask in segment_masks.items():
        usable_windows = window_mask & (actual_dir != 0)
        baseline_green = float((actual_dir[usable_windows] == 1).mean()) if usable_windows.any() else 0.0
        mask = base_mask & window_mask
        pred = pred_dir[mask]
        actual = actual_dir[mask]
        segments[segment] = _compute_metrics(pred, actual, baseline_green, rng)

    total_time = time.perf_counter() - start_time
    return {
        "config": {
            "symbol": symbol,
            "start": start,
            "end": end,
            "k": k,
            "min_body_bps": min_body_bps,
            "min_volume_quantile": min_volume_quantile,
            "weekday_mode": weekday_mode,
            "require_full_window": require_full_window,
        },
        "meta": meta,
        "segments": segments,
        "timing": {"total_s": total_time, "prep_s": prep_time},
    }


def run_optimizer(
    settings: Settings,
    symbol: str,
    start: str,
    end: str,
    k_values: Iterable[int],
    min_body_bps_values: Iterable[float],
    min_volume_quantile_values: Iterable[float],
    weekday_mode: str = "utc_weekend",
    require_full_window: bool = True,
    train_end: Optional[str] = None,
    seed: int = 42,
) -> Dict[str, Any]:
    start_time = time.perf_counter()
    bars_1m, meta = build_1m_bars(settings, symbol, start, end)
    arrays = _prepare_window_arrays(bars_1m, require_full_window=require_full_window)
    rng = np.random.default_rng(seed)

    if arrays.window_start.size == 0:
        return {
            "config": {},
            "meta": meta,
            "ranked": [],
            "best": None,
            "timing": {"total_s": 0.0},
        }

    if train_end:
        train_end_dt, _ = parse_datetime_range(train_end, train_end)
        train_cut = to_ms(train_end_dt)
    else:
        split_idx = int(len(arrays.window_start) * 0.7)
        train_cut = arrays.window_start[split_idx] if split_idx < len(arrays.window_start) else arrays.window_start[-1]

    train_mask = arrays.window_start <= train_cut
    test_mask = arrays.window_start > train_cut

    segment_masks = _segment_mask(arrays.flags, weekday_mode)
    primary_mask = segment_masks["ALL"] if weekday_mode == "all" else segment_masks["WEEKEND_ONLY"]
    if weekday_mode == "ny_weekend":
        primary_mask = segment_masks["WEEKEND_ONLY"]
    elif weekday_mode == "utc_weekend":
        primary_mask = segment_masks["WEEKEND_ONLY"]
    elif weekday_mode == "cme_closed":
        primary_mask = segment_masks["CME_CLOSED_ONLY"]

    bar_open = arrays.bar_open
    bar_close = arrays.bar_close
    bar_volume = arrays.bar_volume
    actual_dir = arrays.label

    ranked: List[Dict[str, Any]] = []
    best = None

    for k in k_values:
        if k < 0 or k > 14:
            continue
        pred_dir = _label_direction(bar_open[:, k], bar_close[:, k])
        body_bps = np.zeros_like(bar_open[:, k], dtype=np.float64)
        valid_open = bar_open[:, k] != 0
        body_bps[valid_open] = np.abs(bar_close[:, k][valid_open] - bar_open[:, k][valid_open]) / bar_open[:, k][valid_open] * 10000
        prefix = bar_volume[:, : k + 1]
        vol_rank = (prefix <= bar_volume[:, k][:, None]).sum(axis=1) / (k + 1)

        for min_body_bps in min_body_bps_values:
            for min_volume_quantile in min_volume_quantile_values:
                base_mask = (
                    (pred_dir != 0)
                    & (actual_dir != 0)
                    & (body_bps >= min_body_bps)
                    & (vol_rank >= min_volume_quantile)
                    & primary_mask
                )
                train_sel = base_mask & train_mask
                test_sel = base_mask & test_mask

                train_baseline = float((actual_dir[train_mask & primary_mask] == 1).mean()) if (train_mask & primary_mask).any() else 0.0
                test_baseline = float((actual_dir[test_mask & primary_mask] == 1).mean()) if (test_mask & primary_mask).any() else 0.0

                train_metrics = _compute_metrics(pred_dir[train_sel], actual_dir[train_sel], train_baseline, rng)
                test_metrics = _compute_metrics(pred_dir[test_sel], actual_dir[test_sel], test_baseline, rng)

                row = {
                    "k": int(k),
                    "min_body_bps": float(min_body_bps),
                    "min_volume_quantile": float(min_volume_quantile),
                    "train": train_metrics,
                    "test": test_metrics,
                }
                ranked.append(row)
                if best is None or train_metrics["accuracy_uplift"] > best["train"]["accuracy_uplift"]:
                    best = row

    ranked_sorted = sorted(ranked, key=lambda r: r["train"]["accuracy_uplift"], reverse=True)
    total_time = time.perf_counter() - start_time
    return {
        "config": {
            "symbol": symbol,
            "start": start,
            "end": end,
            "weekday_mode": weekday_mode,
            "require_full_window": require_full_window,
            "train_end": train_end or datetime.fromtimestamp(train_cut / 1000, tz=timezone.utc).isoformat(),
        },
        "meta": meta,
        "ranked": ranked_sorted,
        "best": best,
        "timing": {"total_s": total_time},
    }

