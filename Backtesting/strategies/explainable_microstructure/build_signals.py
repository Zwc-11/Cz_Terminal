from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List

import json
import sys

import numpy as np
import polars as pl
from catboost import CatBoostRegressor
import optuna
from sklearn.model_selection import TimeSeriesSplit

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
from bmxbt.utils import parse_datetime_range, to_ms  # noqa: E402
from common.schedule import decided_changes  # noqa: E402

LABEL_MS = 3_000  # target_3s

FEATURE_COLS = [
    "l1_imbalance",
    "net_order_flow",
    "vwap_sell_to_mid",
    "volatility",
    "spread",
    "volume_concentration",
    "volume_traded",
    "trade_price_variance",
    "n_trades",
    "vwap_buy_to_mid",
]


@dataclass
class SignalBuildResult:
    strategy_params: Dict[str, Any]
    metadata: Dict[str, Any]


def _tf_to_ms(tf: str) -> int:
    if tf == "1s":
        return 1000
    if tf.endswith("m"):
        return int(tf[:-1]) * 60 * 1000
    if tf.endswith("h"):
        return int(tf[:-1]) * 60 * 60 * 1000
    raise ValueError(f"Unsupported timeframe: {tf}")


def _gmadl(y_true: np.ndarray, y_pred: np.ndarray, a: float = 50.0, b: float = 1.0) -> float:
    score = (1.0 / (1.0 + np.exp(-a * y_true * y_pred))) - 0.5
    return float(np.mean(-score * (np.abs(y_true) ** b)))


