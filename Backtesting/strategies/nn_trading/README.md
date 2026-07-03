# Strategy: NN Trading (10.1007/s00500-025-10980-7)

## Implementation Mapping
- Timeframe: 4h bars.
- Feature set (36):
  - 23 candlestick pattern flags.
  - 6 indicators (`Bollinger`, `ULTOSC`, `RSI`, close % change, z-score, volume z-score).
  - 4 EMA crossover features.
  - 3 temporal features (slot in day, weekday, month).
- Labeling: buy/hold/sell with `alpha` and `beta` thresholds and `(BWin, FWin)` windows from paper candidates.
- Model: MLP classifier with hidden layers `(128, 64, 32)`.
- Trading rule: buy-only with stop-loss (`10%`) and fee-aware execution.
- Execution: replay engine trade-by-trade fills.

## Notes
- Paper code archive was referenced on figshare but inaccessible from this environment due WAF challenge; this implementation follows the method description in the paper text.
