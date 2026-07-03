from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import argparse
import json
import sys

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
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
class StrategySeries:
    name: str
    result_path: Path
    window_start: str
    window_end: str
    equity_ts: np.ndarray
    equity: np.ndarray
    entry_ts: np.ndarray
    entry_side: np.ndarray
    entries_inferred: bool
    trade_count: int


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
    # Fallback: same file name anywhere under Backtesting/results.
    filename = path.name
    candidates = list((BACKTESTING_ROOT / "results").glob(f"**/{filename}"))
    if candidates:
        return candidates[0]
    return path


def _extract_explicit_entries(trades: List[Dict[str, Any]]) -> Tuple[np.ndarray, np.ndarray]:
    if not trades:
        return np.array([], dtype=np.int64), np.array([], dtype=np.int8)
    ts_list: List[int] = []
    side_list: List[int] = []
    for tr in trades:
        ts = tr.get("ts_entry")
        side = str(tr.get("side", "")).lower()
        if ts is None:
            continue
        ts_i = int(ts)
        if "long" in side:
            s_i = 1
        elif "short" in side:
            s_i = -1
        else:
            # If side not present, skip this explicit row.
            continue
        ts_list.append(ts_i)
        side_list.append(s_i)
    if not ts_list:
        return np.array([], dtype=np.int64), np.array([], dtype=np.int8)
    return np.asarray(ts_list, dtype=np.int64), np.asarray(side_list, dtype=np.int8)


def _infer_entries_from_compact_result(
    *,
    equity_ts: np.ndarray,
    trade_count: int,
    strategy_params: Dict[str, Any],
) -> Tuple[np.ndarray, np.ndarray]:
    if trade_count <= 0 or equity_ts.size == 0:
        return np.array([], dtype=np.int64), np.array([], dtype=np.int8)

    # For compact outputs from full_dataset_bar_level, entries are not persisted.
    # Reconstruct a deterministic proxy from observed cadence.
    signal_type = str(strategy_params.get("signal_type", "")).lower()
    if signal_type == "alternating_long_short":
        step = max(1, int(round(equity_ts.size / float(trade_count))))
        ts = equity_ts[::step][:trade_count]
        sides = np.where((np.arange(ts.size) % 2) == 0, 1, -1).astype(np.int8)
        return ts.astype(np.int64), sides

    # Fallback: uniform spacing with unknown side (assume alternating for visibility).
    idx = np.linspace(0, equity_ts.size - 1, num=trade_count, dtype=int)
    ts = equity_ts[idx]
    sides = np.where((np.arange(ts.size) % 2) == 0, 1, -1).astype(np.int8)
    return ts.astype(np.int64), sides


def _build_series(summary: Dict[str, Any]) -> List[StrategySeries]:
    rows = summary.get("rows", [])
    out: List[StrategySeries] = []
    for row in rows:
        result_path = _resolve_result_path(Path(str(row.get("result_file", ""))))
        if not result_path.exists():
            raise FileNotFoundError(f"Result file not found: {result_path}")
        result = _load_json(result_path)
        eq_rows = result.get("equity", [])
        if not eq_rows:
            raise ValueError(f"No equity data in {result_path}")
        eq_ts = np.asarray([int(r["ts"]) for r in eq_rows], dtype=np.int64)
        eq = np.asarray([float(r["equity"]) for r in eq_rows], dtype=np.float64)

        trades = result.get("trades", [])
        entry_ts, entry_side = _extract_explicit_entries(trades)
        inferred = False
        if entry_ts.size == 0:
            inferred = True
            entry_ts, entry_side = _infer_entries_from_compact_result(
                equity_ts=eq_ts,
                trade_count=int(row.get("trade_count", len(trades))),
                strategy_params=result.get("strategy_params", {}),
            )

        out.append(
            StrategySeries(
                name=str(row.get("strategy", result.get("strategy_name", result_path.stem))),
                result_path=result_path,
                window_start=str(row.get("window_start", summary.get("dataset_start", ""))),
                window_end=str(row.get("window_end", summary.get("dataset_end", ""))),
                equity_ts=eq_ts,
                equity=eq,
                entry_ts=entry_ts,
                entry_side=entry_side,
                entries_inferred=inferred,
                trade_count=int(row.get("trade_count", len(trades))),
            )
        )
    return out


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
    return df[["ts", "close"]].copy()


