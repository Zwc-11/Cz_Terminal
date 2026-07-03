from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import argparse
import json
import sys

import numpy as np

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from common.replay_runner import run_replay_with_source
from strategies.explainable_microstructure.build_signals import build_signals as build_micro
from strategies.nn_trading.build_signals import build_signals as build_nn

REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.config import load_settings  # noqa: E402


ROOT = BACKTESTING_ROOT
COMMON_STRATEGY_SOURCE = ROOT / "common" / "replay_signal_strategy.py"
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


def _compress_signal_changes(changes: Sequence[Sequence[float]]) -> List[List[float]]:
    ordered = sorted(
        ([int(item[0]), float(item[1])] for item in changes if len(item) == 2),
        key=lambda item: int(item[0]),
    )
    compact: List[List[float]] = []
    for ts, target in ordered:
        if compact and int(compact[-1][0]) == int(ts):
            compact[-1] = [int(ts), float(target)]
        else:
            compact.append([int(ts), float(target)])
    deduped: List[List[float]] = []
    last_target: float | None = None
    for ts, target in compact:
        if last_target is None or float(target) != float(last_target):
            deduped.append([int(ts), float(target)])
            last_target = float(target)
    return deduped


def _median_reference_price(symbol: str, start_day: str, end_day: str, tf: str) -> float:
    settings = load_settings()
    from bmxbt.api_helpers import load_market_bars  # noqa: E402

    bars, _ = load_market_bars(settings.cache_root, settings.lake_root, symbol, tf, start_day, end_day)
    if bars.is_empty():
        raise FileNotFoundError(f"No {tf} bars for {symbol} {start_day}->{end_day}")
    close = np.asarray(bars.get_column("close").to_numpy(), dtype=float)
    close = close[np.isfinite(close) & (close > 0.0)]
    if close.size == 0:
        raise ValueError(f"No finite close prices for {symbol} {tf}")
    return float(np.median(close))


def _build_micro_schedule(
    *,
    symbol: str,
    days: Sequence[str],
    run_dir: Path,
    lookback_days: int,
    retrain_days: int,
    min_train_days: int,
    base_notional_usd: float,
    signal_tf: str,
    bar_signal_threshold: float,
    min_hold_bars: int,
    optuna_trials: int,
) -> Dict[str, Any]:
    ref_price = _median_reference_price(symbol, days[0], days[-1], "1m")
    qty = float(base_notional_usd / max(ref_price, 1e-9))
    chunks = _chunk_ranges(days, lookback_days=lookback_days, retrain_days=retrain_days, min_train_days=min_train_days)
    combined_changes: List[List[float]] = []
    chunk_metadata: List[Dict[str, Any]] = []
    strategy_dir = run_dir / "explainable_microstructure_2602_00776"
    strategy_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = strategy_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    for chunk_idx, (train_start, train_end, test_start, test_end) in enumerate(chunks):
        build = build_micro(
            symbol=symbol,
            train_start=train_start,
            train_end=train_end,
            test_start=test_start,
            test_end=test_end,
            artifacts_dir=artifacts_dir / f"chunk_{chunk_idx:02d}",
            qty=qty,
            signal_tf=signal_tf,
            bar_signal_threshold=bar_signal_threshold,
            min_hold_bars=min_hold_bars,
            direction=1.0,
            optuna_trials=optuna_trials,
        )
        changes = list(build.strategy_params.get("signal_changes", []))
        if chunk_idx < len(chunks) - 1 and changes and float(changes[-1][1]) == 0.0:
            changes = changes[:-1]
        combined_changes.extend(changes)
        chunk_metadata.append(
            {
                "chunk_idx": int(chunk_idx),
                "train_start": train_start,
                "train_end": train_end,
                "test_start": test_start,
                "test_end": test_end,
                **build.metadata,
            }
        )

    return {
        "strategy": "explainable_microstructure_2602_00776",
        "signal_changes": _compress_signal_changes(combined_changes),
        "qty": float(qty),
        "bar_interval": str(signal_tf),
        "stop_loss_pct": None,
        "window_start": f"{chunks[0][2]}T00:00:00+00:00",
        "window_end": f"{chunks[-1][3]}T23:59:59+00:00",
        "details": {
            "reference_price": float(ref_price),
            "base_notional_usd": float(base_notional_usd),
            "lookback_days": int(lookback_days),
            "retrain_days": int(retrain_days),
            "min_train_days": int(min_train_days),
            "signal_tf": str(signal_tf),
            "bar_signal_threshold": float(bar_signal_threshold),
            "min_hold_bars": int(min_hold_bars),
            "optuna_trials": int(optuna_trials),
            "chunk_metadata": chunk_metadata,
        },
    }


