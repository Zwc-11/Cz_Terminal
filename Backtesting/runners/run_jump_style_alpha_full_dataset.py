from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

import argparse
import json
import sys

import numpy as np

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from common.replay_runner import run_replay_with_source
from strategies.jump_style_alpha.build_signals import build_signals

REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402


ROOT = BACKTESTING_ROOT
RESULTS_DIR = ROOT / "results"
COMMON_STRATEGY_SOURCE = ROOT / "common" / "replay_signal_strategy.py"

SYMBOL_SLIPPAGE_BPS: Dict[str, float] = {
    "BTCUSDT": 0.10,
    "ETHUSDT": 0.15,
}

BAR_SIGNAL_THRESHOLD: Dict[str, float] = {
    "1m": 0.15,
    "5m": 0.10,
    "15m": 0.05,
}

MIN_HOLD_BARS: Dict[str, int] = {
    "1m": 2,
    "5m": 1,
    "15m": 1,
}


def _discover_days(symbol: str, dataset: str) -> List[str]:
    settings = load_settings()
    base = Path(settings.lake_root) / f"dataset={dataset}" / f"symbol={symbol}"
    if not base.exists():
        return []
    return sorted(
        p.name.split("date=", 1)[1]
        for p in base.glob("date=*")
        if p.is_dir() and p.name.startswith("date=")
    )


def _discover_available_days(symbol: str) -> List[str]:
    agg_days = set(_discover_days(symbol, "aggTrades"))
    trade_days = set(_discover_days(symbol, "trades"))
    flow_days = agg_days or trade_days
    days = sorted(flow_days)
    if not days:
        raise FileNotFoundError(f"No aggTrades/trades coverage found for {symbol}")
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


def _summary_row(symbol: str, bar_interval: str, qty: float, result: Dict[str, Any], result_path: Path) -> Dict[str, Any]:
    metrics = result.get("metrics", {})
    trades = result.get("trades", [])
    return {
        "strategy": "jump_style_alpha",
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
    }


