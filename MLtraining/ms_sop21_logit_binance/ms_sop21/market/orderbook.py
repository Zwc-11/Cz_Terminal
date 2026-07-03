from __future__ import annotations

import asyncio
import math
from collections import deque
from dataclasses import dataclass
from typing import Any

import aiohttp


EPS = 1e-12


@dataclass
class TopOfBook:
    bid: float
    bid_qty: float
    ask: float
    ask_qty: float


@dataclass
class BookMetrics:
    ts_ms: int
    mid: float
    micro: float
    spread: float
    spread_frac: float
    obi5: float
    obi20: float
    slope_bid: float
    slope_ask: float
    slope_ratio: float
    depth_near: float
    cancel_bid: float
    cancel_ask: float
    replenish_bid: float
    replenish_ask: float
    churn: float
    vacuum_flag: int


class LocalOrderBook:
    """Maintains L2 orderbook from Binance diff stream with snapshot bridging."""

    def __init__(self, symbol: str, rest_depth_url: str, top_n_levels: int = 20, depth_near_bps: float = 5.0) -> None:
        self.symbol = symbol.upper()
        self.rest_depth_url = rest_depth_url
        self.top_n_levels = top_n_levels
        self.depth_near_bps = depth_near_bps

        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}

        self.last_update_id: int | None = None
        self._bridged = False
        self.book_stable = False
        self.needs_resync = True

        self._buffer: deque[dict[str, Any]] = deque(maxlen=50_000)
        self._trade_by_price: dict[float, float] = {}

        self.last_metrics: BookMetrics | None = None

    @property
    def best_bid(self) -> float:
        if not self.bids:
            return 0.0
        return max(self.bids)

    @property
    def best_ask(self) -> float:
        if not self.asks:
            return 0.0
        return min(self.asks)

    @property
    def mid(self) -> float:
        bid = self.best_bid
        ask = self.best_ask
        if bid <= 0 or ask <= 0:
            return 0.0
        return 0.5 * (bid + ask)

    @property
    def spread(self) -> float:
        bid = self.best_bid
        ask = self.best_ask
        if bid <= 0 or ask <= 0:
            return 0.0
        return max(0.0, ask - bid)

    @property
    def spread_frac(self) -> float:
        m = self.mid
        if m <= 0:
            return 0.0
        return self.spread / m

    def top_of_book(self) -> TopOfBook:
        bid = self.best_bid
        ask = self.best_ask
        return TopOfBook(
            bid=bid,
            bid_qty=self.bids.get(bid, 0.0),
            ask=ask,
            ask_qty=self.asks.get(ask, 0.0),
        )

    def depth_near_qty(self, bps: float | None = None) -> float:
        bps_val = self.depth_near_bps if bps is None else bps
        m = self.mid
        if m <= 0:
            return 0.0
        band = m * (bps_val / 10_000.0)
        low = m - band
        high = m + band
        bid_qty = sum(q for p, q in self.bids.items() if p >= low)
        ask_qty = sum(q for p, q in self.asks.items() if p <= high)
        return bid_qty + ask_qty

    def record_trade(self, price: float, qty: float) -> None:
        # Used to avoid misclassifying traded liquidity as cancellations.
        self._trade_by_price[price] = self._trade_by_price.get(price, 0.0) + max(0.0, qty)

    async def sync_with_snapshot(self, session: aiohttp.ClientSession, limit: int = 1000) -> None:
        params = {"symbol": self.symbol, "limit": str(limit)}
        async with session.get(self.rest_depth_url, params=params) as resp:
            resp.raise_for_status()
            snapshot = await resp.json()
        self.apply_snapshot(snapshot)
        self._apply_buffer_after_snapshot()

    def apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.bids.clear()
        self.asks.clear()
        for px_str, qty_str in snapshot.get("bids", []):
            px = float(px_str)
            qty = float(qty_str)
            if qty > 0:
                self.bids[px] = qty
        for px_str, qty_str in snapshot.get("asks", []):
            px = float(px_str)
            qty = float(qty_str)
            if qty > 0:
                self.asks[px] = qty

        self.last_update_id = int(snapshot["lastUpdateId"])
        self.book_stable = True
        self.needs_resync = False
        self._bridged = False

    def ingest_depth_event(self, event: dict[str, Any], recv_ts_ms: int) -> BookMetrics | None:
        """Returns BookMetrics if event was applied; otherwise None."""
        self._buffer.append(event)
        if self.last_update_id is None:
            return None

        if not self._bridged:
            self._apply_buffer_after_snapshot()
            if not self._bridged:
                return None
            # The current event may already have been applied while bridging.
            if int(event.get("u", 0)) <= (self.last_update_id or 0):
                return self._compute_metrics(ts_ms=recv_ts_ms)

        return self._try_apply_event(event, recv_ts_ms)

    def _apply_buffer_after_snapshot(self) -> None:
        if self.last_update_id is None:
            return

        buffered = sorted(self._buffer, key=lambda x: int(x.get("u", 0)))

        valid = [e for e in buffered if int(e.get("u", 0)) >= self.last_update_id]
        if not valid:
            return

        first_index = None
        for idx, e in enumerate(valid):
            u_low = int(e.get("U", 0))
            u_high = int(e.get("u", 0))
            if u_low <= self.last_update_id <= u_high:
                first_index = idx
                break

        if first_index is None:
            return

        start_events = valid[first_index:]
        for e in start_events:
            if not self._apply_event_with_checks(e):
                self.book_stable = False
                self.needs_resync = True
                return

        self._bridged = True
        self.book_stable = True
        self.needs_resync = False

    def _try_apply_event(self, event: dict[str, Any], recv_ts_ms: int) -> BookMetrics | None:
        ok = self._apply_event_with_checks(event)
        if not ok:
            self.book_stable = False
            self.needs_resync = True
            return None
        self.book_stable = True
        self.needs_resync = False
        return self._compute_metrics(ts_ms=recv_ts_ms)

    def _apply_event_with_checks(self, event: dict[str, Any]) -> bool:
        if self.last_update_id is None:
            return False

        u_low = int(event.get("U", 0))
        u_high = int(event.get("u", 0))
        prev_u = int(event.get("pu", self.last_update_id))

        if u_high < self.last_update_id:
            return True

        if prev_u != self.last_update_id:
            return False

        if u_low > self.last_update_id + 1:
            return False

        self._apply_book_updates(event)
        self.last_update_id = u_high
        return True

    def _apply_book_updates(self, event: dict[str, Any]) -> None:
        bids_updates = event.get("b", [])
        asks_updates = event.get("a", [])

        # Compute per-event dynamics.
        cancel_bid = 0.0
        cancel_ask = 0.0
        replenish_bid = 0.0
        replenish_ask = 0.0

        for px_str, qty_str in bids_updates:
            px = float(px_str)
            new_qty = float(qty_str)
            old_qty = self.bids.get(px, 0.0)
            if new_qty <= 0.0:
                if old_qty > 0.0:
                    reduced = old_qty
                    consumed = self._consume_trade_volume(px=px, amount=reduced)
                    cancel_bid += max(0.0, reduced - consumed)
                    del self.bids[px]
                continue

            if new_qty > old_qty:
                replenish_bid += new_qty - old_qty
            elif new_qty < old_qty:
                reduced = old_qty - new_qty
                consumed = self._consume_trade_volume(px=px, amount=reduced)
                cancel_bid += max(0.0, reduced - consumed)
            self.bids[px] = new_qty

        for px_str, qty_str in asks_updates:
            px = float(px_str)
            new_qty = float(qty_str)
            old_qty = self.asks.get(px, 0.0)
            if new_qty <= 0.0:
                if old_qty > 0.0:
                    reduced = old_qty
                    consumed = self._consume_trade_volume(px=px, amount=reduced)
                    cancel_ask += max(0.0, reduced - consumed)
                    del self.asks[px]
                continue

            if new_qty > old_qty:
                replenish_ask += new_qty - old_qty
            elif new_qty < old_qty:
                reduced = old_qty - new_qty
                consumed = self._consume_trade_volume(px=px, amount=reduced)
                cancel_ask += max(0.0, reduced - consumed)
            self.asks[px] = new_qty

        # Stash latest per-event dynamics in a tiny side channel.
        self._last_dynamics = {
            "cancel_bid": cancel_bid,
            "cancel_ask": cancel_ask,
            "replenish_bid": replenish_bid,
            "replenish_ask": replenish_ask,
        }

    def _consume_trade_volume(self, px: float, amount: float) -> float:
        avail = self._trade_by_price.get(px, 0.0)
        consumed = min(avail, amount)
        left = avail - consumed
        if left <= EPS:
            self._trade_by_price.pop(px, None)
        else:
            self._trade_by_price[px] = left
        return consumed

    def _compute_metrics(self, ts_ms: int) -> BookMetrics:
        tob = self.top_of_book()
        bid = tob.bid
        ask = tob.ask
        mid = self.mid

        spread = 0.0
        spread_frac = 0.0
        if mid > 0 and bid > 0 and ask > 0:
            spread = max(0.0, ask - bid)
            spread_frac = spread / mid

        top_bids = sorted(self.bids.items(), key=lambda x: x[0], reverse=True)[: self.top_n_levels]
        top_asks = sorted(self.asks.items(), key=lambda x: x[0])[: self.top_n_levels]

        def _obi(k: int) -> float:
            b = sum(q for _, q in top_bids[:k])
            a = sum(q for _, q in top_asks[:k])
            return (b - a) / (b + a + EPS)

        obi5 = _obi(5)
        obi20 = _obi(20)

        slope_bid = 0.0
        slope_ask = 0.0
        if mid > 0:
            tick = mid * 1e-7
            for px, qty in top_bids:
                slope_bid += qty / (mid - px + tick)
            for px, qty in top_asks:
                slope_ask += qty / (px - mid + tick)

        slope_ratio = slope_bid / (slope_ask + EPS)

        micro = mid
        if tob.bid_qty + tob.ask_qty > 0 and bid > 0 and ask > 0:
            micro = (ask * tob.bid_qty + bid * tob.ask_qty) / (tob.bid_qty + tob.ask_qty + EPS)

        depth_near = self.depth_near_qty()

        dynamics = getattr(self, "_last_dynamics", {})
        cancel_bid = float(dynamics.get("cancel_bid", 0.0))
        cancel_ask = float(dynamics.get("cancel_ask", 0.0))
        replenish_bid = float(dynamics.get("replenish_bid", 0.0))
        replenish_ask = float(dynamics.get("replenish_ask", 0.0))

        total_top_size = sum(q for _, q in top_bids[:20]) + sum(q for _, q in top_asks[:20])
        churn = (cancel_bid + cancel_ask + replenish_bid + replenish_ask) / (total_top_size + EPS)

        vacuum_flag = 0
        if self.last_metrics is not None:
            spread_jump = spread_frac > 1.8 * self.last_metrics.spread_frac if self.last_metrics.spread_frac > 0 else False
            depth_drop = depth_near < 0.6 * self.last_metrics.depth_near if self.last_metrics.depth_near > 0 else False
            vacuum_flag = 1 if spread_jump and depth_drop else 0

        metrics = BookMetrics(
            ts_ms=ts_ms,
            mid=mid,
            micro=micro,
            spread=spread,
            spread_frac=spread_frac,
            obi5=obi5,
            obi20=obi20,
            slope_bid=slope_bid,
            slope_ask=slope_ask,
            slope_ratio=slope_ratio,
            depth_near=depth_near,
            cancel_bid=cancel_bid,
            cancel_ask=cancel_ask,
            replenish_bid=replenish_bid,
            replenish_ask=replenish_ask,
            churn=churn,
            vacuum_flag=vacuum_flag,
        )
        self.last_metrics = metrics
        return metrics

    async def ensure_synced(self, session: aiohttp.ClientSession) -> None:
        if self.last_update_id is None or self.needs_resync:
            await self.sync_with_snapshot(session=session)

    async def maybe_resync(self, session: aiohttp.ClientSession) -> bool:
        if not self.needs_resync:
            return False
        await asyncio.sleep(0.05)
        await self.sync_with_snapshot(session=session)
        return True
