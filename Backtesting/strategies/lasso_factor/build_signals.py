from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, Sequence, Tuple

import json
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LassoCV
from sklearn.model_selection import TimeSeriesSplit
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


def _build_factor_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    close = df["close"]
    volume = df["volume"]
    ret1 = np.log(close / close.shift(1))

    out["MKT"] = ret1
    out["MOM2"] = np.log(close / close.shift(2))
    out["MOM6"] = np.log(close / close.shift(6))
    out["REV1"] = -ret1

    # Residual momentum proxy: MOM2 residualized by MKT over a rolling window.
    cov = out["MOM2"].rolling(48).cov(out["MKT"])
    var = out["MKT"].rolling(48).var()
    beta = cov / var.replace(0, np.nan)
    out["RMOM"] = out["MOM2"] - beta * out["MKT"]

    out["VOL6"] = ret1.rolling(6).std()
    out["VOL24"] = ret1.rolling(24).std()
    out["SKEW24"] = ret1.rolling(24).skew()
    out["KURT24"] = ret1.rolling(24).kurt()

    out["VOLMOM"] = np.log((volume.rolling(6).mean() + 1e-9) / (volume.rolling(24).mean() + 1e-9))
    out["RANGE"] = (df["high"] - df["low"]) / close
    out["AMIHUD"] = ret1.abs() / (volume + 1e-9)

    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    out["BBZ"] = (close - sma20) / (2 * std20)

    delta = close.diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    rs = up.rolling(14).mean() / down.rolling(14).mean().replace(0, np.nan)
    out["RSI14"] = 100 - (100 / (1 + rs))

    out["target_next"] = np.log(close.shift(-1) / close)
    return out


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


def _score_positions(y_next: np.ndarray, pos: np.ndarray, fee: float, ann: float) -> Tuple[float, float]:
    turnover = np.abs(np.diff(pos, prepend=0.0))
    pnl = pos * y_next - turnover * float(fee)
    mu = float(np.mean(pnl))
    sigma = float(np.std(pnl))
    sharpe = 0.0 if sigma < 1e-12 else float((mu / sigma) * ann)
    return sharpe, float(np.sum(pnl))


def _choose_threshold(
    pred: np.ndarray,
    y: np.ndarray,
    *,
    ann: float,
    fee: float,
    quantiles: Sequence[float],
    min_hold_bars: int,
) -> Tuple[float, float]:
    abs_pred = np.abs(pred)
    if abs_pred.size == 0:
        return 0.0, 0.0
    candidates = sorted({float(np.quantile(abs_pred, q)) for q in quantiles})
    best_theta = 0.0
    best_sharpe = -1e18
    for theta in candidates:
        sig = np.where(pred > theta, 1.0, np.where(pred < -theta, -1.0, 0.0))
        pos = _apply_min_hold(sig, min_hold_bars=min_hold_bars)
        sharpe, _ = _score_positions(y, pos, fee=fee, ann=ann)
        if sharpe > best_sharpe:
            best_sharpe = sharpe
            best_theta = theta
    return float(best_theta), float(best_sharpe)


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
    fee: float = 0.0002,
    stop_loss_pct: float = 0.08,
    direction: float = 1.0,
    min_hold_bars: int = 2,
    threshold_quantiles: Sequence[float] = (0.5, 0.6, 0.7, 0.8, 0.9),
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
        raise FileNotFoundError(f"No {bar_tf} bars found for lasso factor strategy")

    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    factors = _build_factor_frame(df)
    ann = _annualization_factor(bar_tf)

    train_start_ms, _ = day_bounds_ms(train_start)
    _, train_end_ms = day_bounds_ms(train_end)
    test_start_ms, _ = day_bounds_ms(test_start)
    _, test_end_ms = day_bounds_ms(test_end)

    bar_ms = parse_tf_to_ms(bar_tf)
    known = factors.drop(columns=["target_next"]).notnull().all(axis=1)
    # A label reaches one bar ahead: rows whose label ends inside the test period are not for training.
    resolved = factors["target_next"].notnull() & (df["ts"] + 2 * bar_ms <= test_start_ms)

    train_mask = (df["ts"] >= train_start_ms) & (df["ts"] <= train_end_ms) & known & resolved
    test_mask = (df["ts"] >= test_start_ms) & (df["ts"] <= test_end_ms) & known

    feat_cols = [c for c in factors.columns if c != "target_next"]
    X_train = factors.loc[train_mask, feat_cols].to_numpy(dtype=float)
    y_train = factors.loc[train_mask, "target_next"].to_numpy(dtype=float)

    if X_train.shape[0] < 200:
        raise ValueError("Insufficient rows to train lasso factor model")

    scaler = StandardScaler()
    X_train_s = scaler.fit_transform(X_train)

    # Validated on later data than it was fitted on, one bar apart.
    model = LassoCV(cv=TimeSeriesSplit(n_splits=5, gap=1), random_state=42, alphas=100, max_iter=10000)
    model.fit(X_train_s, y_train)

    pred_train = model.predict(X_train_s)
    theta, train_sharpe = _choose_threshold(
        pred_train,
        y_train,
        ann=ann,
        fee=fee,
        quantiles=threshold_quantiles,
        min_hold_bars=min_hold_bars,
    )

    X_test = factors.loc[test_mask, feat_cols].to_numpy(dtype=float)
    y_test = factors.loc[test_mask, "target_next"].fillna(0.0).to_numpy(dtype=float)
    pred_test = model.predict(scaler.transform(X_test))
    test_ts = df.loc[test_mask, "ts"].astype(int).to_list()

    sig = np.where(pred_test > theta, 1.0, np.where(pred_test < -theta, -1.0, 0.0)) * float(direction)
    pos = _apply_min_hold(sig, min_hold_bars=min_hold_bars)
    test_sharpe, test_pnl = _score_positions(y_test, pos, fee=fee, ann=ann)

    changes = decided_changes(
        test_ts,
        pos,
        bar_ms=bar_ms,
        qty=qty if notional_usd is None else None,
        notional_usd=notional_usd,
        close=df.loc[test_mask, "close"].to_numpy(dtype=float),
        flat_at=test_end_ms + 1 - bar_ms,
    )

    nonzero = {k: float(v) for k, v in zip(feat_cols, model.coef_) if abs(v) > 1e-12}

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        "paper": "10.1016/j.ribaf.2026.103298",
        "bar_tf": bar_tf,
        "alpha": float(model.alpha_),
        "selected_factors": nonzero,
        "core_factor_presence": {
            "MKT": "MKT" in nonzero,
            "MOM2": "MOM2" in nonzero,
            "RMOM": "RMOM" in nonzero,
        },
        "threshold": theta,
        "threshold_quantiles": list(threshold_quantiles),
        "direction": float(direction),
        "min_hold_bars": int(min_hold_bars),
        "train_sharpe_bar_model": float(train_sharpe),
        "test_sharpe_bar_model": float(test_sharpe),
        "test_pnl_bar_model": float(test_pnl),
        "train_rows": int(X_train.shape[0]),
        "test_rows": int(X_test.shape[0]),
        "signal_changes": int(len(changes)),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (artifacts_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    strategy_params = {
        "signal_changes": changes,
        "stop_loss_pct": float(stop_loss_pct),
    }
    return SignalBuildResult(strategy_params=strategy_params, metadata=metadata)
