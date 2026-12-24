from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
import json
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from .shared import COMMON_STRATEGY_SOURCE, StrategyConfig, _load_bars, parse_tf_to_ms, run_replay_with_source
from .reporting import _aggregate_chunk_metrics, _build_day_signal_changes

def _run_chunked_strategy(
    *,
    cfg: StrategyConfig,
    symbol: str,
    days: List[str],
    feat: pd.DataFrame,
    pos: np.ndarray,
    score: np.ndarray,
    best_params: Dict[str, Any],
    start_ts: str,
    end_ts: str,
    bar_interval: str,
    fees_bps: float,
    max_leverage: float,
    market_fill: str,
    slippage_bps: float,
    include_snapshots: bool,
    run_dir: Path,
    skip_existing_day_files: bool = False,
) -> Dict[str, Any]:
    ts_all = feat["ts"].to_numpy(dtype=np.int64)
    close_all = feat["close"].to_numpy(dtype=float)
    bar_ms = parse_tf_to_ms(bar_interval)
    day_keys = pd.to_datetime(ts_all, unit="ms", utc=True).strftime("%Y-%m-%d").to_numpy()

    capital = 100000.0
    daily_returns: List[float] = []
    all_trades: List[Dict[str, Any]] = []
    all_equity: List[Dict[str, float]] = []
    events_processed = 0
    day_logs: List[Dict[str, Any]] = []

    for day_idx, day in enumerate(days, start=1):
        mask = day_keys == day
        if not np.any(mask):
            daily_returns.append(0.0)
            day_logs.append(
                {
                    "day": day,
                    "total_return": 0.0,
                    "trade_count": 0,
                    "events_processed": 0,
                    "result_file": None,
                    "skipped": True,
                }
            )
            continue

        day_ts = ts_all[mask]
        day_pos = pos[mask]
        changes = _build_day_signal_changes(
            day_ts,
            day_pos,
            cfg.qty,
            bar_ms=bar_ms,
            notional_usd=cfg.notional_usd,
            day_close=close_all[mask],
        )
        if not changes:
            # No signal for this day. Keep capital flat and add one flat equity point.
            day_end_ts = int(day_ts[-1])
            all_equity.append({"ts": day_end_ts, "equity": float(capital), "drawdown": 0.0})
            daily_returns.append(0.0)
            day_logs.append(
                {
                    "day": day,
                    "total_return": 0.0,
                    "trade_count": 0,
                    "events_processed": 0,
                    "result_file": None,
                    "signal_changes": 0,
                    "skipped": True,
                }
            )
            continue

        day_result_path = run_dir / cfg.name / f"{cfg.name}_{day}_result.json"
        if skip_existing_day_files and day_result_path.exists():
            print(f"[{cfg.name}] day {day_idx}/{len(days)} {day}: reusing existing daily result", flush=True)
            result = json.loads(day_result_path.read_text(encoding="utf-8"))
        else:
            print(f"[{cfg.name}] day {day_idx}/{len(days)} {day}: replaying {len(changes)} signal changes", flush=True)
            replay = run_replay_with_source(
                strategy_name=f"{cfg.name}_{day}",
                strategy_source_path=COMMON_STRATEGY_SOURCE,
                strategy_params={
                    "signal_changes": changes,
                    "stop_loss_pct": cfg.stop_loss_pct,
                },
                symbol=symbol,
                start=day,
                end=day,
                bar_interval=bar_interval,
                fees_bps=fees_bps,
                run_output_dir=run_dir / cfg.name,
                market_fill=market_fill,
                slippage_bps=float(slippage_bps),
                max_leverage=max_leverage,
                include_snapshots=bool(include_snapshots),
            )
            result = replay.result

        # Ensure path points to persisted daily result in both replayed/reused paths.
        if not day_result_path.exists():
            day_result_path.parent.mkdir(parents=True, exist_ok=True)
            day_result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

        metrics = result.get("metrics", {})
        day_ret = float(metrics.get("total_return", 0.0))
        daily_returns.append(day_ret)

        # Rebase each day equity segment from current capital and append.
        day_eq = result.get("equity", [])
        if day_eq:
            day_start_equity = float(day_eq[0]["equity"])
            if day_start_equity <= 0:
                day_start_equity = 100000.0
            for pt in day_eq:
                rel = float(pt["equity"]) / day_start_equity
                all_equity.append(
                    {
                        "ts": int(pt["ts"]),
                        "equity": float(capital * rel),
                        "drawdown": 0.0,
                    }
                )
        else:
            all_equity.append({"ts": int(day_ts[-1]), "equity": float(capital), "drawdown": 0.0})

        capital *= (1.0 + day_ret)
        trades = result.get("trades", [])
        all_trades.extend(trades)
        ev = int(result.get("events_processed", 0))
        events_processed += ev

        day_logs.append(
            {
                "day": day,
                "total_return": day_ret,
                "trade_count": int(len(trades)),
                "events_processed": ev,
                "signal_changes": int(len(changes)),
                "result_file": str(day_result_path),
                "skipped": False,
            }
        )

    # Compute drawdown on stitched equity curve.
    if all_equity:
        eq = np.asarray([float(p["equity"]) for p in all_equity], dtype=float)
        run_max = np.maximum.accumulate(eq)
        draw = np.where(run_max > 0, (eq - run_max) / run_max, 0.0)
        for i, dd in enumerate(draw):
            all_equity[i]["drawdown"] = float(dd)

    agg_metrics = _aggregate_chunk_metrics(
        daily_returns=daily_returns,
        trades=all_trades,
        equity_points=all_equity,
    )
    merged_result = {
        "run_id": f"{cfg.name}-chunked-{datetime.now(timezone.utc).timestamp()}",
        "strategy_name": cfg.name,
        "symbol": symbol,
        "start": start_ts,
        "end": end_ts,
        "bar_interval": bar_interval,
        "fees_bps": fees_bps,
        "max_leverage": float(max_leverage),
        "include_snapshots": bool(include_snapshots),
        "market_fill": str(market_fill),
        "slippage_bps": float(slippage_bps),
        "metrics": agg_metrics,
        "events_processed": int(events_processed),
        "equity": all_equity,
        "trades": all_trades,
        "positions": [],
        "blotter": [],
        "strategy_params": {
            "score_kind": cfg.score_kind,
            "qty": float(cfg.qty),
            "stop_loss_pct": cfg.stop_loss_pct,
            "quality_params": best_params,
        },
        "day_logs": day_logs,
    }
    result_path = run_dir / f"{cfg.name}_result.json"
    result_path.write_text(json.dumps(merged_result, indent=2), encoding="utf-8")
    return {
        "result": merged_result,
        "result_path": result_path,
        "daily_returns": daily_returns,
        "day_logs": day_logs,
        "events_processed": int(events_processed),
    }


