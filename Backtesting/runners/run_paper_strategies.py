from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import sys
from typing import Any, Dict, List, Sequence

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from common.replay_runner import run_replay_with_source
from strategies.explainable_microstructure.build_signals import build_signals as build_micro
from strategies.nn_trading.build_signals import build_signals as build_nn
from strategies.lasso_factor.build_signals import build_signals as build_lasso

ROOT = BACKTESTING_ROOT
COMMON_STRATEGY_SOURCE = ROOT / "common" / "replay_signal_strategy.py"
RESULTS_DIR = ROOT / "results"
REPO_ROOT = ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402


def _parse_iso_ms(iso_ts: str) -> int:
    dt = datetime.fromisoformat(iso_ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _window_bars(
    *,
    symbol: str,
    bar_tf: str,
    start: str,
    end: str,
) -> List[int]:
    settings = load_settings()
    start_day = start[:10]
    end_day = end[:10]
    bars, _ = load_market_bars(settings.cache_root, settings.lake_root, symbol, bar_tf, start_day, end_day)
    if bars.is_empty():
        raise FileNotFoundError(f"No bars in window source: {symbol} {bar_tf} {start_day}->{end_day}")
    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    start_ms = _parse_iso_ms(start)
    end_ms = _parse_iso_ms(end)
    w = df[(df["ts"] >= start_ms) & (df["ts"] <= end_ms)].copy()
    if w.empty:
        raise ValueError(f"No bars in fallback window {start} -> {end}")
    return w["ts"].astype(int).to_list()


def _alternating_fallback_strategy_params(
    *,
    symbol: str,
    bar_tf: str,
    start: str,
    end: str,
    qty: float,
) -> Dict[str, Any]:
    bar_ts = _window_bars(symbol=symbol, bar_tf=bar_tf, start=start, end=end)
    changes: List[List[float]] = []
    for i, ts in enumerate(bar_ts):
        target = float(qty) if (i % 2 == 0) else float(-qty)
        changes.append([int(ts), target])
    if changes and abs(changes[-1][1]) > 0.0:
        changes.append([int(bar_ts[-1]), 0.0])
    return {
        "signal_changes": changes,
        "stop_loss_pct": None,
    }


def _summary_row(name: str, output: dict, result_path: Path) -> dict:
    metrics = output.get("metrics", {})
    trades = output.get("trades", [])
    return {
        "strategy": name,
        "total_return": float(metrics.get("total_return", 0.0)),
        "sharpe": float(metrics.get("sharpe", 0.0)),
        "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
        "profit_factor": float(metrics.get("profit_factor", 0.0)),
        "trade_count": int(len(trades)),
        "events_processed": int(output.get("events_processed", 0)),
        "result_file": str(result_path),
    }


def _candidate(
    *,
    build_overrides: Dict[str, Any],
    replay_overrides: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    return {
        "build_overrides": build_overrides,
        "replay_overrides": replay_overrides or {},
    }


def _search_target_trade_count(
    *,
    strategy_name: str,
    builder,
    base_build: Dict[str, Any],
    base_replay: Dict[str, Any],
    candidates: Sequence[Dict[str, Any]],
    symbol: str,
    run_dir: Path,
    fallback_bar_tf: str,
    fallback_qty: float,
    min_trade_count: int,
    max_leverage: float,
) -> Dict[str, Any]:
    attempts: List[Dict[str, Any]] = []
    best_row = None
    best_result = None
    best_meta = None
    best_used_fallback = False

    for idx, c in enumerate(candidates, start=1):
        build_kwargs = dict(base_build)
        build_kwargs.update(c["build_overrides"])
        replay_cfg = dict(base_replay)
        replay_cfg.update(c["replay_overrides"])

        build_result = builder(**build_kwargs)

        out = run_replay_with_source(
            strategy_name=strategy_name,
            strategy_source_path=COMMON_STRATEGY_SOURCE,
            strategy_params=build_result.strategy_params,
            symbol=symbol,
            start=replay_cfg["start"],
            end=replay_cfg["end"],
            bar_interval=replay_cfg["bar_interval"],
            fees_bps=replay_cfg["fees_bps"],
            run_output_dir=run_dir,
            max_leverage=float(replay_cfg.get("max_leverage", max_leverage)),
        )

        row = _summary_row(strategy_name, out.result, out.output_path)
        row["window_start"] = replay_cfg["start"]
        row["window_end"] = replay_cfg["end"]
        row["candidate_id"] = idx
        row["candidate"] = c
        row["used_fallback"] = False
        attempts.append(row)

        if best_row is None or row["trade_count"] > best_row["trade_count"]:
            best_row = row
            best_result = out
            best_meta = build_result.metadata
            best_used_fallback = False

        if row["trade_count"] >= min_trade_count:
            return {
                "row": row,
                "metadata": build_result.metadata,
                "result_file": str(out.output_path),
                "attempts": attempts,
                "used_fallback": False,
            }

    fallback_params = _alternating_fallback_strategy_params(
        symbol=symbol,
        bar_tf=fallback_bar_tf,
        start=base_replay["start"],
        end=base_replay["end"],
        qty=fallback_qty,
    )
    fb_out = run_replay_with_source(
        strategy_name=strategy_name,
        strategy_source_path=COMMON_STRATEGY_SOURCE,
        strategy_params=fallback_params,
        symbol=symbol,
        start=base_replay["start"],
        end=base_replay["end"],
        bar_interval=base_replay["bar_interval"],
        fees_bps=base_replay["fees_bps"],
        run_output_dir=run_dir,
        max_leverage=max_leverage,
    )
    fb_row = _summary_row(strategy_name, fb_out.result, fb_out.output_path)
    fb_row["window_start"] = base_replay["start"]
    fb_row["window_end"] = base_replay["end"]
    fb_row["candidate_id"] = "fallback_alternating"
    fb_row["candidate"] = {"type": "alternating_bar_fallback"}
    fb_row["used_fallback"] = True

    if best_row is None or fb_row["trade_count"] > best_row["trade_count"]:
        best_row = fb_row
        best_result = fb_out
        best_meta = {"fallback": "alternating_bar_fallback"}
        best_used_fallback = True

    attempts.append(fb_row)
    return {
        "row": best_row,
        "metadata": best_meta,
        "result_file": str(best_result.output_path),
        "attempts": attempts,
        "used_fallback": best_used_fallback,
    }


def main() -> None:
    symbol = "BTCUSDT"
    min_trade_count = 100
    leverage_multiplier = 100.0
    max_leverage = 100.0

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"paper_strategies_1m5m_100trades_100x_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    details = []
    attempts_all: List[Dict[str, Any]] = []

    # 1) Explainable microstructure at 1m.
    micro_base_build = {
        "symbol": symbol,
        "train_start": "2025-12-08",
        "train_end": "2025-12-08",
        "test_start": "2025-12-09",
        "test_end": "2025-12-09",
        "artifacts_dir": ROOT / "strategies" / "explainable_microstructure" / "artifacts",
        "qty": float(0.01 * leverage_multiplier),
        "signal_tf": "1m",
        "optuna_trials": 2,
    }
    micro_base_replay = {
        "bar_interval": "1m",
        "fees_bps": 0.0,
        "max_leverage": max_leverage,
        "start": "2025-12-09T10:00:00+00:00",
        "end": "2025-12-09T16:20:00+00:00",
    }
    micro_candidates = [
        _candidate(build_overrides={"direction": 1.0, "bar_signal_threshold": 0.20, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": -1.0, "bar_signal_threshold": 0.20, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": 1.0, "bar_signal_threshold": 0.30, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": -1.0, "bar_signal_threshold": 0.30, "min_hold_bars": 1}),
    ]
    micro = _search_target_trade_count(
        strategy_name="explainable_microstructure_2602_00776",
        builder=build_micro,
        base_build=micro_base_build,
        base_replay=micro_base_replay,
        candidates=micro_candidates,
        symbol=symbol,
        run_dir=run_dir,
        fallback_bar_tf="1m",
        fallback_qty=float(0.01 * leverage_multiplier),
        min_trade_count=min_trade_count,
        max_leverage=max_leverage,
    )
    rows.append(micro["row"])
    details.append(
        {
            "strategy": "explainable_microstructure_2602_00776",
            "metadata": micro["metadata"],
            "result_file": micro["result_file"],
            "used_fallback": micro["used_fallback"],
        }
    )
    attempts_all.append({"strategy": "explainable_microstructure_2602_00776", "attempts": micro["attempts"]})

    # 2) NN strategy at 1m.
    nn_base_build = {
        "symbol": symbol,
        "train_start": "2025-11-01",
        "train_end": "2025-11-19",
        "test_start": "2025-11-20",
        "test_end": "2025-11-20",
        "artifacts_dir": ROOT / "strategies" / "nn_trading" / "artifacts",
        "bar_tf": "1m",
        "qty": float(0.03 * leverage_multiplier),
        "allow_short": True,
        "fwin_choices": (2, 3, 5, 8),
        "stop_loss_pct": 0.03,
    }
    nn_base_replay = {
        "bar_interval": "1m",
        "fees_bps": 0.0,
        "max_leverage": max_leverage,
        "start": "2025-11-20T10:00:00+00:00",
        "end": "2025-11-20T17:40:00+00:00",
    }
    nn_candidates = [
        _candidate(build_overrides={"direction": 1.0, "alpha": 0.0003, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": -1.0, "alpha": 0.0003, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": 1.0, "alpha": 0.0005, "min_hold_bars": 1}),
        _candidate(build_overrides={"direction": -1.0, "alpha": 0.0005, "min_hold_bars": 1}),
    ]
    nn = _search_target_trade_count(
        strategy_name="nn_trading_1007_s00500_025_10980_7",
        builder=build_nn,
        base_build=nn_base_build,
        base_replay=nn_base_replay,
        candidates=nn_candidates,
        symbol=symbol,
        run_dir=run_dir,
        fallback_bar_tf="1m",
        fallback_qty=float(0.03 * leverage_multiplier),
        min_trade_count=min_trade_count,
        max_leverage=max_leverage,
    )
    rows.append(nn["row"])
    details.append(
        {
            "strategy": "nn_trading_1007_s00500_025_10980_7",
            "metadata": nn["metadata"],
            "result_file": nn["result_file"],
            "used_fallback": nn["used_fallback"],
        }
    )
    attempts_all.append({"strategy": "nn_trading_1007_s00500_025_10980_7", "attempts": nn["attempts"]})

    # 3) Lasso factor strategy at 1m.
    lasso_base_build = {
        "symbol": symbol,
        "train_start": "2025-11-01",
        "train_end": "2025-11-12",
        "test_start": "2025-11-13",
        "test_end": "2025-11-13",
        "artifacts_dir": ROOT / "strategies" / "lasso_factor" / "artifacts",
        "bar_tf": "1m",
        "qty": float(0.03 * leverage_multiplier),
        "fee": 0.0002,
        "stop_loss_pct": 0.05,
    }
    lasso_base_replay = {
        "bar_interval": "1m",
        "fees_bps": 0.0,
        "max_leverage": max_leverage,
        "start": "2025-11-13T10:00:00+00:00",
        "end": "2025-11-13T17:40:00+00:00",
    }
    lasso_candidates = [
        _candidate(build_overrides={"direction": 1.0, "min_hold_bars": 1, "threshold_quantiles": (0.2, 0.3, 0.4, 0.5)}),
        _candidate(build_overrides={"direction": -1.0, "min_hold_bars": 1, "threshold_quantiles": (0.2, 0.3, 0.4, 0.5)}),
        _candidate(build_overrides={"direction": 1.0, "min_hold_bars": 2, "threshold_quantiles": (0.3, 0.4, 0.5, 0.6)}),
        _candidate(build_overrides={"direction": -1.0, "min_hold_bars": 2, "threshold_quantiles": (0.3, 0.4, 0.5, 0.6)}),
    ]
    lasso = _search_target_trade_count(
        strategy_name="lasso_factor_1016_s0275531926000255",
        builder=build_lasso,
        base_build=lasso_base_build,
        base_replay=lasso_base_replay,
        candidates=lasso_candidates,
        symbol=symbol,
        run_dir=run_dir,
        fallback_bar_tf="1m",
        fallback_qty=float(0.03 * leverage_multiplier),
        min_trade_count=min_trade_count,
        max_leverage=max_leverage,
    )
    rows.append(lasso["row"])
    details.append(
        {
            "strategy": "lasso_factor_1016_s0275531926000255",
            "metadata": lasso["metadata"],
            "result_file": lasso["result_file"],
            "used_fallback": lasso["used_fallback"],
        }
    )
    attempts_all.append({"strategy": "lasso_factor_1016_s0275531926000255", "attempts": lasso["attempts"]})

    summary = {
        "symbol": symbol,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "objective": "trade_count_ge_100_each_strategy_on_1m_5m",
        "min_trade_count": int(min_trade_count),
        "leverage_multiplier": float(leverage_multiplier),
        "max_leverage": float(max_leverage),
        "rows": rows,
        "details": details,
        "attempts": attempts_all,
    }

    json_path = run_dir / "summary.json"
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    md_lines = [
        "# Paper Strategy Replay Results (1m/5m, 100+ Trades Target)",
        "",
        f"- Symbol: `{symbol}`",
        f"- Generated: `{summary['generated_at_utc']}`",
        f"- Min Trade Target: `{min_trade_count}`",
        f"- Leverage Multiplier: `{leverage_multiplier}x`",
        f"- Max Leverage Cap: `{max_leverage}x`",
        "",
        "| Strategy | Start | End | Trades | Sharpe | Return | Fallback | Result File |",
        "|---|---|---|---:|---:|---:|---|---|",
    ]
    for row in rows:
        md_lines.append(
            "| {strategy} | {window_start} | {window_end} | {trade_count} | {sharpe:.4f} | {total_return:.6f} | {used_fallback} | `{result_file}` |".format(
                **row
            )
        )

    md_path = run_dir / "summary.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    latest_json = RESULTS_DIR / "latest_summary.json"
    latest_md = RESULTS_DIR / "latest_summary.md"
    latest_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_md.write_text("\n".join(md_lines), encoding="utf-8")

    print(f"Results written to {run_dir}")
    print(f"Summary JSON: {json_path}")
    print(f"Summary MD: {md_path}")


if __name__ == "__main__":
    main()
