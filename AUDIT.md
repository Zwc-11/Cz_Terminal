# Cz_Terminal — Full Engineering Audit

Date: 2026-07-04. Auditor role: quant systems architect / backtesting engine auditor / brutal code reviewer.
Method: full repo inventory, sandbox build + test run, line-level read of every engine-critical file, numerical verification of suspected bugs.

Guiding question throughout: **"Where can this system accidentally create fake alpha?"**

---

## PHASE 1 — Repository inventory

Totals: 22,702 files on disk; **624 tracked by git**; 126 GB local `data/` (untracked, correct); 13 GB `Backtesting/` (results mostly untracked); 38,280 lines of Python across 217 files; 44 JSX; 8 C++ files (~1,600 LOC); 4 Rust files (159 LOC); 5 git commits total.

### Top-level map and classification

| Path | Classification | Verdict |
|---|---|---|
| `backend/py/src/bmxbt/` | Core engine + API (gen 2, the "platform") | Live, canonical |
| `Backtesting/` | Research sprawl (gen 3, most recent work) | Live, but structurally rotten (see `module_support.inject`) |
| `MLtraining/ms_sop21_logit_binance/` | Online ML paper-trading system | Live, best microstructure code in repo, disconnected from everything else |
| `engine_cpp/` | C++20 replay engine + trading-memory scaffolding | Half-wired; **committed build binaries** |
| `backend/rust/rust/bmxbt_rs/` | Rust pyo3 kernel (159 LOC, 2 functions) | Rust theater (see Phase 7) |
| `frontend/` | React 19 + Vite terminal UI | Live, decent |
| `apps/` | 3 README stubs | Dead scaffolding — delete or build |
| `shared/` | config.yaml + contracts README | Mostly aspirational ("contracts" is a README, not contracts) |
| `sql/` | trading_memory schema + views | Live (journal feature) |
| `tools/` | ingest/sync/sample-data/health-check scripts | Live |
| `docs/` | 24 docs | Mixed: some honest, some describe features that don't exist |
| `data/` | 126 GB lake/raw/cache/runs | Untracked except sample scaffolding — correct |
| `Microsoft/` | **Accidentally committed PowerShell ModuleAnalysisCache** | Junk — remove from history |
| `catboost_info/` (root + Backtesting) | CatBoost scratch output | Junk in repo root |
| `tmp/` | 29 MB scratch (dynamic-grid paper code) | Untracked, fine, but confusing |
| `LOGBOOK.md` | 28 KB engineering journal | Genuinely good practice |
| `.env` | Deepcoin API credentials | **Untracked (good)** but lives in repo root on a machine that also runs `exec()` on strategy code |

### File-by-file classification of the Python core

**Core engine (backend/py/src/bmxbt):**
- `engine/replay/engine.py` (670) — event-driven replay engine, the real one. Core engine.
- `engine/replay/execution.py` (268) — order lifecycle + fill models. Core engine, perf-critical.
- `engine/replay/event_stream.py` (208) — parquet/zip → event iterators + 2-way merge. Core engine, **the #1 performance bottleneck**.
- `engine/replay/models.py` (109), `market_state.py` (95), `portfolio.py` (81), `recorder.py`, `metrics.py`, `perf.py`, `bin_writer.py` (197), `cli.py` (201) — core engine support.
- `backtest/engine.py` (194) — vectorized order-executor backtest. Core engine, **contains the as-of-backwards fill bug**.
- `backtest/streaming_engine.py` (804) — a SECOND event engine. **Redundant, worse, half-dead** (order book path never fed). Recommend delete.
- `backtest/strategies.py` (272) — MA crossover + metrics. Strategy logic; same-close fill bias.
- `backtest/metrics.py` (122) — metrics. Wrong annualization for replay equity (see Phase 4).
- `engine/optimization.py` (449) — grid sweep. **Hardcoded to MA crossover regardless of user strategy.** Perf-critical, currently GIL-bound thread pool.
- `execution/model.py` (80) — market-order book walk, Rust bridge.
- `risk/engine.py` (244), `risk/models.py` — real-time risk modes. Works; "toxicity" metric is invented, thresholds unit-fragile.

**API/backend:** `api.py`, `http/routers/*` (backtest_runs, market_data, optimization, replay, streaming, trading_memory, deepcoin_account), `http/contracts.py` (496), `http/runtime.py` (186, includes C++ engine discovery + in-memory `RUNS` store), `http/replay_workers.py` (522, subprocess orchestration), `http/replay_sweep.py`, `http/backtest_utils.py`, `http/strategy_service.py`, `api_helpers.py`, `terminal_router.py` (473), `wallet_tracker_router.py` (945 — **scope creep**: on-chain wallet watching inside a backtesting backend).

**Data pipeline:** `io/ingest.py` (332), `io/discover.py`, `io/scan.py`, `io/coverage.py`, `io/sample.py`, `io/binance_um_sync.py` (467), `config.py` (136), `utils.py`.

**Features/viz:** `features/bars.py` (bars stamped at **open time** — load-bearing fact for Phase 4), `features/footprint.py`, `viz/*`.

**Trading memory (journaling):** `trading_memory/repository.py` (749), `service.py` (647), `models.py`, `snapshot_renderer.py`, `deepcoin_sync.py` + `sql/*.sql`. Self-contained, decently tested (largest test file, 614 lines).

**Research pipeline (Backtesting/):**
- `quality_full_dataset/` — pipeline.py (1018), walkforward.py (732), quality_search.py (790), features.py (619), positioning.py (523), scoring.py (398), execution.py (309), entry_methods.py (220), reporting.py (344), shared.py (327), module_support.py, runner.py. **All glued together by `inject(globals(), ...)` — a 4,000-line implicit monolith with invisible imports.**
- `strategies/*/build_signals.py` — crypto_only_papers (509), jump_style_alpha (695), nn_trading (400), explainable_microstructure (350), lasso_factor (256). Strategy logic.
- `common/agg_trade_event_replay.py` (191) — THIRD execution engine (numpy trade-stream replay). `replay_runner.py` (129), `replay_signal_strategy.py` (94) — bridge into bmxbt replay.
- `runners/run_*.py` (8 files, 300–800 lines each) — orchestration with heavy copy-paste duplication.
- `analysis/plot_*.py` (4 files, ~1,600 LOC) — matplotlib reporting.
- `research/papers/` — **arXiv paper PDFs, tarballs, and 300 PNG chart dumps committed to git** (~10s of MB). Should be pointers, not payloads.

**ML:** `MLtraining/ms_sop21_logit_binance/` — main.py (800), microstructure/features.py (422), market/orderbook.py (387, L2 snapshot+diff with update-id continuity), execution/paper_broker.py (300), strategy/sop_state_machine.py (185), model/online_logistic.py (117), calibration.py (94), labels.py (triple-barrier, online), tests (3 files).

**Dead/duplicate/unclear:**
- `backtest/streaming_engine.py` — duplicate engine, book path dead. Delete.
- `apps/` — dead.
- `shared/contracts/` — README only; the actual contracts are `http/contracts.py` + `frontend/src/api/schemas.ts` (duplicated by hand, no codegen).
- `Backtesting/Backtesting/` — nested leftover results dir from a botched move (REFACTOR_NOTES admits it).
- Legacy shims `Backtesting/run_paper_strategies.py` etc. — kept for CI; fine short-term.
- `data/runs/replay_breakout_ls_strategy.py` — strategy source living inside the data dir. Unclear ownership.
- Three separate execution/accounting implementations (replay ExecutionEngine + PortfolioState, streaming_engine, SimplePortfolio in agg_trade_event_replay) + a fourth in MLtraining paper_broker. Four accounting codebases, none share tests.

---

## PHASE 2 — Build and run audit

What I did in a Linux sandbox (Python 3.10 only available; repo pins `>=3.11,<3.13`):

```
uv venv /tmp/venv310 && uv pip install polars==0.20.31 "numpy<2.3" pyarrow pydantic fastapi httpx pytest duckdb python-dotenv pyyaml typer click uvicorn
PYTHONPATH=backend/py/src python -m pytest backend/py/tests -q   # → 54 passed in 2.63s
ruff 0.8.1 check backend/py/src backend/py/tests                  # → All checks passed
```

**What worked:** backend test suite (54 tests, all green, fast), ruff clean, package imports fine even on 3.10 (the 3.11 floor is softer than pyproject claims). CI YAML is coherent; the `py_compile` shim targets exist.

**What failed / couldn't run here:** frontend `npm ci` + Playwright (not attempted in sandbox; e2e needs the vite dev server per `playwright.config.js` — verify whether the two spec files stub the backend; if they hit live endpoints CI is data-dependent), C++ build (needs cmake+compiler; **a prebuilt `replay_engine.exe`, `.obj`, `.dll`, `CMakeCache.txt` are committed to git** — `engine_cpp/build/` was gitignored only after the fact), Rust wheel (maturin listed but no CI job builds `bmxbt_rs`; every environment silently falls back to Python).

**What is fragile:**
1. `README.md` Quickstart contains a leaked debugging session ("delete the broken venv", `Remove-Item ...`) and a **broken code fence** after the uvicorn line that swallows the next heading. First-five-minutes impression: broken.
2. Two local venvs (`.venv`, `.venv312`) — README instructions drifted from reality.
3. `pyproject.toml` pins `polars==0.20.31` (May 2024 vintage) with `numpy==2.3.5` — a fragile old/new mix; polars 0.20 APIs (`group_by_dynamic` era) block upgrading.
4. `BMXBT_CPP_ENGINE=auto`: if the committed `.exe` exists, the API silently routes replay through a binary that may not match the checked-in C++ sources. Reproducibility hazard and a trust problem.
5. In-memory `RUNS` dict (`http/runtime.py`): every UI backtest/optimization run vanishes on backend restart.
6. No lockfiles for Python (no uv.lock/requirements.txt with hashes); `frontend/package-lock.json` exists (good), but the root `package-lock.json` is a 90-byte stub — delete it.

