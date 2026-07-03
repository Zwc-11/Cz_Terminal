from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from bmxbt.api_helpers import load_market_bars


def test_load_market_bars_from_cache(tmp_path: Path) -> None:
    cache_root = tmp_path / "cache"
    lake_root = tmp_path / "lake"
    symbol = "BTCUSDT"
    tf = "1m"
    year = 2025
    day = "2025-01-01"
    base = cache_root / "bars" / f"symbol={symbol}" / f"tf={tf}" / f"year={year}"
    base.mkdir(parents=True, exist_ok=True)

    start_dt = datetime(2025, 1, 1, tzinfo=timezone.utc)
    bar_ts = [int(start_dt.timestamp() * 1000), int(start_dt.timestamp() * 1000) + 60_000]
    df = pl.DataFrame(
        {
            "bar_ts": bar_ts,
            "open": [30000.0, 30010.0],
            "high": [30020.0, 30030.0],
            "low": [29990.0, 30000.0],
            "close": [30010.0, 30025.0],
            "volume": [12.0, 8.0],
        }
    )
    df.write_parquet(base / f"part-{day}.parquet")

    bars, meta = load_market_bars(
        cache_root,
        lake_root,
        symbol,
        tf,
        start="2025-01-01",
        end="2025-01-02",
    )

    assert meta["source"] == "cache"
    assert bars.height == 2
    assert set(bars.columns) == {"ts", "open", "high", "low", "close", "volume"}
