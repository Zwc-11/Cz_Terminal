# Project Log

This file records issues, root causes, and fixes. Add new entries at the top.

---

## 2026-01-04 - Entry markers missing + entry prices hidden in blotter

Issue
- Chart only showed exit markers; entry markers were missing.
- Blotter did not clearly show entry prices for rows without a `price` field.

Root cause
- Entry markers were rendered below bars; on some zoom/scale states they were clipped, while exits were above-bar and visible.
- Blotter UI only rendered `price`, ignoring `entry_price`/`exit_price` fields from trade summaries.

Fix
- Render entry markers `inBar` and always merge trade markers with optional signal markers.
- Normalize blotter rows to populate `entry_price`/`exit_price` and display Entry/Exit columns in both virtualized and non-virtual tables.

Files
- `frontend/src/components/backtest/BacktestCharts.jsx`
- `frontend/src/components/backtest/BacktestOutputs.jsx`
- `frontend/src/components/backtest/VirtualizedBlotterTable.jsx`

Verification
- Pending: run a replay and confirm Entry markers appear and blotter shows Entry/Exit prices.

---

## 2026-01-02 - Oversized end-of-run fill + inflated PnL in blotter

Issue
- Blotter showed a massive final BUY fill (hundreds of BTC) with huge PnL, skewing metrics.

Root cause
- Max leverage and position mode were collected in the UI but not enforced in replay/bar engines, allowing runaway position scaling.
- The bar-based SecondPulse template always exited with a SELL, even when the entry was a SELL (short), which repeatedly increased short exposure.
- Trade reconstruction paired fills naively, producing incorrect trade-level metrics when scaling/reversing.

Fix
- Added `max_leverage`/`position_mode` to replay requests and enforced leverage caps in replay and bar-mode order application.
- Corrected SecondPulse (bar, minute hold) to track entry side and exit with the opposite order.
- Rebuilt trade reconstruction to handle scaling, partial closes, and reversals correctly.

Files
- `backend/py/src/bmxbt/api.py`
- `backend/py/src/bmxbt/engine/replay/models.py`
- `backend/py/src/bmxbt/engine/replay/engine.py`
- `frontend/src/pages/BacktestTerminal.jsx`
- `frontend/src/components/backtest/SweepPanel.jsx`
- `frontend/src/components/backtest/StrategyEditor.jsx`

Verification
- Pending: rerun the same date range and confirm final fill qty is capped by `max_leverage`, and trade metrics remain stable.

---

## 2026-01-03 - Sweep selection runs produced empty blotter/metrics

Issue
- Clicking a sweep combination sometimes produced a run with no results (empty blotter/metrics).

Root cause
- `executeRun` replaced all params with the sweep row params; missing params (like `allow_short`) caused runtime `NameError` inside the strategy and the bar worker crashed without reporting.
- Bar replay loop had no exception guard, so failures were silent and left progress stuck at 0%.

Fix
- Merge sweep params onto defaults so missing params are supplied.
- Wrap bar replay loop in a try/except and mark the run as `error` with a progress update.

Files
- `frontend/src/pages/BacktestTerminal.jsx`
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: click a sweep row with a missing param and confirm the run completes or surfaces a clear error.

---

## 2026-01-03 - Bar replay NameError on `_cap_order_qty`

Issue
- Bar replay failed with `name '_cap_order_qty' is not defined`.

Root cause
- Helper was defined only in some nested scopes; the bar replay path resolved the name before definition in the running server.

Fix
- Hoisted `_cap_order_qty_for_bar` to module scope and used it in both bar replay and bar sweep.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: restart backend and rerun a bar replay; expect no NameError and results written.

---

## 2026-01-03 - UI crash due to unsorted markers

Issue
- Chart crashed with `Assertion failed: data must be asc ordered by time` when setting markers.

Root cause
- Trade-derived markers were not sorted; when trades arrived out of order the marker list violated the chart ordering constraint.

