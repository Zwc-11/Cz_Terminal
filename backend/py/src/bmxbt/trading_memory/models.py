from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


TradeStatus = Literal["open", "closed"]
TradeSide = Literal["long", "short"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ExchangeEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    exchange: str
    account_label: str = "default"
    symbol: str
    event_type: str
    side: str | None = None
    order_id: str | None = None
    position_id: str | None = None
    client_order_id: str | None = None
    status: str | None = None
    price: float | None = None
    qty: float = Field(default=0.0, ge=0.0)
    fee: float = 0.0
    realized_pnl: float = 0.0
    leverage: float | None = Field(default=None, ge=0.0)
    event_ts: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class JournalEntryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    setup_tag: str | None = None
    thesis: str | None = None
    invalidation: str | None = None
    stop_price: float | None = Field(default=None, ge=0.0)
    target_price: float | None = Field(default=None, ge=0.0)
    confidence: int | None = Field(default=None, ge=1, le=5)
    emotion: str | None = None
    followed_plan: bool | None = None
    session_tag: str | None = None
    mistake_tags: list[str] = Field(default_factory=list)
    notes: str | None = None
    screenshot_path: str | None = None


class JournalEntry(JournalEntryPatch):
    trade_id: str
    created_at: datetime
    updated_at: datetime


class ReviewEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: str | float | int | bool | None
    detail: str | None = None


class ReviewSnapshotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(default_factory=lambda: uuid4().hex)
    model_name: str
    summary: str
    evidence: list[ReviewEvidence] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class ReviewSnapshot(ReviewSnapshotCreate):
    trade_id: str


class TradeAttachmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attachment_id: str = Field(default_factory=lambda: uuid4().hex)
    kind: Literal["chart", "note", "link", "snapshot"] = "chart"
    label: str | None = None
    timeframe: str | None = None
    uri: str | None = None
    note: str | None = None
    created_at: datetime = Field(default_factory=utc_now)


class TradeAttachment(TradeAttachmentCreate):
    trade_id: str


class TradeLifecycleUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_id: str
    exchange: str
    account_label: str = "default"
    symbol: str
    side: TradeSide
    status: TradeStatus = "closed"
    opened_at: datetime
    closed_at: datetime | None = None
    entry_price: float | None = Field(default=None, ge=0.0)
    exit_price: float | None = Field(default=None, ge=0.0)
    qty: float = Field(ge=0.0)
    realized_pnl: float = 0.0
    fees: float = 0.0
    scale_in_count: int = Field(default=0, ge=0)
    scale_out_count: int = Field(default=0, ge=0)
    holding_seconds: float | None = Field(default=None, ge=0.0)
    source_event_count: int = Field(default=0, ge=0)
    last_event_id: str | None = None


class TradeLifecycle(TradeLifecycleUpsert):
    created_at: datetime
    updated_at: datetime


class TradeListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade: TradeLifecycle
    journal: JournalEntry | None = None
    review_count: int = 0


class TradeDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade: TradeLifecycle
    journal: JournalEntry | None = None
    reviews: list[ReviewSnapshot] = Field(default_factory=list)
    attachments: list[TradeAttachment] = Field(default_factory=list)


class DailyJournalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_regime: str | None = None
    session_tags: list[str] = Field(default_factory=list)
    pre_market_plan: str | None = None
    post_market_reflection: str | None = None
    lessons_learned: str | None = None


class DailyJournalEntry(DailyJournalPatch):
    session_date: str
    created_at: datetime
    updated_at: datetime


class DailyTradeMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str
    trade_count: int
    closed_trade_count: int
    open_trade_count: int
    win_rate: float
    net_realized_pnl: float
    gross_fees: float
    avg_realized_pnl: float
    max_drawdown: float
    total_volume: float
    gross_notional: float = 0.0
    best_trade_pnl: float | None = None
    worst_trade_pnl: float | None = None


class TradingDayListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str
    label: str
    metrics: DailyTradeMetrics
    journal: DailyJournalEntry | None = None


class SetupExpectancyMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    trade_count: int
    win_rate: float
    net_realized_pnl: float
    avg_realized_pnl: float


class HeatmapCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    trade_count: int
    win_rate: float
    net_realized_pnl: float


class EquityCurvePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str
    day_pnl: float
    cumulative_pnl: float


class PlaybookInsight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    detail: str
    evidence: list[str] = Field(default_factory=list)
    tone: Literal["positive", "warning", "neutral"] = "neutral"


class TradingMemoryAnalytics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime = Field(default_factory=utc_now)
    equity_curve: list[EquityCurvePoint] = Field(default_factory=list)
    setup_expectancy: list[SetupExpectancyMetric] = Field(default_factory=list)
    session_expectancy: list[SetupExpectancyMetric] = Field(default_factory=list)
    weekday_heatmap: list[HeatmapCell] = Field(default_factory=list)
    playbook_insights: list[PlaybookInsight] = Field(default_factory=list)


class TradingDayDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str
    label: str
    metrics: DailyTradeMetrics
    journal: DailyJournalEntry | None = None
    trades: list[TradeListItem] = Field(default_factory=list)
    top_setup_tags: list[TagMetric] = Field(default_factory=list)
    top_mistake_tags: list[TagMetric] = Field(default_factory=list)
    playbook_insights: list[PlaybookInsight] = Field(default_factory=list)


class TagMetric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag: str
    trade_count: int
    net_realized_pnl: float = 0.0


class TradingMemorySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generated_at: datetime = Field(default_factory=utc_now)
    trade_count: int
    closed_trade_count: int
    open_trade_count: int
    net_realized_pnl: float
    gross_fees: float
    win_rate: float
    avg_realized_pnl: float
    followed_plan_rate: float | None = None
    top_setup_tags: list[TagMetric] = Field(default_factory=list)
    top_mistake_tags: list[TagMetric] = Field(default_factory=list)


class TradingMemorySyncReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str
    account_label: str
    synced_at: datetime = Field(default_factory=utc_now)
    inst_id: str | None = None
    orders_scanned: int = 0
    fills_scanned: int = 0
    raw_event_count: int = 0
    upserted_trade_count: int = 0
    closed_trade_count: int = 0
    open_trade_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class TradeSnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "5m"
    limit: int = Field(default=180, ge=60, le=600)
    attach: bool = True
    force: bool = True


class TradeSnapshotBackfillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeframe: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "5m"
    trade_limit: int = Field(default=120, ge=1, le=1000)
    bar_limit: int = Field(default=180, ge=60, le=600)
    status: Literal["open", "closed", "all"] = "closed"
    only_missing: bool = True
    attach: bool = True
    force: bool = False


class TradeSnapshotBackfillReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeframe: str
    requested_count: int
    processed_count: int = 0
    generated_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    trade_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)


class TradeSnapshotData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_id: str
    timeframe: str
    source_symbol: str
    image_uri: str
    label: str
    note: str
    attachment_id: str | None = None
    generated_at: datetime = Field(default_factory=utc_now)
