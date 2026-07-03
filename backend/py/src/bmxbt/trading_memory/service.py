from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from bmxbt.config import load_settings
from bmxbt.exchanges.deepcoin import DeepcoinClient
from bmxbt.trading_memory.deepcoin_sync import DeepcoinExecutionSync
from bmxbt.trading_memory.models import (
    DailyJournalEntry,
    DailyJournalPatch,
    DailyTradeMetrics,
    EquityCurvePoint,
    ExchangeEventIn,
    HeatmapCell,
    JournalEntryPatch,
    PlaybookInsight,
    ReviewEvidence,
    ReviewSnapshotCreate,
    TradeSnapshotBackfillReport,
    TradeSnapshotBackfillRequest,
    TradeSnapshotRequest,
    SetupExpectancyMetric,
    TagMetric,
    TradeAttachmentCreate,
    TradeDetail,
    TradeLifecycleUpsert,
    TradeListItem,
    TradingDayDetail,
    TradingDayListItem,
    TradingMemoryAnalytics,
    TradingMemorySyncReport,
    TradingMemorySummary,
)
from bmxbt.trading_memory.repository import ExchangeEventRepository, TradingMemoryRepository
from bmxbt.trading_memory.snapshot_renderer import generate_trade_snapshot
from bmxbt.trading_memory.storage import TradingMemoryStore


def _trade_dt(item: TradeListItem) -> datetime:
    return item.trade.closed_at or item.trade.opened_at


def _session_date(item: TradeListItem) -> str:
    return _trade_dt(item).astimezone(timezone.utc).date().isoformat()


def _day_label(session_date: str) -> str:
    return datetime.fromisoformat(session_date).strftime("%a, %b %d")


def _safe_win_rate(items: list[TradeListItem]) -> float:
    closed = [item for item in items if item.trade.status == "closed"]
    if not closed:
        return 0.0
    return sum(1 for item in closed if item.trade.realized_pnl > 0) / len(closed)


def _median(values: list[float | int | None]) -> float | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return float(median(clean))


