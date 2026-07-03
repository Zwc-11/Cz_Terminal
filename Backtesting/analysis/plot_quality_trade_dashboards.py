from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import argparse
import json
import sys

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import pandas as pd


THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402


@dataclass
class StrategyData:
    name: str
    result_path: Path
    trade_count: int
    metrics: Dict[str, Any]
    equity_df: pd.DataFrame
    trades_df: pd.DataFrame
    color: str


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_result_path(path: Path) -> Path:
    if path.exists():
        return path
    text = str(path)
    repaired = text.replace("\\Backtesting\\Backtesting\\", "\\Backtesting\\", 1).replace(
        "/Backtesting/Backtesting/",
        "/Backtesting/",
        1,
    )
    repaired_path = Path(repaired)
    if repaired_path.exists():
        return repaired_path
    filename = path.name
    candidates = list((BACKTESTING_ROOT / "results").glob(f"**/{filename}"))
    if candidates:
        return candidates[0]
    return path


def _load_price_series(*, symbol: str, bar_interval: str, start_day: str, end_day: str) -> pd.DataFrame:
    settings = load_settings()
    bars, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        symbol,
        bar_interval,
        start_day,
        end_day,
    )
    if bars.is_empty():
        raise FileNotFoundError(
            f"No bars found for symbol={symbol} tf={bar_interval} between {start_day} and {end_day}"
        )
    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    required_cols = ["ts", "open", "high", "low", "close", "volume"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required bar columns: {missing}")
    out = df[required_cols].copy()
    out["ts"] = out["ts"].astype("int64")
    for col in ["open", "high", "low", "close", "volume"]:
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0.0).astype("float64")
    out["dt"] = pd.to_datetime(out["ts"], unit="ms", utc=True)
    return out


def _to_side_sign(side_value: str) -> int:
    s = str(side_value).lower()
    if "long" in s or "buy" in s:
        return 1
    if "short" in s or "sell" in s:
        return -1
    return 0


def _build_strategy_data(summary: Dict[str, Any], selected_names: List[str]) -> List[StrategyData]:
    palette = ["#5cc8ff", "#ffd166", "#8ecae6", "#ef476f", "#06d6a0"]
    rows = summary.get("rows", [])
    if not isinstance(rows, list) or not rows:
        raise ValueError("Summary has no strategy rows")

    selected_set = set(selected_names)
    out: List[StrategyData] = []
    color_idx = 0
    for row in rows:
        name = str(row.get("strategy", "")).strip()
        if selected_set and name not in selected_set:
            continue
        result_path = _resolve_result_path(Path(str(row.get("result_file", ""))))
        if not result_path.exists():
            raise FileNotFoundError(f"Result file not found: {result_path}")
        result = _load_json(result_path)

        eq_rows = result.get("equity", [])
        if not eq_rows:
            raise ValueError(f"No equity rows in {result_path}")
        equity_df = pd.DataFrame(eq_rows)
        equity_df["ts"] = equity_df["ts"].astype("int64")
        equity_df["equity"] = equity_df["equity"].astype("float64")
        if "drawdown" not in equity_df.columns:
            running_max = equity_df["equity"].cummax().replace(0.0, np.nan)
            equity_df["drawdown"] = (equity_df["equity"] / running_max - 1.0).fillna(0.0)
        else:
            equity_df["drawdown"] = equity_df["drawdown"].astype("float64")
        equity_df["dt"] = pd.to_datetime(equity_df["ts"], unit="ms", utc=True)

        trade_rows = result.get("trades", [])
        if trade_rows:
            trades_df = pd.DataFrame(trade_rows)
        else:
            trades_df = pd.DataFrame(columns=["ts_entry", "ts_exit", "side", "pnl"])
        for col in ["ts_entry", "ts_exit"]:
            if col in trades_df.columns:
                trades_df[col] = pd.to_numeric(trades_df[col], errors="coerce").fillna(0).astype("int64")
            else:
                trades_df[col] = 0
        if "pnl" in trades_df.columns:
            trades_df["pnl"] = pd.to_numeric(trades_df["pnl"], errors="coerce").fillna(0.0).astype("float64")
        else:
            trades_df["pnl"] = 0.0
        if "side" not in trades_df.columns:
            trades_df["side"] = ""
        trades_df["side_sign"] = trades_df["side"].map(_to_side_sign).astype("int8")
        trades_df["dt_entry"] = pd.to_datetime(trades_df["ts_entry"], unit="ms", utc=True)
        trades_df["dt_exit"] = pd.to_datetime(trades_df["ts_exit"], unit="ms", utc=True)
        trades_df = trades_df.sort_values("ts_exit").reset_index(drop=True)
        trades_df["cum_pnl"] = trades_df["pnl"].cumsum()

        out.append(
            StrategyData(
                name=name,
                result_path=result_path,
                trade_count=int(row.get("trade_count", len(trades_df))),
                metrics=dict(result.get("metrics", {})),
                equity_df=equity_df,
                trades_df=trades_df,
                color=palette[color_idx % len(palette)],
            )
        )
        color_idx += 1

    if not out:
        all_names = [str(r.get("strategy", "")).strip() for r in rows]
        raise ValueError(f"No selected strategies found. Available: {all_names}")
    return out