Fix
- Sort trade markers by time (stable tie-breaker) before calling `setMarkers`.

Files
- `frontend/src/components/backtest/BacktestCharts.jsx`

Verification
- Pending: rerun a backtest with trade markers and confirm no chart assertion.

---

## 2026-01-02 - Event bin lock + V1 Mom+MR params wired

Issue
- Backtests/sweeps could fail with `[WinError 32]` while writing `...bin.tmp` when multiple runs hit the same date range.
- Optimization heatmap looked uniform because the template did not actually use `fast_period/slow_period`.

Root cause
- Event bin writes were not synchronized; concurrent builds tried to delete/replace the same temp file.
- The V1 Mom+MR template still used fixed window sizes (20/5/20), so sweep params had no effect.

Fix
- Added a lock file around event-bin builds, reusing completed bins and avoiding concurrent temp writes.
- Updated the V1 Mom+MR template to compute momentum/mean using `fast_period` and `slow_period`.

Files
- `backend/py/src/bmxbt/engine/replay/bin_writer.py`
- `frontend/src/components/backtest/StrategyEditor.jsx`

Verification
- Pending: rerun backtest/sweep on the same range; expect no WinError and visible heatmap variance after reselecting template.

---

## 2026-01-02 - Sweep selection showed empty blotter/metrics

Issue
- Clicking a sweep combination showed empty blotter/metrics for a long time.

Root cause
- Selection always triggered a full replay (event-level) run, which can take minutes for large date ranges. Results are only available when replay completes, so the UI looked empty.

Fix
- Added a bar-mode replay worker and a `mode` flag on `/replay/run`.
- Sweep row selection now uses `mode=auto`: on_bar strategies run a fast bar replay; event-driven strategies still use full replay.

Files
- `backend/py/src/bmxbt/api.py`
- `frontend/src/pages/BacktestTerminal.jsx`

Verification
- Pending: click a sweep row on an on_bar strategy and confirm blotter/metrics populate quickly.

---

## 2026-01-02 - Bar-mode replay left positions open (no trades)

Issue
- Some bar-mode runs showed a single BUY fill, empty trades, and 0 win/loss stats.

Root cause
- Bar replay did not auto-flatten open positions at the end of the run, leaving unmatched fills.

Fix
- Auto-close any open position at the final bar price in bar replay and bar sweeps.
- This produces a complete entry/exit pair so trades + PnL metrics are populated.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: rerun a bar-mode selection and confirm trades/metrics are populated.

---

## 2026-01-02 - Outputs cards not using full height

Issue
- Metrics/Logs panels left large unused space inside their cards.

Root cause
- `max-height` caps prevented panels from expanding to the full card height.

Fix
- Switched to flex growth with `min-height: 0` so content fills the card and scrolls as needed.

Files
- `frontend/src/components/backtest/BacktestOutputs.css`

Verification
- Pending: confirm Metrics/Logs expand to full card height.

---

## 2026-01-02 - Metrics percent display confusion

Issue
- Metrics panel showed fractional values (e.g., `0.15`) without context, which looked like a data error.

Fix
- Display percent-based metrics (`total_return`, `max_drawdown`, `win_rate`, `cagr`, `exposure_time`) as percentages in the UI.

Files
- `frontend/src/components/backtest/BacktestOutputs.jsx`

Verification
- Pending: confirm metrics render with `%` suffix.

---

## 2026-01-01 - C++ bridge orders always BUY + bool params showing 0/1

Issue
- Blotter showed only BUY fills; PnL/position stayed 0.
- Sweep params sometimes rendered `allow_short` as `0` instead of `true/false`.

Root cause
- The Python strategy bridge emits numeric sides (`1/-1`), but the C++ engine only parsed string sides, defaulting to BUY.
- Strategy param parser treated numeric bools as invalid, returning `None` and leaving UI with numeric leftovers.

