# Backtesting Model

## Execution Timing
- `next_open` (default): signal at bar close, fill at next bar open.
- `same_close`: signal and fill on the same bar close.

## Slippage and Fees
- Slippage is modeled as either depth-based or a simple bps adjustment.
- Fees are applied in basis points (bps) per trade.

## Positioning
- Default position mode is `net`.
- Leverage limits are enforced by `max_leverage` on the run request.

## Metrics
The engine reports:
- Sharpe
- Total return
- Max drawdown
- Profit factor
- Win rate

## Determinism
Runs are deterministic when the `seed` in `shared/config/config.yaml` is fixed. The API sets the RNG seed at startup for reproducible optimization grids.
