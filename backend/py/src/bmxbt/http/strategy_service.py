from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import HTTPException

from bmxbt.artifacts import compute_run_id, data_manifest_from_bars
from bmxbt.backtest.metrics import annualized_sharpe_from_returns, daily_returns_of
from bmxbt.api_helpers import load_market_bars
from bmxbt.backtest.strategies import compute_strategy_metrics, run_ma_crossover
from bmxbt.config import load_settings

from .backtest_utils import build_blotter_from_trades, build_positions_from_trades
from .contracts import EquityPoint, SignalRow, StrategyRunData, StrategyRunRequest, TradeRow
from .runtime import RUNS, get_registry


def execute_strategy_run(request: StrategyRunRequest) -> StrategyRunData:
    start_time = time.time()
    settings = load_settings()
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.symbol,
        request.tf,
        request.start,
        request.end,
    )
    if bars_df.is_empty():
        raise HTTPException(
            status_code=404,
            detail=(
                f"No bars found for {request.symbol} from {request.start} to {request.end}. "
                "Please ingest data first."
            ),
        )

    if "ts" in bars_df.columns:
        bars_df = bars_df.rename({"ts": "bar_ts"})

    if request.strategy_name != "ma_crossover":
        raise HTTPException(status_code=400, detail=f"Unknown strategy: {request.strategy_name}")

    strategy_df = bars_df.rename({"bar_ts": "ts"}) if "bar_ts" in bars_df.columns else bars_df
    result = run_ma_crossover(
        strategy_df,
        fast_period=request.fast_period,
        slow_period=request.slow_period,
        use_ema=request.use_ema,
        allow_short=request.allow_short,
        qty=1.0,
    )

    metrics = compute_strategy_metrics(result.trades, request.fees_bps)
    equity_rows = []
    equity = 100_000.0
    trade_idx = 0
    ts_col = "bar_ts" if "bar_ts" in bars_df.columns else "ts"
    # An open trade counts at every bar's close; otherwise drawdowns inside a trade stay hidden.
    for row in bars_df.sort(ts_col).iter_rows(named=True):
        ts = int(row[ts_col])
        while trade_idx < len(result.trades) and result.trades[trade_idx]["exit_ts"] <= ts:
            trade = result.trades[trade_idx]
            equity += trade["pnl"] - trade["fees"]
            trade_idx += 1
        open_pnl = 0.0
        if trade_idx < len(result.trades) and result.trades[trade_idx]["entry_ts"] <= ts:
            trade = result.trades[trade_idx]
            side = -1.0 if trade["side"] == "short" else 1.0
            open_pnl = side * trade["qty"] * (float(row["close"]) - trade["entry"])
        elif trade_idx >= len(result.trades) and result.position and result.entry_ts <= ts:
            open_pnl = result.position * (float(row["close"]) - result.entry_price)
        equity_rows.append({"ts": ts, "equity": equity + open_pnl})
    if equity_rows:
        equity = equity_rows[-1]["equity"]

    peak = 100_000.0
    for row in equity_rows:
        peak = max(peak, row["equity"])
        row["drawdown_pct"] = (peak - row["equity"]) / peak * 100 if peak > 0 else 0.0
        row["drawdown"] = -(row.get("drawdown_pct", 0.0) / 100.0)

    max_drawdown = max((row["drawdown_pct"] for row in equity_rows), default=0.0)
    sharpe = 0.0
    if len(equity_rows) > 1:
        # sqrt(365) belongs to daily returns; it used to be applied to returns per bar.
        returns = daily_returns_of(
            [row["ts"] for row in equity_rows], [row["equity"] for row in equity_rows]
        )
        sharpe = annualized_sharpe_from_returns(returns)

    metrics["sharpe"] = round(sharpe, 2)
    metrics["max_drawdown"] = round(max_drawdown, 2)
    metrics["total_return"] = round((equity - 100_000.0) / 100_000.0 * 100, 2)

    runtime_ms = int((time.time() - start_time) * 1000)
    positions = build_positions_from_trades(bars_df, result.trades)
    blotter = build_blotter_from_trades(result.trades)
    signals = [signal.to_dict() for signal in result.signals]

    params = {
        "strategy_name": request.strategy_name,
        "fast_period": request.fast_period,
        "slow_period": request.slow_period,
        "use_ema": request.use_ema,
        "allow_short": request.allow_short,
        "fees_bps": request.fees_bps,
        "slippage_bps": request.slippage_bps,
        "qty": 1.0,
    }
    manifest = data_manifest_from_bars(
        bars_df, symbol=request.symbol, tf=request.tf, start=request.start, end=request.end
    )
    run_id = compute_run_id("strategy", params, manifest)
    created_at = datetime.now(tz=timezone.utc).isoformat()
    RUNS[run_id] = {
        "type": "strategy",
        "strategy": request.strategy_name,
        "signals": signals,
        "trades": result.trades,
        "equity": equity_rows,
        "positions": positions,
        "metrics": metrics,
        "blotter": blotter,
        "created_at": created_at,
    }
    get_registry().save(
        run_id,
        kind="strategy",
        params=params,
        data_manifest=manifest,
        metrics=metrics,
        equity=equity_rows,
        trades=result.trades,
        positions=positions,
        blotter=blotter,
        signals=signals,
        strategy=request.strategy_name,
        created_at=created_at,
    )

    return StrategyRunData(
        run_id=run_id,
        signals=[SignalRow(**signal.to_dict()) for signal in result.signals],
        trades=[TradeRow(**trade) for trade in result.trades],
        equity=[EquityPoint(**row) for row in equity_rows],
        metrics=metrics,
        debug={
            "bars_loaded": bars_df.height,
            "runtime_ms": runtime_ms,
            "strategy": request.strategy_name,
            "params": {
                "fast_period": request.fast_period,
                "slow_period": request.slow_period,
                "use_ema": request.use_ema,
            },
        },
    )