Fix
- C++ engine now accepts numeric `side` values in bridge JSON (`<0` => SELL).
- Strategy param coercion accepts numeric 0/1 for bools; sweep UI normalizes bool defaults.

Files
- `engine_cpp/src/replay_engine.cpp`
- `backend/py/src/bmxbt/strategy_parser.py`
- `frontend/src/components/backtest/SweepPanel.jsx`

Verification
- Pending: rebuild C++ engine and rerun a replay; expect SELL fills and non-zero PnL.

---

## 2026-01-01 - Optimization sweep missing `request` query error

Issue
- Optimization Sweep returned `{"detail":[{"type":"missing","loc":["query","request"]...}]}`.

Root cause
- Some clients were issuing GET-based streaming requests without a JSON body; FastAPI interpreted the payload as a required query param named `request`.

Fix
- Added GET+POST compatibility for optimization and replay sweeps, accepting payload from either JSON body or `request` query param, and returning a clear 400 when missing.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: run a sweep; stream should start regardless of POST/GET client.

---

## 2026-01-01 - Sweep progress + ETA visibility

Issue
- Sweep UI showed "Running N combinations" with no ETA or last-update indicator, making it unclear if the run was stuck.

Fix
- Added progress bar, completed/total counter, ETA estimate, and "last update" timer in the sweep header.

Files
- `frontend/src/components/backtest/SweepPanel.jsx`
- `frontend/src/components/backtest/SweepPanel.css`

Verification
- Pending: run a sweep and confirm progress/ETA updates every second.

---

## 2026-01-01 - Removed unused use_ema param from V1 Mom+MR

Issue
- The template exposed `use_ema`, but the strategy never used it, inflating sweep combos and confusing parameter lists.

Fix
- Removed `use_ema` from the V1 Mom+MR template params.

Files
- `frontend/src/components/backtest/StrategyEditor.jsx`

Verification
- Pending: reselect V1 Mom+MR and confirm the sweep panel no longer lists `use_ema`.

---

## 2026-01-01 - Replay sweep stuck at 0% for bar strategies

Issue
- Replay sweep for on_bar strategies appeared stuck at 0% because each combo ran full event replay over trades + snapshots.

Fix
- Added an auto bar-sweep path for strategies that only define `on_bar`, using cached bars and simplified market fills.
- Replay sweep now uses event-driven engine only when `on_trade/on_snapshot` is present or mode is forced to replay.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: run a sweep with V1 Mom+MR and confirm progress advances quickly.

---

## 2026-01-01 - Sweep stalls near completion + no live heatmap

Issue
- Sweep stalled at 15/16 combos and UI showed no heatmap until completion.

Fix
- Added per-combo timeout (env `BMXBT_SWEEP_COMBO_TIMEOUT_S`, default 600s) and stopped waiting on hung futures.
- Plot now renders partial heatmap while running (spinner overlay instead of blocking the plot).
- Results table shows partial results during an active sweep.

Files
- `backend/py/src/bmxbt/api.py`
- `frontend/src/components/backtest/SweepPanel.jsx`
- `frontend/src/components/backtest/SweepPanel.css`

Verification
- Pending: run a sweep and confirm partial heatmap renders and sweep completes even if a combo stalls.

---

## 2026-01-01 - Sweep batches dropped (combo_id type + JSON serialization)

Issue
- Replay sweep often stopped at N-1 combos and heatmap stayed empty; run button re-enabled.

Root cause
- Replay sweep batch rows use numeric `combo_id`, but the frontend schema expected a string, so every batch was discarded.
- Some numeric types (e.g. numpy/Polars scalars) were not JSON serializable, which could terminate the stream.

Fix
- Allow numeric combo_id in the schema and guard search logic.
- Added a JSON default encoder to coerce numpy/Polars scalars into native values.

Files
- `backend/py/src/bmxbt/api.py`
- `frontend/src/api/schemas.ts`
- `frontend/src/components/backtest/SweepPanel.jsx`

