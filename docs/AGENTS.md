# AGENTS.md - How this repo is built (Codex Agent Mode)

This repository contains the full quant backtesting terminal:
- `frontend/` React UI
- `backend/py/` FastAPI API + engine
- `shared/` config
- `data/` local datasets and caches

## Operating Principles
- Correctness first, then performance, then ergonomics.
- Frontend calls backend only through the typed API client.
- Backend never contains UI logic; the engine is pure computation.
- All runs should be reproducible with a fixed seed.
- Avoid loading whole years into memory; scan only needed partitions.

## Required Workflow
1) Update docs first: README.md and the relevant file under `docs/`.
2) Keep API responses wrapped in the `ApiResponse` envelope.
3) Add or update tests when behavior changes.
4) Keep configs in `shared/config/config.yaml` as the single source of truth.

## Performance Rules
- Cache bars and derived arrays for repeat runs.
- Stream optimization results in batches.
- Do not store full trade lists for every sweep combo.

## Safety
- Never execute strategy code for parameter discovery.
- Only parse `# @param` annotations in the editor.

## Config Location
- Default file: `shared/config/config.yaml`
- Overrides: `DATA_ROOT`, `BMXBT_RAW_ROOT`, `BMXBT_LAKE_ROOT`, `BMXBT_CACHE_ROOT`, `BMXBT_JOURNAL_DB_PATH`, `BMXBT_DEPTH_LEVELS`, `BMXBT_TIMESTAMP_UNIT`, `BMXBT_SEED`, or `BMXBT_CONFIG`.
