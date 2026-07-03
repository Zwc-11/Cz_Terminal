from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

import argparse
import json
import sys

import numpy as np
import polars as pl
from catboost import CatBoostRegressor

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from strategies.explainable_microstructure.build_signals import (
    FEATURE_COLS,
    _choose_threshold,
    _load_second_dataset,
    _optimize_catboost,
    _tf_to_ms,
)

REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402


ROOT = BACKTESTING_ROOT
RESULTS_DIR = ROOT / "results"
SYMBOL_SLIPPAGE_BPS: Dict[str, float] = {
    "BTCUSDT": 0.10,
    "ETHUSDT": 0.15,
    "SOLUSDT": 0.20,
}


def _discover_days(symbol: str) -> List[str]:
    settings = load_settings()
    base = Path(settings.lake_root) / "dataset=trades" / f"symbol={symbol}"
    if not base.exists():
        base = Path(settings.lake_root) / "dataset=aggTrades" / f"symbol={symbol}"
    if not base.exists():
        raise FileNotFoundError(f"Missing trades/aggTrades path for {symbol}")
    days = sorted(
        p.name.split("date=", 1)[1]
        for p in base.glob("date=*")
        if p.is_dir() and p.name.startswith("date=")
    )
    if not days:
        raise FileNotFoundError(f"No date partitions found for {symbol}")
    return days


def _load_reference_price(symbol: str, start_day: str, end_day: str) -> float:
    settings = load_settings()
    bars, _ = load_market_bars(settings.cache_root, settings.lake_root, symbol, "1m", start_day, end_day)
    if bars.is_empty():
        raise FileNotFoundError(f"No 1m bars found for {symbol} {start_day}->{end_day}")
    close = np.asarray(bars.get_column("close").to_numpy(), dtype=float)
    close = close[np.isfinite(close) & (close > 0.0)]
    if close.size == 0:
        return 1.0
    return float(np.median(close))


def _day_bounds_ms(day: str) -> Tuple[int, int]:
    start_dt = datetime.fromisoformat(day)
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    end_dt = start_dt + timedelta(days=1) - timedelta(milliseconds=1)
    return int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)


def _chunk_ranges(days: Sequence[str], lookback_days: int, retrain_days: int, min_train_days: int) -> List[Tuple[str, str, str, str]]:
    if len(days) <= min_train_days:
        raise ValueError("Not enough days for requested min_train_days")
    chunks: List[Tuple[str, str, str, str]] = []
    test_idx = int(min_train_days)
    while test_idx < len(days):
        train_start_idx = max(0, test_idx - int(lookback_days))
        train_end_idx = test_idx - 1
        test_end_idx = min(len(days) - 1, test_idx + int(retrain_days) - 1)
        chunks.append((days[train_start_idx], days[train_end_idx], days[test_idx], days[test_end_idx]))
        test_idx = test_end_idx + 1
    return chunks


def _compress_signal_changes(changes: Iterable[Sequence[float]]) -> List[List[float]]:
    ordered = sorted(([int(item[0]), float(item[1])] for item in changes if len(item) == 2), key=lambda item: int(item[0]))
    compact: List[List[float]] = []
    for ts, target in ordered:
        if compact and int(compact[-1][0]) == int(ts):
            compact[-1] = [int(ts), float(target)]
            continue
        compact.append([int(ts), float(target)])
    deduped: List[List[float]] = []
    last_target = 0.0
    for ts, target in compact:
        if not deduped or float(target) != float(last_target):
            deduped.append([int(ts), float(target)])
            last_target = float(target)
    return deduped


def _annualization_factor(bar_interval: str) -> float:
    if bar_interval.endswith("m"):
        mins = int(bar_interval[:-1])
        return float(np.sqrt((60.0 * 24.0 * 365.0) / float(mins)))
    if bar_interval.endswith("h"):
        hours = int(bar_interval[:-1])
        return float(np.sqrt((24.0 * 365.0) / float(hours)))
    return 1.0