def _load_second_dataset(symbol: str, start: str, end: str) -> pl.DataFrame:
    settings = load_settings()

    trade_cols = ["ts", "price", "qty", "side"]
    trades_lf = scan_lake_ts(settings.lake_root, "trades", symbol, start, end, columns=trade_cols)
    if trades_lf is None:
        trades_lf = scan_lake_ts(settings.lake_root, "aggTrades", symbol, start, end, columns=trade_cols)
    if trades_lf is None:
        raise FileNotFoundError("trades/aggTrades data not found for requested range")

    buy_notional = pl.when(pl.col("side") > 0).then(pl.col("price") * pl.col("qty")).otherwise(0.0)
    sell_notional = pl.when(pl.col("side") < 0).then(pl.col("price") * pl.col("qty")).otherwise(0.0)
    buy_qty = pl.when(pl.col("side") > 0).then(pl.col("qty")).otherwise(0.0)
    sell_qty = pl.when(pl.col("side") < 0).then(pl.col("qty")).otherwise(0.0)
    total_notional = (pl.col("price") * pl.col("qty")).sum()

    trades = (
        trades_lf.with_columns(((pl.col("ts") // 1000) * 1000).alias("sec_ts"))
        .group_by("sec_ts")
        .agg(
            [
                (pl.col("qty") * pl.col("side")).sum().alias("net_order_flow"),
                pl.col("qty").sum().alias("volume_traded"),
                pl.len().alias("n_trades"),
                pl.col("price").max().alias("price_high"),
                pl.col("price").min().alias("price_low"),
                pl.col("price").var().fill_null(0.0).alias("trade_price_variance"),
                total_notional.alias("total_notional"),
                buy_notional.sum().alias("buy_notional"),
                sell_notional.sum().alias("sell_notional"),
                buy_qty.sum().alias("buy_qty"),
                sell_qty.sum().alias("sell_qty"),
            ]
        )
        .sort("sec_ts")
    ).collect()

    start_dt, end_dt = parse_datetime_range(start, end)
    start_sec = (to_ms(start_dt) // 1000) * 1000
    end_sec = (to_ms(end_dt) // 1000) * 1000
    base = pl.DataFrame({"sec_ts": np.arange(start_sec, end_sec + 1000, 1000, dtype=np.int64)})

    df = base.join(trades, on="sec_ts", how="left").sort("sec_ts")
    df = df.with_columns(
        [
            pl.col("net_order_flow").fill_null(0.0),
            pl.col("volume_traded").fill_null(0.0),
            pl.col("n_trades").fill_null(0),
            pl.col("trade_price_variance").fill_null(0.0),
            pl.col("buy_notional").fill_null(0.0),
            pl.col("sell_notional").fill_null(0.0),
            pl.col("buy_qty").fill_null(0.0),
            pl.col("sell_qty").fill_null(0.0),
            pl.col("price_high").fill_null(strategy="forward"),
            pl.col("price_low").fill_null(strategy="forward"),
            pl.col("total_notional").fill_null(0.0),
        ]
    )

    df = df.with_columns(
        [
            pl.when(pl.col("volume_traded") > 0)
            .then(pl.col("total_notional") / pl.col("volume_traded"))
            .otherwise(None)
            .alias("mid_raw")
        ]
    ).with_columns(pl.col("mid_raw").forward_fill().alias("mid"))

    df = df.with_columns(
        [
            ((pl.col("price_high") - pl.col("price_low")) / pl.col("mid")).fill_null(0.0).alias("spread"),
            pl.when(pl.col("volume_traded") > 0)
            .then((pl.col("buy_qty") - pl.col("sell_qty")) / pl.col("volume_traded"))
            .otherwise(0.0)
            .alias("l1_imbalance"),
            pl.when(pl.col("buy_qty") > 0)
            .then((pl.col("buy_notional") / pl.col("buy_qty") - pl.col("mid")) / pl.col("mid"))
            .otherwise(0.0)
            .alias("vwap_buy_to_mid"),
            pl.when(pl.col("sell_qty") > 0)
            .then((pl.col("sell_notional") / pl.col("sell_qty") - pl.col("mid")) / pl.col("mid"))
            .otherwise(0.0)
            .alias("vwap_sell_to_mid"),
            pl.when(pl.col("volume_traded") > 0)
            .then((pl.col("buy_qty") - pl.col("sell_qty")).abs() / pl.col("volume_traded"))
            .otherwise(0.0)
            .alias("volume_concentration"),
            (pl.col("trade_price_variance") / (pl.col("mid") * pl.col("mid"))).fill_null(0.0).alias("trade_price_variance"),
        ]
    )

    df = df.with_columns(
        [
            (pl.col("mid").log().diff().rolling_std(window_size=60).fill_null(0.0)).alias("volatility"),
            (pl.col("mid").shift(-3).log() - pl.col("mid").log()).alias("target_3s"),
        ]
    )

    # The last seconds have no label yet. They are left in: whoever trains drops them.
    return df.drop_nulls(["mid"])


def _training_rows(df: pl.DataFrame, start_ms: int, end_ms: int, test_start_ms: int) -> pl.DataFrame:
    """Seconds of the training period whose label, three seconds ahead, was known before the test."""
    last = min(end_ms, test_start_ms - LABEL_MS - 1000)
    return df.filter((pl.col("sec_ts") >= start_ms) & (pl.col("sec_ts") <= last)).drop_nulls(["target_3s"])


def _optimize_catboost(
    X_train: np.ndarray,
    y_train: np.ndarray,
    seed: int = 42,
    n_trials: int = 8,
) -> Dict[str, Any]:
    tscv = TimeSeriesSplit(n_splits=3, gap=LABEL_MS // 1000)

    def objective(trial: optuna.Trial) -> float:
        params = {
            "iterations": trial.suggest_int("iterations", 150, 500),
            "depth": trial.suggest_int("depth", 4, 8),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.15, log=True),
            "l2_leaf_reg": trial.suggest_float("l2_leaf_reg", 1.0, 20.0),
            "subsample": trial.suggest_float("subsample", 0.6, 1.0),
            "loss_function": "RMSE",
            "random_seed": seed,
            "verbose": 0,
        }
        scores = []
        for train_idx, valid_idx in tscv.split(X_train):
            model = CatBoostRegressor(**params)
            model.fit(X_train[train_idx], y_train[train_idx])
            pred = model.predict(X_train[valid_idx])
            scores.append(_gmadl(y_train[valid_idx], pred))
        return float(np.mean(scores))

    sampler = optuna.samplers.TPESampler(seed=seed)
    study = optuna.create_study(direction="minimize", sampler=sampler)
    study.optimize(objective, n_trials=n_trials, show_progress_bar=False)
    return study.best_params


def _choose_threshold(pred: np.ndarray, y: np.ndarray) -> float:
    abs_pred = np.abs(pred)
    quantiles = [0.55, 0.65, 0.75, 0.85, 0.9]
    candidates = sorted({float(np.quantile(abs_pred, q)) for q in quantiles if abs_pred.size > 0})
    if not candidates:
        return 0.0
    best_theta = candidates[0]
    best_score = -1e18
    for theta in candidates:
        sig = np.where(pred > theta, 1.0, np.where(pred < -theta, -1.0, 0.0))
        # Position changes only on signal changes, with tiny turnover penalty.
        pos = np.zeros_like(sig)
        last = 0.0
        for i, s in enumerate(sig):
            if s != last:
                last = s
            pos[i] = last
        turnover = np.abs(np.diff(pos, prepend=0.0)).sum()
        score = float(np.sum(pos * y) - 1e-5 * turnover)
        if score > best_score:
            best_score = score
            best_theta = theta
    return float(best_theta)


def bar_changes(
    seconds: pl.DataFrame,
    sec_sig: np.ndarray,
    *,
    tf_ms: int,
    bar_signal_threshold: float,
    min_hold_bars: int,
    direction: float,
    qty: float | None,
    notional_usd: float | None,
    flat_at: int | None,
) -> tuple[List[List[float]], int]:
    """One vote per bar from the signals of its seconds, decided when the bar is over."""
    bars = (
        seconds.select(
            ((pl.col("sec_ts") // tf_ms) * tf_ms).alias("bar_ts"),
            pl.col("mid"),
            pl.Series("sec_sig", np.asarray(sec_sig, dtype=float)),
        )
        .group_by("bar_ts", maintain_order=True)
        .agg(pl.col("sec_sig").mean(), pl.col("mid").last())
        .sort("bar_ts")
    )
    vote = bars.get_column("sec_sig").to_numpy()
    raw = np.where(vote > bar_signal_threshold, 1.0, np.where(vote < -bar_signal_threshold, -1.0, 0.0))
    side = np.zeros_like(raw)
    last, last_change, hold = 0.0, -(10**9), max(int(min_hold_bars), 1)
    for i, wanted in enumerate(raw * float(direction)):
        if wanted != last and (i - last_change) >= hold:
            last, last_change = float(wanted), i
        side[i] = last
    changes = decided_changes(
        bars.get_column("bar_ts").to_numpy(),
        side,
        bar_ms=tf_ms,
        qty=qty,
        notional_usd=notional_usd,
        close=bars.get_column("mid").to_numpy(),
        flat_at=flat_at,
    )
    return changes, bars.height


def build_signals(
    *,
    symbol: str,
    train_start: str,
    train_end: str,
    test_start: str,
    test_end: str,
    artifacts_dir: Path,
    qty: float = 0.01,
    notional_usd: float | None = None,
    signal_tf: str = "1m",
    bar_signal_threshold: float = 0.45,
    min_hold_bars: int = 4,
    direction: float = 1.0,
    optuna_trials: int = 8,
) -> SignalBuildResult:
    def day_bounds_ms(day: str) -> tuple[int, int]:
        start_dt = datetime.fromisoformat(day)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=1) - timedelta(milliseconds=1)
        return int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)

    all_df = _load_second_dataset(symbol, train_start, test_end)

    train_start_ms, _ = day_bounds_ms(train_start)
    _, train_end_ms = day_bounds_ms(train_end)
    test_start_ms, _ = day_bounds_ms(test_start)
    _, test_end_ms = day_bounds_ms(test_end)

    train_df = _training_rows(all_df, train_start_ms, train_end_ms, test_start_ms)
    test_df = all_df.filter((pl.col("sec_ts") >= test_start_ms) & (pl.col("sec_ts") <= test_end_ms))

    if train_df.height < 5000 or test_df.height < 1000:
        raise ValueError("Insufficient rows for microstructure training/testing")

    X_train = train_df.select(FEATURE_COLS).to_numpy()
    y_train = train_df.get_column("target_3s").to_numpy()
    X_test = test_df.select(FEATURE_COLS).to_numpy()

    best_params = _optimize_catboost(X_train, y_train, n_trials=optuna_trials)
    model = CatBoostRegressor(
        **best_params,
        loss_function="RMSE",
        random_seed=42,
        verbose=0,
    )
    model.fit(X_train, y_train)

    pred_train = model.predict(X_train)
    pred_test = model.predict(X_test)
    theta = _choose_threshold(pred_train, y_train)
    sec_sig = np.where(pred_test > theta, 1.0, np.where(pred_test < -theta, -1.0, 0.0))

    changes, test_bars = bar_changes(
        test_df,
        sec_sig,
        tf_ms=_tf_to_ms(signal_tf),
        bar_signal_threshold=bar_signal_threshold,
        min_hold_bars=min_hold_bars,
        direction=direction,
        qty=qty if notional_usd is None else None,
        notional_usd=notional_usd,
        flat_at=test_end_ms + 1 - _tf_to_ms(signal_tf),
    )

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    model_path = artifacts_dir / "catboost_model.cbm"
    model.save_model(str(model_path))

    metadata = {
        "paper": "arXiv:2602.00776",
        "feature_cols": FEATURE_COLS,
        "best_params": best_params,
        "theta": theta,
        "signal_tf": signal_tf,
        "bar_signal_threshold": bar_signal_threshold,
        "min_hold_bars": int(min_hold_bars),
        "direction": float(direction),
        "optuna_trials": int(optuna_trials),
        "train_rows": train_df.height,
        "test_rows": test_df.height,
        "test_bar_rows": int(test_bars),
        "signal_changes": int(len(changes)),
        "pred_train_mean": float(np.mean(pred_train)),
        "pred_test_mean": float(np.mean(pred_test)),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (artifacts_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    strategy_params = {
        "signal_changes": changes,
        "stop_loss_pct": None,
    }
    return SignalBuildResult(strategy_params=strategy_params, metadata=metadata)
