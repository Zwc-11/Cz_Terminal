from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "py" / "src"))

from bmxbt.config import load_settings
from bmxbt.io.coverage import coverage_summary
from bmxbt.io.ingest import ingest_dataset
from bmxbt.io.discover import lake_partition_path


def _write_index(out_root: Path, lake_root: Path, dataset: str, symbol: str) -> Path:
    out_dir = out_root / dataset
    out_dir.mkdir(parents=True, exist_ok=True)
    df = coverage_summary(lake_root, dataset=dataset, symbol=symbol)
    rows = []
    row_offset = 0
    for row in sorted(df.to_dicts(), key=lambda item: item["date"]):
        day = row["date"]
        part_dir = lake_partition_path(lake_root, dataset, symbol, _parse_date(day))
        part_paths = sorted(part_dir.glob("*.parquet"))
        part_files = [p.name for p in part_paths]
        file_sizes = {p.name: p.stat().st_size for p in part_paths}
        rows_count = int(row["rows"])
        rows.append(
            {
                "dataset": row["dataset"],
                "symbol": row["symbol"],
                "date": day,
                "rows": rows_count,
                "row_offset": row_offset,
                "min_ts": int(row["min_ts"]),
                "max_ts": int(row["max_ts"]),
                "files": part_files,
                "file_sizes": file_sizes,
            }
        )
        row_offset += rows_count
    index_path = out_dir / f"{symbol}.json"
    index_path.write_text(json.dumps({"partitions": rows}, indent=2), encoding="utf-8")
    return index_path


def _parse_date(value: str):
    from datetime import datetime

    return datetime.fromisoformat(value).date()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest raw Binance data into parquet lake + index")
    parser.add_argument("--dataset", required=True, help="Dataset name (trades|aggTrades|bookDepth|indexPriceKlines)")
    parser.add_argument("--symbol", required=True, help="Symbol, e.g. BTCUSDT")
    parser.add_argument("--year", required=True, type=int, help="Year to ingest (e.g. 2024)")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing partitions")
    parser.add_argument("--sample", action="store_true", help="Use sample data instead of raw ZIPs")
    args = parser.parse_args()

    settings = load_settings()
    ingest_dataset(
        settings,
        dataset=args.dataset,
        symbol=args.symbol,
        year=args.year,
        sample=args.sample,
        overwrite=args.overwrite,
    )

    index_root = settings.data_root / "data_index"
    index_path = _write_index(index_root, settings.lake_root, args.dataset, args.symbol)
    print(f"[ingest] index written: {index_path}")


if __name__ == "__main__":
    main()