def _entry_points_from_price(
    price_ts: np.ndarray,
    price_close: np.ndarray,
    entry_ts: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    if entry_ts.size == 0 or price_ts.size == 0:
        return np.array([], dtype=np.int64), np.array([], dtype=np.float64)
    idx = np.searchsorted(price_ts, entry_ts)
    idx = np.clip(idx, 0, len(price_ts) - 1)
    return idx.astype(np.int64), price_close[idx].astype(np.float64)


def _apply_axis_theme(ax: plt.Axes) -> None:
    ax.set_facecolor("#101826")
    ax.grid(True, alpha=0.23, color="#64748b", linewidth=0.65)
    for sp in ax.spines.values():
        sp.set_color("#475569")


def _format_metrics_label(strategy: StrategyData) -> str:
    metrics = strategy.metrics
    total_ret = float(metrics.get("total_return", 0.0)) * 100.0
    sharpe = float(metrics.get("sharpe", 0.0))
    mdd = float(metrics.get("max_drawdown", 0.0)) * 100.0
    pf = float(metrics.get("profit_factor", 0.0))
    return (
        f"{strategy.name}\n"
        f"Return: {total_ret:.2f}%  Sharpe: {sharpe:.2f}\n"
        f"Max DD: {mdd:.2f}%  PF: {pf:.2f}  Trades: {strategy.trade_count}"
    )


def _tf_to_ms(bar_interval: str) -> int:
    tf = str(bar_interval).strip().lower()
    if not tf:
        return 60_000
    if tf.endswith("ms"):
        return max(1, int(tf[:-2]))
    unit = tf[-1]
    value = int(tf[:-1]) if tf[:-1].isdigit() else 1
    multipliers = {"s": 1_000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}
    return max(1, value * multipliers.get(unit, 60_000))


def _plot_candles(ax: plt.Axes, window_df: pd.DataFrame) -> None:
    if window_df.empty:
        return
    x = mdates.date2num(window_df["dt"].dt.to_pydatetime())
    if x.size > 1:
        candle_w = max((x[1] - x[0]) * 0.72, 1e-5)
    else:
        candle_w = 1e-4

    for xi, o, h, l, c in zip(
        x,
        window_df["open"].to_numpy(dtype=np.float64),
        window_df["high"].to_numpy(dtype=np.float64),
        window_df["low"].to_numpy(dtype=np.float64),
        window_df["close"].to_numpy(dtype=np.float64),
    ):
        up = c >= o
        body_color = "#22c55e" if up else "#ef4444"
        edge_color = "#14532d" if up else "#7f1d1d"
        ax.vlines(xi, l, h, color=body_color, linewidth=1.0, alpha=0.9, zorder=2)
        body_bottom = min(o, c)
        body_h = max(abs(c - o), max((h - l) * 0.02, 1e-8))
        ax.add_patch(
            Rectangle(
                (xi - candle_w / 2.0, body_bottom),
                candle_w,
                body_h,
                facecolor=body_color,
                edgecolor=edge_color,
                linewidth=0.6,
                alpha=0.92,
                zorder=3,
            )
        )


def _plot_zoomed_entry_candles(
    *,
    strategy: StrategyData,
    price_df: pd.DataFrame,
    bar_interval: str,
    zoom_trade_count: int,
    zoom_window_bars: int,
    out_png: Path,
) -> None:
    tdf = strategy.trades_df.copy()
    if tdf.empty:
        return

    top_n = max(1, int(zoom_trade_count))
    half_bars = max(8, int(zoom_window_bars) // 2)
    bar_ms = _tf_to_ms(bar_interval)

    tdf["abs_pnl"] = tdf["pnl"].abs()
    focus = tdf.nlargest(top_n, "abs_pnl").sort_values("ts_entry").reset_index(drop=True)
    n = len(focus)
    cols = 2 if n > 1 else 1
    rows = int(np.ceil(n / cols))

    plt.style.use("dark_background")
    fig, axes = plt.subplots(rows, cols, figsize=(11.5 * cols, 4.0 * rows), facecolor="#0b1220")
    axes_arr = np.atleast_1d(axes).ravel()

    price_ts = price_df["ts"].to_numpy(dtype=np.int64)
    price_close = price_df["close"].to_numpy(dtype=np.float64)

    for ax in axes_arr:
        _apply_axis_theme(ax)

    for ax, (_, tr) in zip(axes_arr, focus.iterrows()):
        ts_entry = int(tr["ts_entry"])
        ts_exit = int(tr["ts_exit"])
        start_ts = ts_entry - half_bars * bar_ms
        end_ts = ts_entry + half_bars * bar_ms
        wdf = price_df[(price_df["ts"] >= start_ts) & (price_df["ts"] <= end_ts)]
        if wdf.empty:
            wdf = price_df.iloc[max(0, len(price_df) // 2 - 15) : min(len(price_df), len(price_df) // 2 + 15)].copy()

        _plot_candles(ax, wdf)
        ax.plot(wdf["dt"], wdf["close"], color="#38bdf8", alpha=0.16, linewidth=0.7, zorder=1)

        side = str(tr.get("side", "")).lower()
        side_is_long = "long" in side
        entry_marker = "*" if side_is_long else "X"
        entry_color = "#f59e0b" if side_is_long else "#f97316"
        entry_price = float(tr.get("entry_price", np.nan))
        if not np.isfinite(entry_price) or entry_price <= 0.0:
            idx = int(np.clip(np.searchsorted(price_ts, ts_entry), 0, len(price_ts) - 1))
            entry_price = float(price_close[idx])

        exit_price = float(tr.get("exit_price", np.nan))
        if not np.isfinite(exit_price) or exit_price <= 0.0:
            idx = int(np.clip(np.searchsorted(price_ts, ts_exit), 0, len(price_ts) - 1))
            exit_price = float(price_close[idx])

        dt_entry = pd.to_datetime(ts_entry, unit="ms", utc=True)
        dt_exit = pd.to_datetime(ts_exit, unit="ms", utc=True)
        ax.axvline(dt_entry, color="#f59e0b", linewidth=1.05, alpha=0.95, linestyle="-")
        ax.axvline(dt_exit, color="#a78bfa", linewidth=0.9, alpha=0.9, linestyle="--")
        ax.scatter(dt_entry, entry_price, marker=entry_marker, s=180, color=entry_color, edgecolor="#fde68a", zorder=5)
        ax.scatter(dt_exit, exit_price, marker="o", s=38, color="#a78bfa", edgecolor="#ddd6fe", zorder=5)

        hold_min = (ts_exit - ts_entry) / 60_000.0
        pnl = float(tr.get("pnl", 0.0))
        qty = float(tr.get("qty", 0.0))
        ax.set_title(
            f"{strategy.name} | {side.upper()} | pnl={pnl:,.2f} | qty={qty:.3f} | hold={hold_min:.1f}m",
            fontsize=10,
            color="#e2e8f0",
        )
        ax.set_ylabel("Price")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d %H:%M"))
        ax.tick_params(axis="x", rotation=20)

        ax.legend(
            [
                plt.Line2D([0], [0], marker="*", color="none", markerfacecolor="#f59e0b", markeredgecolor="#fde68a"),
                plt.Line2D([0], [0], marker="o", color="none", markerfacecolor="#a78bfa", markeredgecolor="#ddd6fe"),
            ],
            ["entry candle", "exit"],
            loc="upper left",
            fontsize=8,
            framealpha=0.35,
        )

    for ax in axes_arr[n:]:
        ax.set_visible(False)

    fig.suptitle(
        f"Zoomed Entry Candles ({bar_interval}) | {strategy.name} | Top {n} moves by |PnL|",
        fontsize=14,
        color="#e2e8f0",
        y=0.995,
    )
    fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.98])
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=190, bbox_inches="tight")
    plt.close(fig)


def _plot_entry_density_contour(*, strategies: List[StrategyData], out_png: Path, bins: int = 70) -> None:
    plt.style.use("dark_background")
    n = len(strategies)
    fig, axes = plt.subplots(1, n, figsize=(10.0 * n, 6.0), facecolor="#0b1220")
    axes_arr = np.atleast_1d(axes).ravel()

    for ax in axes_arr:
        _apply_axis_theme(ax)

    for ax, strategy in zip(axes_arr, strategies):
        tdf = strategy.trades_df
        if tdf.empty:
            ax.set_title(f"{strategy.name} (no trades)")
            continue
        x = mdates.date2num(tdf["dt_entry"].dt.to_pydatetime())
        if "entry_price" in tdf.columns:
            y = pd.to_numeric(tdf["entry_price"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        else:
            y = np.zeros(len(tdf), dtype=np.float64)
        if y.size == 0 or np.allclose(y, y[0]):
            y = pd.to_numeric(tdf["pnl"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)

        h, xedges, yedges = np.histogram2d(x, y, bins=(bins, bins))
        xc = (xedges[:-1] + xedges[1:]) * 0.5
        yc = (yedges[:-1] + yedges[1:]) * 0.5
        xx, yy = np.meshgrid(xc, yc)
        density = h.T
        cs = ax.contourf(xx, yy, density, levels=18, cmap="magma")
        ax.scatter(
            mdates.num2date(x[:: max(1, len(x) // 350)]),
            y[:: max(1, len(y) // 350)],
            s=8,
            color="#c4b5fd",
            alpha=0.32,
            linewidths=0.0,
        )
        ax.set_title(f"{strategy.name}\nEntry Density Contour", color="#e2e8f0")
        ax.set_xlabel("Entry Time (UTC)")
        ax.set_ylabel("Entry Price")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        ax.tick_params(axis="x", rotation=20)
        fig.colorbar(cs, ax=ax, pad=0.012, fraction=0.045, label="Entry density")

    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=190, bbox_inches="tight")
    plt.close(fig)


def _plot_entry_density_surface_3d(*, strategies: List[StrategyData], out_png: Path, bins: int = 45) -> None:
    from mpl_toolkits.mplot3d import Axes3D  # noqa: F401

    plt.style.use("dark_background")
    n = len(strategies)
    fig = plt.figure(figsize=(11.0 * n, 7.0), facecolor="#0b1220")

    for i, strategy in enumerate(strategies, start=1):
        ax = fig.add_subplot(1, n, i, projection="3d")
        ax.set_facecolor("#101826")
        tdf = strategy.trades_df
        if tdf.empty:
            ax.set_title(f"{strategy.name} (no trades)")
            continue
        x = mdates.date2num(tdf["dt_entry"].dt.to_pydatetime())
        if "entry_price" in tdf.columns:
            y = pd.to_numeric(tdf["entry_price"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        else:
            y = np.zeros(len(tdf), dtype=np.float64)
        if y.size == 0 or np.allclose(y, y[0]):
            y = pd.to_numeric(tdf["pnl"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)

        h, xedges, yedges = np.histogram2d(x, y, bins=(bins, bins))
        xc = (xedges[:-1] + xedges[1:]) * 0.5
        yc = (yedges[:-1] + yedges[1:]) * 0.5
        xx, yy = np.meshgrid(xc, yc)
        zz = h.T

        surf = ax.plot_surface(xx, yy, zz, cmap="viridis", linewidth=0.0, antialiased=True, alpha=0.95)
        ax.set_title(f"{strategy.name}\n3D Entry Density Surface", color="#e2e8f0")
        ax.set_xlabel("Time")
        ax.set_ylabel("Entry Price")
        ax.set_zlabel("Density")
        xt = np.linspace(float(np.nanmin(x)), float(np.nanmax(x)), num=5)
        ax.set_xticks(xt)
        ax.set_xticklabels([mdates.num2date(v).strftime("%m-%d") for v in xt], rotation=20, ha="right")
        ax.view_init(elev=33, azim=-57)
        fig.colorbar(surf, ax=ax, shrink=0.55, pad=0.08, label="Density")

    fig.subplots_adjust(left=0.02, right=0.98, bottom=0.02, top=0.94, wspace=0.08)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=185, bbox_inches="tight")
    plt.close(fig)


def _plot_vision_dashboard(
    *,
    price_df: pd.DataFrame,
    strategies: List[StrategyData],
    symbol: str,
    out_png: Path,
    equity_mode: str,
) -> None:
    plt.style.use("dark_background")

    fig = plt.figure(figsize=(20, 14), facecolor="#0b1220")
    gs = fig.add_gridspec(4, 1, height_ratios=[2.2, 2.2, 1.8, 1.6], hspace=0.08)
    ax_price_a = fig.add_subplot(gs[0, 0])
    ax_price_b = fig.add_subplot(gs[1, 0], sharex=ax_price_a)
    ax_equity = fig.add_subplot(gs[2, 0], sharex=ax_price_a)
    ax_dd = fig.add_subplot(gs[3, 0], sharex=ax_price_a)
    axes = [ax_price_a, ax_price_b, ax_equity, ax_dd]
    for ax in axes:
        _apply_axis_theme(ax)

    price_ts = price_df["ts"].to_numpy(dtype=np.int64)
    price_close = price_df["close"].to_numpy(dtype=np.float64)
    price_dt = price_df["dt"]

    # Keep top panes focused on entry quality by strategy.
    for pane_idx, strategy in enumerate(strategies[:2]):
        ax = ax_price_a if pane_idx == 0 else ax_price_b
        # Brighter dual-line + star markers so BTC close is visible.
        ax.plot(price_dt, price_close, color="#f8fafc", linewidth=1.25, alpha=0.92, label=f"{symbol} close")
        ax.plot(price_dt, price_close, color="#38bdf8", linewidth=0.85, alpha=0.72)
        star_step = max(1, len(price_df) // 320)
        ax.scatter(
            price_dt.iloc[::star_step],
            price_close[::star_step],
            marker="*",
            s=22,
            color="#fbbf24",
            alpha=0.45,
            linewidths=0.0,
            label=f"{symbol} stars",
            zorder=2,
        )

        entry_ts = strategy.trades_df["ts_entry"].to_numpy(dtype=np.int64)
        entry_side = strategy.trades_df["side_sign"].to_numpy(dtype=np.int8)
        idx, y = _entry_points_from_price(price_ts, price_close, entry_ts)
        long_mask = entry_side > 0
        short_mask = entry_side < 0
        if np.any(long_mask):
            ax.scatter(
                pd.to_datetime(entry_ts[long_mask], unit="ms", utc=True),
                y[long_mask],
                marker="^",
                s=24,
                alpha=0.9,
                color="#22c55e",
                edgecolors="#14532d",
                linewidths=0.45,
                label=f"{strategy.name} long",
                zorder=3,
            )
        if np.any(short_mask):
            ax.scatter(
                pd.to_datetime(entry_ts[short_mask], unit="ms", utc=True),
                y[short_mask],
                marker="v",
                s=24,
                alpha=0.9,
                color="#ef4444",
                edgecolors="#7f1d1d",
                linewidths=0.45,
                label=f"{strategy.name} short",
                zorder=3,
            )
        ax.text(
            0.008,
            0.94,
            _format_metrics_label(strategy),
            transform=ax.transAxes,
            fontsize=9,
            va="top",
            ha="left",
            bbox={"facecolor": "#0f172a", "alpha": 0.82, "edgecolor": "#334155", "boxstyle": "round,pad=0.3"},
        )
        ax.set_ylabel("Price")
        ax.legend(loc="upper right", fontsize=8, framealpha=0.33)

    # If more than two strategies are selected, report overflow in a compact note.
    if len(strategies) > 2:
        extra_names = ", ".join(s.name for s in strategies[2:])
        ax_price_b.text(
            0.99,
            0.04,
            f"Additional strategies (equity/pnl only): {extra_names}",
            transform=ax_price_b.transAxes,
            fontsize=8,
            ha="right",
            va="bottom",
            color="#cbd5e1",
        )

    for strategy in strategies:
        eq = strategy.equity_df
        if equity_mode == "usd":
            eq_line = eq["equity"]
        else:
            eq_base = float(eq["equity"].iloc[0]) if not eq.empty else 1.0
            eq_line = (eq["equity"] / eq_base) * 100.0 if eq_base != 0.0 else eq["equity"]
        ax_equity.plot(eq["dt"], eq_line, color=strategy.color, linewidth=1.3, label=strategy.name)

        dd_pct = eq["drawdown"] * 100.0
        ax_dd.plot(eq["dt"], dd_pct, color=strategy.color, linewidth=1.1, alpha=0.95, label=strategy.name)
        ax_dd.fill_between(eq["dt"], dd_pct, 0.0, color=strategy.color, alpha=0.12)

    if equity_mode == "usd":
        ax_equity.set_ylabel("Equity\n(USD)")
    else:
        ax_equity.set_ylabel("Equity Index\n(100=start)")
    ax_equity.legend(loc="upper left", fontsize=8, ncols=2)
    ax_dd.set_ylabel("Drawdown %")
    ax_dd.axhline(0.0, color="#94a3b8", linewidth=0.8, alpha=0.8)
    ax_dd.legend(loc="lower left", fontsize=8, ncols=2)
    ax_dd.set_xlabel("UTC Time")

    ax_price_a.set_title(
        f"Trade Vision Dashboard | {symbol} | Entry Map + Equity + Drawdown",
        fontsize=14,
        pad=10,
        color="#e2e8f0",
    )

    ax_dd.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.subplots_adjust(top=0.96, bottom=0.05, hspace=0.1)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180, bbox_inches="tight")
    plt.close(fig)


def _plot_pnl_dashboard(*, strategies: List[StrategyData], out_png: Path) -> None:
    plt.style.use("dark_background")
    fig, axes = plt.subplots(2, 2, figsize=(20, 12), facecolor="#0b1220")
    ax_cum = axes[0, 0]
    ax_daily = axes[0, 1]
    ax_hist = axes[1, 0]
    ax_roll = axes[1, 1]
    for ax in [ax_cum, ax_daily, ax_hist, ax_roll]:
        _apply_axis_theme(ax)

    # (1) cumulative realized pnl by trade exit time
    for strategy in strategies:
        tdf = strategy.trades_df
        if tdf.empty:
            continue
        ax_cum.plot(
            tdf["dt_exit"],
            tdf["cum_pnl"],
            linewidth=1.6,
            color=strategy.color,
            label=f"{strategy.name} (final {tdf['cum_pnl'].iloc[-1]:,.0f})",
        )
    ax_cum.axhline(0.0, color="#94a3b8", linewidth=0.8, alpha=0.8)
    ax_cum.set_title("Cumulative Realized PnL")
    ax_cum.set_ylabel("PnL")
    ax_cum.legend(loc="upper left", fontsize=8)

    # (2) daily pnl bars
    day_series: Dict[str, pd.Series] = {}
    for strategy in strategies:
        if strategy.trades_df.empty:
            day_series[strategy.name] = pd.Series(dtype="float64")
            continue
        series = strategy.trades_df.assign(day=lambda d: d["dt_exit"].dt.floor("D")).groupby("day")["pnl"].sum()
        day_series[strategy.name] = series
    if day_series:
        all_days = sorted(set().union(*[set(s.index.tolist()) for s in day_series.values() if not s.empty]))
    else:
        all_days = []
    if all_days:
        day_index = pd.DatetimeIndex(all_days)
        x = mdates.date2num(day_index.to_pydatetime())
        n = len(strategies)
        width = 0.75 / max(n, 1)
        for i, strategy in enumerate(strategies):
            vals = day_series[strategy.name].reindex(day_index, fill_value=0.0).to_numpy(dtype=np.float64)
            offset = (i - (n - 1) / 2.0) * width
            ax_daily.bar(
                x + offset,
                vals,
                width=width * 0.95,
                color=strategy.color,
                alpha=0.7,
                label=strategy.name,
            )
        ax_daily.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        ax_daily.tick_params(axis="x", rotation=25)
    ax_daily.axhline(0.0, color="#94a3b8", linewidth=0.8, alpha=0.8)
    ax_daily.set_title("Daily Realized PnL")
    ax_daily.set_ylabel("PnL / day")
    ax_daily.legend(loc="upper left", fontsize=8)

    # (3) per-trade pnl distribution
    for strategy in strategies:
        tdf = strategy.trades_df
        if tdf.empty:
            continue
        ax_hist.hist(
            tdf["pnl"].to_numpy(dtype=np.float64),
            bins=70,
            alpha=0.38,
            color=strategy.color,
            label=strategy.name,
            density=False,
        )
    ax_hist.axvline(0.0, color="#94a3b8", linewidth=0.8, alpha=0.8)
    ax_hist.set_title("Trade PnL Distribution")
    ax_hist.set_xlabel("PnL per trade")
    ax_hist.set_ylabel("Count")
    ax_hist.legend(loc="upper right", fontsize=8)

    # (4) rolling quality: win-rate and expectancy by trade count
    ax_roll2 = ax_roll.twinx()
    _apply_axis_theme(ax_roll2)
    roll_window = 40
    line_handles: List[Any] = []
    line_labels: List[str] = []
    for strategy in strategies:
        tdf = strategy.trades_df
        if tdf.empty:
            continue
        pnl = tdf["pnl"].to_numpy(dtype=np.float64)
        win = (pnl > 0.0).astype(float)
        roll_win = pd.Series(win).rolling(roll_window, min_periods=5).mean().to_numpy() * 100.0
        roll_exp = pd.Series(pnl).rolling(roll_window, min_periods=5).mean().to_numpy()
        x = np.arange(len(tdf))
        h1 = ax_roll.plot(
            x,
            roll_win,
            color=strategy.color,
            linewidth=1.15,
            label=f"{strategy.name} win%",
        )[0]
        h2 = ax_roll2.plot(
            x,
            roll_exp,
            color=strategy.color,
            linewidth=1.15,
            linestyle="--",
            label=f"{strategy.name} expectancy",
        )[0]
        line_handles.extend([h1, h2])
        line_labels.extend([h1.get_label(), h2.get_label()])

    ax_roll.set_title(f"Rolling Trade Quality (window={roll_window} trades)")
    ax_roll.set_xlabel("Trade index")
    ax_roll.set_ylabel("Win rate %")
    ax_roll2.set_ylabel("Expectancy (PnL/trade)")
    ax_roll.axhline(50.0, color="#94a3b8", linewidth=0.8, alpha=0.5)
    ax_roll2.axhline(0.0, color="#94a3b8", linewidth=0.8, alpha=0.5, linestyle=":")
    if line_handles:
        ax_roll.legend(line_handles, line_labels, loc="upper left", fontsize=7, ncols=2)

    fig.suptitle("Profit and Loss Dashboard", fontsize=15, y=0.995, color="#e2e8f0")
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180, bbox_inches="tight")
    plt.close(fig)


def _sanitize_name(name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in name.strip().lower())
    return cleaned if cleaned else "dashboard"


def main() -> None:
    parser = argparse.ArgumentParser(description="Create detailed vision + PnL dashboards for quality-trade runs")
    parser.add_argument(
        "--summary",
        default=str(BACKTESTING_ROOT / "results" / "latest_quality_trade_summary.json"),
        help="Path to summary.json or latest_quality_trade_summary.json",
    )
    parser.add_argument(
        "--output-dir",
        default=str(BACKTESTING_ROOT / "results" / "plots" / "quality_vision"),
        help="Output directory for generated PNGs",
    )
    parser.add_argument(
        "--strategies",
        nargs="*",
        default=[],
        help="Optional subset of strategy names. Default: all rows in summary.",
    )
    parser.add_argument(
        "--tag",
        default="latest",
        help="Filename tag for output assets.",
    )
    parser.add_argument(
        "--zoom-trades",
        type=int,
        default=8,
        help="How many highest-|PnL| trades to render in zoomed candle panels per strategy.",
    )
    parser.add_argument(
        "--zoom-window-bars",
        type=int,
        default=90,
        help="Window size (bars) around each entry in zoomed candle panels.",
    )
    parser.add_argument(
        "--density-bins",
        type=int,
        default=70,
        help="Bin count for contour/surface density charts.",
    )
    parser.add_argument(
        "--equity-mode",
        choices=["usd", "index"],
        default="usd",
        help="Equity panel mode: usd for absolute equity, index for 100=start normalization.",
    )
    args = parser.parse_args()

    summary_path = Path(args.summary)
    if not summary_path.exists():
        raise FileNotFoundError(f"Summary file not found: {summary_path}")
    summary = _load_json(summary_path)

    selected_names = [str(x).strip() for x in args.strategies if str(x).strip()]
    strategies = _build_strategy_data(summary, selected_names)

    symbol = str(summary.get("symbol", "BTCUSDT"))
    tf = str(summary.get("bar_interval", "1m"))
    start_day = str(summary.get("dataset_start", ""))
    end_day = str(summary.get("dataset_end", ""))
    price_df = _load_price_series(symbol=symbol, bar_interval=tf, start_day=start_day, end_day=end_day)

    out_dir = Path(args.output_dir)
    tag = _sanitize_name(args.tag)
    vision_png = out_dir / f"{tag}_vision_dashboard.png"
    pnl_png = out_dir / f"{tag}_pnl_dashboard.png"
    contour_png = out_dir / f"{tag}_entry_density_contour.png"
    surface3d_png = out_dir / f"{tag}_entry_density_surface3d.png"
    zoom_pngs: Dict[str, str] = {}

    _plot_vision_dashboard(
        price_df=price_df,
        strategies=strategies,
        symbol=symbol,
        out_png=vision_png,
        equity_mode=str(args.equity_mode),
    )
    _plot_pnl_dashboard(strategies=strategies, out_png=pnl_png)
    _plot_entry_density_contour(strategies=strategies, out_png=contour_png, bins=max(20, int(args.density_bins)))
    _plot_entry_density_surface_3d(
        strategies=strategies,
        out_png=surface3d_png,
        bins=max(20, int(args.density_bins) // 2),
    )
    for s in strategies:
        zoom_name = _sanitize_name(s.name)
        zoom_png = out_dir / f"{tag}_zoom_entries_{zoom_name}.png"
        _plot_zoomed_entry_candles(
            strategy=s,
            price_df=price_df,
            bar_interval=tf,
            zoom_trade_count=max(1, int(args.zoom_trades)),
            zoom_window_bars=max(20, int(args.zoom_window_bars)),
            out_png=zoom_png,
        )
        zoom_pngs[s.name] = str(zoom_png)

    meta = {
        "generated_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
        "summary_file": str(summary_path),
        "vision_dashboard": str(vision_png),
        "pnl_dashboard": str(pnl_png),
        "entry_density_contour": str(contour_png),
        "entry_density_surface3d": str(surface3d_png),
        "equity_mode": str(args.equity_mode),
        "zoom_entry_candles": zoom_pngs,
        "strategies": [
            {
                "name": s.name,
                "trade_count": int(s.trade_count),
                "result_file": str(s.result_path),
            }
            for s in strategies
        ],
    }
    meta_path = out_dir / f"{tag}_dashboards_meta.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Vision dashboard: {vision_png}")
    print(f"PnL dashboard: {pnl_png}")
    print(f"Entry density contour: {contour_png}")
    print(f"Entry density 3D surface: {surface3d_png}")
    for s_name, p in zoom_pngs.items():
        print(f"Zoom candles ({s_name}): {p}")
    print(f"Metadata: {meta_path}")


if __name__ == "__main__":
    main()