def _build_nn_schedule(
    *,
    symbol: str,
    days: Sequence[str],
    run_dir: Path,
    lookback_days: int,
    retrain_days: int,
    min_train_days: int,
    base_notional_usd: float,
    notional_mult: float,
    bar_tf: str,
    fee: float,
    alpha: float,
    allow_short: bool,
    min_hold_bars: int,
    fwin_choices: Sequence[int],
    stop_loss_pct: float,
) -> Dict[str, Any]:
    ref_price = _median_reference_price(symbol, days[0], days[-1], bar_tf)
    qty = float((base_notional_usd * notional_mult) / max(ref_price, 1e-9))
    chunks = _chunk_ranges(days, lookback_days=lookback_days, retrain_days=retrain_days, min_train_days=min_train_days)
    combined_changes: List[List[float]] = []
    chunk_metadata: List[Dict[str, Any]] = []
    strategy_dir = run_dir / "nn_trading_1007_s00500_025_10980_7"
    strategy_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = strategy_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    for chunk_idx, (train_start, train_end, test_start, test_end) in enumerate(chunks):
        build = build_nn(
            symbol=symbol,
            train_start=train_start,
            train_end=train_end,
            test_start=test_start,
            test_end=test_end,
            artifacts_dir=artifacts_dir / f"chunk_{chunk_idx:02d}",
            bar_tf=bar_tf,
            qty=qty,
            fee=fee,
            alpha=alpha,
            stop_loss_pct=stop_loss_pct,
            direction=1.0,
            allow_short=allow_short,
            min_hold_bars=min_hold_bars,
            fwin_choices=tuple(int(x) for x in fwin_choices),
        )
        changes = list(build.strategy_params.get("signal_changes", []))
        if chunk_idx < len(chunks) - 1 and changes and float(changes[-1][1]) == 0.0:
            changes = changes[:-1]
        combined_changes.extend(changes)
        chunk_metadata.append(
            {
                "chunk_idx": int(chunk_idx),
                "train_start": train_start,
                "train_end": train_end,
                "test_start": test_start,
                "test_end": test_end,
                **build.metadata,
            }
        )

    return {
        "strategy": "nn_trading_1007_s00500_025_10980_7",
        "signal_changes": _compress_signal_changes(combined_changes),
        "qty": float(qty),
        "bar_interval": str(bar_tf),
        "stop_loss_pct": float(stop_loss_pct),
        "window_start": f"{chunks[0][2]}T00:00:00+00:00",
        "window_end": f"{chunks[-1][3]}T23:59:59+00:00",
        "details": {
            "reference_price": float(ref_price),
            "base_notional_usd": float(base_notional_usd),
            "notional_mult": float(notional_mult),
            "lookback_days": int(lookback_days),
            "retrain_days": int(retrain_days),
            "min_train_days": int(min_train_days),
            "bar_tf": str(bar_tf),
            "fee": float(fee),
            "alpha": float(alpha),
            "allow_short": bool(allow_short),
            "min_hold_bars": int(min_hold_bars),
            "fwin_choices": [int(x) for x in fwin_choices],
            "chunk_metadata": chunk_metadata,
        },
    }