class TradingMemoryService:
    def __init__(self, store: TradingMemoryStore | None = None) -> None:
        self.store = store or TradingMemoryStore()
        self.events = ExchangeEventRepository(self.store)
        self.repo = TradingMemoryRepository(self.store)

    def initialize(self) -> Path:
        return self.store.initialize()

    def record_exchange_events(self, events: list[ExchangeEventIn]) -> int:
        return self.events.upsert_events(events)

    def upsert_trade(self, trade: TradeLifecycleUpsert) -> TradeDetail:
        self.repo.upsert_trade(trade)
        detail = self.repo.get_trade(trade.trade_id)
        if detail is None:
            raise RuntimeError(f"Trade {trade.trade_id} was not persisted.")
        return detail

    def upsert_journal(self, trade_id: str, patch: JournalEntryPatch) -> TradeDetail:
        self.repo.upsert_journal(trade_id, patch)
        detail = self.repo.get_trade(trade_id)
        if detail is None:
            raise RuntimeError(f"Trade {trade_id} was not persisted.")
        return detail

    def upsert_day_journal(self, session_date: str, patch: DailyJournalPatch) -> DailyJournalEntry:
        self.repo.upsert_day_journal(session_date, patch)
        detail = self.repo.get_day_journal(session_date)
        if detail is None:
            raise RuntimeError(f"Day {session_date} was not persisted.")
        return detail

    def add_review(self, trade_id: str, review: ReviewSnapshotCreate) -> TradeDetail:
        self.repo.add_review(trade_id, review)
        detail = self.repo.get_trade(trade_id)
        if detail is None:
            raise RuntimeError(f"Trade {trade_id} was not persisted.")
        return detail

    def add_attachment(self, trade_id: str, attachment: TradeAttachmentCreate) -> TradeDetail:
        self.repo.add_attachment(trade_id, attachment)
        detail = self.repo.get_trade(trade_id)
        if detail is None:
            raise RuntimeError(f"Trade {trade_id} was not persisted.")
        return detail

    def generate_trade_snapshot(
        self,
        trade_id: str,
        request: TradeSnapshotRequest | None = None,
    ) -> TradeDetail:
        detail = self.get_trade(trade_id)
        if detail is None:
            raise KeyError(trade_id)
        request = request or TradeSnapshotRequest()
        snapshot = generate_trade_snapshot(
            trade=detail.trade,
            journal=detail.journal,
            timeframe=request.timeframe,
            limit=request.limit,
        )
        if request.attach:
            attachment_id = f"snapshot:{trade_id}:{request.timeframe}"
            self.repo.add_attachment(
                trade_id,
                TradeAttachmentCreate(
                    attachment_id=attachment_id,
                    kind="snapshot",
                    label=snapshot.label,
                    timeframe=request.timeframe,
                    uri=snapshot.image_uri,
                    note=snapshot.note,
                ),
            )
            updated = self.get_trade(trade_id)
            if updated is None:
                raise RuntimeError(f"Trade {trade_id} snapshot was not persisted.")
            return updated
        return detail

    def backfill_trade_snapshots(
        self,
        request: TradeSnapshotBackfillRequest | None = None,
    ) -> TradeSnapshotBackfillReport:
        request = request or TradeSnapshotBackfillRequest()
        status = None if request.status == "all" else request.status
        trades = self.list_all_trades(status=status)[: request.trade_limit]
        report = TradeSnapshotBackfillReport(
            timeframe=request.timeframe,
            requested_count=len(trades),
        )
        snapshot_request = TradeSnapshotRequest(
            timeframe=request.timeframe,
            limit=request.bar_limit,
            attach=request.attach,
            force=request.force,
        )

        for item in trades:
            report.processed_count += 1
            detail = self.get_trade(item.trade.trade_id)
            if detail is None:
                report.skipped_count += 1
                report.warnings.append(f"{item.trade.trade_id}: trade detail was unavailable.")
                continue

            has_snapshot = any(
                attachment.kind == "snapshot"
                and (attachment.timeframe or request.timeframe) == request.timeframe
                for attachment in detail.attachments
            )
            if request.only_missing and has_snapshot and not request.force:
                report.skipped_count += 1
                continue

            try:
                self.generate_trade_snapshot(item.trade.trade_id, snapshot_request)
            except ValueError as exc:
                report.skipped_count += 1
                report.warnings.append(f"{item.trade.trade_id}: {exc}")
                continue
            except Exception as exc:
                report.failed_count += 1
                report.warnings.append(f"{item.trade.trade_id}: {exc}")
                continue

            report.generated_count += 1
            report.trade_ids.append(item.trade.trade_id)

        return report

    def list_trades(self, limit: int = 100, status: str | None = None) -> list[TradeListItem]:
        return self.repo.list_trades(limit=limit, status=status)

    def list_all_trades(self, status: str | None = None) -> list[TradeListItem]:
        return self.repo.list_trades(limit=None, status=status)

    def get_trade(self, trade_id: str) -> TradeDetail | None:
        return self.repo.get_trade(trade_id)

    def build_summary(self) -> TradingMemorySummary:
        return self.repo.build_summary()

    def sync_from_deepcoin(
        self,
        *,
        limit: int = 100,
        inst_id: str | None = None,
    ) -> TradingMemorySyncReport:
        settings = load_settings()
        client = DeepcoinClient(settings)
        orders = client.fetch_recent_orders(inst_id=inst_id, limit=limit)
        fills = client.fetch_recent_fills(inst_id=inst_id, limit=limit)

        order_events = [
            ExchangeEventIn(
                event_id=f"deepcoin-order:{order['order_id']}",
                exchange="deepcoin",
                account_label=client.account_label,
                symbol=order["instrument_id"],
                event_type="order_execution",
                side=order["side"],
                order_id=order["order_id"],
                client_order_id=order.get("client_order_id"),
                status=order.get("status"),
                price=order.get("average_fill_price") or order.get("price"),
                qty=order.get("filled_size") or order.get("size") or 0.0,
                fee=order.get("fee") or 0.0,
                realized_pnl=order.get("realized_pnl") or 0.0,
                leverage=order.get("leverage"),
                event_ts=datetime.fromtimestamp(
                    (order.get("updated_at_ms") or order.get("created_at_ms") or 0) / 1000,
                    tz=timezone.utc,
                ),
                payload=order,
            )
            for order in orders
            if order.get("order_id") and (order.get("updated_at_ms") or order.get("created_at_ms"))
        ]
        fill_events = [
            ExchangeEventIn(
                event_id=f"deepcoin-fill:{fill['trade_id']}",
                exchange="deepcoin",
                account_label=client.account_label,
                symbol=fill["instrument_id"],
                event_type="fill",
                side=fill["side"],
                order_id=fill.get("order_id"),
                status="filled",
                price=fill.get("price"),
                qty=fill.get("size") or 0.0,
                fee=fill.get("fee") or 0.0,
                event_ts=datetime.fromtimestamp((fill.get("ts_ms") or 0) / 1000, tz=timezone.utc),
                payload=fill,
            )
            for fill in fills
            if fill.get("trade_id") and fill.get("ts_ms")
        ]
        raw_event_count = self.record_exchange_events(order_events + fill_events)

        existing_open_trades = [
            item.trade
            for item in self.list_all_trades(status="open")
            if item.trade.exchange == "deepcoin" and item.trade.account_label == client.account_label
        ]

        sync_report, trades = DeepcoinExecutionSync(settings).build_report(
            account_label=client.account_label,
            inst_id=inst_id,
            orders=orders,
            fills=fills,
            existing_open_trades=existing_open_trades,
        )
        for trade in trades:
            self.repo.upsert_trade(trade)

        sync_report.raw_event_count = raw_event_count
        sync_report.upserted_trade_count = len(trades)
        sync_report.closed_trade_count = sum(1 for trade in trades if trade.status == "closed")
        sync_report.open_trade_count = sum(1 for trade in trades if trade.status == "open")
        return sync_report

    def list_days(self, limit: int = 60) -> list[TradingDayListItem]:
        trades = self.list_all_trades()
        grouped: dict[str, list[TradeListItem]] = defaultdict(list)
        for item in trades:
            grouped[_session_date(item)].append(item)
        day_journals = self.repo.list_day_journals()
        day_keys = sorted(set(grouped) | set(day_journals), reverse=True)[:limit]
        return [
            TradingDayListItem(
                session_date=day_key,
                label=_day_label(day_key),
                metrics=self._build_day_metrics(day_key, grouped.get(day_key, [])),
                journal=day_journals.get(day_key),
            )
            for day_key in day_keys
        ]

    def get_day(self, session_date: str) -> TradingDayDetail | None:
        trades = self.list_all_trades()
        day_trades = [item for item in trades if _session_date(item) == session_date]
        journal = self.repo.get_day_journal(session_date)
        if not day_trades and journal is None:
            return None
        return TradingDayDetail(
            session_date=session_date,
            label=_day_label(session_date),
            metrics=self._build_day_metrics(session_date, day_trades),
            journal=journal,
            trades=day_trades,
            top_setup_tags=self._top_setup_tags(day_trades),
            top_mistake_tags=self._top_mistake_tags(day_trades),
            playbook_insights=self._build_playbook_insights(day_trades),
        )

    def build_analytics(self) -> TradingMemoryAnalytics:
        closed_trades = self.list_all_trades(status="closed")
        grouped_by_day: dict[str, list[TradeListItem]] = defaultdict(list)
        for item in closed_trades:
            grouped_by_day[_session_date(item)].append(item)

        cumulative = 0.0
        equity_curve: list[EquityCurvePoint] = []
        for session_date in sorted(grouped_by_day):
            day_pnl = sum(item.trade.realized_pnl for item in grouped_by_day[session_date])
            cumulative += day_pnl
            equity_curve.append(
                EquityCurvePoint(
                    session_date=session_date,
                    day_pnl=day_pnl,
                    cumulative_pnl=cumulative,
                )
            )

        return TradingMemoryAnalytics(
            equity_curve=equity_curve,
            setup_expectancy=self._breakdown(
                closed_trades,
                key_fn=lambda item: item.journal.setup_tag if item.journal and item.journal.setup_tag else "unlabeled",
            ),
            session_expectancy=self._breakdown(
                closed_trades,
                key_fn=lambda item: item.journal.session_tag if item.journal and item.journal.session_tag else "unspecified",
            ),
            weekday_heatmap=self._weekday_breakdown(closed_trades),
            playbook_insights=self._build_playbook_insights(closed_trades),
        )

    def auto_review_trade(self, trade_id: str) -> TradeDetail:
        detail = self.get_trade(trade_id)
        if detail is None:
            raise KeyError(trade_id)

        current = TradeListItem(trade=detail.trade, journal=detail.journal, review_count=len(detail.reviews))
        closed_history = [
            item
            for item in self.list_all_trades(status="closed")
            if item.trade.trade_id != trade_id
        ]
        if current.journal and current.journal.setup_tag:
            similar = [
                item
                for item in closed_history
                if item.journal and item.journal.setup_tag == current.journal.setup_tag
            ]
        else:
            similar = [item for item in closed_history if item.trade.symbol == current.trade.symbol]

        baseline_win_rate = _safe_win_rate(similar)
        baseline_avg_pnl = (
            sum(item.trade.realized_pnl for item in similar) / len(similar)
            if similar
            else 0.0
        )
        winners = [item for item in similar if item.trade.realized_pnl > 0]
        winning_hold_median = _median([item.trade.holding_seconds for item in winners])

        summary_parts: list[str] = []
        if detail.journal and detail.journal.followed_plan is False:
            summary_parts.append("This trade was marked off-plan, so execution quality is the first issue to review.")
        if detail.trade.realized_pnl < 0 and similar:
            if baseline_win_rate >= 0.5:
                summary_parts.append("Similar trades in your journal still show positive expectancy, which points to execution drift rather than setup failure.")
            else:
                summary_parts.append("Similar trades in your journal have weak expectancy, so this may be a setup-selection problem rather than a single bad execution.")
        elif detail.trade.realized_pnl > 0 and similar and baseline_win_rate < 0.5:
            summary_parts.append("This was a profitable outlier against a weaker historical pattern, so avoid assuming the setup is fixed just because this one worked.")
        if winning_hold_median and detail.trade.holding_seconds is not None:
            if detail.trade.holding_seconds < winning_hold_median * 0.7:
                summary_parts.append("You held this trade much shorter than your winning baseline, which may indicate premature exit behavior.")
            elif detail.trade.holding_seconds > winning_hold_median * 1.5:
                summary_parts.append("You held this trade much longer than your winning baseline, so review whether that matched your plan or added unnecessary exposure.")
        if not summary_parts:
            summary_parts.append("Execution is broadly in line with your current journal baseline; focus on whether the setup tagging and thesis capture are complete.")

        evidence = [
            ReviewEvidence(key="realized_pnl", value=detail.trade.realized_pnl, detail="Realized outcome for the trade."),
            ReviewEvidence(key="similar_trade_count", value=len(similar), detail="Comparable trades used as baseline."),
            ReviewEvidence(key="similar_win_rate", value=round(baseline_win_rate, 4), detail="Win rate for similar trades."),
            ReviewEvidence(key="similar_avg_pnl", value=round(baseline_avg_pnl, 4), detail="Average pnl for similar trades."),
            ReviewEvidence(
                key="followed_plan",
                value=detail.journal.followed_plan if detail.journal else None,
                detail="Manual execution-quality flag from the journal.",
            ),
        ]
        if winning_hold_median is not None:
            evidence.append(
                ReviewEvidence(
                    key="winning_hold_median_seconds",
                    value=round(winning_hold_median, 2),
                    detail="Median hold time of winning similar trades.",
                )
            )

        return self.add_review(
            trade_id,
            ReviewSnapshotCreate(
                model_name="heuristic-playbook-v1",
                summary=" ".join(summary_parts),
                evidence=evidence,
            ),
        )

    def _build_day_metrics(self, session_date: str, items: list[TradeListItem]) -> DailyTradeMetrics:
        ordered = sorted(items, key=_trade_dt)
        cumulative = 0.0
        peak = 0.0
        max_drawdown = 0.0
        for item in ordered:
            pnl = item.trade.realized_pnl if item.trade.status == "closed" else 0.0
            cumulative += pnl
            peak = max(peak, cumulative)
            max_drawdown = max(max_drawdown, peak - cumulative)

        closed = [item for item in items if item.trade.status == "closed"]
        pnls = [item.trade.realized_pnl for item in closed]
        gross_notional = sum(
            abs((item.trade.entry_price or item.trade.exit_price or 0.0) * item.trade.qty)
            for item in items
        )
        return DailyTradeMetrics(
            session_date=session_date,
            trade_count=len(items),
            closed_trade_count=len(closed),
            open_trade_count=sum(1 for item in items if item.trade.status == "open"),
            win_rate=_safe_win_rate(items),
            net_realized_pnl=sum(item.trade.realized_pnl for item in items),
            gross_fees=sum(item.trade.fees for item in items),
            avg_realized_pnl=(sum(pnls) / len(pnls)) if pnls else 0.0,
            max_drawdown=max_drawdown,
            total_volume=sum(item.trade.qty for item in items),
            gross_notional=gross_notional,
            best_trade_pnl=max(pnls) if pnls else None,
            worst_trade_pnl=min(pnls) if pnls else None,
        )

    def _top_setup_tags(self, items: list[TradeListItem]) -> list[TagMetric]:
        grouped: dict[str, list[TradeListItem]] = defaultdict(list)
        for item in items:
            label = item.journal.setup_tag if item.journal and item.journal.setup_tag else "unlabeled"
            grouped[label].append(item)
        ranked = sorted(
            grouped.items(),
            key=lambda pair: (len(pair[1]), sum(item.trade.realized_pnl for item in pair[1])),
            reverse=True,
        )
        return [
            TagMetric(
                tag=label,
                trade_count=len(group_items),
                net_realized_pnl=sum(item.trade.realized_pnl for item in group_items),
            )
            for label, group_items in ranked[:5]
        ]

    def _top_mistake_tags(self, items: list[TradeListItem]) -> list[TagMetric]:
        counter: Counter[str] = Counter()
        for item in items:
            if item.journal:
                counter.update(item.journal.mistake_tags)
        return [
            TagMetric(tag=tag, trade_count=count, net_realized_pnl=0.0)
            for tag, count in counter.most_common(5)
        ]

    def _breakdown(
        self,
        items: list[TradeListItem],
        *,
        key_fn,
    ) -> list[SetupExpectancyMetric]:
        grouped: dict[str, list[TradeListItem]] = defaultdict(list)
        for item in items:
            grouped[key_fn(item)].append(item)
        ranked = sorted(
            grouped.items(),
            key=lambda pair: (len(pair[1]), sum(item.trade.realized_pnl for item in pair[1])),
            reverse=True,
        )
        return [
            SetupExpectancyMetric(
                label=label,
                trade_count=len(group_items),
                win_rate=_safe_win_rate(group_items),
                net_realized_pnl=sum(item.trade.realized_pnl for item in group_items),
                avg_realized_pnl=sum(item.trade.realized_pnl for item in group_items) / len(group_items),
            )
            for label, group_items in ranked[:8]
        ]

    def _weekday_breakdown(self, items: list[TradeListItem]) -> list[HeatmapCell]:
        weekday_map: dict[str, list[TradeListItem]] = defaultdict(list)
        for item in items:
            label = _trade_dt(item).astimezone(timezone.utc).strftime("%A")
            weekday_map[label].append(item)
        ordered_days = [
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        ]
        return [
            HeatmapCell(
                label=day,
                trade_count=len(weekday_map.get(day, [])),
                win_rate=_safe_win_rate(weekday_map.get(day, [])),
                net_realized_pnl=sum(item.trade.realized_pnl for item in weekday_map.get(day, [])),
            )
            for day in ordered_days
        ]

    def _build_playbook_insights(self, items: list[TradeListItem]) -> list[PlaybookInsight]:
        closed = [item for item in items if item.trade.status == "closed"]
        if not closed:
            return [
                PlaybookInsight(
                    title="Need More History",
                    detail="Add more closed trades and journal tags to unlock expectancy and playbook comparisons.",
                    tone="neutral",
                )
            ]

        winners = [item for item in closed if item.trade.realized_pnl > 0]
        losers = [item for item in closed if item.trade.realized_pnl <= 0]
        insights: list[PlaybookInsight] = []

        setup_breakdown = self._breakdown(
            closed,
            key_fn=lambda item: item.journal.setup_tag if item.journal and item.journal.setup_tag else "unlabeled",
        )
        if setup_breakdown:
            best_setup = max(setup_breakdown, key=lambda row: row.avg_realized_pnl)
            insights.append(
                PlaybookInsight(
                    title="Best Setup Cluster",
                    detail=f"{best_setup.label} is currently your strongest tagged setup by average pnl.",
                    evidence=[
                        f"Trades: {best_setup.trade_count}",
                        f"Win rate: {best_setup.win_rate:.0%}",
                        f"Avg pnl: {best_setup.avg_realized_pnl:.2f}",
                    ],
                    tone="positive" if best_setup.avg_realized_pnl > 0 else "warning",
                )
            )

        winner_hold = _median([item.trade.holding_seconds for item in winners])
        loser_hold = _median([item.trade.holding_seconds for item in losers])
        if winner_hold is not None and loser_hold is not None:
            direction = "longer" if winner_hold > loser_hold else "shorter"
            insights.append(
                PlaybookInsight(
                    title="Hold-Time Drift",
                    detail=f"Your winners tend to hold {direction} than your losers.",
                    evidence=[
                        f"Winner median: {winner_hold:.0f}s",
                        f"Loser median: {loser_hold:.0f}s",
                    ],
                    tone="positive" if winner_hold > loser_hold else "warning",
                )
            )

        followed_values = [
            item
            for item in closed
            if item.journal and item.journal.followed_plan is not None
        ]
        if followed_values:
            followed = [item for item in followed_values if item.journal and item.journal.followed_plan]
            off_plan = [item for item in followed_values if item.journal and item.journal.followed_plan is False]
            if followed and off_plan:
                followed_win_rate = _safe_win_rate(followed)
                off_plan_win_rate = _safe_win_rate(off_plan)
                insights.append(
                    PlaybookInsight(
                        title="Plan Adherence Edge",
                        detail="Trades marked as on-plan outperform off-plan trades in your own journal baseline."
                        if followed_win_rate >= off_plan_win_rate
                        else "Off-plan trades are not underperforming yet, which suggests your tagging may need tighter standards.",
                        evidence=[
                            f"On-plan win rate: {followed_win_rate:.0%}",
                            f"Off-plan win rate: {off_plan_win_rate:.0%}",
                        ],
                        tone="positive" if followed_win_rate >= off_plan_win_rate else "warning",
                    )
                )

        mistakes = self._top_mistake_tags(closed)
        if mistakes:
            top_mistake = mistakes[0]
            insights.append(
                PlaybookInsight(
                    title="Repeated Mistake",
                    detail=f"{top_mistake.tag} is the most repeated mistake tag in the current sample.",
                    evidence=[f"Tagged trades: {top_mistake.trade_count}"],
                    tone="warning",
                )
            )

        weekday_breakdown = self._weekday_breakdown(closed)
        best_weekday = max(weekday_breakdown, key=lambda row: row.net_realized_pnl, default=None)
        if best_weekday and best_weekday.trade_count > 0:
            insights.append(
                PlaybookInsight(
                    title="Best Day Of Week",
                    detail=f"{best_weekday.label} is currently your strongest day by net realized pnl.",
                    evidence=[
                        f"Trades: {best_weekday.trade_count}",
                        f"Net pnl: {best_weekday.net_realized_pnl:.2f}",
                    ],
                    tone="positive" if best_weekday.net_realized_pnl > 0 else "warning",
                )
            )

        return insights[:5]
