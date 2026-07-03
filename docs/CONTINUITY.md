# CONTINUITY.md - Design decisions + how to resume work

## Product Goal
Deliver a production-grade, Bloomberg-like quant backtest terminal with fast optimization and safe strategy parameter discovery.

## Current State
- Frontend and backend are in this repo (`frontend/`, `backend/py/`).
- API responses are versioned and wrapped in `ApiResponse`.
- Strategy parameter parsing uses `# @param` annotations only.
- Optimization sweeps stream NDJSON batches with bounded concurrency.

## Config
- File: `shared/config/config.yaml`
- Keys: data_root, raw_root, lake_root, cache_root, depth_levels, timestamp_unit, seed
- Env overrides: `DATA_ROOT`, `BMXBT_RAW_ROOT`, `BMXBT_LAKE_ROOT`, `BMXBT_CACHE_ROOT`, `BMXBT_DEPTH_LEVELS`, `BMXBT_TIMESTAMP_UNIT`, `BMXBT_SEED`, `BMXBT_CONFIG`

## Data Layout
- Sample data for CI: `data/sample`
- Cache layout:
  - Bars: `data/cache/bars/symbol={symbol}/tf={tf}/year={year}/part-*.parquet`
  - Footprint: `data/cache/footprint/symbol={symbol}/tf={tf}/tick={tick}/year={year}/part-*.parquet`

## Engine Boundaries
- Engine lives under `backend/py/src/bmxbt/engine/`.
- API layer is FastAPI only; no UI or rendering logic.
- Frontend consumes data only via `frontend/src/api/client.ts`.

## Resume Checklist
1) Verify config and sample data with `python tools/dev/generate_sample_data.py`.
2) Run backend tests: `python -m pytest backend/py/tests`.
3) Run frontend E2E: `cd frontend && npm run test:e2e`.
4) If optimization changes, update `docs/optimization.md` and add/adjust tests.