def _render_markdown(rows: Sequence[Dict[str, Any]], details_path: Path) -> str:
    lines = [
        "# Jump Style Alpha Full Backtest",
        "",
        f"Summary JSON: `{details_path}`",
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
    qty: float,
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
    output_path = output_dir / "jump_style_alpha_fast_bar_result.json"
    output_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    return output, output_path


def _run_combo(
    *,
    symbol: str,
    bar_interval: str,
    days: Sequence[str],
    run_dir: Path,
    lookback_days: int,
    retrain_days: int,
    min_train_days: int,
    base_notional_usd: float,
    fees_bps: float,
    slippage_bps: float,
    max_leverage: float,
) -> Dict[str, Any]:
    ref_price = _load_reference_price(symbol, days[0], days[-1])
    qty = float(base_notional_usd / max(ref_price, 1e-9))
    chunks = _chunk_ranges(days, lookback_days=lookback_days, retrain_days=retrain_days, min_train_days=min_train_days)
    combo_dir = run_dir / f"{symbol}_{bar_interval}"
    combo_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = combo_dir / "artifacts"

    all_changes: List[List[float]] = []
    chunk_metadata: List[Dict[str, Any]] = []
    stop_loss_pct: float | None = 0.012
    use_depth_replay = False

    for idx, (train_start, train_end, test_start, test_end) in enumerate(chunks):
        result = build_signals(
            symbol=symbol,
            train_start=train_start,
            train_end=train_end,
            test_start=test_start,
            test_end=test_end,
            artifacts_dir=artifacts_dir,
            qty=qty,
            signal_tf=bar_interval,
            taker_fee_bps=fees_bps,
            slippage_bps=slippage_bps,
            bar_signal_threshold=BAR_SIGNAL_THRESHOLD.get(bar_interval, 0.10),
            min_hold_bars=MIN_HOLD_BARS.get(bar_interval, 1),
            stop_loss_pct=0.012,
            flatten_at_end=idx == (len(chunks) - 1),
        )
        all_changes.extend(result.strategy_params.get("signal_changes", []))
        stop_loss_pct = result.strategy_params.get("stop_loss_pct")
        chunk_metadata.append(result.metadata)
        use_depth_replay = use_depth_replay or (str(result.metadata.get("feature_mode", "")) == "depth")

    signal_changes = _compress_signal_changes(all_changes)
    if not signal_changes:
        raise ValueError(f"No signal changes generated for {symbol} {bar_interval}")

    replay_start = chunks[0][2]
    replay_end = chunks[-1][3]
    if use_depth_replay:
        replay_result, replay_path = None, None
        replay = run_replay_with_source(
            strategy_name=f"jump_style_alpha_{symbol}_{bar_interval}",
            strategy_source_path=COMMON_STRATEGY_SOURCE,
            strategy_params={"signal_changes": signal_changes, "stop_loss_pct": stop_loss_pct},
            symbol=symbol,
            start=f"{replay_start}T00:00:00+00:00",
            end=f"{replay_end}T23:59:59+00:00",
            bar_interval=bar_interval,
            fees_bps=fees_bps,
            slippage_bps=slippage_bps,
            run_output_dir=combo_dir,
            market_fill="depth",
            max_leverage=max_leverage,
            include_snapshots=True,
        )
        replay_result = replay.result
        replay_path = replay.output_path
    else:
        replay_result, replay_path = _fast_bar_backtest(
            symbol=symbol,
            bar_interval=bar_interval,
            start_day=replay_start,
            end_day=replay_end,
            signal_changes=signal_changes,
            qty=qty,
            fees_bps=fees_bps,
            slippage_bps=slippage_bps,
            output_dir=combo_dir,
        )

    details = {
        "strategy": "jump_style_alpha",
        "symbol": symbol,
        "bar_interval": bar_interval,
        "reference_price": float(ref_price),
        "qty": float(qty),
        "base_notional_usd": float(base_notional_usd),
        "fees_bps": float(fees_bps),
        "slippage_bps": float(slippage_bps),
        "max_leverage": float(max_leverage),
        "replay_start": replay_start,
        "replay_end": replay_end,
        "signal_change_count": int(len(signal_changes)),
        "chunk_count": int(len(chunks)),
        "use_depth_replay": bool(use_depth_replay),
        "chunk_metadata": chunk_metadata,
        "result_file": str(replay_path),
    }
    details_path = combo_dir / "jump_style_alpha_details.json"
    details_path.write_text(json.dumps(details, indent=2), encoding="utf-8")

    row = _summary_row(symbol, bar_interval, qty, replay_result, replay_path)
    row["window_start"] = f"{replay_start}T00:00:00+00:00"
    row["window_end"] = f"{replay_end}T23:59:59+00:00"
    row["details_file"] = str(details_path)
    row["execution_mode"] = "replay_depth" if use_depth_replay else "fast_bar"
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description="Run full walk-forward replay for jump_style_alpha.")
    parser.add_argument("--symbols", nargs="*", default=["BTCUSDT", "ETHUSDT"], help="Symbols to run.")
    parser.add_argument("--bar-intervals", nargs="*", default=["1m", "5m", "15m"], help="Bar intervals to run.")
    parser.add_argument("--lookback-days", type=int, default=21, help="Trailing train window in days.")
    parser.add_argument("--retrain-days", type=int, default=365, help="Days traded before refitting.")
    parser.add_argument("--min-train-days", type=int, default=21, help="Warmup days before first test chunk.")
    parser.add_argument("--base-notional-usd", type=float, default=10_000.0, help="Target USD notional per position.")
    parser.add_argument("--fees-bps", type=float, default=5.0, help="Taker fee in bps.")
    parser.add_argument("--max-leverage", type=float, default=1.0, help="Replay leverage cap.")
    parser.add_argument("--start-day", default="", help="Optional inclusive dataset start day.")
    parser.add_argument("--end-day", default="", help="Optional inclusive dataset end day.")
    args = parser.parse_args()

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"jump_style_alpha_full_dataset_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    rows: List[Dict[str, Any]] = []
    for raw_symbol in args.symbols:
        symbol = str(raw_symbol).upper().strip()
        days = _discover_available_days(symbol)
        if args.start_day:
            days = [day for day in days if day >= str(args.start_day).strip()]
        if args.end_day:
            days = [day for day in days if day <= str(args.end_day).strip()]
        if not days:
            raise ValueError(f"No available days remain for {symbol} after start/end filters")
        for bar_interval in args.bar_intervals:
            slippage_bps = float(SYMBOL_SLIPPAGE_BPS.get(symbol, 0.20))
            row = _run_combo(
                symbol=symbol,
                bar_interval=str(bar_interval).strip().lower(),
                days=days,
                run_dir=run_dir,
                lookback_days=int(args.lookback_days),
                retrain_days=int(args.retrain_days),
                min_train_days=int(args.min_train_days),
                base_notional_usd=float(args.base_notional_usd),
                fees_bps=float(args.fees_bps),
                slippage_bps=slippage_bps,
                max_leverage=float(args.max_leverage),
            )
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
        "strategy": "jump_style_alpha",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "rows": rows,
        "run_dir": str(run_dir),
    }
    summary_json = run_dir / "summary.json"
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    latest_json = RESULTS_DIR / "latest_jump_style_alpha_summary.json"
    latest_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    latest_md = RESULTS_DIR / "latest_jump_style_alpha_summary.md"
    latest_md.write_text(_render_markdown(rows, summary_json), encoding="utf-8")
    print(f"[summary] {summary_json}", flush=True)


if __name__ == "__main__":
    main()
