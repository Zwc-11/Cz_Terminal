from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from statistics import median
from sqlite3 import Row

from bmxbt.trading_memory.models import (
    DailyJournalEntry,
    DailyJournalPatch,
    DailyTradeMetrics,
    EquityCurvePoint,
    ExchangeEventIn,
    JournalEntry,
    JournalEntryPatch,
    PlaybookInsight,
    ReviewSnapshot,
    ReviewSnapshotCreate,
    SetupExpectancyMetric,
    TagMetric,
    TradeAttachment,
    TradeAttachmentCreate,
    TradeDetail,
    TradeLifecycle,
    TradeLifecycleUpsert,
    TradeListItem,
    TradingDayDetail,
    TradingDayListItem,
    TradingMemoryAnalytics,
    TradingMemorySummary,
    HeatmapCell,
)
from bmxbt.trading_memory.storage import TradingMemoryStore


def _isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _parse_dt(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise TypeError(f"Unsupported datetime value: {value!r}")


def _decode_tags(raw_value: object) -> list[str]:
    if raw_value in (None, ""):
        return []
    if isinstance(raw_value, str):
        try:
            decoded = json.loads(raw_value)
        except json.JSONDecodeError:
            return []
        if isinstance(decoded, list):
            return [str(item) for item in decoded if str(item).strip()]
    return []


def _encode_tags(values: list[str]) -> str:
    return json.dumps([str(item) for item in values if str(item).strip()], sort_keys=True)


def _journal_from_row(row: Row) -> JournalEntry | None:
    journal_fields = (
        "setup_tag",
        "thesis",
        "invalidation",
        "stop_price",
        "target_price",
        "confidence",
        "emotion",
        "followed_plan",
        "session_tag",
        "notes",
        "screenshot_path",
    )
    if all(row[field] is None for field in journal_fields) and not _decode_tags(
        row["mistake_tags_json"]
    ):
        return None
    return JournalEntry(
        trade_id=row["trade_id"],
        setup_tag=row["setup_tag"],
        thesis=row["thesis"],
        invalidation=row["invalidation"],
        stop_price=row["stop_price"],
        target_price=row["target_price"],
        confidence=row["confidence"],
        emotion=row["emotion"],
        followed_plan=None
        if row["followed_plan"] is None
        else bool(row["followed_plan"]),
        session_tag=row["session_tag"],
        mistake_tags=_decode_tags(row["mistake_tags_json"]),
        notes=row["notes"],
        screenshot_path=row["screenshot_path"],
        created_at=_parse_dt(row["journal_created_at"]),
        updated_at=_parse_dt(row["journal_updated_at"]),
    )


def _day_journal_from_row(row: Row) -> DailyJournalEntry | None:
    if row["session_date"] is None:
        return None
    if all(
        row[field] is None
        for field in (
            "market_regime",
            "pre_market_plan",
            "post_market_reflection",
            "lessons_learned",
            "day_created_at",
            "day_updated_at",
        )
    ) and not _decode_tags(row["session_tags_json"]):
        return None
    return DailyJournalEntry(
        session_date=row["session_date"],
        market_regime=row["market_regime"],
        session_tags=_decode_tags(row["session_tags_json"]),
        pre_market_plan=row["pre_market_plan"],
        post_market_reflection=row["post_market_reflection"],
        lessons_learned=row["lessons_learned"],
        created_at=_parse_dt(row["day_created_at"]),
        updated_at=_parse_dt(row["day_updated_at"]),
    )


def _trade_from_row(row: Row) -> TradeLifecycle:
    return TradeLifecycle(
        trade_id=row["trade_id"],
        exchange=row["exchange"],
        account_label=row["account_label"],
        symbol=row["symbol"],
        side=row["side"],
        status=row["status"],
        opened_at=_parse_dt(row["opened_at"]),
        closed_at=_parse_dt(row["closed_at"]) if row["closed_at"] else None,
        entry_price=row["entry_price"],
        exit_price=row["exit_price"],
        qty=row["qty"],
        realized_pnl=row["realized_pnl"],
        fees=row["fees"],
        scale_in_count=row["scale_in_count"],
        scale_out_count=row["scale_out_count"],
        holding_seconds=row["holding_seconds"],
        source_event_count=row["source_event_count"],
        last_event_id=row["last_event_id"],
        created_at=_parse_dt(row["created_at"]),
        updated_at=_parse_dt(row["updated_at"]),
    )


def _attachment_from_row(row: Row) -> TradeAttachment:
    return TradeAttachment(
        attachment_id=row["attachment_id"],
        trade_id=row["trade_id"],
        kind=row["kind"],
        label=row["label"],
        timeframe=row["timeframe"],
        uri=row["uri"],
        note=row["note"],
        created_at=_parse_dt(row["created_at"]),
    )


class ExchangeEventRepository:
    def __init__(self, store: TradingMemoryStore) -> None:
        self.store = store

    def upsert_events(self, events: list[ExchangeEventIn]) -> int:
        if not events:
            return 0
        with self.store.connection() as conn:
            conn.executemany(
                """
                INSERT INTO raw_exchange_events (
                    event_id,
                    exchange,
                    account_label,
                    symbol,
                    event_type,
                    side,
                    order_id,
                    position_id,
                    client_order_id,
                    status,
                    price,
                    qty,
                    fee,
                    realized_pnl,
                    leverage,
                    event_ts,
                    payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    status = excluded.status,
                    price = excluded.price,
                    qty = excluded.qty,
                    fee = excluded.fee,
                    realized_pnl = excluded.realized_pnl,
                    leverage = excluded.leverage,
                    payload_json = excluded.payload_json
                """,
                [
                    (
                        event.event_id,
                        event.exchange,
                        event.account_label,
                        event.symbol,
                        event.event_type,
                        event.side,
                        event.order_id,
                        event.position_id,
                        event.client_order_id,
                        event.status,
                        event.price,
                        event.qty,
                        event.fee,
                        event.realized_pnl,
                        event.leverage,
                        _isoformat(event.event_ts),
                        json.dumps(event.payload, sort_keys=True),
                    )
                    for event in events
                ],
            )
            return len(events)


class TradingMemoryRepository:
    def __init__(self, store: TradingMemoryStore) -> None:
        self.store = store

    def upsert_trade(self, trade: TradeLifecycleUpsert) -> None:
        with self.store.connection() as conn:
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO trade_lifecycles (
                    trade_id,
                    exchange,
                    account_label,
                    symbol,
                    side,
                    status,
                    opened_at,
                    closed_at,
                    entry_price,
                    exit_price,
                    qty,
                    realized_pnl,
                    fees,
                    scale_in_count,
                    scale_out_count,
                    holding_seconds,
                    source_event_count,
                    last_event_id,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_id) DO UPDATE SET
                    exchange = excluded.exchange,
                    account_label = excluded.account_label,
                    symbol = excluded.symbol,
                    side = excluded.side,
                    status = excluded.status,
                    opened_at = excluded.opened_at,
                    closed_at = excluded.closed_at,
                    entry_price = excluded.entry_price,
                    exit_price = excluded.exit_price,
                    qty = excluded.qty,
                    realized_pnl = excluded.realized_pnl,
                    fees = excluded.fees,
                    scale_in_count = excluded.scale_in_count,
                    scale_out_count = excluded.scale_out_count,
                    holding_seconds = excluded.holding_seconds,
                    source_event_count = excluded.source_event_count,
                    last_event_id = excluded.last_event_id,
                    updated_at = excluded.updated_at
                """,
                (
                    trade.trade_id,
                    trade.exchange,
                    trade.account_label,
                    trade.symbol,
                    trade.side,
                    trade.status,
                    _isoformat(trade.opened_at),
                    _isoformat(trade.closed_at),
                    trade.entry_price,
                    trade.exit_price,
                    trade.qty,
                    trade.realized_pnl,
                    trade.fees,
                    trade.scale_in_count,
                    trade.scale_out_count,
                    trade.holding_seconds,
                    trade.source_event_count,
                    trade.last_event_id,
                    now,
                    now,
                ),
            )

    def upsert_journal(self, trade_id: str, patch: JournalEntryPatch) -> None:
        with self.store.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM trade_lifecycles WHERE trade_id = ?",
                (trade_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(trade_id)
            existing_row = conn.execute(
                """
                SELECT
                    setup_tag,
                    thesis,
                    invalidation,
                    stop_price,
                    target_price,
                    confidence,
                    emotion,
                    followed_plan,
                    session_tag,
                    mistake_tags_json,
                    notes,
                    screenshot_path
                FROM journal_entries
                WHERE trade_id = ?
                """,
                (trade_id,),
            ).fetchone()
            existing = dict(existing_row) if existing_row is not None else {}
            fields_set = patch.model_fields_set
            mistake_tags = (
                patch.mistake_tags
                if "mistake_tags" in fields_set
                else _decode_tags(existing.get("mistake_tags_json"))
            )
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO journal_entries (
                    trade_id,
                    setup_tag,
                    thesis,
                    invalidation,
                    stop_price,
                    target_price,
                    confidence,
                    emotion,
                    followed_plan,
                    session_tag,
                    mistake_tags_json,
                    notes,
                    screenshot_path,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_id) DO UPDATE SET
                    setup_tag = excluded.setup_tag,
                    thesis = excluded.thesis,
                    invalidation = excluded.invalidation,
                    stop_price = excluded.stop_price,
                    target_price = excluded.target_price,
                    confidence = excluded.confidence,
                    emotion = excluded.emotion,
                    followed_plan = excluded.followed_plan,
                    session_tag = excluded.session_tag,
                    mistake_tags_json = excluded.mistake_tags_json,
                    notes = excluded.notes,
                    screenshot_path = excluded.screenshot_path,
                    updated_at = excluded.updated_at
                """,
                (
                    trade_id,
                    patch.setup_tag if "setup_tag" in fields_set else existing.get("setup_tag"),
                    patch.thesis if "thesis" in fields_set else existing.get("thesis"),
                    patch.invalidation
                    if "invalidation" in fields_set
                    else existing.get("invalidation"),
                    patch.stop_price if "stop_price" in fields_set else existing.get("stop_price"),
                    patch.target_price if "target_price" in fields_set else existing.get("target_price"),
                    patch.confidence if "confidence" in fields_set else existing.get("confidence"),
                    patch.emotion if "emotion" in fields_set else existing.get("emotion"),
                    None
                    if (
                        "followed_plan" in fields_set and patch.followed_plan is None
                    )
                    else (
                        int(patch.followed_plan)
                        if "followed_plan" in fields_set
                        else existing.get("followed_plan")
                    ),
                    patch.session_tag
                    if "session_tag" in fields_set
                    else existing.get("session_tag"),
                    json.dumps(mistake_tags, sort_keys=True),
                    patch.notes if "notes" in fields_set else existing.get("notes"),
                    patch.screenshot_path
                    if "screenshot_path" in fields_set
                    else existing.get("screenshot_path"),
                    now,
                    now,
                ),
            )

    def add_review(self, trade_id: str, review: ReviewSnapshotCreate) -> None:
        with self.store.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM trade_lifecycles WHERE trade_id = ?",
                (trade_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(trade_id)
            conn.execute(
                """
                INSERT INTO review_snapshots (
                    review_id,
                    trade_id,
                    model_name,
                    summary,
                    evidence_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(review_id) DO UPDATE SET
                    model_name = excluded.model_name,
                    summary = excluded.summary,
                    evidence_json = excluded.evidence_json,
                    created_at = excluded.created_at
                """,
                (
                    review.review_id,
                    trade_id,
                    review.model_name,
                    review.summary,
                    json.dumps([item.model_dump(mode="json") for item in review.evidence]),
                    _isoformat(review.created_at),
                ),
            )

    def add_attachment(self, trade_id: str, attachment: TradeAttachmentCreate) -> None:
        with self.store.connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM trade_lifecycles WHERE trade_id = ?",
                (trade_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(trade_id)
            conn.execute(
                """
                INSERT INTO trade_attachments (
                    attachment_id,
                    trade_id,
                    kind,
                    label,
                    timeframe,
                    uri,
                    note,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(attachment_id) DO UPDATE SET
                    kind = excluded.kind,
                    label = excluded.label,
                    timeframe = excluded.timeframe,
                    uri = excluded.uri,
                    note = excluded.note,
                    created_at = excluded.created_at
                """,
                (
                    attachment.attachment_id,
                    trade_id,
                    attachment.kind,
                    attachment.label,
                    attachment.timeframe,
                    attachment.uri,
                    attachment.note,
                    _isoformat(attachment.created_at),
                ),
            )

    def upsert_day_journal(self, session_date: str, patch: DailyJournalPatch) -> None:
        with self.store.connection() as conn:
            existing_row = conn.execute(
                """
                SELECT
                    market_regime,
                    session_tags_json,
                    pre_market_plan,
                    post_market_reflection,
                    lessons_learned
                FROM daily_session_notes
                WHERE session_date = ?
                """,
                (session_date,),
            ).fetchone()
            existing = dict(existing_row) if existing_row is not None else {}
            fields_set = patch.model_fields_set
            session_tags = (
                patch.session_tags
                if "session_tags" in fields_set
                else _decode_tags(existing.get("session_tags_json"))
            )
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO daily_session_notes (
                    session_date,
                    market_regime,
                    session_tags_json,
                    pre_market_plan,
                    post_market_reflection,
                    lessons_learned,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_date) DO UPDATE SET
                    market_regime = excluded.market_regime,
                    session_tags_json = excluded.session_tags_json,
                    pre_market_plan = excluded.pre_market_plan,
                    post_market_reflection = excluded.post_market_reflection,
                    lessons_learned = excluded.lessons_learned,
                    updated_at = excluded.updated_at
                """,
                (
                    session_date,
                    patch.market_regime
                    if "market_regime" in fields_set
                    else existing.get("market_regime"),
                    _encode_tags(session_tags),
                    patch.pre_market_plan
                    if "pre_market_plan" in fields_set
                    else existing.get("pre_market_plan"),
                    patch.post_market_reflection
                    if "post_market_reflection" in fields_set
                    else existing.get("post_market_reflection"),
                    patch.lessons_learned
                    if "lessons_learned" in fields_set
                    else existing.get("lessons_learned"),
                    now,
                    now,
                ),
            )

    def list_trades(
        self, limit: int | None = 100, status: str | None = None
    ) -> list[TradeListItem]:
        query = """
            SELECT *
            FROM trade_memory_view
        """
        params: list[object] = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY opened_at DESC"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        with self.store.connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [
            TradeListItem(
                trade=_trade_from_row(row),
                journal=_journal_from_row(row),
                review_count=int(row["review_count"] or 0),
            )
            for row in rows
        ]

    def get_trade(self, trade_id: str) -> TradeDetail | None:
        with self.store.connection() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM trade_memory_view
                WHERE trade_id = ?
                """,
                (trade_id,),
            ).fetchone()
            if row is None:
                return None
            review_rows = conn.execute(
                """
                SELECT review_id, trade_id, model_name, summary, evidence_json, created_at
                FROM review_snapshots
                WHERE trade_id = ?
                ORDER BY created_at DESC
                """,
                (trade_id,),
            ).fetchall()
            attachment_rows = conn.execute(
                """
                SELECT attachment_id, trade_id, kind, label, timeframe, uri, note, created_at
                FROM trade_attachments
                WHERE trade_id = ?
                ORDER BY created_at DESC
                """,
                (trade_id,),
            ).fetchall()
        reviews = [
            ReviewSnapshot(
                review_id=review_row["review_id"],
                trade_id=review_row["trade_id"],
                model_name=review_row["model_name"],
                summary=review_row["summary"],
                evidence=[
                    review_evidence
                    for review_evidence in json.loads(review_row["evidence_json"] or "[]")
                ],
                created_at=_parse_dt(review_row["created_at"]),
            )
            for review_row in review_rows
        ]
        return TradeDetail(
            trade=_trade_from_row(row),
            journal=_journal_from_row(row),
            reviews=reviews,
            attachments=[_attachment_from_row(attachment_row) for attachment_row in attachment_rows],
        )

    def get_day_journal(self, session_date: str) -> DailyJournalEntry | None:
        with self.store.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    session_date,
                    market_regime,
                    session_tags_json,
                    pre_market_plan,
                    post_market_reflection,
                    lessons_learned,
                    created_at AS day_created_at,
                    updated_at AS day_updated_at
                FROM daily_session_notes
                WHERE session_date = ?
                """,
                (session_date,),
            ).fetchone()
        if row is None:
            return None
        return _day_journal_from_row(row)

    def list_day_journals(self) -> dict[str, DailyJournalEntry]:
        with self.store.connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    session_date,
                    market_regime,
                    session_tags_json,
                    pre_market_plan,
                    post_market_reflection,
                    lessons_learned,
                    created_at AS day_created_at,
                    updated_at AS day_updated_at
                FROM daily_session_notes
                ORDER BY session_date DESC
                """
            ).fetchall()
        out: dict[str, DailyJournalEntry] = {}
        for row in rows:
            entry = _day_journal_from_row(row)
            if entry is not None:
                out[entry.session_date] = entry
        return out

    def build_summary(self) -> TradingMemorySummary:
        with self.store.connection() as conn:
            aggregate_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS trade_count,
                    SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed_trade_count,
                    SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_trade_count,
                    COALESCE(SUM(realized_pnl), 0) AS net_realized_pnl,
                    COALESCE(SUM(fees), 0) AS gross_fees,
                    COALESCE(AVG(CASE WHEN status = 'closed' THEN realized_pnl END), 0) AS avg_realized_pnl,
                    COALESCE(
                        AVG(
                            CASE
                                WHEN status = 'closed' THEN CASE WHEN realized_pnl > 0 THEN 1.0 ELSE 0.0 END
                                ELSE NULL
                            END
                        ),
                        0
                    ) AS win_rate
                FROM trade_lifecycles
                """
            ).fetchone()
            setup_rows = conn.execute(
                """
                SELECT setup_tag, trade_count, net_realized_pnl
                FROM setup_performance_view
                ORDER BY trade_count DESC, net_realized_pnl DESC, setup_tag ASC
                LIMIT 5
                """
            ).fetchall()
            journal_rows = conn.execute(
                """
                SELECT followed_plan, mistake_tags_json
                FROM journal_entries
                """
            ).fetchall()

        followed_values = [
            bool(row["followed_plan"])
            for row in journal_rows
            if row["followed_plan"] is not None
        ]
        followed_plan_rate = (
            sum(1 for value in followed_values if value) / len(followed_values)
            if followed_values
            else None
        )

        mistake_counter: Counter[str] = Counter()
        for row in journal_rows:
            mistake_counter.update(_decode_tags(row["mistake_tags_json"]))

        top_mistake_tags = [
            TagMetric(tag=tag, trade_count=count, net_realized_pnl=0.0)
            for tag, count in mistake_counter.most_common(5)
        ]

        top_setup_tags = [
            TagMetric(
                tag=row["setup_tag"],
                trade_count=row["trade_count"],
                net_realized_pnl=row["net_realized_pnl"],
            )
            for row in setup_rows
        ]

        return TradingMemorySummary(
            trade_count=int(aggregate_row["trade_count"] or 0),
            closed_trade_count=int(aggregate_row["closed_trade_count"] or 0),
            open_trade_count=int(aggregate_row["open_trade_count"] or 0),
            net_realized_pnl=float(aggregate_row["net_realized_pnl"] or 0.0),
            gross_fees=float(aggregate_row["gross_fees"] or 0.0),
            win_rate=float(aggregate_row["win_rate"] or 0.0),
            avg_realized_pnl=float(aggregate_row["avg_realized_pnl"] or 0.0),
            followed_plan_rate=followed_plan_rate,
            top_setup_tags=top_setup_tags,
            top_mistake_tags=top_mistake_tags,
        )
