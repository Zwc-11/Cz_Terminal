from __future__ import annotations

import dataclasses
import uuid

from ms_sop21.execution.fill_model import FillModel


@dataclasses.dataclass
class OpenedPosition:
    trade_id: str
    direction: int


@dataclasses.dataclass
class Position:
    trade_id: str
    direction: int
    qty: float
    entry_price: float
    entry_ts_ms: int
    notional: float
    u: float
    d: float
    arm_idx: int
    p60: float
    p300: float
    p_final: float
    stop_price: float
    take_profit_price: float
    trail_frac: float
    trail_stop: float
    best_mark: float
    worst_mark: float
    mae: float
    mfe: float
    realized_pnl: float
    realized_fees: float


@dataclasses.dataclass
class ClosedTrade:
    trade_id: str
    direction: int
    entry_ts_ms: int
    exit_ts_ms: int
    entry_price: float
    exit_price: float
    qty: float
    gross_pnl: float
    realized_pnl: float
    fees: float
    mae: float
    mfe: float
    reason: str
    arm_idx: int
    p60: float
    p300: float
    p_final: float
    u: float
    d: float
    u_ref_notional: float


class PaperBroker:
    def __init__(self, fill_model: FillModel, notional: float = 2500.0, panel_leverage: float = 25.0) -> None:
        self.fill_model = fill_model
        self.notional = notional
        self.panel_leverage = panel_leverage

        self.position: Position | None = None
        self.closed_trades: list[ClosedTrade] = []
        self.realized_pnl_total = 0.0

    def open_position(
        self,
        direction: int,
        ts_ms: int,
        market_ctx: dict[str, float],
        u: float,
        d: float,
        arm_idx: int,
        p60: float,
        p300: float,
        p_final: float,
    ) -> OpenedPosition | None:
        if self.position is not None:
            return None

        bid = float(market_ctx.get("bid", 0.0))
        ask = float(market_ctx.get("ask", 0.0))
        mid = float(market_ctx.get("mid", 0.0))
        spread_frac = float(market_ctx.get("spread_frac", 0.0))
        depth_near = float(market_ctx.get("depth_near", 0.0))

        order_side = 1 if direction > 0 else -1
        fill = self.fill_model.fill_price(
            order_side=order_side,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_frac=spread_frac,
            depth_near_qty=depth_near,
            notional=self.notional,
        )

        if fill.price <= 0:
            return None

        qty = self.notional / fill.price
        trade_id = str(uuid.uuid4())

        if direction > 0:
            stop_price = fill.price * (1.0 - d)
            take_profit_price = fill.price * (1.0 + u)
        else:
            stop_price = fill.price * (1.0 + d)
            take_profit_price = fill.price * (1.0 - u)

        self.position = Position(
            trade_id=trade_id,
            direction=direction,
            qty=qty,
            entry_price=fill.price,
            entry_ts_ms=ts_ms,
            notional=self.notional,
            u=u,
            d=d,
            arm_idx=arm_idx,
            p60=p60,
            p300=p300,
            p_final=p_final,
            stop_price=stop_price,
            take_profit_price=take_profit_price,
            trail_frac=0.0,
            trail_stop=0.0,
            best_mark=fill.price,
            worst_mark=fill.price,
            mae=0.0,
            mfe=0.0,
            realized_pnl=-fill.fee,
            realized_fees=fill.fee,
        )

        self.realized_pnl_total -= fill.fee
        return OpenedPosition(trade_id=trade_id, direction=direction)

    def enable_trailing_stop(self, trailing_frac: float) -> None:
        if self.position is None:
            return
        self.position.trail_frac = max(0.0, trailing_frac)
        if self.position.direction > 0:
            self.position.trail_stop = self.position.best_mark * (1.0 - self.position.trail_frac)
        else:
            self.position.trail_stop = self.position.best_mark * (1.0 + self.position.trail_frac)

    def _close_qty(
        self,
        close_qty: float,
        ts_ms: int,
        market_ctx: dict[str, float],
        reason: str,
    ) -> ClosedTrade | None:
        pos = self.position
        if pos is None:
            return None
        if close_qty <= 0:
            return None

        close_qty = min(close_qty, pos.qty)
        if close_qty <= 0:
            return None

        bid = float(market_ctx.get("bid", 0.0))
        ask = float(market_ctx.get("ask", 0.0))
        mid = float(market_ctx.get("mid", 0.0))
        spread_frac = float(market_ctx.get("spread_frac", 0.0))
        depth_near = float(market_ctx.get("depth_near", 0.0))

        order_side = -1 if pos.direction > 0 else 1
        notional_close = close_qty * mid if mid > 0 else close_qty * pos.entry_price
        fill = self.fill_model.fill_price(
            order_side=order_side,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_frac=spread_frac,
            depth_near_qty=depth_near,
            notional=notional_close,
        )

        gross_pnl = pos.direction * (fill.price - pos.entry_price) * close_qty
        realized = gross_pnl - fill.fee

        pos.realized_pnl += realized
        pos.realized_fees += fill.fee
        pos.qty -= close_qty

        self.realized_pnl_total += realized

        if pos.qty > 1e-12:
            return None

        closed = ClosedTrade(
            trade_id=pos.trade_id,
            direction=pos.direction,
            entry_ts_ms=pos.entry_ts_ms,
            exit_ts_ms=ts_ms,
            entry_price=pos.entry_price,
            exit_price=fill.price,
            qty=close_qty,
            gross_pnl=pos.realized_pnl + pos.realized_fees,
            realized_pnl=pos.realized_pnl,
            fees=pos.realized_fees,
            mae=pos.mae,
            mfe=pos.mfe,
            reason=reason,
            arm_idx=pos.arm_idx,
            p60=pos.p60,
            p300=pos.p300,
            p_final=pos.p_final,
            u=pos.u,
            d=pos.d,
            u_ref_notional=pos.notional * pos.u,
        )

        self.closed_trades.append(closed)
        self.position = None
        return closed

    def reduce_position(self, fraction: float, ts_ms: int, market_ctx: dict[str, float], reason: str) -> ClosedTrade | None:
        pos = self.position
        if pos is None:
            return None
        frac = min(1.0, max(0.0, fraction))
        close_qty = pos.qty * frac
        return self._close_qty(close_qty=close_qty, ts_ms=ts_ms, market_ctx=market_ctx, reason=reason)

    def close_position(self, ts_ms: int, market_ctx: dict[str, float], reason: str) -> ClosedTrade | None:
        if self.position is None:
            return None
        return self._close_qty(close_qty=self.position.qty, ts_ms=ts_ms, market_ctx=market_ctx, reason=reason)

    def update_mark(self, ts_ms: int, mark: float, market_ctx: dict[str, float]) -> list[ClosedTrade]:
        pos = self.position
        if pos is None:
            return []

        ret = 0.0
        if mark > 0 and pos.entry_price > 0:
            ret = pos.direction * (mark - pos.entry_price) / pos.entry_price

        pos.mae = min(pos.mae, ret)
        pos.mfe = max(pos.mfe, ret)

        if pos.direction > 0:
            if mark > pos.best_mark:
                pos.best_mark = mark
            if mark < pos.worst_mark:
                pos.worst_mark = mark
            if pos.trail_frac > 0:
                pos.trail_stop = max(pos.trail_stop, pos.best_mark * (1.0 - pos.trail_frac))

            if mark <= pos.stop_price:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="catastrophic_stop")
                return [c] if c else []
            if pos.trail_frac > 0 and mark <= pos.trail_stop:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="trailing_stop")
                return [c] if c else []
            if mark >= pos.take_profit_price:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="take_profit")
                return [c] if c else []

        else:
            if pos.best_mark == pos.entry_price:
                pos.best_mark = mark
            if mark < pos.best_mark:
                pos.best_mark = mark
            if mark > pos.worst_mark:
                pos.worst_mark = mark
            if pos.trail_frac > 0:
                pos.trail_stop = min(pos.trail_stop if pos.trail_stop > 0 else 1e18, pos.best_mark * (1.0 + pos.trail_frac))

            if mark >= pos.stop_price:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="catastrophic_stop")
                return [c] if c else []
            if pos.trail_frac > 0 and pos.trail_stop > 0 and mark >= pos.trail_stop:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="trailing_stop")
                return [c] if c else []
            if mark <= pos.take_profit_price:
                c = self.close_position(ts_ms=ts_ms, market_ctx=market_ctx, reason="take_profit")
                return [c] if c else []

        return []

    def unrealized_pnl(self, mark: float) -> float:
        pos = self.position
        if pos is None:
            return 0.0
        return pos.direction * (mark - pos.entry_price) * pos.qty
