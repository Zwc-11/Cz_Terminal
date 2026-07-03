from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from bmxbt.config import Settings
from bmxbt.trading_memory.models import TradeLifecycle, TradeLifecycleUpsert, TradingMemorySyncReport


def _dt_from_ms(value: int | None) -> datetime | None:
    if value in (None, 0):
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def _side_from_position(position_side: str) -> str:
    return "long" if position_side == "long" else "short"


def _is_open_action(side: str, position_side: str) -> bool:
    return (position_side == "long" and side == "buy") or (
        position_side == "short" and side == "sell"
    )


def _safe_symbol(raw: str | None) -> str:
    return (raw or "").strip().upper()


def _safe_position_side(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    return value if value in {"long", "short"} else ""


@dataclass
class ExecutionOrder:
    order_id: str
    instrument_id: str
    side: str
    position_side: str
    avg_fill_price: float
    filled_size: float
    realized_pnl: float
    fee: float
    fee_currency: str
    updated_at: datetime


@dataclass
class ActiveTradeRun:
    trade_id: str
    exchange: str
    account_label: str
    symbol: str
    position_side: str
    opened_at: datetime
    entry_notional: float = 0.0
    entry_qty_total: float = 0.0
    remaining_qty: float = 0.0
    open_fee_total: float = 0.0
    close_notional: float = 0.0
    close_qty_total: float = 0.0
    close_fee_total: float = 0.0
    realized_pnl_total: float = 0.0
    open_event_count: int = 0
    close_event_count: int = 0
    last_event_id: str | None = None
    closed_at: datetime | None = None
    source_event_ids: list[str] = field(default_factory=list)

    @classmethod
    def from_existing_trade(cls, trade: TradeLifecycle) -> ActiveTradeRun:
        entry_qty = max(float(trade.qty or 0.0), 0.0)
        source_ids: list[str] = []
        if trade.last_event_id:
            source_ids.append(trade.last_event_id)
        return cls(
            trade_id=trade.trade_id,
            exchange=trade.exchange,
            account_label=trade.account_label,
            symbol=trade.symbol,
            position_side=trade.side,
            opened_at=trade.opened_at,
            entry_notional=(trade.entry_price or 0.0) * entry_qty,
            entry_qty_total=entry_qty,
            remaining_qty=entry_qty,
            open_fee_total=trade.fees,
            close_notional=0.0,
            close_qty_total=0.0,
            close_fee_total=0.0,
            realized_pnl_total=trade.realized_pnl,
            open_event_count=max(int(trade.scale_in_count or 0) + (1 if entry_qty > 0 else 0), 0),
            close_event_count=max(int(trade.scale_out_count or 0), 0),
            last_event_id=trade.last_event_id,
            closed_at=trade.closed_at,
            source_event_ids=source_ids,
        )

    def record_open(self, order: ExecutionOrder) -> None:
        self.entry_notional += order.avg_fill_price * order.filled_size
        self.entry_qty_total += order.filled_size
        self.remaining_qty += order.filled_size
        self.open_fee_total += order.fee
        self.open_event_count += 1
        self.last_event_id = order.order_id
        self.source_event_ids.append(order.order_id)

    def record_close(self, order: ExecutionOrder, warnings: list[str]) -> None:
        if self.remaining_qty <= 1e-9:
            warnings.append(
                f"{self.symbol}: received closing order {order.order_id} with no open run."
            )
            return
        matched_qty = min(self.remaining_qty, order.filled_size)
        if matched_qty <= 1e-9:
            return
        fill_fraction = matched_qty / order.filled_size if order.filled_size > 0 else 0.0
        self.close_notional += order.avg_fill_price * matched_qty
        self.close_qty_total += matched_qty
        self.close_fee_total += order.fee * fill_fraction
        self.realized_pnl_total += order.realized_pnl * fill_fraction
        self.remaining_qty -= matched_qty
        self.close_event_count += 1
        self.closed_at = order.updated_at
        self.last_event_id = order.order_id
        self.source_event_ids.append(order.order_id)
        if order.filled_size - matched_qty > 1e-9:
            warnings.append(
                f"{self.symbol}: order {order.order_id} closed more size than was tracked in the current run."
            )

    def to_trade(self) -> TradeLifecycleUpsert:
        status = "closed" if self.remaining_qty <= 1e-9 else "open"
        entry_price = (
            self.entry_notional / self.entry_qty_total if self.entry_qty_total > 0 else None
        )
        exit_price = (
            self.close_notional / self.close_qty_total if self.close_qty_total > 0 else None
        )
        holding_seconds = None
        if status == "closed" and self.closed_at is not None:
            holding_seconds = max(
                (self.closed_at - self.opened_at).total_seconds(),
                0.0,
            )
        return TradeLifecycleUpsert(
            trade_id=self.trade_id,
            exchange=self.exchange,
            account_label=self.account_label,
            symbol=self.symbol,
            side=_side_from_position(self.position_side),
            status=status,
            opened_at=self.opened_at,
            closed_at=self.closed_at if status == "closed" else None,
            entry_price=entry_price,
            exit_price=exit_price,
            qty=self.entry_qty_total if status == "closed" else self.remaining_qty,
            realized_pnl=self.realized_pnl_total,
            fees=self.open_fee_total + self.close_fee_total,
            scale_in_count=max(self.open_event_count - 1, 0),
            scale_out_count=max(self.close_event_count - 1, 0),
            holding_seconds=holding_seconds,
            source_event_count=len(self.source_event_ids),
            last_event_id=self.last_event_id,
        )


class DeepcoinExecutionSync:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build_report(
        self,
        *,
        account_label: str,
        inst_id: str | None,
        orders: list[dict[str, object]],
        fills: list[dict[str, object]],
        existing_open_trades: list[TradeLifecycle] | None = None,
        exchange: str = "deepcoin",
    ) -> tuple[TradingMemorySyncReport, list[TradeLifecycleUpsert]]:
        warnings: list[str] = []
        executions = self._normalize_orders(orders, warnings)
        runs: dict[tuple[str, str], ActiveTradeRun] = {}
        upserts: list[TradeLifecycleUpsert] = []
        existing_by_key: dict[tuple[str, str], list[TradeLifecycle]] = {}
        for trade in existing_open_trades or []:
            key = (trade.symbol, trade.side)
            existing_by_key.setdefault(key, []).append(trade)
        for bucket in existing_by_key.values():
            bucket.sort(key=lambda trade: (trade.opened_at, trade.trade_id))

        for execution in executions:
            key = (execution.instrument_id, execution.position_side)
            current = runs.get(key)
            if _is_open_action(execution.side, execution.position_side):
                if current is None or current.remaining_qty <= 1e-9:
                    current = ActiveTradeRun(
                        trade_id=f"{exchange}:{account_label}:{execution.instrument_id}:{execution.position_side}:{execution.order_id}",
                        exchange=exchange,
                        account_label=account_label,
                        symbol=execution.instrument_id,
                        position_side=execution.position_side,
                        opened_at=execution.updated_at,
                    )
                    runs[key] = current
                current.record_open(execution)
                continue

            if current is None:
                existing_bucket = existing_by_key.get(key) or []
                if existing_bucket:
                    current = ActiveTradeRun.from_existing_trade(existing_bucket.pop(0))
                    runs[key] = current
                else:
                    warnings.append(
                        f"{execution.instrument_id}: skipped close order {execution.order_id} because no opening execution was present in the sync window."
                    )
                    continue

            current.record_close(execution, warnings)
            if current.remaining_qty <= 1e-9:
                upserts.append(current.to_trade())
                runs.pop(key, None)

        for run in runs.values():
            upserts.append(run.to_trade())

        report = TradingMemorySyncReport(
            connector=exchange,
            account_label=account_label,
            inst_id=inst_id,
            orders_scanned=len(orders),
            fills_scanned=len(fills),
            raw_event_count=len(orders) + len(fills),
            upserted_trade_count=len(upserts),
            closed_trade_count=sum(1 for trade in upserts if trade.status == "closed"),
            open_trade_count=sum(1 for trade in upserts if trade.status == "open"),
            warnings=warnings,
        )
        return report, upserts

    def _normalize_orders(
        self,
        orders: list[dict[str, object]],
        warnings: list[str],
    ) -> list[ExecutionOrder]:
        normalized: list[ExecutionOrder] = []
        for order in orders:
            status = str(order.get("status") or "").lower()
            instrument_id = _safe_symbol(order.get("instrument_id"))
            position_side = _safe_position_side(order.get("position_side"))
            side = str(order.get("side") or "").lower()
            filled_size = float(order.get("filled_size") or 0.0)
            avg_fill_price = float(order.get("average_fill_price") or 0.0)
            updated_at = _dt_from_ms(order.get("updated_at_ms"))
            order_id = str(order.get("order_id") or "").strip()
            if status != "filled":
                continue
            if not order_id or not instrument_id or not position_side or side not in {"buy", "sell"}:
                warnings.append(
                    f"Skipped malformed Deepcoin order row: {order_id or instrument_id or 'unknown-order'}."
                )
                continue
            if filled_size <= 0 or avg_fill_price <= 0 or updated_at is None:
                warnings.append(
                    f"Skipped Deepcoin order {order_id} because size, price, or timestamp was missing."
                )
                continue
            normalized.append(
                ExecutionOrder(
                    order_id=order_id,
                    instrument_id=instrument_id,
                    side=side,
                    position_side=position_side,
                    avg_fill_price=avg_fill_price,
                    filled_size=filled_size,
                    realized_pnl=float(order.get("realized_pnl") or 0.0),
                    fee=float(order.get("fee") or 0.0),
                    fee_currency=str(order.get("fee_currency") or ""),
                    updated_at=updated_at,
                )
            )
        normalized.sort(key=lambda item: (item.updated_at, item.order_id))
        return normalized
