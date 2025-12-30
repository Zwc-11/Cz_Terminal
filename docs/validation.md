# Validation and Realism

This system is designed for realistic market replay, but it is not
a perfect reconstruction of exchange matching.

## What is realistic

- Events replay in time order (no look-ahead).
- Fills depend on snapshot depth and traded volume.
- Fees and slippage are applied per fill.
- Deterministic mode enables reproducible runs.

## What is not identifiable

- Exact queue position (order book updates are snapshot-only).
- Hidden liquidity or iceberg behavior.
- Exchange matching rules beyond price-time priority.

## Recommended Use

- Use replay for strategy validation and stress testing.
- Compare with bar backtests to measure sensitivity to microstructure.
- Do not interpret results as exact execution performance.
