# Strategy: Explainable Microstructure (arXiv 2602.00776)

## Implementation Mapping
- 1-second microstructure features:
  - `l1_imbalance`
  - `net_order_flow`
  - `vwap_sell_to_mid`
  - `volatility`
  - `spread`
  - `volume_concentration`
  - `volume_traded`
  - `trade_price_variance`
  - `n_trades`
  - `vwap_buy_to_mid`
- Target: `log(mid[t+3s] / mid[t])`
- Model: `CatBoostRegressor` with small Optuna tuning and GMADL-based model selection.
- Signal: symmetric threshold on predicted return, then sign-based position.
- Execution: replay engine market orders with top-of-book depth fills.

## Notes
- Paper-specific thresholds/hyperparameters were not fully disclosed in the text, so they are optimized on local data.
