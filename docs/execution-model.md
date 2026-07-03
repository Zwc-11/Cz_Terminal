# Execution Model

This document describes the OMS assumptions used by the replay engine.

## Order Types

- Market
- Limit (GTC)
- Cancel
- Replace

Orders may partially fill. Market orders are filled immediately against the
current snapshot depth (VWAP across levels).

## Fees

Fees are applied per fill:
- If maker/taker fees are provided, they are used per order type.
- Otherwise `fees_bps` is applied to all fills.

Fees are included in realized PnL and portfolio cash.

## Slippage for Market Orders

Market orders consume snapshot depth using VWAP:
- Depth levels are traversed until the quantity is filled.
- If depth is insufficient, the last trade price is used as a fallback.

The market fill model is configurable:
- `mid` uses the midpoint (research-only)
- `top` crosses at best bid/ask
- `depth` walks the book levels (default)

If `slippage_bps` is set, the fill price is adjusted by the bps after the base model.

## Limit Fill Models

Limit order fills are approximated using one of three models:

A) Optimistic
- Fills as soon as a trade prints through the limit price.

B) Conservative (default)
- Fills only when cumulative traded volume through price exceeds:
  `alpha * queue_estimate + order_qty`

C) Probabilistic
- Uses `volume_through / (alpha * queue_estimate + order_qty)` as a probability.
- Seeded randomness enables deterministic runs when requested.

Queue estimates are taken from the snapshot at order placement.

## Latency

Optional `latency_ms` delays order arrival.
Orders become active only after the latency period elapses.

## Limitations

- Snapshot-only L2 (no incremental updates).
- Queue estimate is approximate and does not model order cancellations.
- Aggressor side is inferred from Binance fields; this is not a full order book.
