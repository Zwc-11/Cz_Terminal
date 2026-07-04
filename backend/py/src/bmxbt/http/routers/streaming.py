from __future__ import annotations

from fastapi import APIRouter, HTTPException

router = APIRouter()

# The standalone streaming engine was removed (AUDIT.md Phase 3/Phase 18): it loaded
# every trade into a heapq, never fed the order book, and reported a sqrt(252) Sharpe
# on a 24/7 market. The unified replay engine is the single execution path now.
_GONE_DETAIL = (
    "The standalone streaming backtest engine has been removed. Use the unified "
    "replay engine at /api/runs/replay instead (see docs/market-replay.md)."
)


@router.post("/runs/streaming")
def create_streaming_run() -> None:
    raise HTTPException(status_code=410, detail=_GONE_DETAIL)


@router.get("/runs/streaming/{run_id}/equity")
def streaming_run_equity(run_id: str) -> None:
    raise HTTPException(status_code=410, detail=_GONE_DETAIL)


@router.get("/runs/streaming/{run_id}/trades")
def streaming_run_trades(run_id: str) -> None:
    raise HTTPException(status_code=410, detail=_GONE_DETAIL)
