from __future__ import annotations

"""Legacy prototype runner for a mixed single-asset non-ML bundle.

This runner is retained for reproducibility of earlier experiments only.
It must not be presented as an exact replication of the ranked paper set
(`copula`, `tech titans`, `volatility-managed momentum`,
`uncertainty-risk`, `dynamic grid`).
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence

import argparse
import json
import os
import struct
import subprocess
import sys

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import polars as pl

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from quality_full_dataset.reporting import _advanced_stats, _to_signal_changes
from quality_full_dataset.shared import (
    RESULTS_DIR,
    _discover_days,
    _load_bars,
    _resolve_execution_settings,
)
from strategies.crypto_only_papers.build_signals import build_crypto_only_paper_signals

REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.config import load_settings  # noqa: E402
from bmxbt.engine.replay.engine import build_trades_from_fills  # noqa: E402
from bmxbt.engine.replay.metrics import compute_replay_metrics  # noqa: E402
from bmxbt.engine.replay.models import Fill  # noqa: E402
from bmxbt.engine.replay.portfolio import PortfolioState  # noqa: E402
from bmxbt.http.runtime import compute_drawdowns, find_cpp_engine, read_jsonl  # noqa: E402
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms  # noqa: E402

EVENT_BIN_HEADER_FMT = "<4sHHIQQQ"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, complex):
        return float(value.real)
    if isinstance(value, np.generic):
        return value.item()
    return value


def _summary_row(
    *,
    symbol: str,
    bar_interval: str,
    notional_usd: float,
    paper: str,
    result: Dict[str, Any],
    result_path: Path,
    details_path: Path,
    extra_metrics: Dict[str, Any],
) -> Dict[str, Any]:
    metrics = result.get("metrics", {})
    trades = result.get("trades", [])
    row = {
        "strategy": str(result.get("strategy_name", "")),
        "paper": paper,
        "symbol": symbol,
        "bar_interval": bar_interval,
        "notional_usd": float(notional_usd),
        "total_return": float(metrics.get("total_return", 0.0)),
        "sharpe": float(metrics.get("sharpe", 0.0)),
        "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
        "profit_factor": float(metrics.get("profit_factor", 0.0)),
        "trade_count": int(len(trades)),
        "events_processed": int(result.get("events_processed", 0)),
        "result_file": str(result_path),
        "details_file": str(details_path),
    }
    row.update(extra_metrics)
    return row


def _trade_day_report(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades:
        return {
            "active_days": 0,
            "mean_trades_per_day": 0.0,
            "median_trades_per_day": 0.0,
            "max_trades_per_day": 0,
        }
    ts_list: List[int] = []
    for tr in trades:
        ts = tr.get("ts_entry", tr.get("ts", 0))
        try:
            ts_list.append(int(ts))
        except Exception:
            continue
    if not ts_list:
        return {
            "active_days": 0,
            "mean_trades_per_day": 0.0,
            "median_trades_per_day": 0.0,
            "max_trades_per_day": 0,
        }
    day_series = pd.to_datetime(pd.Series(ts_list, dtype="int64"), unit="ms", utc=True).dt.strftime("%Y-%m-%d")
    counts = day_series.value_counts().sort_index()
    return {
        "active_days": int(counts.size),
        "mean_trades_per_day": float(counts.mean()),
        "median_trades_per_day": float(counts.median()),
        "max_trades_per_day": int(counts.max()),
    }


def _render_markdown(rows: Sequence[Dict[str, Any]], summary_json: Path) -> str:
    lines = [
        "# Legacy Single-Asset Prototype Strategy Backtest",
        "",
        f"Summary JSON: `{summary_json}`",
        "",
        "This run is not an exact replication of the ranked research-paper set.",
        "",
        "| Strategy | Paper | TF | Trades | Return | Sharpe | Max DD | PF | Sortino | Calmar |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            "| {strategy} | {paper} | {bar_interval} | {trade_count} | {total_return:.6f} | {sharpe:.4f} | {max_drawdown:.6f} | {profit_factor:.4f} | {sortino_daily:.4f} | {calmar:.4f} |".format(
                **row
            )
        )
    return "\n".join(lines) + "\n"


def _plot_detail(
    *,
    bars: pd.DataFrame,
    payload: Dict[str, Any],
    out_path: Path,
    title: str,
) -> None:
    ts = pd.to_datetime(pd.to_numeric(bars["ts"], errors="coerce").to_numpy(dtype=np.int64), unit="ms", utc=True)
    close = pd.to_numeric(bars["close"], errors="coerce").to_numpy(dtype=float)

    equity = payload.get("equity", [])
    eq_ts = pd.to_datetime([int(r["ts"]) for r in equity], unit="ms", utc=True) if equity else []
    eq_y = [float(r["equity"]) for r in equity]
    dd_y = [float(r.get("drawdown", 0.0)) for r in equity]

    trades = payload.get("trades", [])
    long_entries_x: List[pd.Timestamp] = []
    long_entries_y: List[float] = []
    short_entries_x: List[pd.Timestamp] = []
    short_entries_y: List[float] = []
    exits_x: List[pd.Timestamp] = []
    exits_y: List[float] = []

    bar_ts = pd.to_numeric(bars["ts"], errors="coerce").to_numpy(dtype=np.int64)
    for tr in trades:
        if "ts_entry" in tr:
            entry_ts = int(tr["ts_entry"])
            idx = int(np.clip(np.searchsorted(bar_ts, entry_ts), 0, len(bar_ts) - 1))
            side = str(tr.get("side", "")).lower()
            if side == "long":
                long_entries_x.append(pd.to_datetime(entry_ts, unit="ms", utc=True))
                long_entries_y.append(float(close[idx]))
            elif side == "short":
                short_entries_x.append(pd.to_datetime(entry_ts, unit="ms", utc=True))
                short_entries_y.append(float(close[idx]))
        if "ts_exit" in tr:
            exit_ts = int(tr["ts_exit"])
            idx = int(np.clip(np.searchsorted(bar_ts, exit_ts), 0, len(bar_ts) - 1))
            exits_x.append(pd.to_datetime(exit_ts, unit="ms", utc=True))
            exits_y.append(float(close[idx]))

    fig, axes = plt.subplots(3, 1, figsize=(17, 10), sharex=False, gridspec_kw={"height_ratios": [2.3, 1.2, 0.9]})
    ax_price, ax_eq, ax_dd = axes

    ax_price.plot(ts, close, color="#9cc9ff", linewidth=0.9, label="BTCUSDT close")
    if long_entries_x:
        ax_price.scatter(long_entries_x, long_entries_y, marker="^", s=20, color="#22c55e", alpha=0.8, label="Long entry")
    if short_entries_x:
        ax_price.scatter(short_entries_x, short_entries_y, marker="v", s=20, color="#ef4444", alpha=0.8, label="Short entry")
    if exits_x:
        ax_price.scatter(exits_x, exits_y, marker="x", s=14, color="#f59e0b", alpha=0.6, label="Exit")
    ax_price.set_title(title)
    ax_price.set_ylabel("Price")
    ax_price.grid(True, alpha=0.2)
    ax_price.legend(loc="upper left", fontsize=8)

    if equity:
        ax_eq.plot(eq_ts, eq_y, color="#60a5fa", linewidth=1.1)
    ax_eq.set_ylabel("Equity")
    ax_eq.grid(True, alpha=0.2)

    if equity:
        ax_dd.fill_between(eq_ts, dd_y, 0.0, color="#ef4444", alpha=0.35)
    ax_dd.set_ylabel("Drawdown")
    ax_dd.set_xlabel("UTC Time")
    ax_dd.grid(True, alpha=0.2)
    ax_dd.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))

    fig.autofmt_xdate()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _plot_timeframe_equity(rows: Sequence[Dict[str, Any]], out_path: Path, tf: str) -> None:
    fig, ax = plt.subplots(figsize=(16, 7))
    for row in rows:
        payload = json.loads(Path(str(row["result_file"])).read_text(encoding="utf-8"))
        eq = payload.get("equity", [])
        if not eq:
            continue
        t = pd.to_datetime([int(r["ts"]) for r in eq], unit="ms", utc=True)
        y = [float(r["equity"]) for r in eq]
        ax.plot(t, y, linewidth=1.05, label=f'{row["strategy"]} ({row["trade_count"]} trades)')
    ax.set_title(f"Crypto-Only Paper Strategies Equity Curves ({tf})")
    ax.set_xlabel("UTC Time")
    ax.set_ylabel("Equity")
    ax.grid(True, alpha=0.22)
    ax.legend(loc="best", fontsize=8)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _load_trade_day_arrays(symbol: str, day: str, cache: Dict[str, Dict[str, np.ndarray]]) -> Dict[str, np.ndarray]:
    cache_key = f"{symbol}:{day}"
    if cache_key in cache:
        return cache[cache_key]

    settings = load_settings()
    base = Path(settings.lake_root) / "dataset=aggTrades" / f"symbol={symbol}" / f"date={day}"
    if not base.exists():
        base = Path(settings.lake_root) / "dataset=trades" / f"symbol={symbol}" / f"date={day}"
    paths = sorted(base.glob("*.parquet"))
    if not paths:
        cache[cache_key] = {"ts": np.asarray([], dtype=np.int64), "price": np.asarray([], dtype=float)}
        return cache[cache_key]

    frames = [pl.read_parquet(path, columns=["ts", "price"]).sort("ts") for path in paths]
    df = pl.concat(frames) if len(frames) > 1 else frames[0]
    out = {
        "ts": df["ts"].to_numpy().astype(np.int64, copy=False),
        "price": df["price"].to_numpy().astype(float, copy=False),
    }
    cache[cache_key] = out
    return out


def _run_agg_trade_signal_replay(
    *,
    strategy_name: str,
    signal_changes: List[List[float]],
    bars: pd.DataFrame,
    symbol: str,
    start: str,
    end: str,
    bar_interval: str,
    fees_bps: float,
    slippage_bps: float,
    max_leverage: float,
    run_output_dir: Path,
    trade_cache: Dict[str, Dict[str, np.ndarray]],
) -> Dict[str, Any]:
    strategy_dir = run_output_dir / strategy_name
    strategy_dir.mkdir(parents=True, exist_ok=True)

    bar_ts = pd.to_numeric(bars["ts"], errors="coerce").to_numpy(dtype=np.int64)
    bar_close = pd.to_numeric(bars["close"], errors="coerce").to_numpy(dtype=float)
    day_keys = pd.to_datetime(bar_ts, unit="ms", utc=True).strftime("%Y-%m-%d")
    unique_days = pd.Index(day_keys).unique().tolist()

    bar_ms = parse_tf_to_ms(bar_interval)
    pending_idx = 0
    fills: List[Dict[str, Any]] = []
    events_processed = 0
    fee_rate = float(fees_bps) / 10_000.0
    slip_rate = float(slippage_bps) / 10_000.0
    exec_portfolio = PortfolioState(cash=100_000.0)

    for day in unique_days:
        day_data = _load_trade_day_arrays(symbol, day, trade_cache)
        trade_ts = day_data["ts"]
        trade_px = day_data["price"]
        events_processed += int(trade_ts.size)
        if trade_ts.size == 0:
            continue
        last_trade_ts = int(trade_ts[-1])

        while pending_idx < len(signal_changes) and int(signal_changes[pending_idx][0]) <= last_trade_ts:
            change_ts = int(signal_changes[pending_idx][0])
            target_qty = float(signal_changes[pending_idx][1])
            idx = int(np.searchsorted(trade_ts, change_ts, side="left"))
            if idx >= trade_ts.size:
                break
            raw_price = float(trade_px[idx])
            current_qty = float(exec_portfolio.position.qty)
            equity_now = float(exec_portfolio.mark(raw_price))
            if raw_price <= 0.0 or equity_now <= 0.0:
                max_pos_qty = 0.0
            else:
                max_pos_qty = float(max((equity_now * float(max_leverage)) / raw_price, 0.0))
            target_capped = float(np.clip(target_qty, -max_pos_qty, max_pos_qty))
            delta_qty = float(target_capped - current_qty)
            pending_idx += 1
            if abs(delta_qty) < 1e-12:
                continue
            fill_price = raw_price * (1.0 + slip_rate) if delta_qty > 0.0 else raw_price * (1.0 - slip_rate)
            fee = abs(delta_qty) * fill_price * fee_rate
            fill_row = {
                "ts": int(trade_ts[idx]),
                "side": "BUY" if delta_qty > 0.0 else "SELL",
                "qty": float(abs(delta_qty)),
                "price": float(fill_price),
                "fee": float(fee),
                "requested_target_qty": float(target_qty),
                "executed_target_qty": float(target_capped),
            }
            fills.append(fill_row)
            fill = Fill(
                order_id="agg_exec",
                ts=int(fill_row["ts"]),
                side=1 if delta_qty > 0.0 else -1,
                qty=float(abs(delta_qty)),
                price=float(fill_price),
                fee=float(fee),
                liquidity="taker",
            )
            exec_portfolio.apply_fill(fill)
            exec_portfolio.mark(fill_price)

    equity_rows: List[Dict[str, Any]] = []
    blotter_rows = fills
    portfolio = PortfolioState(cash=100_000.0)
    positions: List[Dict[str, Any]] = []
    fill_idx = 0
    for ts, close in zip(bar_ts, bar_close):
        # The row is the value at the close of this bar, so it counts every fill inside it.
        while fill_idx < len(blotter_rows) and int(blotter_rows[fill_idx]["ts"]) < int(ts) + bar_ms:
            row = blotter_rows[fill_idx]
            side = 1 if str(row.get("side", "")).upper() == "BUY" else -1
            fill = Fill(
                order_id="agg",
                ts=int(row["ts"]),
                side=side,
                qty=float(row["qty"]),
                price=float(row["price"]),
                fee=float(row["fee"]),
                liquidity="taker",
            )
            update = portfolio.apply_fill(fill)
            row["pnl"] = update["pnl"]
            row["position"] = update["position"]
            portfolio.mark(fill.price)
            positions.append(
                {
                    "ts": fill.ts,
                    "position_qty": portfolio.position.qty,
                    "avg_price": portfolio.position.avg_price,
                    "unrealized_pnl": portfolio.position.unrealized_pnl,
                }
            )
            fill_idx += 1
        equity_rows.append({"ts": int(ts), "equity": float(portfolio.mark(float(close)))})

    compute_drawdowns(equity_rows)
    trades = build_trades_from_fills(blotter_rows)
    metrics = compute_replay_metrics(equity_rows, trades, positions, parse_tf_to_ms(bar_interval))
    result = {
        "run_id": f"{strategy_name}-agg-event",
        "strategy_name": strategy_name,
        "symbol": symbol,
        "start": start,
        "end": end,
        "bar_interval": bar_interval,
        "fees_bps": float(fees_bps),
        "max_leverage": float(max_leverage),
        "include_snapshots": False,
        "market_fill": "agg_trade_next_print",
        "slippage_bps": float(slippage_bps),
        "metrics": metrics,
        "events_processed": int(events_processed),
        "equity": equity_rows,
        "trades": trades,
        "positions": positions,
        "blotter": blotter_rows,
        "strategy_params": {"signal_changes": signal_changes, "stop_loss_pct": None},
        "engine": "agg_trade_event_fill",
    }
    result_path = strategy_dir / f"{strategy_name}_result.json"
    result_path.write_text(json.dumps(_json_safe(result), indent=2), encoding="utf-8")
    return {"result": result, "output_path": result_path}


def _run_cpp_signal_replay(
    *,
    strategy_name: str,
    signal_changes: List[List[float]],
    symbol: str,
    start: str,
    end: str,
    bar_interval: str,
    fees_bps: float,
    slippage_bps: float,
    market_fill: str,
    max_leverage: float,
    run_output_dir: Path,
) -> Dict[str, Any]:
    settings = load_settings()
    cpp_engine = find_cpp_engine(REPO_ROOT)
    if cpp_engine is None:
        raise FileNotFoundError("C++ replay engine binary not found")
    plugin_path = REPO_ROOT / "engine_cpp" / "build" / "plugins" / "signal_schedule" / "libsignal_schedule.dll"
    if not plugin_path.exists():
        raise FileNotFoundError(f"Signal schedule plugin not found: {plugin_path}")

    start_dt, end_dt = parse_datetime_range(start, end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)

    event_bins_dir = RESULTS_DIR / "_event_bins"
    event_bins_dir.mkdir(parents=True, exist_ok=True)
    event_bin = event_bins_dir / f"{symbol}_{start_dt.strftime('%Y%m%d')}_{end_dt.strftime('%Y%m%d')}_agg_trade_only.bin"
    if not event_bin.exists():
        dataset_root = Path(settings.lake_root) / "dataset=aggTrades" / f"symbol={symbol}"
        if not dataset_root.exists():
            dataset_root = Path(settings.lake_root) / "dataset=trades" / f"symbol={symbol}"
        paths = []
        for day_dir in sorted(dataset_root.glob("date=*")):
            day = day_dir.name.split("date=", 1)[1]
            if day < start_dt.date().isoformat() or day > end_dt.date().isoformat():
                continue
            paths.extend(sorted(day_dir.glob("*.parquet")))
        if not paths:
            raise FileNotFoundError(f"No aggTrades/trades partitions found for {symbol} {start} -> {end}")

        event_count = 0
        record_dtype = np.dtype(
            [
                ("ts", "<u8"),
                ("type", "u1"),
                ("side", "i1"),
                ("reserved", "<u2"),
                ("price", "<f4"),
                ("qty", "<f4"),
            ]
        )
        with event_bin.open("wb") as handle:
            handle.write(struct.pack(EVENT_BIN_HEADER_FMT, b"BMXE", 1, 0, int(record_dtype.itemsize), 0, start_ms, end_ms))
            for path in paths:
                df = pl.read_parquet(path, columns=["ts", "price", "qty", "side"]).filter(
                    (pl.col("ts") >= start_ms) & (pl.col("ts") <= end_ms)
                )
                if df.is_empty():
                    continue
                arr = np.empty(df.height, dtype=record_dtype)
                arr["ts"] = df["ts"].to_numpy().astype(np.uint64, copy=False)
                arr["type"] = 1
                arr["side"] = df["side"].to_numpy().astype(np.int8, copy=False)
                arr["reserved"] = 0
                arr["price"] = df["price"].to_numpy().astype(np.float32, copy=False)
                arr["qty"] = df["qty"].to_numpy().astype(np.float32, copy=False)
                handle.write(arr.tobytes())
                event_count += int(df.height)
            handle.seek(0)
            handle.write(
                struct.pack(
                    EVENT_BIN_HEADER_FMT,
                    b"BMXE",
                    1,
                    0,
                    int(record_dtype.itemsize),
                    int(event_count),
                    start_ms,
                    end_ms,
                )
            )

    strategy_dir = run_output_dir / strategy_name
    strategy_dir.mkdir(parents=True, exist_ok=True)
    signal_changes_path = strategy_dir / "signal_changes.json"
    signal_changes_path.write_text(json.dumps(signal_changes), encoding="utf-8")

    env = os.environ.copy()
    env["BMXBT_SIGNAL_CHANGES_FILE"] = str(signal_changes_path.resolve())
    env["BMXBT_BAR_INTERVAL_MS"] = str(parse_tf_to_ms(bar_interval))
    cmd = [
        str(cpp_engine),
        "--input",
        str(event_bin),
        "--output",
        str(strategy_dir),
        "--bar-interval-ms",
        str(parse_tf_to_ms(bar_interval)),
        "--progress-interval-ms",
        "200",
        "--fees-bps",
        str(fees_bps),
        "--fill-model",
        "conservative",
        "--market-fill",
        str(market_fill),
        "--slippage-bps",
        str(slippage_bps),
        "--queue-alpha",
        "0.6",
        "--latency-ms",
        "0",
        "--seed",
        "42",
        "--deterministic",
        "true",
        "--run-id",
        strategy_name,
        "--strategy-plugin",
        str(plugin_path),
        "--mmap",
    ]
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"C++ replay failed exit={proc.returncode}: {proc.stdout[-2000:]} {proc.stderr[-2000:]}")

    equity_rows = read_jsonl(strategy_dir / "equity.jsonl")
    blotter_rows = read_jsonl(strategy_dir / "blotter.jsonl")
    compute_drawdowns(equity_rows)
    portfolio = PortfolioState(cash=100_000.0)
    positions = []
    for row in blotter_rows:
        side_raw = str(row.get("side", "")).upper()
        side = 1 if side_raw == "BUY" else -1
        fill = Fill(
            order_id="cpp",
            ts=int(row.get("ts", 0)),
            side=side,
            qty=float(row.get("qty", 0.0)),
            price=float(row.get("price", 0.0)),
            fee=float(row.get("fee", 0.0)),
            liquidity="taker",
        )
        update = portfolio.apply_fill(fill)
        row["pnl"] = update["pnl"]
        row["position"] = update["position"]
        portfolio.mark(fill.price)
        positions.append(
            {
                "ts": fill.ts,
                "position_qty": portfolio.position.qty,
                "avg_price": portfolio.position.avg_price,
                "unrealized_pnl": portfolio.position.unrealized_pnl,
            }
        )
    trades = build_trades_from_fills(blotter_rows)
    metrics = compute_replay_metrics(equity_rows, trades, positions, parse_tf_to_ms(bar_interval))
    metrics_path = strategy_dir / "metrics.json"
    if metrics_path.exists():
        try:
            cpp_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            if isinstance(cpp_metrics, dict):
                metrics = {**cpp_metrics, **metrics}
        except Exception:
            pass
    result = {
        "run_id": f"{strategy_name}-cpp",
        "strategy_name": strategy_name,
        "symbol": symbol,
        "start": start,
        "end": end,
        "bar_interval": bar_interval,
        "fees_bps": float(fees_bps),
        "max_leverage": float(max_leverage),
        "include_snapshots": True,
        "market_fill": market_fill,
        "slippage_bps": float(slippage_bps),
        "metrics": metrics,
        "events_processed": int(len(equity_rows)),
        "equity": equity_rows,
        "trades": trades,
        "positions": positions,
        "blotter": blotter_rows,
        "strategy_params": {"signal_changes": signal_changes, "stop_loss_pct": None},
        "engine": "cpp_event_bin",
    }
    result_path = strategy_dir / f"{strategy_name}_result.json"
    result_path.write_text(json.dumps(_json_safe(result), indent=2), encoding="utf-8")
    return {"result": result, "output_path": result_path}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run crypto-only paper-backed BTC strategies on the event-driven replay engine.")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--timeframes", nargs="+", default=["1m", "5m", "15m"])
    parser.add_argument("--max-notional-usd", type=float, default=75_000.0)
    parser.add_argument("--execution-profile", default="binance_um_vip0_taker")
    parser.add_argument("--fees-bps", type=float, default=0.0)
    parser.add_argument("--slippage-bps", type=float, default=0.0)
    parser.add_argument("--market-fill", default="depth")
    parser.add_argument("--include-snapshots", action="store_true", default=None)
    parser.add_argument("--max-leverage", type=float, default=1.0)
    args = parser.parse_args()

    symbol = str(args.symbol).upper()
    execution = _resolve_execution_settings(args, symbol)
    execution["market_fill"] = "top"
    execution.setdefault("notes", [])
    execution["notes"].append(
        "Replay uses compact aggTrades-only event bins with top/last-trade market fills plus configured slippage; this preserves event-time execution while avoiding full-depth snapshot payloads."
    )
    days = _discover_days(symbol)
    start_day = str(days[0])
    end_day = str(days[-1])
    start_ts = f"{start_day}T00:00:00+00:00"
    end_ts = f"{end_day}T23:59:59+00:00"

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"crypto_only_papers_btc_event_{run_stamp}"
    plots_dir = run_dir / "plots"
    run_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    details_rows: List[Dict[str, Any]] = []
    plot_meta: Dict[str, Any] = {"timeframe_equity": {}, "detail_plots": []}
    trade_cache: Dict[str, Dict[str, np.ndarray]] = {}

    for tf in args.timeframes:
        print(f"[load] {symbol} {tf} bars", flush=True)
        bars = _load_bars(symbol, tf, start_day, end_day)
        if bars.empty:
            continue
        # Positions are lagged: the one held in a bar was decided at the close before it, and is
        # sized by that close.
        known_price = bars["close"].astype(float).shift(1).fillna(bars["open"].astype(float)).to_numpy()

        builds = build_crypto_only_paper_signals(bars, tf=str(tf))
        for build in builds:
            print(f"[replay] {symbol} {tf} {build.name}", flush=True)
            signal_changes = _to_signal_changes(
                pd.to_numeric(bars["ts"], errors="coerce").to_numpy(dtype=np.int64),
                np.asarray(build.position, dtype=float),
                notional_usd=float(args.max_notional_usd),
                known_price=known_price,
            )
            out = _run_agg_trade_signal_replay(
                strategy_name=build.name,
                signal_changes=signal_changes,
                bars=bars,
                symbol=symbol,
                start=start_ts,
                end=end_ts,
                bar_interval=str(tf),
                fees_bps=float(execution["fees_bps"]),
                slippage_bps=float(execution["slippage_bps"]),
                max_leverage=float(args.max_leverage),
                run_output_dir=run_dir / f"{symbol}_{tf}",
                trade_cache=trade_cache,
            )
            result_payload = out["result"] if isinstance(out, dict) else out.result
            result_path = out["output_path"] if isinstance(out, dict) else out.output_path

            extra_stats = _advanced_stats(
                daily_returns=[],
                trades=result_payload.get("trades", []),
                equity_points=result_payload.get("equity", []),
            )
            day_report = _trade_day_report(result_payload.get("trades", []))
            details = {
                "strategy": build.name,
                "paper": build.paper,
                "family": build.family,
                "direction_mode": build.direction_mode,
                "symbol": symbol,
                "bar_interval": tf,
                "start": start_ts,
                "end": end_ts,
                "max_notional_usd": float(args.max_notional_usd),
                "execution": execution,
                "signal_change_count": int(len(signal_changes)),
                "signal_metadata": build.metadata,
                "trade_day_report": day_report,
                "advanced_stats": extra_stats,
                "result_file": str(result_path),
            }
            details_path = run_dir / f"{symbol}_{tf}" / f"{build.name}_details.json"
            details_path.write_text(json.dumps(_json_safe(details), indent=2), encoding="utf-8")

            row = _summary_row(
                symbol=symbol,
                bar_interval=str(tf),
                notional_usd=float(args.max_notional_usd),
                paper=build.paper,
                result=result_payload,
                result_path=result_path,
                details_path=details_path,
                extra_metrics={**extra_stats, **day_report},
            )
            row = _json_safe(row)
            details = _json_safe(details)
            rows.append(row)
            details_rows.append(details)

            detail_plot = plots_dir / f"{symbol.lower()}_{tf}_{build.name}.png"
            _plot_detail(
                bars=bars,
                payload=result_payload,
                out_path=detail_plot,
                title=f"{build.name} | {symbol} {tf}",
            )
            plot_meta["detail_plots"].append(
                {
                    "strategy": build.name,
                    "symbol": symbol,
                    "bar_interval": tf,
                    "plot_file": str(detail_plot),
                }
            )

    for tf in args.timeframes:
        tf_rows = [row for row in rows if str(row["bar_interval"]) == str(tf)]
        if not tf_rows:
            continue
        equity_plot = plots_dir / f"{symbol.lower()}_{tf}_equity_all.png"
        _plot_timeframe_equity(tf_rows, equity_plot, tf=str(tf))
        plot_meta["timeframe_equity"][str(tf)] = str(equity_plot)

    summary = {
        "symbol": symbol,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "objective": "legacy_single_asset_non_ml_prototype_bundle_event_replay",
        "paper_replication_status": "not_exact_ranked_paper_replication",
        "dataset_start": start_day,
        "dataset_end": end_day,
        "execution": execution,
        "max_leverage": float(args.max_leverage),
        "max_notional_usd": float(args.max_notional_usd),
        "rows": rows,
        "details": details_rows,
        "plots": plot_meta,
    }
    summary_json = run_dir / "summary.json"
    summary_md = run_dir / "summary.md"
    plots_json = run_dir / "plots_meta.json"

    summary_json.write_text(json.dumps(_json_safe(summary), indent=2), encoding="utf-8")
    summary_md.write_text(_render_markdown(rows, summary_json), encoding="utf-8")
    plots_json.write_text(json.dumps(_json_safe(plot_meta), indent=2), encoding="utf-8")

    latest_json = RESULTS_DIR / "latest_crypto_only_paper_summary.json"
    latest_md = RESULTS_DIR / "latest_crypto_only_paper_summary.md"
    latest_json.write_text(summary_json.read_text(encoding="utf-8"), encoding="utf-8")
    latest_md.write_text(summary_md.read_text(encoding="utf-8"), encoding="utf-8")

    print(json.dumps({"summary_json": str(summary_json), "summary_md": str(summary_md), "plots_meta": str(plots_json)}, indent=2))


if __name__ == "__main__":
    main()
