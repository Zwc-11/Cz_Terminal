# Data Layout and Import

The replay engine uses local data from `DATA_ROOT` (no TradingView).
All paths are Windows-safe and Linux-safe.

## Configuration

Set the data root with one of:
- `DATA_ROOT` environment variable
- `BMXBT_CONFIG` pointing to a config file
- `shared/config/config.yaml`

Default layout:
```
data/
  Binance_data/     # raw ZIP files from Binance
  lake/             # normalized parquet (date partitions)
  cache/            # cached bars or derived features
```

## Supported Datasets

Binance USDT-M ZIPs:
- `trades` or `aggTrades`
- `bookDepth` snapshots
- Optional: `indexPriceKlines` (1m/5m/etc bars for reference)

## Lake Format

Normalized parquet stored as:
```
lake/
  dataset=trades/
    symbol=BTCUSDT/
      date=2025-01-01/
        part-0000.parquet
```

Trades schema:
- `ts` (int64 ms)
- `price` (float)
- `qty` (float)
- `side` (int: buy=1, sell=-1)

bookDepth schema (top N levels):
- `ts` (int64 ms)
- `bid_px_1`, `bid_qty_1`, ... `ask_px_1`, `ask_qty_1`

## Import

Use the ingest CLI or scripts to normalize ZIPs:
```
python -m bmxbt.cli ingest --dataset trades --symbol BTCUSDT --year 2025
python -m bmxbt.cli ingest --dataset bookDepth --symbol BTCUSDT --year 2025
```

The replay engine can read raw ZIPs directly as a fallback,
but parquet is faster and recommended for large runs.

## Coverage and Validation

Coverage is tracked in:
```
lake/_coverage/coverage.parquet
```

Use this to inspect missing days and validate completeness.
