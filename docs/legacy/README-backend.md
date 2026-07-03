# Personal Quant Terminal (Backend + Data)

Legacy doc from the pre-monorepo layout. The active frontend now lives in `frontend/`.

## Layout
- `backend/py` - Python services + CLI (`bmxbt`) + API (`bmxbt.api`)
- `backend/rust` - Optional Rust accelerators
- `shared/contracts` - API schemas and message formats
- `shared/config` - Default config + env templates
- `data/Binance_data` - Raw ZIPs (aggTrades/trades/bookDepth/indexPriceKlines; indexPriceKlines uses SYMBOL-1m-YYYY-MM-DD.zip)
- `data/lake`, `data/cache` - Parquet lake + caches (ignored by git)
- `docs` - Planning, architecture, how-to
- `tools/dev` - Dev helpers and Windows scripts

## Run Backend (CLI)
From repo root:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -U pip
pip install -e backend/py[dev]

# If bmxbt is not on PATH, use .\.venv\Scripts\bmxbt.exe
# Verify setup
bmxbt doctor --symbol BTCUSDT --year 2025

# Run tests
pytest backend/py/tests
```

Config lives in `shared/config/config.yaml` and uses forward slashes:
```yaml
data_root: "data"
raw_root: "data/Binance_data"
lake_root: "data/lake"
cache_root: "data/cache"
depth_levels: 20
timestamp_unit: "auto"
```
Environment overrides are supported via `DATA_ROOT`, `BMXBT_*` variables, or `BMXBT_CONFIG`.

Example rebuild (BTCUSDT):
```bash
.\.venv\Scripts\bmxbt.exe reset --yes
.\.venv\Scripts\bmxbt.exe doctor --symbol BTCUSDT --year 2025
.\.venv\Scripts\bmxbt.exe ingest --symbol BTCUSDT --year 2025 --datasets aggTrades,trades,bookDepth,indexPriceKlines
.\.venv\Scripts\bmxbt.exe build-bars --symbol BTCUSDT --year 2025 --base-tf 1s --tfs 1m,5m,15m,1h,4h
.\.venv\Scripts\bmxbt.exe plot-footprint --symbol BTCUSDT --date "2025-11-24" --tf 5m --tick-size 0.1 --bars 100 --annotate-mode count
.\.venv\Scripts\bmxbt.exe plot-bars --symbol BTCUSDT --start "2025-11-24" --end "2025-12-24" --tfs 1m,5m,15m,1h,4h
```

## Run Backend API
```bash
uvicorn bmxbt.api:app --host 0.0.0.0 --port 8000
```
Key endpoints:
- `GET /health`
- `GET /market/bars?symbol=BTCUSDT&start=YYYY-MM-DD&end=YYYY-MM-DD&tf=5m`
- `POST /runs` -> `{run_id}`
- `GET /runs/{id}/equity` / `metrics` / `trades` / `positions` / `blotter`
- `POST /runs/sweep` (beta)
- `WS /ws/runs/{id}`

Execution timing options: `next_open` (default) or `same_close`.

## Run Frontend
```bash
cd ../frontend
npm install
npm run dev
```
Then open http://localhost:5173

## Dev Helpers
- Make targets: `make backend-install`, `make backend-help`, `make backend-test`, `make frontend-dev`, `make reset-data`
- Windows scripts: `tools/dev/windows/*.bat`

## Roadmap
- Backtesting visible windows and workflow panels
- Algorithm writing/strategy editor windows
- Live trading adapters and broker connectors
- Research notebooks and scripts

## Docs
- `docs/ARCHITECTURE.md`
- `docs/START_GUIDE.md`
- `docs/CONTINUITY.md`
- `docs/AGENTS.md`
