from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..contracts import ApiResponse, SignalRow, SignalsData, StrategyRunData, StrategyRunRequest
from ..runtime import get_run
from ..strategy_service import execute_strategy_run


router = APIRouter()


@router.post("/runs/strategy", response_model=ApiResponse[StrategyRunData])
def run_strategy(request: StrategyRunRequest) -> ApiResponse[StrategyRunData]:
    return ApiResponse(data=execute_strategy_run(request))


@router.get("/runs/{run_id}/signals", response_model=ApiResponse[SignalsData])
def run_signals(run_id: str) -> ApiResponse[SignalsData]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = SignalsData(signals=[SignalRow(**row) for row in run.get("signals", [])])
    return ApiResponse(data=payload)
