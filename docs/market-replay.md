# Market Replay Engine

This document describes the event-driven replay engine and its time semantics.

## Overview

The replay engine replays Binance USDT-M data in timestamp order, combining:
- Trade events (trades or aggTrades)
- L2 order book snapshots (bookDepth)

The engine runs in two modes:
- Run mode: process all events until end_ts
- Step mode: process N events at a time for interactive playback

## Event Merge Rules

Events are merged into a single time-ordered stream:
- Events are ordered by `ts` ascending.
- When timestamps are equal, snapshots are applied before trades (stable tie-break).
- This ensures the book is refreshed before trade processing at the same timestamp.

## Replay Loop

For each event:
1) Update market state (trade or snapshot).
2) Execute OMS logic (fills, queue tracking).
3) Invoke strategy callback for the event type.
4) Record fills, equity, and progress.

Derived bars (optional) are built from trades and emitted on interval boundaries
to support `on_bar` callbacks without relying on external candles.

## Determinism

Probabilistic fill models use a seeded RNG (`seed` in ReplayConfig).
When `deterministic=true`, the RNG is fixed and repeated runs produce identical fills.

## Stale Book Behavior

Between snapshots, the book is held constant by default.
When `trade_through=true`, trades reduce top-of-book levels until the trade quantity is consumed.

## Strategy Callbacks

Replay strategies may implement:
- `on_trade(event, market, portfolio, orders)`
- `on_snapshot(event, market, portfolio, orders)`
- `on_bar(bar, market, portfolio, orders)`

Each callback sees only past data (no look-ahead).

## Replay CLI (Scaffold)

A Python CLI exists as a subprocess-friendly scaffold:
- Module: `bmxbt.engine.replay.cli`
- Writes `data/runs/<run_id>/progress.json` and `perf.json`
- Outputs final artifacts to `data/runs/<run_id>/result.json`

Set `BMXBT_REPLAY_SUBPROCESS=1` to run replay via the subprocess path
from FastAPI (progress uses file heartbeats; SSE polls them).

## C++ Engine + Python Bridge (Scaffold)

The C++ engine lives in `engine_cpp/` and reads a fixed-width binary event stream.
It supports:
- DLL strategy plugins (export `create_strategy` / `destroy_strategy`)
- A non-blocking Python bridge that consumes bar closes via `bar_feed.jsonl`
- File-based progress heartbeats (`progress.json`) and perf reports (`perf.json`)

See `engine_cpp/README.md` for build/run steps and the binary format.