def _fast_bar_backtest(
    *,
    symbol: str,
    bar_interval: str,
    start_day: str,
    end_day: str,
    signal_changes: Sequence[Sequence[float]],
    fees_bps: float,
    slippage_bps: float,
    output_dir: Path,
) -> Tuple[Dict[str, Any], Path]:
    settings = load_settings()
    bars, _ = load_market_bars(settings.cache_root, settings.lake_root, symbol, bar_interval, start_day, end_day)
    if bars.is_empty():
        raise FileNotFoundError(f"No bars found for {symbol} {bar_interval} {start_day}->{end_day}")
    bar_ts = np.asarray(bars.get_column("ts").to_numpy(), dtype=np.int64)
    close = np.asarray(bars.get_column("close").to_numpy(), dtype=float)
    if bar_ts.size < 2:
        raise ValueError("Not enough bars for fast backtest")

    ordered_changes = sorted(([int(item[0]), float(item[1])] for item in signal_changes if len(item) == 2), key=lambda item: int(item[0]))
    position = np.zeros(bar_ts.size, dtype=float)
    change_idx = 0
    current_target = 0.0
    for idx, ts in enumerate(bar_ts):
        while change_idx < len(ordered_changes) and int(ordered_changes[change_idx][0]) <= int(ts):
            current_target = float(ordered_changes[change_idx][1])
            change_idx += 1
        position[idx] = current_target

    prev_position = np.roll(position, 1)
    prev_position[0] = 0.0
    delta_qty = position - prev_position
    cost_rate = (float(fees_bps) + float(slippage_bps)) / 10_000.0
    execution_cost = np.abs(delta_qty) * close * cost_rate

    price_diff = np.diff(close, prepend=close[0])
    pnl = prev_position * price_diff - execution_cost
    equity = 100_000.0 + np.cumsum(pnl)
    bar_returns = np.where(np.roll(equity, 1) > 0.0, pnl / np.roll(equity, 1), 0.0)
    bar_returns[0] = 0.0

    ann = _annualization_factor(bar_interval)
    mean_ret = float(np.mean(bar_returns))
    std_ret = float(np.std(bar_returns))
    sharpe = 0.0 if std_ret < 1e-12 else float((mean_ret / std_ret) * ann)
    running_max = np.maximum.accumulate(equity)
    drawdown = np.where(running_max > 0.0, (equity - running_max) / running_max, 0.0)
    profit_factor = float(np.sum(pnl[pnl > 0.0]) / abs(np.sum(pnl[pnl < 0.0]))) if np.any(pnl < 0.0) else 0.0

    trades: List[Dict[str, float]] = []
    for idx, delta in enumerate(delta_qty):
        if abs(delta) < 1e-12:
            continue
        trades.append(
            {
                "ts": int(bar_ts[idx]),
                "delta_qty": float(delta),
                "position_qty": float(position[idx]),
                "price": float(close[idx]),
                "cost": float(execution_cost[idx]),
            }
        )

    output = {
        "mode": "fast_bar",
        "symbol": symbol,
        "bar_interval": bar_interval,
        "start": f"{start_day}T00:00:00+00:00",
        "end": f"{end_day}T23:59:59+00:00",
        "metrics": {
            "total_return": float((equity[-1] / 100_000.0) - 1.0),
            "sharpe": sharpe,
            "max_drawdown": float(np.min(drawdown)) if drawdown.size else 0.0,
            "profit_factor": profit_factor,
        },
        "events_processed": int(bar_ts.size),
        "equity": [{"ts": int(ts), "equity": float(eq), "drawdown": float(dd)} for ts, eq, dd in zip(bar_ts, equity, drawdown)],
        "trades": trades,
        "positions": [{"ts": int(ts), "qty": float(pos), "price": float(px)} for ts, pos, px in zip(bar_ts, position, close)],
        "blotter": trades,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "explainable_microstructure_original_fast_bar_result.json"
    output_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    return output, output_path


def _summary_row(symbol: str, bar_interval: str, qty: float, result: Dict[str, Any], result_path: Path, details_path: Path) -> Dict[str, Any]:
    metrics = result.get("metrics", {})
    trades = result.get("trades", [])
    return {
        "strategy": "explainable_microstructure_original",
        "symbol": symbol,
        "bar_interval": bar_interval,
        "qty": float(qty),
        "total_return": float(metrics.get("total_return", 0.0)),
        "sharpe": float(metrics.get("sharpe", 0.0)),
        "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
        "profit_factor": float(metrics.get("profit_factor", 0.0)),
        "trade_count": int(len(trades)),
        "events_processed": int(result.get("events_processed", 0)),
        "result_file": str(result_path),
        "details_file": str(details_path),
    }


def _render_markdown(rows: Sequence[Dict[str, Any]], summary_json: Path) -> str:
    lines = [
        "# Original Explainable Microstructure Full Backtest",
        "",
        f"Summary JSON: `{summary_json}`",
        "",
        "| Strategy | Symbol | Bar TF | Trades | Total Return | Sharpe | Max Drawdown | Profit Factor |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        lines.append(
            "| {strategy} | {symbol} | {bar_interval} | {trade_count} | {total_return:.6f} | {sharpe:.4f} | {max_drawdown:.6f} | {profit_factor:.4f} |".format(
                **row
            )
        )
    return "\n".join(lines) + "\n"


def _build_chunk_signals(
    *,
    symbol: str,
    train_start: str,
    train_end: str,
    test_start: str,
    test_end: str,
    qty: float,
    bar_intervals: Sequence[str],
    bar_signal_threshold: float,
    min_hold_bars: int,
    optuna_trials: int,
) -> Tuple[Dict[str, List[List[float]]], Dict[str, Dict[str, Any]], CatBoostRegressor]:
    all_df = _load_second_dataset(symbol, train_start, test_end)

    train_start_ms, _ = _day_bounds_ms(train_start)
    _, train_end_ms = _day_bounds_ms(train_end)
    test_start_ms, _ = _day_bounds_ms(test_start)
    _, test_end_ms = _day_bounds_ms(test_end)

    train_df = all_df.filter((pl.col("sec_ts") >= train_start_ms) & (pl.col("sec_ts") <= train_end_ms))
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
    test_ts = np.asarray(test_df.get_column("sec_ts").to_numpy(), dtype=np.int64)

    shared_metadata = {
        "paper": "arXiv:2602.00776",
        "feature_cols": FEATURE_COLS,
        "best_params": best_params,
        "theta": float(theta),
        "bar_signal_threshold": float(bar_signal_threshold),
        "min_hold_bars": int(min_hold_bars),
        "direction": 1.0,
        "optuna_trials": int(optuna_trials),
        "train_rows": int(train_df.height),
        "test_rows": int(test_df.height),
        "pred_train_mean": float(np.mean(pred_train)),
        "pred_test_mean": float(np.mean(pred_test)),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    changes_by_tf: Dict[str, List[List[float]]] = {}
    metadata_by_tf: Dict[str, Dict[str, Any]] = {}
    sec_sig_float = sec_sig.astype(float)
    for raw_tf in bar_intervals:
        bar_interval = str(raw_tf).strip().lower()
        tf_ms = _tf_to_ms(bar_interval)
        bar_ts = (test_ts // tf_ms) * tf_ms
        agg = (
            pl.DataFrame(
                {
                    "bar_ts": bar_ts,
                    "sec_sig": sec_sig_float,
                }
            )
            .group_by("bar_ts")
            .agg(pl.col("sec_sig").mean().alias("bar_sig_mean"))
            .sort("bar_ts")
        )
        agg_ts = np.asarray(agg.get_column("bar_ts").to_numpy(), dtype=np.int64)
        agg_sig = np.asarray(agg.get_column("bar_sig_mean").to_numpy(), dtype=float)
        bar_sig = np.where(
            agg_sig > bar_signal_threshold,
            1.0,
            np.where(agg_sig < -bar_signal_threshold, -1.0, 0.0),
        )
        raw_targets = bar_sig * float(qty)

        smoothed_targets = np.zeros_like(raw_targets)
        last_target = 0.0
        last_change_i = -10**9
        hold = max(int(min_hold_bars), 1)
        for idx, target in enumerate(raw_targets):
            if target != last_target and (idx - last_change_i) >= hold:
                last_target = float(target)
                last_change_i = idx
            smoothed_targets[idx] = last_target

        changes: List[List[float]] = []
        applied_last = 0.0
        for ts, target in zip(agg_ts, smoothed_targets):
            if float(target) != float(applied_last):
                changes.append([int(ts), float(target)])
                applied_last = float(target)
        if agg_ts.size > 0 and float(applied_last) != 0.0:
            changes.append([int(agg_ts[-1]), 0.0])

        changes_by_tf[bar_interval] = changes
        metadata_by_tf[bar_interval] = {
            **shared_metadata,
            "signal_tf": bar_interval,
            "test_bar_rows": int(agg_ts.size),
            "signal_changes": int(len(changes)),
        }

    return changes_by_tf, metadata_by_tf, model


def _run_symbol(
    *,
    symbol: str,
    bar_intervals: Sequence[str],
    days: Sequence[str],
    run_dir: Path,
    lookback_days: int,
    retrain_days: int,
    min_train_days: int,
    base_notional_usd: float,
    fees_bps: float,
    slippage_bps: float,
    bar_signal_threshold: float,
    min_hold_bars: int,
    optuna_trials: int,
) -> List[Dict[str, Any]]:
    normalized_bar_intervals = [str(item).strip().lower() for item in bar_intervals]
    ref_price = _load_reference_price(symbol, days[0], days[-1])
    qty = float(base_notional_usd / max(ref_price, 1e-9))
    chunks = _chunk_ranges(days, lookback_days=lookback_days, retrain_days=retrain_days, min_train_days=min_train_days)

    combined_changes: Dict[str, List[List[float]]] = {bar_interval: [] for bar_interval in normalized_bar_intervals}
    chunk_metadata: Dict[str, List[Dict[str, Any]]] = {bar_interval: [] for bar_interval in normalized_bar_intervals}

    for chunk_idx, (train_start, train_end, test_start, test_end) in enumerate(chunks):
        chunk_changes, chunk_meta, model = _build_chunk_signals(
            symbol=symbol,
            train_start=train_start,
            train_end=train_end,
            test_start=test_start,
            test_end=test_end,
            qty=qty,
            bar_intervals=normalized_bar_intervals,
            bar_signal_threshold=bar_signal_threshold,
            min_hold_bars=min_hold_bars,
            optuna_trials=optuna_trials,
        )
        for bar_interval in normalized_bar_intervals:
            combo_dir = run_dir / f"{symbol}_{bar_interval}"
            artifacts_dir = combo_dir / "artifacts"
            artifacts_dir.mkdir(parents=True, exist_ok=True)
            metadata_path = artifacts_dir / f"metadata_chunk_{chunk_idx:02d}.json"
            metadata_path.write_text(json.dumps(chunk_meta[bar_interval], indent=2), encoding="utf-8")
            model_path = artifacts_dir / f"catboost_model_chunk_{chunk_idx:02d}.cbm"
            model.save_model(str(model_path))

            changes = list(chunk_changes[bar_interval])
            if chunk_idx < len(chunks) - 1 and changes and float(changes[-1][1]) == 0.0:
                changes = changes[:-1]
            combined_changes[bar_interval].extend(changes)
            chunk_metadata[bar_interval].append(chunk_meta[bar_interval])

    rows: List[Dict[str, Any]] = []
    replay_start = chunks[0][2]
    replay_end = chunks[-1][3]
    for bar_interval in normalized_bar_intervals:
        combo_dir = run_dir / f"{symbol}_{bar_interval}"
        signal_changes = _compress_signal_changes(combined_changes[bar_interval])
        result, result_path = _fast_bar_backtest(
            symbol=symbol,
            bar_interval=bar_interval,
            start_day=replay_start,
            end_day=replay_end,
            signal_changes=signal_changes,
            fees_bps=fees_bps,
            slippage_bps=slippage_bps,
            output_dir=combo_dir,
        )
        details = {
            "strategy": "explainable_microstructure_original",
            "symbol": symbol,
            "bar_interval": bar_interval,
            "reference_price": float(ref_price),
            "qty": float(qty),
            "base_notional_usd": float(base_notional_usd),
            "fees_bps": float(fees_bps),
            "slippage_bps": float(slippage_bps),
            "replay_start": replay_start,
            "replay_end": replay_end,
            "signal_change_count": int(len(signal_changes)),
            "chunk_count": int(len(chunks)),
            "bar_signal_threshold": float(bar_signal_threshold),
            "min_hold_bars": int(min_hold_bars),
            "optuna_trials": int(optuna_trials),
            "chunk_metadata": chunk_metadata[bar_interval],
            "result_file": str(result_path),
        }
        details_path = combo_dir / "explainable_microstructure_original_details.json"
        details_path.write_text(json.dumps(details, indent=2), encoding="utf-8")
        row = _summary_row(symbol, bar_interval, qty, result, result_path, details_path)
        row["window_start"] = f"{replay_start}T00:00:00+00:00"
        row["window_end"] = f"{replay_end}T23:59:59+00:00"
        rows.append(row)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the original explainable_microstructure build_signals.py on the full dataset.")
    parser.add_argument("--symbols", nargs="*", default=["BTCUSDT"], help="Symbols to run.")
    parser.add_argument("--bar-intervals", nargs="*", default=["1m", "5m", "15m"], help="Bar intervals to run.")
    parser.add_argument("--lookback-days", type=int, default=7, help="Train lookback in days per chunk.")
    parser.add_argument("--retrain-days", type=int, default=7, help="Days traded before refitting.")
    parser.add_argument("--min-train-days", type=int, default=7, help="Warmup days before first chunk.")
    parser.add_argument("--base-notional-usd", type=float, default=10_000.0, help="Target USD notional per position.")
    parser.add_argument("--fees-bps", type=float, default=5.0, help="Execution fee in bps.")
    parser.add_argument("--start-day", default="", help="Optional inclusive dataset start day.")
    parser.add_argument("--end-day", default="", help="Optional inclusive dataset end day.")
    parser.add_argument("--bar-signal-threshold", type=float, default=0.45, help="Bar aggregation threshold.")
    parser.add_argument("--min-hold-bars", type=int, default=4, help="Minimum hold bars.")
    parser.add_argument("--optuna-trials", type=int, default=2, help="Optuna trials per chunk.")
    args = parser.parse_args()

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"explainable_microstructure_original_full_dataset_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    for raw_symbol in args.symbols:
        symbol = str(raw_symbol).upper().strip()
        days = _discover_days(symbol)
        if args.start_day:
            days = [day for day in days if day >= str(args.start_day).strip()]
        if args.end_day:
            days = [day for day in days if day <= str(args.end_day).strip()]
        if not days:
            raise ValueError(f"No available days remain for {symbol} after start/end filters")

        symbol_rows = _run_symbol(
            symbol=symbol,
            bar_intervals=args.bar_intervals,
            days=days,
            run_dir=run_dir,
            lookback_days=int(args.lookback_days),
            retrain_days=int(args.retrain_days),
            min_train_days=int(args.min_train_days),
            base_notional_usd=float(args.base_notional_usd),
            fees_bps=float(args.fees_bps),
            slippage_bps=float(SYMBOL_SLIPPAGE_BPS.get(symbol, 0.20)),
            bar_signal_threshold=float(args.bar_signal_threshold),
            min_hold_bars=int(args.min_hold_bars),
            optuna_trials=int(args.optuna_trials),
        )
        for row in symbol_rows:
            rows.append(row)
            print(
                "[done] symbol={} tf={} trades={} total_return={:.6f} sharpe={:.4f}".format(
                    row["symbol"],
                    row["bar_interval"],
                    row["trade_count"],
                    row["total_return"],
                    row["sharpe"],
                ),
                flush=True,
            )

    summary = {
        "strategy": "explainable_microstructure_original",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "rows": rows,
        "run_dir": str(run_dir),
    }
    summary_json = run_dir / "summary.json"
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_json = RESULTS_DIR / "latest_explainable_microstructure_original_summary.json"
    latest_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_md = RESULTS_DIR / "latest_explainable_microstructure_original_summary.md"
    latest_md.write_text(_render_markdown(rows, summary_json), encoding="utf-8")
    print(f"[summary] {summary_json}", flush=True)


if __name__ == "__main__":
    main()