def _plot_equity(strategies: List[StrategySeries], out_png: Path) -> None:
    fig, ax = plt.subplots(figsize=(15, 7))
    for s in strategies:
        t = pd.to_datetime(s.equity_ts, unit="ms", utc=True)
        ax.plot(t, s.equity, linewidth=1.15, label=f"{s.name} (trades={s.trade_count})")
    if len(strategies) == 1:
        ax.set_title(f"Full-Dataset Equity Curve ({strategies[0].name})")
    else:
        ax.set_title("Full-Dataset Equity Curves (All 3 Strategies)")
    ax.set_xlabel("UTC Time")
    ax.set_ylabel("Equity")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="best", fontsize=8)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def _plot_entries(
    *,
    strategies: List[StrategySeries],
    price_df: pd.DataFrame,
    out_png: Path,
) -> None:
    price_ts = price_df["ts"].to_numpy(dtype=np.int64)
    price_close = price_df["close"].to_numpy(dtype=np.float64)
    price_dt = pd.to_datetime(price_ts, unit="ms", utc=True)

    n = len(strategies)
    fig, axes = plt.subplots(n, 1, figsize=(16, 4.8 * n), sharex=True)
    if n == 1:
        axes = [axes]

    for ax, s in zip(axes, strategies):
        ax.plot(price_dt, price_close, color="#2b5d8a", linewidth=0.8, alpha=0.9, label="BTCUSDT Close")

        if s.entry_ts.size > 0:
            idx = np.searchsorted(price_ts, s.entry_ts)
            idx = np.clip(idx, 0, len(price_ts) - 1)
            y = price_close[idx]
            long_mask = s.entry_side > 0
            short_mask = s.entry_side < 0
            if np.any(long_mask):
                ax.scatter(
                    pd.to_datetime(s.entry_ts[long_mask], unit="ms", utc=True),
                    y[long_mask],
                    marker="^",
                    s=8,
                    alpha=0.55,
                    color="#08a045",
                    label="Entry Long",
                )
            if np.any(short_mask):
                ax.scatter(
                    pd.to_datetime(s.entry_ts[short_mask], unit="ms", utc=True),
                    y[short_mask],
                    marker="v",
                    s=8,
                    alpha=0.55,
                    color="#d7263d",
                    label="Entry Short",
                )

        infer_tag = " (entries inferred)" if s.entries_inferred else ""
        ax.set_title(f"{s.name}{infer_tag}")
        ax.set_ylabel("Price")
        ax.grid(True, alpha=0.22)
        ax.legend(loc="upper left", fontsize=8)

    axes[-1].set_xlabel("UTC Time")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=140)
    plt.close(fig)


def _pick_best_strategy_name(summary: Dict[str, Any]) -> str:
    rows = summary.get("rows", [])
    if not isinstance(rows, list) or not rows:
        raise ValueError("Summary rows are empty; cannot select best strategy")

    def _score(row: Dict[str, Any]) -> Tuple[float, float, float]:
        sharpe = float(row.get("sharpe", 0.0))
        total_return = float(row.get("total_return", 0.0))
        profit_factor = float(row.get("profit_factor", 0.0))
        return sharpe, total_return, profit_factor

    best_row = max(rows, key=_score)
    return str(best_row.get("strategy", "")).strip()


def _sanitize_name(name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in name.lower())
    return cleaned[:80] if cleaned else "strategy"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Plot full-dataset strategy graphs (equity + entries) from latest summary"
    )
    parser.add_argument(
        "--summary",
        default=str(BACKTESTING_ROOT / "results" / "latest_full_dataset_summary.json"),
        help="Path to full-dataset summary JSON",
    )
    parser.add_argument(
        "--output-dir",
        default=str(BACKTESTING_ROOT / "results" / "plots"),
        help="Output directory for PNG charts",
    )
    parser.add_argument(
        "--strategy",
        default="all",
        help="Strategy selector: 'all', 'best', or exact strategy name.",
    )
    args = parser.parse_args()

    summary_path = Path(args.summary)
    if not summary_path.exists():
        raise FileNotFoundError(f"Summary file not found: {summary_path}")

    summary = _load_json(summary_path)
    strategies_all = _build_series(summary)
    selector = str(args.strategy).strip()
    if not selector or selector.lower() == "all":
        strategies = strategies_all
        selected_tag = "all3"
    else:
        selected_name = _pick_best_strategy_name(summary) if selector.lower() == "best" else selector
        strategies = [s for s in strategies_all if s.name == selected_name]
        if not strategies:
            available = ", ".join(s.name for s in strategies_all)
            raise ValueError(f"Strategy '{selected_name}' not found. Available: {available}")
        selected_tag = _sanitize_name(strategies[0].name)
    symbol = str(summary.get("symbol", "BTCUSDT"))
    bar_interval = str(summary.get("bar_interval", "1m"))
    start_day = str(summary.get("dataset_start"))
    end_day = str(summary.get("dataset_end"))
    price_df = _load_price_series(
        symbol=symbol,
        bar_interval=bar_interval,
        start_day=start_day,
        end_day=end_day,
    )

    out_dir = Path(args.output_dir)
    equity_png = out_dir / f"full_dataset_equity_{selected_tag}.png"
    entries_png = out_dir / f"full_dataset_entries_{selected_tag}.png"
    _plot_equity(strategies, equity_png)
    _plot_entries(strategies=strategies, price_df=price_df, out_png=entries_png)

    meta = {
        "summary_file": str(summary_path),
        "selected_strategy": selector,
        "equity_plot": str(equity_png),
        "entries_plot": str(entries_png),
        "strategies": [
            {
                "name": s.name,
                "trade_count": s.trade_count,
                "entries_plotted": int(s.entry_ts.size),
                "entries_inferred": bool(s.entries_inferred),
                "result_file": str(s.result_path),
            }
            for s in strategies
        ],
    }
    meta_path = out_dir / "full_dataset_plots_meta.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Equity plot: {equity_png}")
    print(f"Entries plot: {entries_png}")
    print(f"Metadata: {meta_path}")


if __name__ == "__main__":
    main()
