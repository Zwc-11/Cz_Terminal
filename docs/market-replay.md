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

Between snapshots, the book is held constant.
The last trade updates the last price, while best bid/ask remain from the last snapshot.

## Strategy Callbacks

Replay strategies may implement:
- `on_trade(event, market, portfolio, orders)`
- `on_snapshot(event, market, portfolio, orders)`
- `on_bar(bar, market, portfolio, orders)`

Each callback sees only past data (no look-ahead).
