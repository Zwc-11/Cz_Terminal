from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

from ..contracts import (
    ApiResponse,
    EquityData,
    EquityPoint,
    StreamingRunData,
    StreamingRunRequest,
    TradeRow,
    TradesData,
)
from ..runtime import RUNS


router = APIRouter()


@router.post("/runs/streaming", response_model=ApiResponse[StreamingRunData])
def create_streaming_run(request: StreamingRunRequest) -> ApiResponse[StreamingRunData]:
    from bmxbt.backtest.streaming_engine import SimpleMomentumStrategy, run_streaming_backtest

    if request.strategy_type != "momentum":
        raise HTTPException(status_code=400, detail=f"Unknown strategy type: {request.strategy_type}")

    strategy = SimpleMomentumStrategy(lookback=request.lookback, threshold=request.threshold)
    try:
        results = run_streaming_backtest(
            symbol=request.symbol,
            start=request.start,
            end=request.end,
            strategy=strategy,
            bar_interval=request.bar_interval,
            initial_capital=request.initial_capital,
            fees_bps=request.fees_bps,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Streaming backtest failed: {exc}")

    run_id = f"STREAM-{uuid.uuid4().hex[:8]}"
    RUNS[run_id] = {
        "type": "streaming",
        "equity": results.get("equity_history", []),
        "trades": results.get("trade_history", []),
        "metrics": {
            "initial_capital": results.get("initial_capital", 0),
            "final_equity": results.get("final_equity", 0),
            "total_pnl": results.get("total_pnl", 0),
            "total_return": results.get("total_return_pct", 0),
            "max_drawdown": results.get("max_drawdown_pct", 0),
            "sharpe": results.get("sharpe_ratio", 0),
            "trade_count": results.get("trade_count", 0),
            "events_processed": results.get("events_processed", 0),
        },
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
    }
    payload = StreamingRunData(
        run_id=run_id,
        mode="streaming",
        events_processed=int(results.get("events_processed", 0)),
        trades_processed=int(results.get("trades_processed", 0)),
        metrics=RUNS[run_id]["metrics"],
    )
    return ApiResponse(data=payload)


@router.get("/runs/streaming/{run_id}/equity", response_model=ApiResponse[EquityData])
def streaming_run_equity(run_id: str) -> ApiResponse[EquityData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = EquityData(rows=[EquityPoint(**row) for row in run.get("equity", [])])
    return ApiResponse(data=payload)


@router.get("/runs/streaming/{run_id}/trades", response_model=ApiResponse[TradesData])
def streaming_run_trades(run_id: str) -> ApiResponse[TradesData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = TradesData(rows=[TradeRow(**row) for row in run.get("trades", [])])
    return ApiResponse(data=payload)
