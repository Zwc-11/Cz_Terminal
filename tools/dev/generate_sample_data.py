from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

import polars as pl


def generate_sample_bars(root: Path) -> None:
    cache_root = root / "cache" / "bars" / "symbol=BTCUSDT" / "tf=5m" / "year=2025"
    cache_root.mkdir(parents=True, exist_ok=True)
    sample_path = cache_root / "part-sample.parquet"
    if sample_path.exists():
        return

    start_dt = datetime(2025, 11, 1, tzinfo=timezone.utc)
    start_ms = int(start_dt.timestamp() * 1000)
    bar_ts = [start_ms, start_ms + 300_000, start_ms + 600_000]
    df = pl.DataFrame(
        {
            "bar_ts": bar_ts,
            "open": [35000.0, 35100.0, 35200.0],
            "high": [35200.0, 35350.0, 35400.0],
            "low": [34800.0, 34950.0, 35100.0],
            "close": [35100.0, 35250.0, 35300.0],
            "volume": [1200.0, 980.0, 1100.0],
        }
    )
    df.write_parquet(sample_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate tiny sample data for quickstarts/tests.")
    parser.add_argument(
        "--out",
        default="data/sample",
        help="Output folder for sample data (default: data/sample).",
    )
    args = parser.parse_args()
    root = Path(args.out)
    generate_sample_bars(root)
    print(f"Sample data generated in {root}")


if __name__ == "__main__":
    main()
