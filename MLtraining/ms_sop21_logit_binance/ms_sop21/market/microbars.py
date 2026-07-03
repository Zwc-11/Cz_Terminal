from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MicroBar:
    sec_ts_ms: int
    open: float
    high: float
    low: float
    close: float
    sum_qty: float
    sum_sv: float
    trade_count: int


class MicroBarBuilder:
    """Builds 1-second micro-bars from mid/mark updates and trades."""

    def __init__(self) -> None:
        self._current_sec: int | None = None
        self._open = 0.0
        self._high = 0.0
        self._low = 0.0
        self._close = 0.0
        self._sum_qty = 0.0
        self._sum_sv = 0.0
        self._trade_count = 0

    def _ensure(self, sec: int, price: float) -> None:
        if self._current_sec is None or self._current_sec != sec:
            self._current_sec = sec
            self._open = price
            self._high = price
            self._low = price
            self._close = price
            self._sum_qty = 0.0
            self._sum_sv = 0.0
            self._trade_count = 0

    def ingest_mid(self, ts_ms: int, price: float) -> None:
        sec = ts_ms // 1000
        self._ensure(sec=sec, price=price)
        if price > self._high:
            self._high = price
        if price < self._low:
            self._low = price
        self._close = price

    def ingest_trade(self, ts_ms: int, reference_price: float, qty: float, signed_volume: float) -> None:
        sec = ts_ms // 1000
        self._ensure(sec=sec, price=reference_price)
        if reference_price > self._high:
            self._high = reference_price
        if reference_price < self._low:
            self._low = reference_price
        self._close = reference_price
        self._sum_qty += qty
        self._sum_sv += signed_volume
        self._trade_count += 1

    def close_second(self, sec_ts_ms: int) -> MicroBar | None:
        sec = sec_ts_ms // 1000
        if self._current_sec is None:
            return None
        if self._current_sec != sec:
            return None
        return MicroBar(
            sec_ts_ms=sec_ts_ms,
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            sum_qty=self._sum_qty,
            sum_sv=self._sum_sv,
            trade_count=self._trade_count,
        )
