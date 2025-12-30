from __future__ import annotations

import time

from bmxbt.execution.model import fill_market_order


def main() -> None:
    bid_px = [99.0 - i * 0.1 for i in range(20)]
    bid_qty = [2.0 for _ in range(20)]
    ask_px = [101.0 + i * 0.1 for i in range(20)]
    ask_qty = [2.0 for _ in range(20)]
    qty = 10.0
    loops = 50_000

    start = time.perf_counter()
    for _ in range(loops):
        fill_market_order(bid_px, bid_qty, ask_px, ask_qty, side=1, qty=qty, use_rust=False)
    py_time = time.perf_counter() - start

    start = time.perf_counter()
    for _ in range(loops):
        fill_market_order(bid_px, bid_qty, ask_px, ask_qty, side=1, qty=qty, use_rust=True)
    rust_time = time.perf_counter() - start

    print(f"Python fallback: {py_time:.4f}s")
    print(f"Rust (if available): {rust_time:.4f}s")


if __name__ == "__main__":
    main()
