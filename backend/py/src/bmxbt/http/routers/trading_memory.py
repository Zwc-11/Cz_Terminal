from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from bmxbt.exchanges.deepcoin import DeepcoinAPIError, DeepcoinConfigError
from bmxbt.trading_memory.models import (
    DailyJournalPatch,
    JournalEntryPatch,
    TradeAttachmentCreate,
    TradeSnapshotBackfillRequest,
    TradeLifecycleUpsert,
    TradeSnapshotRequest,
)
from bmxbt.trading_memory.service import TradingMemoryService


router = APIRouter(tags=["trading-memory"])

API_VERSION = "v1"


def _envelope(data: Any, warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "version": API_VERSION,
        "data": data,
        "warnings": warnings or [],
    }


def _service() -> TradingMemoryService:
    return TradingMemoryService()


@router.get("/trading-memory/summary")
def trading_memory_summary() -> dict[str, Any]:
    summary = _service().build_summary()
    return _envelope(summary.model_dump(mode="json"))


@router.get("/trading-memory/analytics")
def trading_memory_analytics() -> dict[str, Any]:
    analytics = _service().build_analytics()
    return _envelope(analytics.model_dump(mode="json"))


@router.post("/trading-memory/sync/deepcoin")
def sync_trading_memory_deepcoin(
    limit: int = Query(default=100, ge=20, le=100),
    inst_id: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        report = _service().sync_from_deepcoin(limit=limit, inst_id=inst_id)
    except DeepcoinConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DeepcoinAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _envelope(report.model_dump(mode="json"))


@router.get("/trading-memory/days")
def list_trading_memory_days(
    limit: int = Query(default=60, ge=1, le=365),
) -> dict[str, Any]:
    rows = _service().list_days(limit=limit)
    return _envelope({"rows": [row.model_dump(mode="json") for row in rows], "count": len(rows)})


@router.get("/trading-memory/days/{session_date}")
def get_trading_memory_day(session_date: str) -> dict[str, Any]:
    detail = _service().get_day(session_date)
    if detail is None:
        raise HTTPException(status_code=404, detail="Day not found")
    return _envelope(detail.model_dump(mode="json"))


@router.put("/trading-memory/days/{session_date}")
def upsert_trading_memory_day(session_date: str, payload: DailyJournalPatch) -> dict[str, Any]:
    detail = _service().upsert_day_journal(session_date, payload)
    return _envelope(detail.model_dump(mode="json"))


@router.get("/trading-memory/trades")
def list_trading_memory_trades(
    limit: int = Query(default=100, ge=1, le=500),
    status: str | None = Query(default=None, pattern="^(open|closed)$"),
) -> dict[str, Any]:
    rows = _service().list_trades(limit=limit, status=status)
    return _envelope(
        {
            "rows": [row.model_dump(mode="json") for row in rows],
            "count": len(rows),
        }
    )


@router.get("/trading-memory/trades/{trade_id}")
def get_trading_memory_trade(trade_id: str) -> dict[str, Any]:
    detail = _service().get_trade(trade_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Trade not found")
    return _envelope(detail.model_dump(mode="json"))


@router.post("/trading-memory/trades")
def upsert_trading_memory_trade(payload: TradeLifecycleUpsert) -> dict[str, Any]:
    detail = _service().upsert_trade(payload)
    return _envelope(detail.model_dump(mode="json"))


@router.put("/trading-memory/trades/{trade_id}/journal")
def upsert_trading_memory_journal(trade_id: str, payload: JournalEntryPatch) -> dict[str, Any]:
    try:
        detail = _service().upsert_journal(trade_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trade not found") from exc
    return _envelope(detail.model_dump(mode="json"))


@router.post("/trading-memory/trades/{trade_id}/attachments")
def add_trading_memory_attachment(
    trade_id: str, payload: TradeAttachmentCreate
) -> dict[str, Any]:
    try:
        detail = _service().add_attachment(trade_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trade not found") from exc
    return _envelope(detail.model_dump(mode="json"))


@router.post("/trading-memory/trades/{trade_id}/review/auto")
def auto_review_trading_memory_trade(trade_id: str) -> dict[str, Any]:
    try:
        detail = _service().auto_review_trade(trade_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trade not found") from exc
    return _envelope(detail.model_dump(mode="json"))


@router.post("/trading-memory/trades/{trade_id}/snapshot")
def generate_trading_memory_snapshot(
    trade_id: str,
    payload: TradeSnapshotRequest,
) -> dict[str, Any]:
    try:
        detail = _service().generate_trade_snapshot(trade_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Trade not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _envelope(detail.model_dump(mode="json"))


@router.post("/trading-memory/snapshots/backfill")
def backfill_trading_memory_snapshots(
    payload: TradeSnapshotBackfillRequest,
) -> dict[str, Any]:
    report = _service().backfill_trade_snapshots(payload)
    return _envelope(report.model_dump(mode="json"), warnings=report.warnings)