Verification
- Pending: run a sweep and confirm batches populate results + heatmap.

---

## 2026-01-01 - V1 Mom+MR template only accumulated longs

Issue
- Sample MA strategy could keep adding longs without closing, resulting in BUY-only blotter.

Root cause
- The template was stateless; it never tracked current position, so it could stack buys and never emit closes.

Fix
- Added a simple position state to the template, emitting closes on opposite signals and allowing shorts when enabled.

Files
- `frontend/src/components/backtest/StrategyEditor.jsx`

Verification
- Pending: run the template and confirm SELL fills appear.

---

## 2026-01-01 - C++ blotter missing PnL/position (BUY-only display)

Issue
- Blotter rows from C++ runs showed only BUY side and missing PnL/position columns.

Root cause
- C++ engine writes blotter.jsonl with only ts/side/qty/price/fee; no PnL/position fields.
- UI renders `--` for missing fields, and it was hard to verify exits.

Fix
- Post-process C++ blotter rows in `_cpp_worker` using the Python PortfolioState.
- Inject per-fill `pnl` and `position`, and populate `positions` series for metrics.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: rerun a C++ replay and confirm blotter shows PnL/position and sells.

---

## 2026-01-01 - Replay speed tuning (decision interval + mmap)

Issue
- Event-driven `on_trade` strategies run slower due to Python callback overhead.

Fix
- Added a separate "Decision Interval" control so users can run bar-based strategies at 1s/5s cadence while keeping chart timeframe at 1m/5m, enabling the C++ engine for faster execution.
- Enabled C++ engine mmap reads by default (`BMXBT_CPP_MMAP=1`) for faster binary decoding.
- Added a bar-based second-level template to demonstrate fast, non-HFT entries with multi-minute holds.

Files
- `frontend/src/components/backtest/RunControls.jsx`
- `frontend/src/pages/BacktestTerminal.jsx`
- `frontend/src/components/backtest/SweepPanel.jsx`
- `frontend/src/components/backtest/StrategyEditor.jsx`
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: run a 4-day replay with `Decision Interval=1s` and a bar-based strategy; compare ev/s to on_trade.

---

## 2026-01-01 - Replay progress stuck at 0% during event-bin build

Issue
- Replay runs showed `0%` / `0 ev/s` while building event bins for new date ranges.

Root cause
- C++ runs build event bins synchronously without progress updates, so the SSE stream had no progress file to read until the engine started.

Fix
- Added progress updates during bin build (stage `build` / `build_complete`).
- Added UI stage display so users see whether the run is building or replaying.

Files
- `backend/py/src/bmxbt/engine/replay/bin_writer.py`
- `backend/py/src/bmxbt/api.py`
- `frontend/src/pages/BacktestTerminal.jsx`
- `frontend/src/components/backtest/RunControls.jsx`
- `frontend/src/state/runContext.jsx`

Verification
- Pending: run a new date range and confirm progress moves during bin build.

---

## 2026-01-01 - Optimization sweep request rejected (missing timeframe)

Issue
- Sweep panel returned `Field required` errors when running replay sweeps.

Root cause
- Replay sweep payload omitted `dataset.timeframe`, but backend schema requires it.

Fix
- Included `dataset.timeframe` in replay sweep payload.

Files
- `frontend/src/components/backtest/SweepPanel.jsx`

Verification
- Pending: run a replay sweep and confirm NDJSON stream starts.

---

## 2026-01-01 - Replay progress stuck + 0 bars from C++ event bin

Issue
- Replay showed tiny percent (e.g., `1e-10%`), `0 ev/s`, and produced zero bars/fills.

Symptoms
- Progress `total_events_est` was astronomically large.
- C++ replay completed fast but `equity.jsonl` and `blotter.jsonl` were empty.

Root cause
- C++ `FileHeader` struct was not packed, so header reads were offset by 4 bytes.
- This corrupted the event_count and shifted record decoding, causing trade events to be misread.

