# Project Log

This file records issues, root causes, and fixes. Add new entries at the top.

---

## 2025-12-29 - UI crash on 1m/5m backtests

Issue
- UI crashed with "Invalid index 0" / "Cannot convert undefined or null to object".

Symptoms
- Crash only after selecting 1m/5m timeframes.
- Stack trace pointed to `react-window` and `VirtualizedBlotterTable`.

Root cause
- `react-window` v2 API mismatch. The app used v1 props (`itemCount`, `itemSize`, children) while v2 requires `rowComponent`, `rowCount`, `rowHeight`, and `rowProps`.
- Large 1m/5m runs activated virtualization and hit invalid indices.

Fix
- Migrated virtualized tables to v2 API.
- Added guards for empty arrays before scrolling.

Files
- `frontend/src/components/backtest/VirtualizedResultsTable.jsx`
- `frontend/src/components/backtest/VirtualizedBlotterTable.jsx`

Verification
- Ran 1m/5m backtests; no crash; tables render.

---

## 2025-12-29 - Added app-wide log stream (UI)

Issue
- No centralized in-app log to track run lifecycle, API activity, and UI errors.

Fix
- Added log context with persistence to `localStorage`.
- Added Logs panel with filter/search/clear.
- Emitted logs from API client, backtest run flow, and error boundary.

Files
- `frontend/src/state/logContext.jsx`
- `frontend/src/utils/logging.ts`
- `frontend/src/components/LogsPanel.jsx`
- `frontend/src/components/LogsPanel.css`
- `frontend/src/components/PanelDrawer.jsx`
- `frontend/src/components/ErrorBoundary.jsx`
- `frontend/src/api/client.ts`
- `frontend/src/pages/BacktestTerminal.jsx`

Verification
- Opened Logs panel and confirmed run + API events appear.
