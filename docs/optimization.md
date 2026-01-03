# Optimization

## Goals
- Scale to large grids without freezing the UI.
- Stream incremental results instead of waiting for full completion.
- Keep memory bounded by storing only aggregate metrics per combo.

## Execution Strategy
- The backend runs a bounded worker pool (CPU cores - 1 by default).
- Grid results stream in batches (default chunk size: 10 combos).
- Aggregated metrics only; full trade lists are fetched on demand for the best or selected run.
- Sweeps are capped server-side (`BMXBT_SWEEP_MAX_COMBOS`, default 20k) to avoid runaway memory use.
- Top-K results are persisted to `data/runs/SWEEP-*/topK/topk.json` for quick drill-down.

## Heatmap First
- Heatmap is the default visualization and computed immediately.
- 3D surface is optional and computed only when selected.
- 3D view is automatically downsampled and disabled for very large grids.

## Caching
- Bars are cached per symbol/timeframe/year.
- Indicator arrays can be reused across combos when applicable (e.g., MA periods).

## API Endpoints
- `POST /api/optimize/grid` returns a full batch result (small sweeps).
- `POST /api/optimize/grid/stream` streams NDJSON batches for large sweeps.
- `POST /runs/sweep` is a legacy sweep endpoint (kept for compatibility).

## Frontend Behavior
- The optimizer UI consumes streamed batches and renders incrementally.
- Large tables are virtualized to keep memory stable.
- Aborted runs do not update state when a newer run has started.
- UI batches incoming rows to avoid render thrash on large sweeps.