Fix
- Packed `FileHeader` to 1-byte alignment and added a size assert (36 bytes).
- This restores correct header reads, event counts, and trade parsing.

Files
- `engine_cpp/src/replay_engine.cpp`

Verification
- Pending: rebuild C++ engine and rerun a replay to confirm non-zero bars/fills.

---

## 2026-01-01 - UI shows empty blotter/metrics after replay completes

Issue
- UI completed a replay run but blotter/metrics stayed empty.

Symptoms
- Run completed with 100% but "No metrics yet" and empty blotter table.

Root cause
- `/replay/results` only read from in-memory `REPLAY_RUNS`.
- If the backend restarted or the run state was missing, results on disk were ignored and 404'd.

Fix
- `/replay/results` now falls back to `data/runs/<run_id>/result.json` even when `REPLAY_RUNS` is empty.

Files
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: rerun a replay and confirm metrics/blotter load after completion or server restart.

---

## 2026-01-01 - C++ replay stops early / 0% progress on long ranges

Issue
- Long-range runs (e.g., through 2025-12-26) completed instantly and showed `0%` / `0 ev/s`.

Symptoms
- `progress.json` showed `total_events_est: 0`.
- `data/events/..._d20.bin` header had `event_count=0` despite large file size.

Root cause
- Event binary was partially written (header never rewritten) and reused on subsequent runs.
- `_cpp_worker` treated existing bins as valid and skipped rebuilding.

Fix
- Event bin writer now writes to a temp file and atomically replaces the final path.
- `_cpp_worker` validates event bin header + file size and rebuilds if incomplete.

Files
- `backend/py/src/bmxbt/engine/replay/bin_writer.py`
- `tools/build_event_bin.py`
- `backend/py/src/bmxbt/api.py`

Verification
- Pending: rerun long-range replay and confirm non-zero total_events_est and full run.

---

## 2026-01-01 - Replay results not loaded when stream ends unexpectedly

Issue
- SSE disconnect could prevent `/replay/results` fetch, leaving UI empty.

Fix
- Client now loads results when progress stage is `complete` or when stream disconnects.
- This ensures blotter/metrics populate even if the SSE "complete" event is missed.

Files
- `frontend/src/pages/BacktestTerminal.jsx`

Verification
- Pending: run replay and confirm metrics/blotter appear even after stream disconnect.

---

## 2026-01-01 - UI error: drawdown_pct expected number, received null

Issue
- UI showed `data.equity.0.drawdown_pct Expected number, received null`.

Root cause
- `EquityPoint.drawdown_pct` is optional, but FastAPI serialized it as `null` when missing.
- Zod schema accepts `number | undefined`, not `null`, so `/replay/results` failed validation.

Fix
- Excluded `None` fields in `/replay/results` responses so missing `drawdown_pct` is omitted.
- Made frontend schema accept `null` drawdown fields to avoid hard failures on legacy payloads.

Files
- `backend/py/src/bmxbt/api.py`
- `frontend/src/api/schemas.ts`

Verification
- Pending: rerun replay and confirm results load without schema error.

---

## 2026-01-01 - Replay strategy cadence confusion (bar vs trade)

Issue
- Users expected per-trade decisions but the default strategy runs on 5m bars.

Root cause
- C++ Python bridge only supports `on_bar`, so strategies trade on bar closes when using the C++ engine.

Fix
- If a Python strategy defines `on_trade` or `on_snapshot`, the backend now forces the Python replay engine (which supports event callbacks).
- Blotter timestamps now render with seconds and milliseconds for clarity.

Files
- `backend/py/src/bmxbt/api.py`
- `frontend/src/components/backtest/BacktestOutputs.jsx`

Verification
- Pending: run a strategy with `on_trade` and confirm per-trade callbacks execute.

---

## 2026-01-01 - Backend startup failure on Python 3.14