def _run_full_replay(
    *,
    strategy_name: str,
    signal_changes: Sequence[Sequence[float]],
    stop_loss_pct: float | None,
    symbol: str,
    start: str,
    end: str,
    bar_interval: str,
    fees_bps: float,
    slippage_bps: float,
    max_leverage: float,
    market_fill: str,
    include_snapshots: bool,
    run_dir: Path,
) -> Tuple[Dict[str, Any], Path]:
    replay = run_replay_with_source(
        strategy_name=strategy_name,
        strategy_source_path=COMMON_STRATEGY_SOURCE,
        strategy_params={
            "signal_changes": list(signal_changes),
            "stop_loss_pct": stop_loss_pct,
        },
        symbol=symbol,
        start=start,
        end=end,
        bar_interval=bar_interval,
        fees_bps=float(fees_bps),
        run_output_dir=run_dir,
        market_fill=market_fill,
        slippage_bps=float(slippage_bps),
        max_leverage=float(max_leverage),
        include_snapshots=bool(include_snapshots),
    )
    return replay.result, replay.output_path


def _summary_row(
    *,
    strategy_name: str,
    signal_change_count: int,
    qty: float,
    bar_interval: str,
    start: str,
    end: str,
    result: Dict[str, Any],
    result_path: Path,
    details_path: Path,
) -> Dict[str, Any]:
    metrics = result.get("metrics", {})
    trades = result.get("trades", [])
    return {
        "strategy": strategy_name,
        "qty": float(qty),
        "bar_interval": str(bar_interval),
        "window_start": str(start),
        "window_end": str(end),
        "signal_change_count": int(signal_change_count),
        "total_return": float(metrics.get("total_return", 0.0)),
        "sharpe": float(metrics.get("sharpe", 0.0)),
        "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
        "profit_factor": float(metrics.get("profit_factor", 0.0)),
        "trade_count": int(len(trades)),
        "events_processed": int(result.get("events_processed", 0)),
        "result_file": str(result_path),
        "details_file": str(details_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run actual explainable_microstructure and nn_trading full-dataset event-driven replays.")
    parser.add_argument("--symbol", default="BTCUSDT", help="Symbol to replay.")
    parser.add_argument(
        "--strategies",
        nargs="*",
        default=["explainable_microstructure_2602_00776", "nn_trading_1007_s00500_025_10980_7"],
        help="Subset of strategies to run.",
    )
    parser.add_argument("--start-day", default="", help="Optional inclusive dataset start day.")
    parser.add_argument("--end-day", default="", help="Optional inclusive dataset end day.")
    parser.add_argument("--fees-bps", type=float, default=5.0, help="Execution fee in bps.")
    parser.add_argument("--slippage-bps", type=float, default=-1.0, help="Execution slippage in bps. Negative uses symbol preset.")
    parser.add_argument("--market-fill", choices=("mid", "top", "depth"), default="depth", help="Replay market fill model.")
    parser.add_argument("--include-snapshots", action=argparse.BooleanOptionalAction, default=False, help="Include orderbook snapshots.")
    parser.add_argument("--max-leverage", type=float, default=100.0, help="Replay leverage cap.")
    parser.add_argument("--base-notional-usd", type=float, default=10_000.0, help="Base USD notional for micro strategy.")

    parser.add_argument("--micro-lookback-days", type=int, default=7, help="Microstructure trailing train window size.")
    parser.add_argument("--micro-retrain-days", type=int, default=7, help="Microstructure test chunk size.")
    parser.add_argument("--micro-min-train-days", type=int, default=7, help="Microstructure warmup days.")
    parser.add_argument("--micro-signal-tf", default="1m", help="Microstructure bar interval for signal schedule.")
    parser.add_argument("--micro-bar-threshold", type=float, default=0.45, help="Microstructure bar aggregation threshold.")
    parser.add_argument("--micro-min-hold-bars", type=int, default=4, help="Microstructure minimum hold bars.")
    parser.add_argument("--micro-optuna-trials", type=int, default=2, help="Microstructure Optuna trials per retrain.")

    parser.add_argument("--nn-lookback-days", type=int, default=21, help="NN trailing train window size.")
    parser.add_argument("--nn-retrain-days", type=int, default=7, help="NN test chunk size.")
    parser.add_argument("--nn-min-train-days", type=int, default=21, help="NN warmup days.")
    parser.add_argument("--nn-bar-tf", default="5m", help="NN feature/replay bar interval.")
    parser.add_argument("--nn-notional-mult", type=float, default=3.0, help="NN position notional multiplier vs base.")
    parser.add_argument("--nn-train-fee", type=float, default=-1.0, help="Training fee assumption. Negative uses fees_bps / 10,000.")
    parser.add_argument("--nn-alpha", type=float, default=0.0015, help="NN label alpha.")
    parser.add_argument("--nn-stop-loss-pct", type=float, default=0.03, help="NN stop loss fraction.")
    parser.add_argument("--nn-min-hold-bars", type=int, default=2, help="NN minimum hold bars.")
    parser.add_argument("--nn-allow-short", action=argparse.BooleanOptionalAction, default=True, help="Allow NN short signals.")
    parser.add_argument("--nn-fwin-choices", nargs="*", type=int, default=[2, 3, 6, 12], help="NN forward-window candidates.")
    args = parser.parse_args()

    symbol = str(args.symbol).upper().strip()
    days = _discover_days(symbol)
    if args.start_day:
        days = [day for day in days if day >= str(args.start_day).strip()]
    if args.end_day:
        days = [day for day in days if day <= str(args.end_day).strip()]
    if not days:
        raise ValueError(f"No days available for {symbol} after applying start/end filters")

    slippage_bps = float(args.slippage_bps)
    if slippage_bps < 0.0:
        slippage_bps = float(SYMBOL_SLIPPAGE_BPS.get(symbol, 0.20))

    nn_train_fee = float(args.nn_train_fee)
    if nn_train_fee < 0.0:
        nn_train_fee = float(args.fees_bps) / 10_000.0

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"paper_strategies_full_dataset_event_actual_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    requested = {str(x).strip() for x in args.strategies if str(x).strip()}
    valid = {
        "explainable_microstructure_2602_00776",
        "nn_trading_1007_s00500_025_10980_7",
    }
    unknown = sorted(requested - valid)
    if unknown:
        raise ValueError(f"Unknown --strategies values: {unknown}")

    rows: List[Dict[str, Any]] = []
    details: List[Dict[str, Any]] = []
    strategy_cfgs: List[Dict[str, Any]] = []
    if "explainable_microstructure_2602_00776" in requested:
        strategy_cfgs.append(
            _build_micro_schedule(
                symbol=symbol,
                days=days,
                run_dir=run_dir,
                lookback_days=int(args.micro_lookback_days),
                retrain_days=int(args.micro_retrain_days),
                min_train_days=int(args.micro_min_train_days),
                base_notional_usd=float(args.base_notional_usd),
                signal_tf=str(args.micro_signal_tf).strip().lower(),
                bar_signal_threshold=float(args.micro_bar_threshold),
                min_hold_bars=int(args.micro_min_hold_bars),
                optuna_trials=int(args.micro_optuna_trials),
            )
        )
    if "nn_trading_1007_s00500_025_10980_7" in requested:
        strategy_cfgs.append(
            _build_nn_schedule(
                symbol=symbol,
                days=days,
                run_dir=run_dir,
                lookback_days=int(args.nn_lookback_days),
                retrain_days=int(args.nn_retrain_days),
                min_train_days=int(args.nn_min_train_days),
                base_notional_usd=float(args.base_notional_usd),
                notional_mult=float(args.nn_notional_mult),
                bar_tf=str(args.nn_bar_tf).strip().lower(),
                fee=float(nn_train_fee),
                alpha=float(args.nn_alpha),
                allow_short=bool(args.nn_allow_short),
                min_hold_bars=int(args.nn_min_hold_bars),
                fwin_choices=tuple(int(x) for x in args.nn_fwin_choices),
                stop_loss_pct=float(args.nn_stop_loss_pct),
            )
        )

    for cfg in strategy_cfgs:
        strategy_name = str(cfg["strategy"])
        result, result_path = _run_full_replay(
            strategy_name=strategy_name,
            signal_changes=cfg["signal_changes"],
            stop_loss_pct=cfg["stop_loss_pct"],
            symbol=symbol,
            start=str(cfg["window_start"]),
            end=str(cfg["window_end"]),
            bar_interval=str(cfg["bar_interval"]),
            fees_bps=float(args.fees_bps),
            slippage_bps=float(slippage_bps),
            max_leverage=float(args.max_leverage),
            market_fill=str(args.market_fill),
            include_snapshots=bool(args.include_snapshots),
            run_dir=run_dir / strategy_name,
        )
        details_path = run_dir / f"{strategy_name}_details.json"
        detail_payload = {
            "strategy": strategy_name,
            "symbol": symbol,
            "window_start": cfg["window_start"],
            "window_end": cfg["window_end"],
            "fees_bps": float(args.fees_bps),
            "slippage_bps": float(slippage_bps),
            "market_fill": str(args.market_fill),
            "include_snapshots": bool(args.include_snapshots),
            "max_leverage": float(args.max_leverage),
            "signal_change_count": int(len(cfg["signal_changes"])),
            "qty": float(cfg["qty"]),
            "bar_interval": str(cfg["bar_interval"]),
            "result_file": str(result_path),
            **cfg["details"],
        }
        details_path.write_text(json.dumps(detail_payload, indent=2), encoding="utf-8")
        rows.append(
            _summary_row(
                strategy_name=strategy_name,
                signal_change_count=int(len(cfg["signal_changes"])),
                qty=float(cfg["qty"]),
                bar_interval=str(cfg["bar_interval"]),
                start=str(cfg["window_start"]),
                end=str(cfg["window_end"]),
                result=result,
                result_path=result_path,
                details_path=details_path,
            )
        )
        details.append(detail_payload)
        print(
            "[done] {} trades={} return={:.6f} sharpe={:.4f} events={}".format(
                strategy_name,
                int(rows[-1]["trade_count"]),
                float(rows[-1]["total_return"]),
                float(rows[-1]["sharpe"]),
                int(rows[-1]["events_processed"]),
            ),
            flush=True,
        )

    summary = {
        "symbol": symbol,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "event_driven_trade_stream_actual_builders",
        "dataset_start": days[0],
        "dataset_end": days[-1],
        "fees_bps": float(args.fees_bps),
        "slippage_bps": float(slippage_bps),
        "market_fill": str(args.market_fill),
        "include_snapshots": bool(args.include_snapshots),
        "max_leverage": float(args.max_leverage),
        "rows": rows,
        "details": details,
        "run_dir": str(run_dir),
    }

    json_path = run_dir / "summary.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    md_lines = [
        "# Full Dataset Event-Driven Results (Actual Strategy Builders)",
        "",
        f"- Symbol: `{symbol}`",
        f"- Dataset Start: `{days[0]}`",
        f"- Dataset End: `{days[-1]}`",
        f"- Generated: `{summary['generated_at_utc']}`",
        f"- Fees (bps): `{summary['fees_bps']}`",
        f"- Slippage (bps): `{summary['slippage_bps']}`",
        f"- Market Fill: `{summary['market_fill']}`",
        f"- Include Snapshots: `{summary['include_snapshots']}`",
        "",
        "| Strategy | Bar TF | Trades | Signal Changes | Sharpe | Return | Events | Result File |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        md_lines.append(
            "| {strategy} | {bar_interval} | {trade_count} | {signal_change_count} | {sharpe:.4f} | {total_return:.6f} | {events_processed} | `{result_file}` |".format(
                **row
            )
        )

    md_path = run_dir / "summary.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    latest_json = RESULTS_DIR / "latest_full_dataset_summary.json"
    latest_md = RESULTS_DIR / "latest_full_dataset_summary.md"
    latest_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_md.write_text("\n".join(md_lines), encoding="utf-8")

    print(f"[summary] {json_path}", flush=True)


if __name__ == "__main__":
    main()
