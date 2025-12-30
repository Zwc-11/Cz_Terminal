# Architecture

## Overview
Cz Terminal is a three-layer system:
- Frontend: React terminal UI, charts, editor, and optimization views
- Backend API: FastAPI service that exposes typed, versioned endpoints
- Engine: pure Python backtest core (data models, execution, metrics, optimization)

## Component Diagram
```
[Frontend UI]
   |  HTTP/WS (typed client)
   v
[Backend API]  ->  [Engine]
   |                 |
   |                 +-- metrics, execution, optimization
   |
   +-- data IO (bars, caches)
```

## Data Flow
1) UI requests bars or runs from the backend.
2) Backend loads cached bars/footprints from `data/cache` (or builds if missing).
3) Engine executes the strategy in fast or full mode.
4) Backend streams results in batches to the UI (NDJSON) and stores run summaries.
5) UI renders heatmaps/tables and fetches full details only for selected runs.

## Boundaries
- Frontend communicates only via `frontend/src/api/client.ts`.
- Backend is UI-agnostic and only returns typed data payloads.
- Engine has no HTTP or framework dependencies; it is pure computation.

## Repo Layout
- `frontend/` React UI + typed API client
- `backend/py/` FastAPI service + engine integration
- `backend/py/src/bmxbt/engine/` core models, execution, metrics, optimization
- `shared/` config and shared assets
- `data/` local datasets and caches
- `docs/` design docs and guides
