from __future__ import annotations

import time

from bmxbt.features.footprint import build_footprint
from bmxbt.io.sample import sample_trades
from datetime import date


def main() -> None:
    df = sample_trades(day=date(2025, 1, 1), rows=50_000)
    tf = "5s"
    tick = 0.1

    start = time.perf_counter()
    build_footprint(df, tf=tf, tick_size=tick, use_rust=False)
    py_time = time.perf_counter() - start

    start = time.perf_counter()
    build_footprint(df, tf=tf, tick_size=tick, use_rust=True)
    rust_time = time.perf_counter() - start

    print(f"Python fallback: {py_time:.4f}s")
    print(f"Rust (if available): {rust_time:.4f}s")


if __name__ == "__main__":
    main()