Issue
- `uvicorn bmxbt.api:app` failed with `ModuleNotFoundError: pydantic_core._pydantic_core`.

Symptoms
- Backend crashed during import on Python 3.14.

Root cause
- Python 3.14 is not supported by required native wheels (pydantic-core/polars).
- The repo allowed any Python >=3.11, so a 3.14 venv silently installed incompatible deps.

Fix
- Restricted backend `requires-python` to `>=3.11,<3.13`.
- Added an early runtime guard in `bmxbt.__init__` with a clear error message.
- Updated README quickstart + backend README to specify Python 3.11/3.12.

Files
- `backend/py/pyproject.toml`
- `backend/py/src/bmxbt/__init__.py`
- `README.md`
- `backend/py/README.md`

Verification
- Not run locally (requires recreating venv with Python 3.11/3.12).

---

## 2025-12-30 - C++ replay engine: fill models + perf parity

Issue
- C++ replay scaffold only supported market orders, no queue-aware limit fills, and perf reports lacked detail.

Symptoms
- Limit orders from Python bridge were ignored or never filled.
- No per-stage timing for decode/replay/strategy/sink in C++ runs.

Root cause
- C++ engine lacked order state, fill model logic, and perf instrumentation.

Fix
- Added order state tracking with queue estimates and limit fill models (optimistic/conservative/probabilistic).
- Added latency support, deterministic RNG, cancel/replace command handling, and detailed perf.json output.

Files
- `engine_cpp/src/replay_engine.cpp`
- `engine_cpp/include/engine.hpp`
- `backend/py/src/bmxbt/api.py`
- `backend/py/src/bmxbt/strategy_bridge.py`
- `engine_cpp/README.md`

Verification
- Pending: rebuild C++ engine and run a replay to confirm perf.json and limit fills.

---

## 2025-12-30 - Market fill models + split binary merge

Issue
- Replay needed MID/TOP/DEPTH market fills and C++ merge of split binaries.

Fix
- Added market fill options with optional bps slippage for replay.
- Added `--split` output in `tools.build_event_bin` and C++ merge via `--trades/--snapshots`.
- Added `--trade-through` and `--mmap` options for C++ replay.

Files
- `engine_cpp/src/replay_engine.cpp`
- `engine_cpp/README.md`
- `tools/build_event_bin.py`
- `backend/py/src/bmxbt/engine/replay/execution.py`
- `backend/py/src/bmxbt/api.py`
- `frontend/src/components/backtest/RunControls.jsx`
- `frontend/src/pages/BacktestTerminal.jsx`
- `docs/data.md`
- `docs/api.md`
- `docs/execution-model.md`
- `docs/market-replay.md`

Verification
- `python -m pytest backend/py/tests` (pass)
- `cmake --build engine_cpp/build --config Release` (pass)

---

## 2025-12-31 - BookDepth ingest + replay benchmarks

Issue
- Replay benchmarks reported 0 events because bookDepth was not ingested into the parquet lake.

Fix
- Ingested `bookDepth` ZIPs into `data/lake`.
- Re-ran replay benchmark in the actual data range (2025-11-01..2025-11-02).
- Built a C++ event bin and validated C++ replay output + perf.json.

Verification
- `python -m tools.ingest --dataset bookDepth --symbol BTCUSDT --year 2025`
- `python backend/py/scripts/bench_replay.py --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02 --bar-interval 1m`
- `python -m tools.build_event_bin --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02 --out data/events/BTCUSDT.bin`
- `engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --output data/runs/CPP-BENCH --bar-interval-ms 60000 --mmap`

---

## 2025-12-29 - Replay run error: on_bar signature mismatch

Issue
- Run Backtest shows: `on_bar() takes 1 positional argument but 4 were given`.

Symptoms
- Error banner appears immediately after starting replay runs.
- Default editor strategy defines `on_bar(bars)` only.

