# Binance UM Daily Sync

This script keeps UM daily ZIPs up to date for:
- `aggTrades`
- `trades`
- `bookDepth`

It automatically:
- detects the latest day already present in your backtesting system (`raw_root` and `lake_root`)
- starts from the next missing day
- downloads to `raw_root` (`data/Binance_data` by default)
- verifies `.CHECKSUM`
- optionally ingests into lake and builds bars cache

## Script

`tools/binance_um_daily_sync.py`

Main CLI alias:

`bmxbt sync-binance-um`

## First run (if no local data)

```powershell
.\.venv\Scripts\python.exe tools/binance_um_daily_sync.py `
  --symbol BTCUSDT `
  --datasets aggTrades trades bookDepth `
  --market um `
  --bootstrap-start-date 2025-11-01
```

Equivalent:

```powershell
.\.venv\Scripts\bmxbt.exe sync-binance-um `
  --symbol BTCUSDT `
  --datasets aggTrades trades bookDepth `
  --market um `
  --bootstrap-start-date 2025-11-01
```

## Daily run

```powershell
.\.venv\Scripts\python.exe tools/binance_um_daily_sync.py `
  --symbol BTCUSDT `
  --datasets aggTrades trades bookDepth `
  --market um
```

Equivalent:

```powershell
.\.venv\Scripts\bmxbt.exe sync-binance-um `
  --symbol BTCUSDT `
  --datasets aggTrades trades bookDepth `
  --market um
```

## Dry run

```powershell
.\.venv\Scripts\python.exe tools/binance_um_daily_sync.py `
  --symbol BTCUSDT `
  --datasets aggTrades trades bookDepth `
  --market um `
  --dry-run `
  --no-ingest `
  --no-build-bars
```

## Windows Task Scheduler (daily 07:30 UTC example)

```powershell
schtasks /Create /F /SC DAILY /ST 07:30 /TN "CzTerminal_BinanceUM_DailySync" `
  /TR "E:\Cz_Terminal\.venv\Scripts\python.exe E:\Cz_Terminal\tools\binance_um_daily_sync.py --symbol BTCUSDT --datasets aggTrades trades bookDepth --market um"
```

## Linux cron (daily 07:30 UTC)

```bash
30 7 * * * /path/to/Cz_Terminal/.venv/bin/python /path/to/Cz_Terminal/tools/binance_um_daily_sync.py --symbol BTCUSDT --datasets aggTrades trades bookDepth --market um >> /path/to/Cz_Terminal/logs/binance_um_daily_sync.log 2>&1
```

## Notes

- Default end date is yesterday UTC (avoids partial current-day files).
- Use `--max-days N` to backfill in bounded chunks instead of one long run.
- Use `--checksum-mode optional` if you want to proceed when `.CHECKSUM` is temporarily unavailable.
- Use `--no-ingest --no-build-bars` if you only want ZIP download staging.
