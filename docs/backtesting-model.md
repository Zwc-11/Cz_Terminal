# Backtesting Model

## Execution Timing
- `next_open` (default): signal at bar close, fill at the open of the next bar.
- `same_close`: signal and fill on the same bar close. That price can no longer be had once it is
  known, so this is for comparison only.

## No future
A bar is stamped with the time it opens, but its close, high and low are known only when it is over.
Three rules follow, and the code refuses to run without them:

1. **Every decision carries the moment it was made**, the close of its bar.
   `Backtesting/common/schedule.py::decided_changes` is the one place that stamps target positions;
   the Python replay, the trade replay, the bar replay and the C++ plugin all read that stamp.
2. **Nothing trades before its stamp.** Market orders woken by a trade pay the worse of the last book
   and that trade. A cancel or a change of price takes as long as an order.
3. **The future is changed and the past must not move.** `bmxbt.research.future_blind` runs the same
   code on data that is cut off after a moment, then on data that is nonsense after it. A decision
   before that moment that changes raises `FutureUsed`. `run_bar_backtest` does this for every
   strategy it is given; `Backtesting/tests/test_future_blind.py` does it for every signal builder.

### Results from before 24 December 2026
These had a view of the future and have to be run again before anyone relies on them:

| Run | What it knew |
|---|---|
| `run_paper_event_fill_reduced`, pairs | decided on the close of a 5-minute bar, bought at its first trade |
| `run_paper_event_fill_reduced` and `run_exact_paper_native_backtests`, momentum | sized each week with that week's own return |
| `run_quality_trade_full_dataset`, walk-forward | the trend of the whole day, and how often a setting would trade that day |
| all quality runs | the median price impact of the whole history |
| `jump_style_alpha` with depth | trades up to 5 seconds after each snapshot |
| `nn_trading` | training labels up to 12 bars into the test period |
| every run with a notional size | the median or 95th percentile price of the whole period, as size |
| moving averages in the UI and the optimizer | filled at the close that gave the signal |
| bar replay in the UI | filled market orders at the close that gave the signal, limit orders at any price |
| `run_dynamic_grid`, `run_vol_managed_momentum_reduced` | reported the best grid and the best variant of the period |
| `run_paper_strategies` | reported the setting that traded most in the test window, without fees |

Cached bars built before that date can start a day with a price from later that day. Rebuild them with
`overwrite`. The dynamic grid now reports equal shares in all grids, the momentum run its middle
variant, `run_paper_strategies` its first candidate. The in-sample modes still pick after seeing the
results: they describe the past and are not a forecast.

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

The yearly Sharpe ratio is made of daily returns, days without a trade included, whatever the length
of the bars.

## Determinism
Runs are deterministic when the `seed` in `shared/config/config.yaml` is fixed. The API sets the RNG seed at startup for reproducible optimization grids.