Root cause
- Replay engine always invoked `on_bar(bar, market, portfolio, orders)` (and other callbacks with 4 args).
- Legacy strategies in the editor expect single-argument signatures, causing a TypeError.

Fix
- Added a signature-aware strategy adapter that calls callbacks with the arity they accept.
- When a strategy defines `on_bar(bars)`, the replay engine now passes the bar history list to preserve legacy behavior.

Files
- `backend/py/src/bmxbt/engine/replay/engine.py`

Verification
- Not run locally (requires UI run). Re-run Backtest to confirm error banner is gone.

---

## 2025-12-29 - Chart crash: duplicate timestamps in series data

Issue
- UI crash with `Assertion failed: data must be asc ordered by time` from `lightweight-charts`.

Symptoms
- Crash when starting replay runs; stack pointed to `BacktestCharts.jsx` `setData`.

Root cause
- Replay bar stream + cached bars produced duplicate timestamps.
- `lightweight-charts` requires strictly increasing time (no duplicates).

Fix
- De-duplicate series data by timestamp before calling `setData`.
- Applied to candles, volume, and equity/drawdown series.

Files
- `frontend/src/components/backtest/BacktestCharts.jsx`

Verification
- Not run locally (requires UI run). Re-run Backtest to confirm no chart crash.

---

## 2025-12-29 - Replay stream errors / stalls under fast clicking

Issue
- SSE occasionally disconnected (“run stream error”) and runs could report 0 ev/s intermittently.

Symptoms
- UI relied on per-event SSE (fills/bars/equity), causing heavy payloads and disconnects.
- Progress stalls were hard to diagnose without timing instrumentation.

Root cause
- Replay used an in-memory queue and per-event SSE; the UI could not keep up, causing backpressure and disconnects.

Fix
- Added a lightweight perf tracker (decode/strategy/replay/sink/RSS).
- Engine writes `data/runs/<run_id>/progress.json` heartbeats; SSE now polls that file (progress-only).
- Results are fetched after completion via `/replay/results`.

Files
- `backend/py/src/bmxbt/engine/replay/perf.py`
- `backend/py/src/bmxbt/engine/replay/engine.py`
- `backend/py/src/bmxbt/api.py`
- `frontend/src/pages/BacktestTerminal.jsx`
- `frontend/src/api/client.ts`
- `frontend/src/api/schemas.ts`

Verification
- Not run locally (requires UI run). Re-run Backtest; progress should update without stream errors.

---

## 2025-12-29 - Windows progress heartbeat write failure

Issue
- Red error: `[WinError 5] Access is denied` when writing `progress.json`.

Symptoms
- Backtest starts, then error appears; progress heartbeat fails to update.
- Error points to `progress.tmp -> progress.json` rename.

Root cause
- On Windows, replacing an existing file can fail if the reader (SSE poller) has it open.

Fix
- Updated `_atomic_write_json` to use unique temp files and fall back to direct overwrite when rename fails.
- Added small retry with backoff to avoid transient file locks.

Files
- `backend/py/src/bmxbt/api.py`
- `backend/py/src/bmxbt/engine/replay/cli.py`

Verification
- Not run locally (requires UI run). Re-run Backtest and confirm no access denied error.

---

## 2025-12-30 - Binary event builder wrote 0 events

Issue
- `tools.build_event_bin` produced an empty `.bin` file and the C++ engine replayed 0 events.

Symptoms
- Output: `[event_bin] wrote 0 events`
- C++ engine reported `done events=0`.

Root cause
- Requested date range did not overlap available lake coverage; the builder silently proceeded.

Fix
- Added automatic range clamping to available coverage (from `_coverage` or lake paths).
- Added a flag `--no-auto-range` to force failure instead of clamping.

Files
- `tools/build_event_bin.py`
- `engine_cpp/README.md`
- `docs/data.md`

Verification
- Not run locally (requires CLI run). Re-run `tools.build_event_bin` and confirm non-zero events.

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
