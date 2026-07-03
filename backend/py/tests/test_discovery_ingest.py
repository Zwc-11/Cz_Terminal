from pathlib import Path
import zipfile

import polars as pl

from bmxbt.config import Settings
from bmxbt.io.discover import discover_raw_files
from bmxbt.io.ingest import ingest_dataset


def _write_zip_csv(path: Path, csv_text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("data.csv", csv_text)


def test_discover_and_ingest_zip(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    dataset = "aggTrades"
    symbol = "BTCUSDT"
    day = "2025-01-01"
    zip_path = raw_root / dataset / symbol / f"{symbol}-{dataset}-{day}.zip"
    csv_text = (
        "timestamp,price,qty,isBuyerMaker\n"
        "1735689600000,30000,0.1,true\n"
        "1735689601000,30001,0.2,false\n"
    )
    _write_zip_csv(zip_path, csv_text)
    settings = Settings(
        raw_root=raw_root,
        lake_root=tmp_path / "lake",
        cache_root=tmp_path / "cache",
        depth_levels=20,
        timestamp_unit="ms",
    )
    found = discover_raw_files(raw_root, dataset=dataset, symbol=symbol, year=2025)
    assert len(found) == 1
    ingest_dataset(settings, dataset, symbol, 2025, sample=False, overwrite=False)
    out_path = (
        settings.lake_root
        / f"dataset={dataset}"
        / f"symbol={symbol}"
        / f"date={day}"
        / "part-0000.parquet"
    )
    assert out_path.exists()
    df = pl.read_parquet(out_path)
    assert set(df.columns) >= {"ts", "price", "qty", "side"}
    assert df.height == 2

def test_ingest_index_price_klines(tmp_path: Path) -> None:
    raw_root = tmp_path / "raw"
    dataset = "indexPriceKlines"
    symbol = "BTCUSDT"
    day = "2025-01-01"
    zip_path = raw_root / dataset / symbol / f"{symbol}-1m-{day}.zip"
    csv_text = (
        "open_time,open,high,low,close,volume\n"
        "1735689600000,30000,30010,29990,30005,12.5\n"
        "1735689660000,30005,30020,30000,30010,9.0\n"
    )
    _write_zip_csv(zip_path, csv_text)
    settings = Settings(
        raw_root=raw_root,
        lake_root=tmp_path / "lake",
        cache_root=tmp_path / "cache",
        depth_levels=20,
        timestamp_unit="ms",
    )
    found = discover_raw_files(raw_root, dataset=dataset, symbol=symbol, year=2025)
    assert len(found) == 1
    ingest_dataset(settings, dataset, symbol, 2025, sample=False, overwrite=False)
    out_path = (
        settings.lake_root
        / f"dataset={dataset}"
        / f"symbol={symbol}"
        / f"date={day}"
        / "part-0000.parquet"
    )
    assert out_path.exists()
    df = pl.read_parquet(out_path)
    assert set(["ts", "open", "high", "low", "close", "volume"]).issubset(df.columns)
    assert df.height == 2