def _plot_equity_and_entries(
    rows: List[Dict[str, Any]],
    out_dir: Path,
    prefix: str,
    price_label_symbol: str,
) -> Dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    strategy_payloads = []
    for row in rows:
        result_path = Path(str(row["result_file"]))
        payload = json.loads(result_path.read_text(encoding="utf-8"))
        strategy_payloads.append((row["strategy"], payload))

    # Equity plot.
    fig, ax = plt.subplots(figsize=(15, 7))
    for name, payload in strategy_payloads:
        eq = payload.get("equity", [])
        if not eq:
            continue
        t = pd.to_datetime([int(r["ts"]) for r in eq], unit="ms", utc=True)
        y = [float(r["equity"]) for r in eq]
        ax.plot(t, y, linewidth=1.1, label=f"{name} (trades={len(payload.get('trades', []))})")
    ax.set_title("Quality-Filtered Event-Driven Equity Curves")
    ax.set_xlabel("UTC Time")
    ax.set_ylabel("Equity")
    ax.grid(True, alpha=0.25)
    ax.legend(loc="best", fontsize=8)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    equity_png = out_dir / f"{prefix}_equity_all3.png"
    fig.savefig(equity_png, dpi=140)
    plt.close(fig)

    # Entry plot.
    first_payload = strategy_payloads[0][1]
    start_day = str(first_payload["start"])[:10]
    end_day = str(first_payload["end"])[:10]
    symbol = str(first_payload["symbol"])
    price_df = _load_bars(symbol, "1m", start_day, end_day)[["ts", "close"]].copy()
    price_ts = price_df["ts"].to_numpy(dtype=np.int64)
    price_close = price_df["close"].to_numpy(dtype=float)
    price_dt = pd.to_datetime(price_ts, unit="ms", utc=True)

    fig2, axes = plt.subplots(len(strategy_payloads), 1, figsize=(16, 4.5 * len(strategy_payloads)), sharex=True)
    if len(strategy_payloads) == 1:
        axes = [axes]
    for ax, (name, payload) in zip(axes, strategy_payloads):
        ax.plot(
            price_dt,
            price_close,
            color="#2b5d8a",
            linewidth=0.8,
            alpha=0.9,
            label=f"{price_label_symbol} Close",
        )
        trades = payload.get("trades", [])
        entries = []
        sides = []
        for tr in trades:
            if "ts_entry" not in tr:
                continue
            entries.append(int(tr["ts_entry"]))
            side = str(tr.get("side", "")).lower()
            sides.append(1 if side == "long" else -1)
        if entries:
            ent = np.asarray(entries, dtype=np.int64)
            side_arr = np.asarray(sides, dtype=np.int8)
            idx = np.searchsorted(price_ts, ent)
            idx = np.clip(idx, 0, len(price_ts) - 1)
            y = price_close[idx]
            long_mask = side_arr > 0
            short_mask = side_arr < 0
            if np.any(long_mask):
                ax.scatter(
                    pd.to_datetime(ent[long_mask], unit="ms", utc=True),
                    y[long_mask],
                    marker="^",
                    s=7,
                    alpha=0.6,
                    color="#08a045",
                    label="Entry Long",
                )
            if np.any(short_mask):
                ax.scatter(
                    pd.to_datetime(ent[short_mask], unit="ms", utc=True),
                    y[short_mask],
                    marker="v",
                    s=7,
                    alpha=0.6,
                    color="#d7263d",
                    label="Entry Short",
                )
        ax.set_title(name)
        ax.set_ylabel("Price")
        ax.grid(True, alpha=0.22)
        ax.legend(loc="upper left", fontsize=8)
    axes[-1].set_xlabel("UTC Time")
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig2.autofmt_xdate()
    fig2.tight_layout()
    entries_png = out_dir / f"{prefix}_entries_all3.png"
    fig2.savefig(entries_png, dpi=140)
    plt.close(fig2)

    return {
        "equity_plot": str(equity_png),
        "entries_plot": str(entries_png),
    }
