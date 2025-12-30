from __future__ import annotations

from typing import Iterable, Tuple


try:
    import numpy as np
    import bmxbt_rs  # type: ignore

    _RUST_AVAILABLE = True
except Exception:
    np = None
    bmxbt_rs = None
    _RUST_AVAILABLE = False


def _to_list(values: Iterable[float]) -> list[float]:
    if hasattr(values, "tolist"):
        return list(values.tolist())
    return list(values)


def _fill_market_order_fallback(
    bid_px: Iterable[float],
    bid_qty: Iterable[float],
    ask_px: Iterable[float],
    ask_qty: Iterable[float],
    side: int,
    qty: float,
) -> Tuple[float, float, int]:
    if qty <= 0:
        return 0.0, 0.0, 0
    if side not in (-1, 1):
        raise ValueError("side must be +1 (buy) or -1 (sell)")
    if side == 1:
        prices = _to_list(ask_px)
        sizes = _to_list(ask_qty)
    else:
        prices = _to_list(bid_px)
        sizes = _to_list(bid_qty)
    remaining = float(qty)
    notional = 0.0
    filled = 0.0
    levels_used = 0
    for price, size in zip(prices, sizes):
        if remaining <= 0:
            break
        if price is None or size is None:
            continue
        level_qty = float(size)
        if level_qty <= 0:
            continue
        take = min(remaining, level_qty)
        notional += take * float(price)
        remaining -= take
        filled += take
        levels_used += 1
    if filled == 0:
        return 0.0, 0.0, 0
    return notional / filled, filled, levels_used


def fill_market_order(
    bid_px: Iterable[float],
    bid_qty: Iterable[float],
    ask_px: Iterable[float],
    ask_qty: Iterable[float],
    side: int,
    qty: float,
    use_rust: bool = True,
) -> Tuple[float, float, int]:
    if use_rust and _RUST_AVAILABLE:
        bid_px_arr = np.asarray(list(bid_px), dtype=float)
        bid_qty_arr = np.asarray(list(bid_qty), dtype=float)
        ask_px_arr = np.asarray(list(ask_px), dtype=float)
        ask_qty_arr = np.asarray(list(ask_qty), dtype=float)
        return bmxbt_rs.fill_market_order(
            bid_px_arr, bid_qty_arr, ask_px_arr, ask_qty_arr, side, qty
        )
    return _fill_market_order_fallback(bid_px, bid_qty, ask_px, ask_qty, side, qty)
