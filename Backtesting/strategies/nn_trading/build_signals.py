from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import json
import sys

import numpy as np
import pandas as pd
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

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

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402
from bmxbt.utils import parse_tf_to_ms  # noqa: E402
from common.schedule import decided_changes  # noqa: E402


@dataclass
class SignalBuildResult:
    strategy_params: Dict[str, Any]
    metadata: Dict[str, Any]


def _tf_to_minutes(tf: str) -> int:
    if tf.endswith("m"):
        return int(tf[:-1])
    if tf.endswith("h"):
        return int(tf[:-1]) * 60
    raise ValueError(f"Unsupported timeframe: {tf}")


def _annualization_factor(tf: str) -> float:
    mins = _tf_to_minutes(tf)
    periods_per_year = (60.0 * 24.0 * 365.0) / float(mins)
    return float(np.sqrt(periods_per_year))


def _rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    ma_up = up.rolling(period).mean()
    ma_down = down.rolling(period).mean()
    rs = ma_up / ma_down.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _ultosc(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr_low = pd.concat([df["low"], prev_close], axis=1).min(axis=1)
    tr_high = pd.concat([df["high"], prev_close], axis=1).max(axis=1)
    bp = df["close"] - tr_low
    tr = tr_high - tr_low
    avg7 = bp.rolling(7).sum() / tr.rolling(7).sum()
    avg14 = bp.rolling(14).sum() / tr.rolling(14).sum()
    avg28 = bp.rolling(28).sum() / tr.rolling(28).sum()
    return 100.0 * (4 * avg7 + 2 * avg14 + avg28) / 7.0


def _candlestick_features(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    upper = h - pd.concat([o, c], axis=1).max(axis=1)
    lower = pd.concat([o, c], axis=1).min(axis=1) - l

    out["pat_doji"] = (body / rng < 0.1).astype(int)
    out["pat_gravestone_doji"] = ((body / rng < 0.1) & (upper > 2 * lower)).astype(int)
    out["pat_dragonfly_doji"] = ((body / rng < 0.1) & (lower > 2 * upper)).astype(int)

    prev_o = o.shift(1)
    prev_c = c.shift(1)
    prev_body_low = pd.concat([prev_o, prev_c], axis=1).min(axis=1)
    prev_body_high = pd.concat([prev_o, prev_c], axis=1).max(axis=1)
    body_low = pd.concat([o, c], axis=1).min(axis=1)
    body_high = pd.concat([o, c], axis=1).max(axis=1)

    out["pat_bullish_engulfing"] = ((prev_c < prev_o) & (c > o) & (body_low <= prev_body_low) & (body_high >= prev_body_high)).astype(int)
    out["pat_bearish_engulfing"] = ((prev_c > prev_o) & (c < o) & (body_low <= prev_body_low) & (body_high >= prev_body_high)).astype(int)

    out["pat_hammer"] = ((lower > 2 * body) & (upper < body)).astype(int)
    out["pat_hanging_man"] = ((lower > 2 * body) & (upper < body) & (c < o)).astype(int)
    out["pat_inverted_hammer"] = ((upper > 2 * body) & (lower < body) & (c > o)).astype(int)
    out["pat_shooting_star"] = ((upper > 2 * body) & (lower < body) & (c < o)).astype(int)

    out["pat_morning_star"] = ((c.shift(2) < o.shift(2)) & (body.shift(1) < body.shift(2)) & (c > o) & (c > ((o.shift(2) + c.shift(2)) / 2))).astype(int)
    out["pat_evening_star"] = ((c.shift(2) > o.shift(2)) & (body.shift(1) < body.shift(2)) & (c < o) & (c < ((o.shift(2) + c.shift(2)) / 2))).astype(int)

    out["pat_bullish_harami"] = ((prev_c < prev_o) & (c > o) & (body_high < prev_body_high) & (body_low > prev_body_low)).astype(int)
    out["pat_bearish_harami"] = ((prev_c > prev_o) & (c < o) & (body_high < prev_body_high) & (body_low > prev_body_low)).astype(int)

    out["pat_piercing_line"] = ((prev_c < prev_o) & (o < prev_c) & (c > (prev_o + prev_c) / 2)).astype(int)
    out["pat_dark_cloud_cover"] = ((prev_c > prev_o) & (o > prev_c) & (c < (prev_o + prev_c) / 2)).astype(int)

    out["pat_three_white_soldiers"] = ((c > o) & (c.shift(1) > o.shift(1)) & (c.shift(2) > o.shift(2))).astype(int)
    out["pat_three_black_crows"] = ((c < o) & (c.shift(1) < o.shift(1)) & (c.shift(2) < o.shift(2))).astype(int)

    out["pat_inside_bar"] = ((h < h.shift(1)) & (l > l.shift(1))).astype(int)
    out["pat_outside_bar"] = ((h > h.shift(1)) & (l < l.shift(1))).astype(int)

    out["pat_marubozu_bull"] = ((c > o) & (upper / rng < 0.05) & (lower / rng < 0.05)).astype(int)
    out["pat_marubozu_bear"] = ((c < o) & (upper / rng < 0.05) & (lower / rng < 0.05)).astype(int)
    out["pat_long_upper_shadow"] = (upper / rng > 0.6).astype(int)
    out["pat_long_lower_shadow"] = (lower / rng > 0.6).astype(int)
    return out


def _build_features(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    feat = pd.DataFrame(index=df.index)
    feat = pd.concat([feat, _candlestick_features(df)], axis=1)

    close = df["close"]
    vol = df["volume"]

    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    feat["ind_bollinger_z"] = (close - sma20) / (2 * std20)
    feat["ind_ultosc"] = _ultosc(df)
    feat["ind_rsi14"] = _rsi(close, 14)
    feat["ind_close_pct_change"] = close.pct_change()
    feat["ind_close_zscore_30"] = (close - close.rolling(30).mean()) / close.rolling(30).std()
    feat["ind_volume_zscore_30"] = (vol - vol.rolling(30).mean()) / vol.rolling(30).std()

    ema1 = close.ewm(span=1, adjust=False).mean()
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema100 = close.ewm(span=100, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()
    feat["ema_cross_1_20"] = (ema1 - ema20) / close
    feat["ema_cross_1_50"] = (ema1 - ema50) / close
    feat["ema_cross_1_100"] = (ema1 - ema100) / close
    feat["ema_cross_21_50"] = (ema21 - ema50) / close

    dt = pd.to_datetime(df["ts"], unit="ms", utc=True)
    feat["time_slot_in_day"] = ((dt.dt.hour // 4).astype(float))
    feat["time_day_of_week"] = dt.dt.dayofweek.astype(float)
    feat["time_month"] = dt.dt.month.astype(float)

    feature_cols = list(feat.columns)
    return feat, feature_cols


def _label_series(df: pd.DataFrame, fwin: int, alpha: float) -> pd.Series:
    future_ret = np.log(df["close"].shift(-fwin) / df["close"])
    labels = pd.Series(index=df.index, data=1, dtype=np.int64)  # hold
    labels[future_ret >= alpha] = 0  # long
    labels[future_ret <= -alpha] = 2  # short
    return labels


def _resolved_before(df: pd.DataFrame, fwin: int, bar_ms: int, moment: int) -> pd.Series:
    """Rows whose label, ``fwin`` bars ahead, was known by ``moment``."""
    label_known_at = df["ts"].shift(-fwin) + bar_ms
    return label_known_at.notnull() & (label_known_at <= moment)


def _balance_train(X: np.ndarray, y: np.ndarray, seed: int = 42) -> Tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    idx_buy = np.where(y == 0)[0]
    idx_hold = np.where(y == 1)[0]
    idx_sell = np.where(y == 2)[0]
    keep = max(len(idx_buy), len(idx_sell), 1)
    if len(idx_buy) > keep:
        idx_buy = rng.choice(idx_buy, keep, replace=False)
    if len(idx_sell) > keep:
        idx_sell = rng.choice(idx_sell, keep, replace=False)
    keep_hold = min(len(idx_hold), max(keep * 2, 300))
    if len(idx_hold) > keep_hold:
        idx_hold = rng.choice(idx_hold, keep_hold, replace=False)
    selected = np.concatenate([idx_buy, idx_hold, idx_sell])
    rng.shuffle(selected)
    return X[selected], y[selected]


def _signals_from_preds(preds: np.ndarray, allow_short: bool) -> np.ndarray:
    if allow_short:
        return np.where(preds == 0, 1.0, np.where(preds == 2, -1.0, 0.0))
    return np.where(preds == 0, 1.0, 0.0)


def _apply_min_hold(sig: np.ndarray, min_hold_bars: int) -> np.ndarray:
    hold = max(int(min_hold_bars), 1)
    out = np.zeros_like(sig, dtype=float)
    last = 0.0
    last_change = -10**9
    for i, s in enumerate(sig):
        if s != last and (i - last_change) >= hold:
            last = float(s)
            last_change = i
        out[i] = last
    return out


def _score_signals(close: pd.Series, pos: np.ndarray, fee: float, ann: float) -> Tuple[float, float]:
    ret = np.log(close.shift(-1) / close).fillna(0.0).to_numpy(dtype=float)
    turnover = np.abs(np.diff(pos, prepend=0.0))
    pnl = pos * ret - turnover * float(fee)
    mu = float(np.mean(pnl))
    sigma = float(np.std(pnl))
    sharpe = 0.0 if sigma < 1e-12 else float((mu / sigma) * ann)
    return sharpe, float(np.sum(pnl))


def build_signals(
    *,
    symbol: str,
    train_start: str,
    train_end: str,
    test_start: str,
    test_end: str,
    artifacts_dir: Path,
    bar_tf: str = "5m",
    qty: float = 0.02,
    notional_usd: float | None = None,
    fee: float = 0.0003,
    alpha: float = 0.0015,
    stop_loss_pct: float = 0.03,
    direction: float = 1.0,
    allow_short: bool = True,
    min_hold_bars: int = 2,
    fwin_choices: Sequence[int] = (2, 3, 6, 12),
) -> SignalBuildResult:
    def day_bounds_ms(day: str) -> tuple[int, int]:
        start_dt = datetime.fromisoformat(day)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(days=1) - timedelta(milliseconds=1)
        return int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)

    settings = load_settings()
    bars, _ = load_market_bars(settings.cache_root, settings.lake_root, symbol, bar_tf, train_start, test_end)
    if bars.is_empty():
        raise FileNotFoundError(f"No {bar_tf} bars found for strategy_nn_trading")

    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    feat, feature_cols = _build_features(df)
    ann = _annualization_factor(bar_tf)

    train_start_ms, _ = day_bounds_ms(train_start)
    _, train_end_ms = day_bounds_ms(train_end)
    test_start_ms, _ = day_bounds_ms(test_start)
    _, test_end_ms = day_bounds_ms(test_end)

    bar_ms = parse_tf_to_ms(bar_tf)
    mask_train = (df["ts"] >= train_start_ms) & (df["ts"] <= train_end_ms)
    mask_test = (df["ts"] >= test_start_ms) & (df["ts"] <= test_end_ms)

    best = None
    scaler_out = None
    model_out = None
    best_fwin = None

    for fwin in fwin_choices:
        labels = _label_series(df, fwin=fwin, alpha=alpha)
        valid = feat.notnull().all(axis=1) & labels.notnull()
        train_idx = np.where(mask_train & valid & _resolved_before(df, fwin, bar_ms, test_start_ms))[0]
        if train_idx.size < 500:
            continue

        split_at = int(train_idx.size * 0.8)
        train_val = train_idx[split_at:]
        # Labels look fwin bars ahead, so the last ones before the split already know the validation.
        train_fit = train_idx[:split_at]
        train_fit = train_fit[train_fit + fwin < train_val[0]] if train_val.size else train_fit
        if train_fit.size < 300 or train_val.size < 80:
            continue

        X_train = feat.iloc[train_fit][feature_cols].to_numpy(dtype=float)
        y_train = labels.iloc[train_fit].to_numpy(dtype=int)
        if np.unique(y_train).size < 2:
            continue

        Xb, yb = _balance_train(X_train, y_train)
        if np.unique(yb).size < 2:
            continue

        scaler = StandardScaler()
        Xb_scaled = scaler.fit_transform(Xb)

        model = MLPClassifier(
            hidden_layer_sizes=(128, 64, 32),
            activation="relu",
            solver="adam",
            alpha=1e-4,
            learning_rate_init=1e-3,
            max_iter=500,
            random_state=42,
            early_stopping=True,
            validation_fraction=0.1,
            n_iter_no_change=15,
        )
        model.fit(Xb_scaled, yb)

        X_val = feat.iloc[train_val][feature_cols].to_numpy(dtype=float)
        pred_val = model.predict(scaler.transform(X_val))
        sig_val = _signals_from_preds(pred_val, allow_short=allow_short) * float(direction)
        pos_val = _apply_min_hold(sig_val, min_hold_bars=min_hold_bars)
        val_close = df.iloc[train_val].reset_index(drop=True)["close"]
        val_sharpe, val_pnl = _score_signals(val_close, pos_val, fee=fee, ann=ann)

        if best is None or val_sharpe > best:
            best = val_sharpe
            scaler_out = scaler
            model_out = model
            best_fwin = int(fwin)
            best_pnl = float(val_pnl)

    if model_out is None or scaler_out is None or best_fwin is None:
        raise ValueError("Failed to train any MLP model for NN strategy")

    labels = _label_series(df, fwin=best_fwin, alpha=alpha)
    valid = feat.notnull().all(axis=1) & labels.notnull()
    train_all_idx = np.where(mask_train & valid & _resolved_before(df, best_fwin, bar_ms, test_start_ms))[0]
    test_idx = np.where(mask_test & feat.notnull().all(axis=1))[0]
    if test_idx.size < 20:
        raise ValueError("Insufficient test bars for NN strategy")

    # Refit selected model on full train range for the chosen horizon.
    X_train_all = feat.iloc[train_all_idx][feature_cols].to_numpy(dtype=float)
    y_train_all = labels.iloc[train_all_idx].to_numpy(dtype=int)
    Xb, yb = _balance_train(X_train_all, y_train_all)
    scaler = StandardScaler()
    Xb_scaled = scaler.fit_transform(Xb)
    model = MLPClassifier(
        hidden_layer_sizes=(128, 64, 32),
        activation="relu",
        solver="adam",
        alpha=1e-4,
        learning_rate_init=1e-3,
        max_iter=500,
        random_state=42,
        early_stopping=True,
        validation_fraction=0.1,
        n_iter_no_change=15,
    )
    model.fit(Xb_scaled, yb)

    X_test = feat.iloc[test_idx][feature_cols].to_numpy(dtype=float)
    pred_test = model.predict(scaler.transform(X_test))
    sig_test = _signals_from_preds(pred_test, allow_short=allow_short) * float(direction)
    pos_test = _apply_min_hold(sig_test, min_hold_bars=min_hold_bars)
    test_close = df.iloc[test_idx].reset_index(drop=True)["close"]
    test_sharpe, test_pnl = _score_signals(test_close, pos_test, fee=fee, ann=ann)

    test_rows = df.iloc[test_idx].reset_index(drop=True)
    changes = decided_changes(
        test_rows["ts"].to_numpy(),
        pos_test,
        bar_ms=bar_ms,
        qty=qty if notional_usd is None else None,
        notional_usd=notional_usd,
        close=test_rows["close"].to_numpy(dtype=float),
        flat_at=test_end_ms + 1 - bar_ms,
    )

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    model_bundle = {
        "feature_cols": feature_cols,
        "bar_tf": bar_tf,
        "best_fwin": int(best_fwin),
        "best_val_sharpe": float(best),
        "best_val_pnl": float(best_pnl),
        "test_sharpe_bar_model": float(test_sharpe),
        "test_pnl_bar_model": float(test_pnl),
        "alpha": float(alpha),
        "direction": float(direction),
        "allow_short": bool(allow_short),
        "min_hold_bars": int(min_hold_bars),
        "stop_loss_pct": stop_loss_pct,
        "fee": fee,
    }
    (artifacts_dir / "model_metadata.json").write_text(json.dumps(model_bundle, indent=2), encoding="utf-8")

    metadata = {
        "paper": "10.1007/s00500-025-10980-7",
        "bar_tf": bar_tf,
        "best_fwin": int(best_fwin),
        "best_val_sharpe": float(best),
        "test_sharpe_bar_model": float(test_sharpe),
        "test_pnl_bar_model": float(test_pnl),
        "test_bars": int(test_idx.size),
        "signal_changes": int(len(changes)),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    strategy_params = {
        "signal_changes": changes,
        "stop_loss_pct": float(stop_loss_pct),
    }
    return SignalBuildResult(strategy_params=strategy_params, metadata=metadata)