**What should be automated:** one `make bootstrap` that creates the venv, installs pinned deps, generates sample data, runs pytest + ruff + a golden-file backtest; CI job that builds the Rust wheel and runs the Python↔Rust parity tests; CI job that builds engine_cpp on Linux and runs a C++↔Python replay parity test.

**Exact commands you should run locally (Windows):**
```powershell
py -3.12 -m venv .venv && .\.venv\Scripts\Activate.ps1
python -m pip install -e backend\py[dev]
python -m pytest backend\py\tests -q
python tools\dev\generate_sample_data.py --out data\sample
python -m uvicorn bmxbt.api:app --port 8000        # terminal A
cd frontend; npm ci; npm run dev                    # terminal B
npx playwright test                                 # with A+B running
cmake -S engine_cpp -B engine_cpp\build && cmake --build engine_cpp\build --config Release
cd backend\rust\rust\bmxbt_rs; maturin develop --release
```

---

## PHASE 3 — Line-by-line audit of load-bearing files

Format per your spec. Files not individually listed inherit the folder-level verdicts in Phase 1.

### File: backend/py/src/bmxbt/engine/replay/engine.py
- **Purpose:** Event-driven market replay: merges trades+snapshots, drives strategy callbacks, orders, risk hooks, bars, equity recording.
- **Current quality:** The best of the three engines. Coherent event loop, deterministic tie-break (snapshot-first), latency on placement, per-event risk hooks.
- **Problems found:**
  1. `_call_bar` lines 119–124: `return None` after `return fn(...)` — unreachable dead code; the whole arity-sniffing dispatch (`inspect.signature` to decide whether a strategy `on_bar` gets `(bar)` or `(bars_history)` or `(bar, market, portfolio, orders)`) is magic that makes the strategy ABI undiscoverable and untypable.
  2. `load_python_strategy` uses `exec(source, env)` on strategy source received over HTTP. README says the platform "never executes or introspects code" — that sentence is true only of the *param parser*; the replay path absolutely executes user code. Fine for a local tool, but the README claim is misleading and `.env` (exchange keys) sits in the same process's reach.
  3. `_maybe_record_equity` line 383: `peak = max(point["equity"] for point in self.recorder.equity_points)` — O(n) scan per recorded point → O(n²) over a run. Keep a running peak.
  4. Risk engine sees equity only at stride-sampled points (`_equity_stride` = events/2000 by default). On a 50M-event replay the kill switch evaluates every 25k events — intra-stride drawdowns are invisible to it. Document or tighten.
  5. `PortfolioState(cash=100_000.0)` hardcoded; `ReplayConfig` has no `initial_cash`.
  6. Bars: `_update_bar` emits a completed bar only when the *next* trade arrives — correct causally, but empty-bar periods produce no bar close at all, so `on_bar` strategies stall in illiquid periods (and differ from the lake's bar series, which fills gaps).
  7. `build_trades_from_fills` is correct (verified), but duplicates PortfolioState logic with different fee attribution — two sources of truth for PnL.
- **Why this matters:** This is the engine your headline claims rest on. O(n²) equity, un-typed strategy ABI, and hardcoded capital are the difference between "demo" and "platform."
- **Concrete fix:** running-peak drawdown; `initial_cash` in config; replace arity sniffing with an explicit `Strategy` protocol class (Phase 9); emit synthetic bar-closes on a timer event; single accounting implementation.
- **Priority:** P1 (P0 for none — the true P0s are elsewhere). **Rewritten?** No — refactor.
- **Best language:** Python now; the inner loop is the Stage-6 Rust candidate.
- **Required tests:** empty-bar gap test; equity-peak O(n) regression test (perf budget); strategy-ABI contract tests for all callback signatures; determinism test (two runs, byte-identical results).

### File: backend/py/src/bmxbt/engine/replay/execution.py
- **Purpose:** Order state machine + fill models (optimistic/conservative/probabilistic; market fills mid/top/depth).
- **Current quality:** Reasonable skeleton, several correctness landmines.
- **Problems found:**
  1. **Infinite-liquidity fallback** (`_fill_market_order` lines 148–152): if book walk yields nothing, the ENTIRE remaining qty fills at `last_price`. A 10,000 BTC market order in an empty book fills at last trade price. Fake-fill generator for any size-sensitive strategy.
  2. **Zombie market orders:** if activated when book is empty AND `last_price <= 0` (replay start), `_fill_market_order` returns `[]`, order stays OPEN, but `on_trade` only re-checks LIMIT orders → the market order never fills and never errors. Silent order loss.
  3. **Probabilistic fill gate inverted** (line 206): `if self.config.deterministic and self._rng.random() > ratio` — the random gate only runs when `deterministic=True`. Naming/semantics are backwards; `deterministic=False` yields the *more* deterministic behavior (always fill scaled qty).
  4. **Marketable limit orders mispriced:** a buy limit above the ask does not execute against the book; it waits for a downtick trade and then fills at `order.price` (worse than ask) with MAKER fees. Both price and liquidity flag are wrong for crossing limits.
  5. **Conservative model fills all-at-once:** after `cum_volume ≥ queue_target`, the entire remaining qty fills on one (possibly tiny) trade — no pacing by trade size.
  6. **Optimistic model takes 100% of every crossing trade** — front-of-queue assumption, fine as a bound, but pair with docs.
  7. `_estimate_queue` uses exact float equality `level.price == order.price` — misses queue at equal-but-not-bitwise prices; no tick rounding anywhere (no tick size/lot size concept in the whole engine).
  8. **O(all-orders-ever) scan per trade** (`on_trade` line 252 iterates `self.orders.values()`): filled/cancelled orders are never evicted from the active path. 1M trades × 5k lifetime orders = 5B iterations. Keep an active-order list keyed by price.
  9. No cancel latency (cancels are instant while placements have latency) — asymmetric and optimistic for maker strategies that yank stale quotes.
  10. Latency default 0 in `ReplayConfig` — the honest default should be nonzero.
- **Why this matters:** Every one of 1–4 can print PnL that no exchange would have given you.
- **Concrete fix:** partial-fill up to walked depth + leave remainder open or reject (configurable `on_empty_book: reject|last_price`); marketable-limit → treat as taker against book with taker fee; rename `deterministic` → `sample_queue` and fix gate; per-price active order book for O(levels) matching; add `cancel_latency_ms`.
- **Priority:** **P0** (items 1–4). **Rewritten?** Partially — the fill section, yes.
- **Best language:** Python until Stage 6; then this is the core of the Rust kernel.
- **Required tests:** empty-book market order → rejected (not filled-at-last, not zombie); marketable buy-limit fills ≤ ask with taker fee; conservative fill paced by trade volume; probabilistic fills reproducible under fixed seed and changed under different seed; 100k-order perf regression test.

### File: backend/py/src/bmxbt/engine/replay/portfolio.py
- **Purpose:** Cash/position/PnL accounting.
- **Problems found:** **Fee double-count on reversal fills — verified numerically:** buy 1 @100 (fee 1) → sell 2 @110 (fee 2) → buy 1 @110 (fee 1) ends flat with true net +6.0; `PortfolioState.realized_pnl` reports **+5.0** (cash correctly 100,006). Cause: closing branch subtracts the full fill fee from realized PnL *and* seeds `fees_open` for the reversed leg with a pro-rata share of the same fee, which is subtracted again at the next close. Also: `mark()` = `cash + qty·price` is linear-perp-ish; no margin, no funding, no borrow cost, shorts earn full cash credit.
- **Why this matters:** Any strategy that flips long↔short in one order (all `replay_signal_strategy` target-position strategies do exactly this) has every reversal's fee counted twice in realized PnL and trade stats. Systematic pessimistic bias — the "safe" direction, but wrong is wrong, and win-rate/avg-trade stats are contaminated.
- **Concrete fix:** in the reversing branch, subtract only `fee · closing_qty/qty` from realized; seed `fees_open` with the remainder. Property test: for any fill sequence ending flat, `realized_pnl == cash - initial_cash` exactly.
- **Priority:** **P0.** **Rewritten?** No — 6-line fix + invariant tests. **Language:** Python (then port with parity tests).
- **Required tests:** the invariant above as a Hypothesis property test (random fill sequences); reversal fee attribution unit test; short-side symmetry test.

### File: backend/py/src/bmxbt/backtest/engine.py
- **Purpose:** Vectorized "orders → book fills → equity" backtest used by CLI/simple paths.
- **Problems found:** **Look-backward fill (P0):** `_asof_index` uses `searchsorted(ts, side="right") - 1` — an order at time T fills against the book snapshot AT OR BEFORE T. bookDepth snapshots are ~1s+ apart; any strategy whose signal correlates with the move since the last snapshot (i.e., every breakout/momentum signal) buys at the pre-move book. This is the textbook stale-quote fill and it *manufactures* alpha. Additionally `strategy_fn(bars, qty)` hands the strategy the entire future DataFrame — nothing stops `orders[t]` from being computed with `bars[t+k]`.
- **Concrete fix:** fill at the first snapshot with `snap_ts ≥ order_ts + latency` (`side="left"`, +1 semantics), reject orders beyond last snapshot; wrap strategy input in a view that only exposes rows `≤ t` (Phase 9 SDK).
- **Priority:** **P0.** **Rewritten?** The fill-join, yes (3 lines + tests). **Language:** Python/Polars.
- **Required tests:** golden test where the book jumps 100 bps between snapshots and a buy order lands mid-gap — fill must be at the post-order snapshot price; monotonic-join property test.

### File: backend/py/src/bmxbt/backtest/streaming_engine.py
- **Purpose:** Second event engine ("tick-by-tick, causal, prevents overfitting" per docstring).
- **Problems found:** (1) loads **every trade into a Python heapq** (`load_data`) — O(N log N), dict-per-row; a month of BTC aggTrades OOMs; the input is already sorted, a heap is pointless. (2) `load_data` **never loads bookDepth**, so the order book is empty forever: market orders fill at `last_price ± 5bps` flat slippage; limit orders reference `best_ask/best_bid = None` and **can never fill**. Half the file is dead. (3) Docstring claims "partial fills, queue position" — neither exists here. (4) Empty-bar handling: `_close_bar` early-returns without advancing `_current_bar_start`, so after any empty bar every later bar's `ts` is mislabeled. (5) Sharpe uses `√252` on 1-minute-bar returns of a 24/7 market — annualization off by ~√(1440·365/252) ≈ 45×. (6) Fee ignored in realized PnL on the close-and-reverse branch. (7) O(all orders) scan per trade.
- **Why this matters:** It's wired into `http/routers/streaming.py` — a user can run it from the UI and get numbers whose slippage, fills, bar labels, and Sharpe are all wrong, in an engine whose docstring advertises realism.
- **Concrete fix:** **Delete this file.** Fold anything unique (BAR_CLOSE scheduling idea, `on_fill` callback) into `engine/replay/engine.py`. One event engine, one truth.
- **Priority:** **P0** (by deletion). **Rewritten?** No — deleted. **Required tests:** none; add a router test that `streaming` endpoints route to the unified engine.

### File: backend/py/src/bmxbt/engine/optimization.py + http/routers/optimization.py + http/strategy_service.py
- **Purpose:** Parameter sweep + heatmap; "backtest run" behind the UI.
- **Problems found:**
  1. **The optimizer only ever runs the built-in MA crossover.** `_combo_metrics` reads `fast_period/slow_period/use_ema/allow_short` and calls `_run_ma_crossover_metrics`; `optimize_run` hardcodes `strategy_name="ma_crossover"`; `execute_strategy_run` raises for any other name. The strategy editor + `# @param` UX implies you're optimizing *your* strategy. You are not. This is the repo's largest silent overclaim.
  2. Same-bar close fills: signal from MA(close[0..i]) executed AT close[i]. Standard 1-bar optimism; must be next-bar-open (docs/backtesting-model.md even documents `next_open` as the default — **the documented default doesn't exist in code**).
  3. Equity/total_return/drawdown/sharpe computed from trades with `fees=0.0` at that point (fees only patched later inside `compute_strategy_metrics` for PF/win-rate) → headline heatmap metrics are gross-of-fees while PF is net. Inconsistent within one row.
  4. Sharpe: per-trade returns annualized by √252 — meaningless; also `profit_factor=0.0` when there are zero losing trades (perfect runs rank last), and 999.99 sentinel elsewhere.
  5. `ThreadPoolExecutor` for pure-Python CPU-bound work — GIL serializes it; overhead makes it *slower* than a plain loop. "Bounded concurrency" is currently concurrency theater.
  6. Grid rows stream in `as_completed` order — non-deterministic ordering run-to-run.
  7. No run persistence (in-memory `RUNS`), no run hash, no stored config → optimization results are unciteable and unreproducible after restart.
- **Concrete fix:** Phase 10 design below. Minimum viable honesty: rename UI label to "MA crossover template sweep" until arbitrary-strategy sweeps exist; next-open fills; fees inside the equity path; ProcessPoolExecutor or Rust batch kernel; persist every run row to DuckDB/parquet with config hash.
- **Priority:** **P0** (honesty + fees), P1 (perf). **Rewritten?** Yes, mostly. **Language:** Python orchestration; per-combo kernel later Rust.
- **Required tests:** golden sweep on sample data (fixed seed → identical result file hash); fee-sensitivity test (fees 0 vs 10 bps must change total_return); "unknown param names don't silently no-op" test.

### File: backend/py/src/bmxbt/backtest/metrics.py (+ replay/metrics.py)
- **Problems found:** annualization assumes equity points are spaced `tf_ms` apart, but replay equity is event-stride sampled → Sharpe/vol scale with event density, not time. `(end/start)^(1/years)` on a negative equity ratio returns a complex number in Python → JSON serialization crash (reachable: no liquidation model, equity can go negative). `profit_factor=0` when no losses. Max drawdown from stride-sampled points understates true DD.
- **Fix:** resample equity to a fixed time grid before stats; guard negative equity (report NaN + flag); PF=+inf policy decided once, repo-wide; three Sharpe conventions currently exist (√252 bar, √(yr/tf) stride, √365 daily in agg_trade_event_replay) — standardize on daily-resampled √365 for crypto, one shared function.
- **Priority:** **P0** (comparability of every number the system reports). **Tests:** metrics golden values on synthetic equity curves (flat, linear, sinusoid, gap); complex-number regression test.

### File: Backtesting/common/agg_trade_event_replay.py
- **Purpose:** Third engine — numpy trade-stream replay of target-position schedules.
- **Quality:** Small and mostly honest. The only engine with a defensible Sharpe (daily resample, √365).
- **Problems found:** fills at raw trade print ± flat slippage (no spread — you always trade at last price, effectively half-spread better than reality for takers); `equity_rows.append(...)` **per trade** — a dict per aggTrade; a multi-month multi-symbol run allocates hundreds of millions of dicts (this is why full-dataset runs crawl and why 16,438 result JSONs exist); signal application at `change_ts <= trade_ts` is correct ONLY if callers lag positions (crypto_only_papers does via `_lag_position`; the quality pipeline routes through the bmxbt replay instead — see Phase 4 item 1).
- **Fix:** vectorize: `np.searchsorted` signal timestamps into the trade array, segment-wise position array, equity = cumulative cash + pos·price computed as arrays, downsample equity to 1s/1m grid before materializing dicts. ~100× speedup, same numbers.
- **Priority:** P1. **Language:** Python/NumPy (this is exactly what NumPy is for).
- **Tests:** parity test vs current loop on 1 day of data (exact equality); memory ceiling test.

### File: Backtesting/quality_full_dataset/* (pipeline/walkforward/quality_search/scoring/features/execution/…)
- **Purpose:** The flagship research pipeline: features → score (incl. Lasso/NN) → per-day walk-forward parameter selection → event replay verification → reports.
- **Current quality:** The research *intent* is above-retail (per-day WF refits, causal risk overlay, replay verification of vectorized results). The *implementation* is a maintenance disaster and has leak-shaped edges.
- **Problems found:**
  1. `module_support.inject(globals(), ...)` in every file — cross-module names materialize invisibly; ruff/mypy/IDE/refactors are blind. This is the single worst architectural decision in the repo.
  2. `features.py` puts the label **`ret_fwd_1` inside the feature frame**. Every downstream function receives the future in column 7. Today, usages I traced are selection/eval (`_optimize_quality_positions`, WF tuning, `_edge_corr`) — but nothing structural prevents a feature or entry method from reading it. One typo away from silent leakage; leakage prevention by vigilance instead of by construction.
  3. `_score_lasso_factor` (non-WF variant) fits `LassoCV` on the **full period** and predicts the same period — pure in-sample scores. The WF variant exists and is correct-shaped (trailing-days fit). Both are selectable; any reported number produced by the non-WF path is contaminated. The artifact JSONs don't always record which path produced them.
  4. Warmup bootstrap trades the same day it fit on (first N bars fit → rest of day traded) with no embargo bar between fit and trade segments; the last fit bar's `ret_fwd_1` overlaps the first traded bar.
  5. **Meta-overfitting is the elephant:** the hardcoded per-family grids (`wf_quantiles=[0.94,0.97]`, `target_long_share=0.85/0.92`, asymmetry profiles, `insample_*` levels) were themselves iterated against this exact dataset across the dozens of full-dataset runs sitting in `Backtesting/results/`. The walk-forward is honest *inside* the run; the run's hyper-hyper-parameters were chosen by looking at the answers. Long-share targets of 0.85–0.97 on a 2024–2026 crypto dataset is a long-BTC prior wearing a lab coat.
  6. Per-day chunked replay (`execution.py::_run_chunked_strategy`) force-flattens at UTC midnight boundaries via per-day signal schedules and compounds `capital *= (1+day_ret)` — multi-day holds pay entry/exit costs at every midnight; overnight gap PnL attribution is distorted (fees make it pessimistic, gap-skipping can go either way).
  7. Mixed concerns: matplotlib plotting inside `execution.py`; results JSON schema ad hoc and version-less.
- **Fix:** kill `inject` (real imports; it's a day of mechanical work); move labels to a separate frame/namespace `labels_df` that only eval code may import; delete the non-WF Lasso path or gate it behind `--insample-diagnostics` with the word INSAMPLE stamped into every output filename; add 1-bar embargo in warmup split; continuous replay across days (signal schedule is already global — chunk the *data*, not the *position*); declare the meta-parameter grids in a versioned YAML that is hashed into the run ID so "which knobs did I tune" is auditable.
- **Priority:** P0 (items 2,3), P1 (1,5,6). **Rewritten?** Restructured, not rewritten — the logic is mostly sane, the packaging is not. **Language:** Python.
- **Required tests:** leakage canary (inject a feature = `ret_fwd_1` shifted −1; pipeline must FAIL a pre-run check); WF-vs-insample output paths produce different files with different tags; day-boundary continuity test (position carried across midnight in continuous mode).

### File: MLtraining/ms_sop21_logit_binance/*
- **Purpose:** Live-stream paper trading: L2 book reconstruction (snapshot+diff, update-id continuity), 1s microstructure features, two online logistic heads (60s/300s) trained from online triple-barrier labels, SOP state machine, paper broker.
- **Current quality:** The most genuinely impressive code in the repo. Online labels can't leak by construction; book reconstruction with continuity checks is real microstructure work; has its own tests and CI job.
- **Problems found:** binary label collapses {loss, timeout} into y=0 — the model predicts "profit barrier hit" not "direction," and downstream sizing treats p as directional confidence; calibration exists but no stored calibration curves; no persistence/replayability of the exact feature stream (can't retrain offline or A/B a new model on yesterday's stream — the system can't do research on itself); `run_forever.py` restart semantics untested; fill model optimistic (need to read `fill_model.py` against spread-crossing assumptions before quoting any paper-PnL number); zero integration with the Backtesting stack — features/labels/models don't exist offline.
- **Fix:** Phase 8 design — record the 1s feature/label stream to parquet as a first-class artifact; that single change turns this from a demo into a research system.
- **Priority:** P1. **Language:** Python (feature computation is 1s cadence — no native need yet).

### File: engine_cpp/* 
- **Purpose:** C++20 replay engine reading a custom `events.bin` (BMXE header) + DLL strategy plugins + trading-memory core.
- **Problems found:** committed build artifacts (`replay_engine.exe`, `.obj`, `.dll`, `CMakeCache.txt`) — unauditable binary in a repo that also auto-prefers it (`BMXBT_CPP_ENGINE=auto` in `http/runtime.py::should_use_cpp`); **no parity test** exists proving C++ results == Python results on the same events; no CI build; 1,172-line replay_engine.cpp is scaffolding-grade (single file, no tests).
- **Fix:** `git rm -r --cached engine_cpp/build`; flip default to `BMXBT_CPP_ENGINE=off` until a parity suite exists (same events.bin → byte-identical blotter/equity between Python and C++, tolerance 0); add Linux CI build. Longer term: see Phase 7 — Rust supersedes this.
- **Priority:** **P0** (the silent-auto + committed-binary combination), P2 (the code itself).

### File: backend/rust/rust/bmxbt_rs/*
- **Purpose:** pyo3 kernel: `fill_market_order` (walk ≤20 levels), `build_footprint`.
- **Problems found:** 159 LOC total, `utils.rs` empty, not built anywhere in CI, and the call pattern (`list(bid_px)` → `np.asarray` → Rust, per market order) spends more on conversion than a 20-element Python loop costs. Negative-value Rust. Also the double nesting `backend/rust/rust/` is a path stutter.
- **Fix:** either delete until Stage 6, or make it worth existing: batch APIs that take whole arrays for a full run (Phase 7). Keep the parity test pattern (`test_execution.py` already compares fallback vs Rust — good instinct).
- **Priority:** P2.

### File: backend/py/src/bmxbt/risk/engine.py
- **Purpose:** Pre-trade checks + drawdown/vol/toxicity mode machine (normal → reduce-only → cancel-only → halt).
- **Problems found:** volatility = std of last ≤120 **per-event** log returns ×10⁴ — event-time, not wall-time: the same market at 10× trade arrival rate has ~identical per-event vol but wildly different per-second vol, so thresholds mean different things across regimes/symbols. "Toxicity" (`abs_ret·(1+spread/20)·(1+|imb|)·(0.7+qty/25)/100`) is an invented score with five magic constants and no documented calibration — `docs/REALTIME_RISK_ENGINE.md` should say "heuristic," not imply VPIN-class science. Hardcoded 1.4×/0.7× hysteresis multipliers. Otherwise: pre-trade clipping logic is careful (leverage-aware close-then-open, notional/qty caps, rate limits) and honestly the strongest correctness surface in the backend.
- **Fix:** time-bucketed returns (e.g., 1s) for vol; rename toxicity → `stress_heuristic`; move constants to `shared/config/risk_defaults.yaml` (file already exists!).
- **Priority:** P2.

### Frontend (folder-level)
- `api/client.ts` + `schemas.ts` (zod) typed client — good. Duplicated by hand vs `http/contracts.py` — drift guaranteed; generate one from the other (openapi → zod via `openapi-zod-client`, or pydantic → JSON schema).
- 40+ components; state via context+actions; Monaco editor; lightweight-charts; react-window virtualization; playwright configured. Above-average retail frontend. Real gaps are workflow features (Phase 13), not code quality. One real risk: run views render whatever the in-memory backend returns; no run permalink survives a restart.

---

## PHASE 4 — Backtesting correctness audit (the ledger)

Each risk: current handling → location → severity → fix → proving test.

1. **Lookahead / stale-book fills — `backtest/engine.py::_asof_index` fills orders against the book at-or-before order time. PRESENT, P0.** Fix + test in Phase 3. The replay engine path is causally correct (order → latency → next event fill). The bar path (`run_ma_crossover`, optimizer) executes signal-bar close = 1-bar optimism, P0 given it powers the UI.
2. **Signal-timestamp semantics.** Bars are stamped at **open time** (`features/bars.py: ts//tf_ms*tf_ms`). Paths audited: quality pipeline → bmxbt replay `on_bar` fires after bar completion → correct; `crypto_only_papers` → `_lag_position` → correct; any *future* caller feeding unlagged bar-indexed positions into `agg_trade_event_replay` (which applies at `change_ts ≤ trade_ts`, i.e., the bar's OPEN) would get a full bar of lookahead **silently**. MISSING: an interface that makes wrong timing unrepresentable. Fix: signal schedules must carry `decision_ts` and executors must assert `fill_ts > decision_ts`. Test: feed unlagged positions; executor must refuse.
3. **Indicator repainting.** Supertrend implementation in crypto_only_papers uses only [i−1] state — no repaint. EMA warmup uses full-series ewm from index 0 — mild warmup contamination at window start, standard. Handled-ish. P3.
4. **Close-only data when OHLC available:** optimizer/MA path uses closes only — acceptable; stop-loss in `replay_signal_strategy` checks mid on every trade event — good (intrabar).
5. **Bid/ask spread ignored:** `agg_trade_event_replay` fills at trade print (no spread); streaming_engine fills at last±5bps with empty book. PRESENT in 2 of 3 engines, P0-adjacent for taker strategies at 1m — half-spread on BTC ≈ 0.1–0.5 bps, but on ENJ/ROSE/WIF (your paper set!) spreads are 5–30 bps and this alone can flip sign. Fix: synthesize bid/ask from bookDepth as-of (forward), or spread-model fallback (rolling half-spread estimate from quote data). Test: fee/spread stress: PnL(spread=0) vs PnL(estimated spread) reported side-by-side per run.
6. **Queue position:** modeled only in replay ExecutionEngine (queue_alpha·snapshot qty). Snapshot-only book makes real queueing unknowable — the model is a labeled approximation, honest per validation.md. P2: document per-fill `queue_assumption` in blotter rows.
7. **Partial fills:** replay: yes (limits), market: no (all-or-nothing at VWAP, plus infinite-liquidity fallback). P0 fix in Phase 3.
8. **Latency:** placement-only, default 0. No cancel/replace latency. P1: default 50–100ms, add cancel latency, jitter under seed control.
9. **Slippage:** flat bps or depth walk. No impact model (participation-rate cap). P2: add per-order participation cap (e.g., fill ≤ α·trade volume while resting).
10. **Funding:** absent everywhere in backtests (Deepcoin funding dashboard exists for *live* data — `tools/deepcoin_funding_dashboard.py` — but no funding accrual in any engine). For perp strategies holding hours-days this is 5–15 bps/8h — **material, PRESENT nowhere, P0 for any perp result you show anyone.** Fix: funding-rate events in the event stream; accrue `pos·mark·rate` at funding timestamps. Test: hold long across 3 known funding events; equity delta equals accrued funding exactly.
11. **Fees:** maker/taker split in replay engine only; optimizer's headline metrics gross-of-fees (P0, Phase 3); no fee tiers/BNB discounts (P3).
12. **Liquidation:** absent. Leverage cap at entry only; adverse moves can take equity negative with no liquidation event (which then feeds the complex-CAGR crash). P1: maintenance-margin model + liquidation event + test (equity path crossing MM → forced close at mark ± penalty).
13. **Order size vs depth:** depth walk exists (good) but falls back to infinite liquidity (P0 above).
14. **Optimistic stop/TP:** stops implemented as market orders on next trade after mid crosses — no gap-through modeling on bars path (bar engines have no stops at all). P2.
15. **Same-bar ambiguity:** replay path resolves by event order (real trades) — genuinely solved where the replay is used. Bar path: no OHLC path-ordering policy — unneeded once fills move to next-open. P2.
16. **Timestamp alignment / timezones:** all epoch-ms UTC; `datetime_from_ms` uses tz-aware UTC; day partitioning via UTC strftime. OK. One gap: no assertion that trade/bookDepth streams are individually sorted before merge (`merge_event_stream` silently interleaves unsorted input). P1: add monotonicity assertion (cheap) + quarantine file for violations.
17. **Resampling bugs:** `load_market_bars` fills empty bars via full index join (good); engine `_update_bar` skips empty bars (inconsistent with lake bars — P2, unify).
18. **Missing data gaps:** `io/coverage.py` computes coverage; nothing *blocks* a backtest spanning a gap; results silently include the hole. P1: run manifest must include coverage %, refuse below threshold unless `--allow-gaps`.
19. **Duplicate events:** no dedup on ingest beyond sort. Binance zips occasionally duplicate boundary rows. P1: `unique(subset=[ts, price, qty, side, trade_id])` on ingest + count report.
20. **Survivorship / symbol selection:** symbol lists are hardcoded in runners (BTC/ETH/ENJ/ROSE/WIF...) — chosen in 2026 with knowledge of which coins survived/mooned. PRESENT as bias, undocumented. P1: document selection date + rule; for breadth claims, use a point-in-time top-N-by-volume universe file.
21. **Parameter overfitting / train-test contamination:** Phase 3 quality_full_dataset items 3–5. The non-WF Lasso path and grid-metaparameter iteration are the two honest-to-god fake-alpha factories in this repo. P0.
22. **Reporting only best runs:** `Backtesting/results/` holds dozens of timestamped runs; reports cite the good ones; nothing forces reporting the distribution. P1: run registry (Phase 10) with mandatory "all runs for this experiment" tables.
23. **Sharpe validity:** three conventions (√252-on-bars, √(yr/tf)-on-stride, √365-daily). P0 — unify (Phase 3 metrics fix).
24. **Drawdown:** stride-sampled underestimate in replay; running_max division when running_max ≤ 0 in `_equity_curve` (cash starts at 0 → first drawdown divides by 0/negative peak). P1 + unit test with equity starting at 0.
25. **Compounding assumptions:** per-day `capital *= (1+day_ret)` while intraday runs are fixed-notional (qty from cfg, not capital-scaled) — mixed compounding semantics between the stitched curve and the per-day replays. P2: pick arithmetic-on-fixed-notional or full compounding, document.
26. **Portfolio accounting:** double-fee reversal bug (P0, verified). Four accounting implementations with zero shared tests (P1: one `accounting` module, property-tested, all engines import it).

---

## PHASE 5 — Market replay and execution simulation

### What the current design can and cannot support

Can (already): trade-by-trade playback; book snapshots (replace-whole-book); market/limit; partials on limits; placement latency; maker/taker fees; deterministic seed; kill-switch/reduce-only modes.
Cannot (structurally): book **deltas**/L3; queue by (price,time) priority; stop/stop-limit/post-only/reduce-only order types (`OrderType` has exactly MARKET, LIMIT); cancel latency; funding events; liquidations; multi-symbol time sync; margin (position or portfolio); exchange downtime modeling; self-impact.

### Target execution simulator (concrete)

**Event types** (single tagged union, one binary/Arrow schema):
`TRADE{ts, price, qty, aggressor}`, `BOOK_SNAPSHOT{ts, levels}`, `BOOK_DELTA{ts, side, price, qty}` (when data allows), `FUNDING{ts, rate}`, `TIMER{ts, kind}` (bar closes, mark updates — synthesized, deterministic), `ORDER_*{...}` (user intents after latency), `EXCHANGE_STATUS{ts, halted}`.

**Ordering rule:** strict (ts, source_seq, kind_priority) with documented tie-break: BOOK before TRADE at equal ts (current choice, keep), user-order arrivals AFTER market events at same ts (never trade on information you caused). All events flow through ONE queue; strategy callbacks may only enqueue intents, never mutate state.

**Timestamp semantics:** every event carries `exchange_ts`; user intents carry `decision_ts` and `arrival_ts = decision_ts + latency(seed)`; fills carry `fill_ts ≥ arrival_ts`. Invariant checked at runtime: `fill_ts > decision_ts` — this single assertion kills the entire class of bug in Phase 4 item 2.

**Order state machine:** `INTENT → (risk) → ACCEPTED|REJECTED; ACCEPTED → OPEN → {PARTIAL* → FILLED, CANCEL_PENDING → CANCELLED, EXPIRED}`; marketable limits short-circuit `OPEN → taker fill`. Explicit transitions table + a test per edge.

**Fill model (levels of realism, selectable per run and REPORTED in the artifact):**
- L0 `bar_next_open` (bar data only, honest label)
- L1 `print_cross` (trade prints cross limit price; taker at synthetic spread)
- L2 `depth_walk` (current) + participation cap + **no infinite-liquidity fallback**
- L3 `queue_sim` (position = initial level qty; decremented by prints at price and by observed qty reductions between snapshots attributable to cancels via a cancel-ratio parameter)
Every result JSON records `fill_model_level` — cross-level PnL deltas ARE the realism-sensitivity report.

**Fee model:** maker/taker bps + funding accrual on FUNDING events. **Latency model:** fixed + seeded jitter, separate place/cancel. **Queue model:** as L3. **Risk checks:** existing RealTimeRiskEngine, driven by TIMER-based equity (fixes stride sampling). **Ledger:** single double-entry `accounting.py`: every fill produces balanced postings (cash, position, fees, funding, realized) — invariant `sum(postings)==0`, equity derivable two ways and asserted equal.

**Determinism guarantee:** run_id = hash(config + data manifest + code version); test replays the same run twice and diffs blotters byte-for-byte; any RNG behind one seeded generator owned by the engine.

**Edge-case tests (each is one file in `tests/execution/`):** same-ts trade+snapshot ordering; cancel racing fill (cancel arrival between partial fills); replace loses queue; marketable limit at exact ask; empty book rejection; zero-qty trade events; funding at position flip instant; halt during open order; end-of-data with resting orders (auto-expire policy); duplicate order ids impossible.

---

## PHASE 6 — Performance audit

Ranked by measured/structural severity. No profiler was run in the sandbox (no data volume there); hypotheses below are from complexity analysis of read code — each fix ships with the benchmark that proves it.

- **P0 — `event_stream._iter_parquet_rows`: `pl.read_parquet(...).iter_rows(named=True)`** → dict per row + dataclass per row + `raw=row` retention. At ~5M trades/day this is ~50–100× slower than columnar. Fix: read once into arrays (`to_numpy()` per column), iterate index-only, construct events lazily or switch the engine loop to array cursors. Benchmark: events/sec on 1 day BTC (target: from ~100–300k/s → 3–10M/s in Python-array mode). This one change makes whole-month replays interactive.
- **P0 — streaming_engine heap-loads all trades** → deleted (Phase 3).
- **P0 — `ExecutionEngine.on_trade` iterates all orders ever** → active-order index; benchmark: 1M trades + 10k orders sim.
- **P1 — `agg_trade_event_replay` per-trade dict equity** → vectorize (Phase 3); benchmark: full-dataset runner wall-clock (expect hours → minutes).
- **P1 — optimizer ThreadPool (GIL)** → `ProcessPoolExecutor` with shared read-only arrays via `multiprocessing.shared_memory`, or run the whole grid inside one Rust batch call. Multiprocessing HURTS when each combo <10ms (IPC dominates) — batch combos per worker (chunks of 100+).
- **P1 — replay equity O(n²) peak scan** → running max.
- **P1 — repeated data loading per day-chunk in quality pipeline** (per-day `run_replay_with_source` re-opens the same parquet partitions) → one continuous stream, or memoize day-arrays.
- **P2 — JSON result blobs** (16k files, some huge; `equity` arrays inline) → parquet for series, JSON only for scalar metadata + pointers. DuckDB over the parquet becomes your query layer for free.
- **P2 — `_read_zip_csv` on demand** → always materialize to lake parquet on first touch (cache exists; make it mandatory).
- **P2 — frontend heatmap re-render** — already virtualized/batched per LOGBOOK; fine.
- **Where NumPy/Numba helps:** agg-trade replay, indicator batches, footprint. **Where Polars/DuckDB helps:** lake scans (predicate pushdown replaces `_filter_rows` row loop), run-registry queries. **Where GPU is unnecessary:** everything current (event replay is branchy-serial; grids are embarrassingly CPU-parallel; no deep nets in the loop). GPU later only if you train large nets in Phase 8.
- **Complexity wins available:** event merge already O(n); the wins are constant-factor (10–100×) from de-Pythonizing the hot loop, not algorithmic.

---

## PHASE 7 — C++/Rust plan

Verdict on current native code: the Rust module is a stub whose per-call conversion overhead likely exceeds its savings; the C++ engine is a parallel universe with no parity proof and a committed .exe. **Neither is currently earning its complexity.** Pick ONE native language: **Rust** (pyo3/maturin already configured; memory safety in a long-running engine; single toolchain for kernel + future CLI tools). Retire `engine_cpp` (archive branch) unless you have a strong C++-specific reason; two native stacks is how solo projects die.

Stages (gates, not dates):
1. **Optimize Python first** (Phase 6 P0/P1). Exit gate: 1 day BTC replay < 10s, month < 5min, in pure Python arrays.
2. **Isolate hot path behind an interface:** `run_events(events: Arrow table, orders_api) → (fills, equity)` — the engine consumes Arrow RecordBatches only. This boundary is the future FFI boundary.
3. **Rust kernel prototype:** `bmxbt_rs.replay(events_arrow, config_json, strategy=None)` for the *strategy-free* target-position schedule case first (covers the whole Backtesting pipeline — no Python callbacks in the loop → no FFI churn). Data across boundary: Arrow arrays zero-copy (arrow-rs), config as serde JSON, results back as Arrow. Memory layout: SoA columns (ts:i64, price:f64, qty:f64, side:i8), book as fixed [20×4] f64 rows.
4. **Parity gate:** golden runs (≥5 configs × 3 days data) must match Python blotter/equity to 1e-9 before the Rust path can be default. Property tests with random schedules.
5. **Benchmark gate:** criterion + pytest-benchmark; publish `docs/benchmarks.md` with real numbers (current file is a methodology stub with no results — an empty claim).
6. **Replace by config flip, keep Python fallback forever** (CI runs both).

Native-module scorecard: replay kernel for schedules — YES (10–50× expected, biggest leverage); grid executor — YES (embarrassingly parallel in rayon, kills the GIL problem); order-book delta reconstruction — YES *when* you get delta data; indicator batch — NO (NumPy/polars sufficient); portfolio accounting — port only as part of kernel (never maintain two accounting truths — generate tests from the Python property suite); Monte Carlo/walk-forward runner — NO (orchestration, keep Python); footprint — already there, fine.

---

## PHASE 8 — ML research system

Current state: one strong *online* system (MLtraining) with no offline counterpart; offline "ML" in Backtesting (Lasso/NN/CatBoost artifacts committed without training code for nn_trading's metadata — the model file is in git, the recipe isn't fully reproducible from the repo); no experiment tracking; no purged CV; labels co-resident with features (Phase 3).

Design (trading-specific, minimal):

```
research/
  features/            # feature defs: pure fn(bars|events, params) -> df with [ts, symbol, f_*]
    registry.py        # name -> (fn, version, deps, warmup_bars, point_in_time: bool)
  labels/              # triple_barrier.py, fwd_return.py  -> [ts, symbol, label_*, resolve_ts]
  datasets/            # build_dataset.py: features ⋈ labels with embargo; writes parquet + manifest
  cv/                  # purged_kfold.py, walk_forward.py (embargo_bars param, purge overlap by resolve_ts)
  models/              # baselines.py (always-flat, random-seeded, logistic), gbm.py
  eval/                # metrics.py (AUC, calibration, hit-rate by regime), leakage_checks.py
  experiments/         # runs/<exp_id>/ config.yaml, metrics.json, model.bin, plots/, MANIFEST
  cli.py               # research build-dataset / train / evaluate / compare
```

Non-negotiables: (1) **labels carry `resolve_ts`** and the CV purges any training sample whose resolve_ts ≥ test-fold start (embargo on top); (2) **leakage_checks.py runs before every train**: feature-vs-future-return correlation at lag 0 must not exceed lag-k envelope; shuffled-label AUC must be ~0.5; a deliberately leaky canary feature must be caught (test the checker); (3) **baseline gauntlet**: nothing is a result unless it beats always-flat, random, AND logistic-on-3-obvious-features out-of-sample; (4) experiment artifacts are append-only, exp_id = hash(dataset manifest + config + code rev) — reruns collide loudly instead of overwriting; (5) **prediction→position is a config, not code**: `{threshold, sizing: prob-linear|fixed, max_leverage}` recorded per experiment; (6) decay monitoring = rolling OOS AUC/calibration chart per experiment, auto-generated. Bridge to MLtraining: record its live 1s feature+label stream to parquet in this schema; then the online system's models become offline-evaluable and vice versa — that closes the loop and is the single most valuable ML task available to you.

---

## PHASE 9 — Strategy SDK redesign

Current interface problems: module-level functions discovered by `exec` + arity sniffing; params injected as bare globals; no metadata, no warmup declaration, no constraints, no way to prevent cheating; `# @param` comments parsed separately from the code that uses them (drift invisible).

Target (single file per strategy, explicit, cheat-resistant):

```python
from czt.sdk import Strategy, param, OrderCtx, MarketView

class Breakout(Strategy):
    """Donchian breakout, long/flat."""
    api_version = 1
    lookback   = param(int, default=20, sweep=range(10, 51, 5))
    atr_mult   = param(float, default=2.0, sweep=[1.0, 1.5, 2.0])
    meta = dict(
        timeframe="1m", assets=["BTCUSDT"], warmup_bars=50,
        order_types={"market", "limit"}, max_leverage=2.0,
        version="2026.07.04",
    )
    def on_bar(self, bar, view: MarketView, ctx: OrderCtx) -> None:
        hh = view.bars.high[-self.lookback:].max()   # view ends at CURRENT bar
        if bar.close > hh and ctx.position.qty <= 0:
            ctx.target_position(1.0)
```

Cheat-resistance by construction: `MarketView` is a windowed, copy-on-slice view that **physically cannot index past now** (negative indices only; `__getitem__` with future ts raises); labels/forward columns are never present in view frames; `ctx.target_position`/`ctx.order()` stamp `decision_ts` automatically; warmup enforced (callbacks start after `warmup_bars`); param objects give the optimizer its grid from the SAME source the code reads (kills `# @param` drift); `meta.version` + source hash flow into every run artifact. Vectorized research mode: the same class may implement `build_positions(df) -> Series`, and the harness AUTO-LAGS it by one bar and cross-checks against the event path on a sample window (vectorized vs event PnL delta reported — your repo already half-does this in quality_full_dataset; make it a first-class "parity report"). ML strategies: `on_bar` pulls `self.model.predict(view.features_now())` where `features_now` is served by the Phase 8 feature registry with point-in-time guarantee. Multi-asset/portfolio: `on_bar(bars: dict[symbol, Bar], ...)` + portfolio ctx — defer until single-asset is airtight.

---

## PHASE 10 — Optimization framework

Current: hardcoded MA sweep, GIL threads, gross-of-fees headline metrics, no persistence, no WF, no robustness (Phase 3). Design:

- **Run artifact schema** (`runs/<run_id>/`): `config.yaml` (full resolved config incl. data manifest, fill_model_level, code rev), `metrics.json`, `equity.parquet`, `trades.parquet`, `MANIFEST.sha256`. run_id = content hash → cherry-picking becomes visible because *every* run exists and is listable.
- **Result DB:** DuckDB file over `runs/**/metrics.json` (or a small `runs.parquet` index appended per run): columns `(run_id, experiment_id, strategy, version, params_json, split, fold, sharpe_d365, ret, mdd, pf, trades, fees_paid, fill_model, data_hash, created_at)`.
- **Search:** grid (exists), random (trivial), Bayesian later via optuna — but ONLY inside the inner loop of **walk-forward**: outer loop = contiguous train/val/test windows (purged), inner = search on train, select on val, report test only. Nested test results are the ONLY numbers allowed in reports (enforced by report generator reading `split=="test"`).
- **Robustness score per param point:** median of neighbors in param space (heatmap smoothing) minus λ·|point − neighborhood median|; report `robust_sharpe = min(sharpe_test across folds)` and fee-stress delta `PnL(fees×2, slip×2)`. Rank by robust expectancy, never by in-sample total return.
- **Sensitivity:** existing heatmap is the right UI — feed it fold-median test metrics instead of single-run in-sample numbers.
- **Failure modes to design for:** worker crash mid-grid (resume from run registry — idempotent by run_id), duplicate submission (hash collision → skip), param grids exceeding budget (MAX_SWEEP_VALUES exists — keep), metric=NaN rows (rank last, never dropped silently).
- **API:** `POST /api/experiments` (spec) → `GET /api/experiments/{id}/runs?split=test` → stream progress as now. Frontend gets an Experiments panel listing ALL experiments ever, with fold-spread box plots — that view is what makes cherry-picking embarrassing.

---

## PHASE 11 — Data architecture

Current: sane skeleton (raw zips → `data/lake/dataset=X/symbol=Y/date=Z/*.parquet` partitions, cache for bars, coverage summary; `.gitignore` correctly excludes payloads; `binance_um_daily_sync` for pulls). Gaps: no validation gate, no dedup, no manifest, no gap policy, funding/OI/liquidation datasets absent from schema even though strategies need them; timestamp-unit sniffing (`timestamp_unit="auto"`) is a silent-failure design; `data/data_index/bookDepth/BTCUSDT.json` is one tracked index file for one symbol (inconsistent).

Layered fix (bronze/silver/gold, minimal):
- **Bronze** = raw zips as downloaded, checksummed manifest (`data/raw/MANIFEST.parquet`: file, sha256, source_url, downloaded_at).
- **Silver** = current lake, but written ONLY through a validator: ts strictly monotonic per file (else quarantine), unique on (ts, trade_id) or full row, price/qty > 0, side ∈ {−1,1}, per-day row count vs exchange-published counts where available; validation report parquet per partition. Add datasets: `fundingRate`, `openInterest`, `liquidationSnapshot` (Binance provides all three for UM futures).
- **Gold** = derived: bars (all tfs), features (Phase 8), event binaries for the Rust kernel. Rebuildable, hashed, never committed.
- **Never in git:** anything under bronze/silver/gold, result equity/trade parquets, model binaries >1MB, personal `.env`, venvs, build outputs, `catboost_info`, PowerShell caches, arXiv PDFs/tarballs (link them in a papers.md instead — `Backtesting/research/papers/` currently ships ~300 PNGs + PDFs + a .tar inside the repo).
- **In git:** manifests, schemas, validators, `data/sample/` generator + tiny generated fixture for CI (exists — good), coverage reports.
- DuckDB as the query layer over silver/gold for ad-hoc research; local-first stays as-is.

---

## PHASE 12 — Risk, portfolio, accounting

One `accounting/` module (see Phase 5 ledger), used by ALL engines. Data structures:

```python
@dataclass class Posting:   ts:int; account:str; amount:float; currency:str; ref:str
@dataclass class Position:  symbol:str; qty:float; avg_px:float; side_mode:Literal["net"]
@dataclass class Ledger:    postings:list[Posting]; positions:dict[str,Position]; cash:dict[str,float]
```

Rules: every fill → postings {cash Δ, fee Δ, realized Δ, position Δ} with `sum(Δcash-like)==0`; funding events → postings; equity(t) = cash + Σ qty·mark computed ONLY from the ledger (single source). Margin: per-position initial/maintenance %, portfolio equity check each TIMER; breach → liquidation event through the SAME fill pipeline (taker fee + penalty bps). Sizing utilities: vol-target (rolling realized vol → qty), fixed-notional, capped-Kelly (`f = min(kelly_fraction·f*, cap)` — only with explicit cap, per your instinct). Kill-switch behaviors already exist in RiskEngine — connect to TIMER equity and add `daily_loss_limit` (missing today; only drawdown-from-peak exists). Required tests: property test round-trip (any fill sequence ending flat: realized == Δcash, ledger balanced); funding accrual golden; liquidation trigger path; netting across partial closes; multi-asset equity aggregation; order rejection postings (none).

---

## PHASE 13 — Frontend/terminal UX

Current: solid component base (Monaco editor, lightweight-charts, heatmap, virtualized blotter, command palette, logs panel — LOGBOOK shows real iteration). What a *researcher* still can't answer in the UI: What data/assumptions produced this run? (no run manifest view) — Is it overfit? (no fold/test-split display) — Can I reproduce it? (runs die with the process) — What changed between runs? (no diff).

Priority views to add (order matters):
1. **Run detail = artifact viewer:** config hash, data coverage %, fill model level, fee/slippage settings, code version — rendered from the Phase 10 artifact, with copyable `czt run --replay <run_id>` line.
2. **Experiment view:** all runs of an experiment, train/val/test split columns, fold box plots, robustness heatmap (fold-median), fee-stress delta column.
3. **Run diff:** two run_ids → config diff + metric delta + overlaid equity curves.
4. **Trade forensics:** click equity dip → trade list slice → replay viewer at those timestamps with book snapshot + fills overlaid (replay viewer components partially exist: OrderBook.jsx, TradeFeed.jsx).
5. **Regime panel:** returns bucketed by vol-tercile/trend-tercile (data already in features).
6. **Research journal:** you already built trading_memory + JournalWorkspace for live trades — point the same machinery at backtest runs (annotation per run_id). Low-hanging and genuinely differentiating.
7. Later: ML experiment panel (Phase 8 artifacts), audit report export (one HTML per run — sell-side style tear sheet).

Frontend engineering fixes: generate `schemas.ts` from the FastAPI OpenAPI schema in CI (drift test); persist runs server-side so deep links survive restarts; the two SVG "screenshots" in README must become real screenshots (they're currently hand-drawn mockups presented as screenshots — recruiter-visible credibility hit).

---

## PHASE 14 — Testing and CI

Current: 54 backend tests (green, fast — mostly API-shape + a few engine unit tests), 3 ML tests, 2 Playwright specs, ruff. Missing everything that guards correctness claims.

Test suite to build (names = files):
- `test_accounting_properties.py` — Hypothesis: random fill sequences, ledger invariants (catches the verified reversal-fee bug class forever).
- `test_fill_models.py` — empty-book reject; marketable-limit taker; conservative pacing; probabilistic seed determinism.
- `test_no_lookahead.py` — the assertion `fill_ts > decision_ts` fuzzed over random schedules/latencies; stale-book asof direction test.
- `test_same_bar.py` — order placed on bar close fills no earlier than next event.
- `test_metrics_golden.py` — synthetic curves → exact expected Sharpe/DD/CAGR; negative-equity guard.
- `test_replay_determinism.py` — same config+data twice → byte-identical blotter; changed seed → different (where stochastic).
- `test_event_stream.py` — unsorted input rejected; duplicate rows deduped; gap manifests in coverage.
- `test_walkforward_leakage.py` — canary future feature must abort pipeline; WF day-isolation (mutate day d's returns → positions for days < d unchanged).
- `test_engine_parity.py` — vectorized vs event-replay PnL delta < tolerance on sample data; later Python vs Rust exact.
- `test_api_contracts.py` — OpenAPI schema snapshot vs `schemas.ts` codegen (drift gate).
- Benchmarks: `pytest-benchmark` suite (events/sec, grid combos/sec) with regression thresholds stored in repo.

CI (GitHub Actions matrix): lint (ruff+black+eslint+prettier) → typecheck (add mypy on `bmxbt.engine.*` and `accounting` only, strict; pyright optional) → backend tests → sample-data golden backtest (run twice, diff artifacts → determinism in CI) → Rust build + maturin wheel + parity tests → frontend build + Playwright (with stubbed backend fixtures, not live data) → benchmark smoke (fail if >30% regression) → `pip-audit`/`npm audit` → docs link check. Drop the committed .exe from the pipeline entirely.

---

## PHASE 15 — Evidence package / resume claims

Claims you can make TODAY, supported: "Built an event-driven market replay engine (trades + L2 snapshots) with configurable fill models, latency, maker/taker fees, and deterministic seeding, plus a real-time risk engine (reduce-only/cancel-only/kill-switch) — Python/FastAPI/React" ✅ (code exists, tests pass). "Built a live L2 order-book reconstruction and online-learning paper-trading system for Binance futures (snapshot+diff continuity, triple-barrier online labels, calibrated online logistic)" ✅ — honestly your strongest line. "Daily walk-forward parameter selection pipeline with event-replay verification over multi-month tick data" ✅ with the caveat fixes.

Claims currently on/near the README that are NOT supported: "Realistic order execution" (infinite-liquidity fallback, marketable-limit mispricing) — supported after Phase 5 fixes + tests. "Deterministic backtests" — partially; supported after determinism CI test exists. "Heatmap-first optimization [of your strategies]" — false today (MA-only); supported after Phase 10. "next_open default execution" (docs/backtesting-model.md) — doesn't exist; write the code or delete the doc. "Benchmarks" — docs/benchmarks.md has methodology, zero numbers; run and publish. Screenshots — mockups; replace with real captures + a 90-second screen recording (script: load data → write strategy → run → open heatmap → open run artifact → rerun from hash → identical result).

Evidence artifacts to produce (each one closes a claim): ARCHITECTURE.md with real module diagram; `make demo` that goes zero→backtest on sample data in <2 min; published benchmark table (events/sec Python vs Rust); `docs/limitations.md` (move validation.md content up a level, expand with Phase 4 ledger); one worked strategy example + one ML example + one replay-forensics example as committed notebooks/markdown with pinned sample data; failed-assumptions page (you have LOGBOOK — distill it); real git history going forward (5 bulk commits is a red flag to any reviewer — small PRs against yourself with CI green badges from now on).

---

## PHASE 16 — Competitive position

- **NautilusTrader** — closest to your ambition (event-driven, Rust core, live+backtest parity). Learn: single engine for backtest/live, strict order state machine, Arrow data model. Don't compete on breadth of adapters.
- **vectorbt** — owns fast vectorized sweeps. Learn: columnar everything, param broadcasting. Your edge over it: event-level realism it fundamentally can't do.
- **Lean/QuantConnect** — owns cloud + multi-asset breadth. Not your fight.
- **Backtrader/bt/Zipline-reloaded** — legacy bar-level; you already exceed their realism ceiling in design; their lesson is API ergonomics (Backtrader's strategy API is why people stayed).
- **Freqtrade/Jesse/Hummingbot** — crypto retail; own live-bot UX. Their weakness is research rigor — exactly your chosen ground.
- **Qlib** — owns the ML factor pipeline (point-in-time, experiment mgmt). Steal its dataset/experiment discipline for Phase 8; ignore its equities focus.
- **Internal firm systems** (from talks: deterministic replay, artifact provenance, sim-vs-prod diffing) — the cultural bar for Phase 10/15.

**Niche Cz_Terminal can own:** *the honest crypto microstructure research terminal* — tick-level replay + queue-aware fills + walk-forward discipline + provenance-hashed artifacts + a UI built around "prove I'm not fooling myself," running on one Windows box. Nobody in the open-source list couples (a) L2-aware crypto replay, (b) anti-overfit workflow enforcement, and (c) a real terminal UI. Unrealistic to compete on: execution latency, exchange breadth, community size, cloud. Realistic to beat: everyone above on *verifiable realism per dollar* and on research UX honesty.

---

## PHASE 17 — Target architecture

```
cz_terminal/
├── core/                      # pure library, no I/O side effects
│   ├── events/                # schemas (Arrow), merge, validation
│   ├── execution/             # order SM, fill models L0-L3, latency
│   ├── accounting/            # ledger (single truth)
│   ├── risk/                  # existing engine, time-based inputs
│   ├── metrics/               # ONE metrics module, daily-√365
│   └── engine.py              # replay loop (Python ref impl)
├── kernel_rs/                 # Rust: schedule-replay + grid executor (Arrow in/out)
├── data/                      # bronze/silver/gold + validators + manifests
├── research/                  # Phase 8 (features/labels/cv/experiments)
├── strategies/                # SDK (Phase 9) + user strategies
├── optimize/                  # Phase 10 (search, registry, robustness)
├── server/                    # FastAPI: thin routers over core + registry (no logic in routers)
├── frontend/                  # as-is + Phase 13 views
├── tools/                     # ingest/sync/demo
└── tests/                     # Phase 14 tree, incl. golden/ and benchmarks/
```

Storage: parquet everywhere + DuckDB query layer + one SQLite (trading_memory, keep). API: REST + NDJSON streams (keep), all responses carrying `run_id`/artifact pointers instead of inline megabyte arrays. Deletions: streaming_engine.py, engine_cpp (archived), `module_support.inject`, `apps/`, `Microsoft/`, committed binaries/PDFs. The bmxbt package becomes `core` + `server`; Backtesting/ dissolves into `strategies/` + `research/` + `optimize/`.

---

## PHASE 18 — Roadmap (each stage gated by its acceptance tests)

**Stage 0 — Truth & reproducibility (days).** Fix README fence + venv instructions; `git rm --cached` engine_cpp/build, Microsoft/, catboost_info, paper PDFs/PNGs; delete streaming_engine + apps/; flip `BMXBT_CPP_ENGINE` default off; add uv lockfile; label optimizer UI "MA template". Accept: fresh clone → `make demo` green; repo < 100 MB; no doc describes a nonexistent feature. Difficulty: low. *Why: every later claim inherits this credibility.*
**Stage 1 — Correctness before speed (1–2 wks).** Fix: reversal fee (portfolio.py), asof-backward fill (backtest/engine.py), infinite-liquidity fallback + zombie orders + marketable limits (execution.py), metrics unification (√365 daily; fees in optimizer equity; PF policy; negative-equity guard), next-open fills in bar path. Ship `accounting/` with property tests. Accept: Phase 14 correctness tests green; a KNOWN-BAD strategy (deliberate lookahead) now loses its fake edge in a regression fixture. *Why: this is the fake-alpha kill list.*
**Stage 2 — Realistic execution (2–3 wks).** Funding events; decision_ts/arrival_ts/fill_ts invariant; cancel latency; participation cap; fill-model levels L0–L3 recorded per run; liquidation model v1. Accept: edge-case test files all green; sample strategy PnL reported across L0–L3 in one table. 
**Stage 3 — Data & artifacts (1–2 wks).** Silver validators + dedup + manifests; run artifact schema + registry + run_id hashing; UI run-detail view. Accept: `czt run --replay <id>` reproduces byte-identical metrics; backend restart loses nothing.
**Stage 4 — Optimization & robustness (2–3 wks).** Arbitrary-strategy sweeps via SDK; ProcessPool; nested WF; robustness scores; experiment UI with fold spreads. Accept: optimizer runs a user SDK strategy end-to-end; report generator refuses non-test-split numbers.
**Stage 5 — ML pipeline (3–4 wks).** Phase 8 skeleton; record MLtraining live stream to parquet; purged CV; leakage checker with canary test; baseline gauntlet; first honest experiment (probably a null result — publish it, it's evidence).
**Stage 6 — Rust kernel (2–4 wks).** Schedule-replay + grid executor per Phase 7; parity + benchmark gates; publish numbers.
**Stage 7 — Terminal UX (ongoing).** Run diff, trade forensics, regime panel, journal-on-runs, real screenshots + demo video.
**Stage 8 — Paper bridge (after 1–6 only).** Unify MLtraining paper broker with core execution API so sim and paper share the order state machine; sim-vs-paper divergence report. NOT before the backtester is proven — your own rule, correct.
**Stage 9 — Public proof (1 wk).** Evidence package (Phase 15), pinned demo dataset, CI badges, CONTRIBUTING, issue templates.

---

## PHASE 19 — Next 10 actions (Codex-ready)

1. **Fix reversal fee double-count.** Objective: realized PnL correct on reversing fills. Files: `backend/py/src/bmxbt/engine/replay/portfolio.py`; new `backend/py/tests/test_accounting_properties.py`. Notes: closing branch must subtract only `fee·closing_qty/qty`; seed `fees_open` with remainder. Tests: the verified scenario (expect +6.0) + Hypothesis flat-sequence invariant. Done: property test 1,000 cases green.
2. **Fix as-of fill direction.** Files: `backend/py/src/bmxbt/backtest/engine.py`. Notes: `np.searchsorted(ts_array, order.ts + latency_ms, side="left")`; drop orders past last snapshot; add `latency_ms` param. Tests: gap-jump golden (buy fills at post-move book). Done: test proves no stale-book fill.
3. **Remove infinite-liquidity fallback + zombie orders.** Files: `engine/replay/execution.py`. Notes: partial-fill to walked depth, remainder stays OPEN with re-try on next book event; `on_empty_book="reject"` default; market orders re-checked on trade events too. Tests: `test_fill_models.py` cases from Phase 14. Done: empty-book order → status REJECTED, never phantom-filled.
4. **Marketable-limit handling.** Files: `engine/replay/execution.py`. Notes: on activation, if limit crosses book → taker fill against depth at book prices, taker fee, remainder rests. Tests: buy limit ≥ ask fills at ask (not limit price) with taker fee. Done: test green + blotter liquidity flag correct.
5. **Unify metrics.** Files: new `bmxbt/core/metrics.py`; delete dup logic in `backtest/metrics.py`, `engine/replay/metrics.py`, `strategy_service.py`, `engine/optimization.py`, `streaming_engine.py` (via deletion). Notes: daily-resampled √365 Sharpe; fees inside equity; PF=inf policy; negative-equity → NaN + flag. Tests: `test_metrics_golden.py`. Done: one import path; goldens green.
6. **Delete streaming_engine.py + apps/ + Microsoft/ + committed binaries/PDFs.** Files: those + `.github/workflows/ci.yml`, `http/routers/streaming.py` (reroute to replay engine). Notes: `git rm -r --cached engine_cpp/build Microsoft catboost_info Backtesting/research/papers/*.pdf *.tar *.zip`; add papers.md with links. Done: repo size < 100 MB; CI green; `/api/streaming` routes to unified engine or returns 410.
7. **Kill `module_support.inject`.** Files: all of `Backtesting/quality_full_dataset/*.py`. Notes: mechanical — replace with explicit `from .shared import ...`; ruff will enumerate every missing name. Tests: existing runner smoke on sample data unchanged output hash. Done: `inject` deleted; ruff green; mypy can parse the package.
8. **Quarantine labels.** Files: `Backtesting/quality_full_dataset/features.py`, `scoring.py`, `walkforward.py`, `pipeline.py`. Notes: `build_features()` returns features only; new `build_labels()` returns `[ts, ret_fwd_1]`; eval/selection functions take labels explicitly; add pre-run leakage canary check. Tests: `test_walkforward_leakage.py` canary. Done: no `ret_fwd_1` column in any frame reaching entry/positioning code paths.
9. **Run artifact + registry v1.** Files: new `bmxbt/artifacts.py`; `http/strategy_service.py`, `http/runtime.py` (replace in-memory RUNS), `http/routers/backtest_runs.py`. Notes: write `runs/<run_id>/{config.yaml, metrics.json, equity.parquet, trades.parquet}`; run_id = sha256(config+data manifest); list endpoint reads registry. Tests: rerun same config → same run_id, identical metrics.json; restart server → runs still listed. Done: UI shows runs after backend restart.
10. **Determinism CI gate.** Files: `.github/workflows/ci.yml`, `tools/dev/ci_golden_run.py`. Notes: generate sample data, run one replay + one sweep twice, `sha256` compare artifacts. Done: CI job "determinism" required-green on main.

---

## PHASE 20 — Verdict

**Strong:** the replay engine's causal event loop and risk engine; MLtraining's online microstructure system (book reconstruction + online triple-barrier — legitimately uncommon at retail); walk-forward *intent* in the quality pipeline; data lake layout; typed API client; LOGBOOK discipline; validation.md honesty; test suite exists and passes.

**Fake or overclaimed:** the optimizer optimizes only a built-in MA crossover while the UI implies it sweeps your strategy; docs describe a `next_open` default that isn't implemented; "realistic fills" coexists with an infinite-liquidity fallback; streaming_engine's docstring advertises queue/partial fills it doesn't have; "screenshots" are drawn SVGs; benchmarks doc has no benchmarks; the committed C++ .exe silently becomes the engine on machines that have it.

**Biggest correctness risk:** the metrics + fill layer jointly — three Sharpe conventions, gross-of-fee heatmaps, stale-book as-of fills, reversal fee double-count (verified). Any equity curve this system prints today has an unquantified sign-unknown bias. Second: `ret_fwd_1` living inside the feature frame — leakage held off by vigilance only. Third: meta-overfitting via hand-iterated grid constants against one dataset.

**Biggest performance bottleneck:** row-wise Python event iteration (`iter_rows(named=True)` → dict → dataclass per trade) and the per-trade dict equity in agg replay. Fix those two and the platform is 10–100× faster before any Rust.

**Biggest architecture problem:** four engines and four accounting implementations with no shared truth, glued at the newest layer by `inject(globals())`. Consolidation is worth more than any new feature.

**Most impressive thing to build next:** the provenance-hashed run artifact + determinism CI gate + fill-model-level sensitivity table. That triad is what makes a skeptical quant engineer stop scrolling — nobody at retail ships "here is the hash, rerun it yourself, and here's how the PnL degrades as execution gets more honest."

**Stop doing:** adding strategy families and result folders (you have dozens of runs and one engine bug class contaminating all of them); maintaining two native stacks; scope-creep features in the backtesting backend (wallet tracker belongs elsewhere); bulk commits.

**Double down on:** the replay engine as the single execution truth; MLtraining→offline bridge; anti-overfit workflow as the product identity; the terminal UI as a *provenance* browser, not a chart browser.

Net: this is a serious, above-retail codebase wearing some costume jewelry. Strip the overclaims, fix the five P0 correctness items, consolidate to one engine + one ledger + one metrics module, and the sentence you want a recruiter to say — "this person understands correctness, speed, data, execution realism, and research discipline" — becomes defensible with evidence, not vibes.
