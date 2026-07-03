# Strategies

## Parameter Specification
Parameters are discovered via comment annotations only:

```text
# @param <name> <type> default=<value> sweep=<values>
```

Examples:
```text
# @param atr_period int default=14 sweep=10,14,20
# @param lookback int default=20 sweep=range(10,51,5)
# @param atr_mult float default=2.0 sweep=linspace(0.5,2.0,7)
# @param use_ema bool default=false sweep=true,false
```

Supported types: `int`, `float`, `bool`, `str`.

## Notes
- The parser never executes code and never evaluates Python ASTs.
- Malformed annotations produce warnings but do not crash the editor.
- The UI preserves user-entered values when the param list changes.

## Strategy Template (Python)
```python
# @param fast_period int default=20 sweep=10,20,30
# @param slow_period int default=50 sweep=50,100,150
# @param use_ema bool default=false sweep=true,false

# Your strategy code goes here
```

## Replay Strategy Callbacks

Replay strategies can implement the following callbacks:

```python
def on_trade(event, market, portfolio, orders):
    # event.ts, event.price, event.qty, event.side
    # market.best_bid, market.best_ask, market.mid
    # portfolio.position.qty, portfolio.cash
    # orders.buy_market(...), orders.sell_limit(...)
    pass

def on_snapshot(event, market, portfolio, orders):
    pass

def on_bar(bar, market, portfolio, orders):
    # bar.ts, bar.open, bar.high, bar.low, bar.close, bar.volume
    pass
```

Strategies are executed in a causal order with no look-ahead.

## Paper Strategy Backtests

Research-inspired strategy implementations that run on the trade-by-trade replay engine are under:

- `Backtesting/strategies/explainable_microstructure/`
- `Backtesting/strategies/nn_trading/`
- `Backtesting/strategies/lasso_factor/`

Run all three and generate a combined report:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_paper_strategies.py
```
