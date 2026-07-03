# Realtime Risk Engine

## Goal
Build a deterministic pre/in/post-trade risk layer that can enforce hard constraints and auto-shrink risk under stress.

## Module
- `backend/py/src/bmxbt/risk/models.py`
- `backend/py/src/bmxbt/risk/engine.py`
- `backend/py/src/bmxbt/risk/attribution.py`

## Controls Implemented
### Pre-trade
- Max order size (`max_order_qty`)
- Max absolute position (`max_abs_position_qty`)
- Max notional per order (`max_notional_per_order`)
- Max leverage (`max_leverage`)
- Max order rate per minute (`max_orders_per_min`)
- Min order interval (`min_order_interval_ms`)
- Limit price deviation cap (`max_limit_deviation_bps`)
- Optional short disable (`allow_short`)

### In-trade
- Dynamic mode switching:
  - `normal`
  - `reduce_only`
  - `cancel_only`
  - `halted` (kill switch)
- Stress inputs:
  - realized volatility (bps)
  - toxicity proxy
  - drawdown
- Automatic cancel-all when mode is `cancel_only` or `halted`.

### Post-trade
- Loss reason classifier in `classify_loss_reason(...)` for fast attribution buckets:
  - `toxic_flow_adverse_selection`
  - `volatility_regime_break`
  - `overheld_position`
  - `weak_signal_entry`
  - `adverse_move_after_entry`
  - `slippage_or_impact_tail`
  - `model_miss_or_regime_shift`

## API/Replay Integration
- `ReplayRunRequest` and `ReplaySweepRequest` accept:
  - `risk_enabled: bool`
  - `risk_limits: Dict[str, Any]`
- Replay outputs include:
  - `risk_events` (mode changes, rejections, clipping, cancel-all actions)

## Example `risk_limits`
```json
{
  "max_order_qty": 2.0,
  "max_abs_position_qty": 8.0,
  "max_notional_per_order": 150000.0,
  "max_leverage": 25.0,
  "max_orders_per_min": 180,
  "min_order_interval_ms": 40,
  "max_limit_deviation_bps": 15.0,
  "reduce_only_drawdown_pct": 0.12,
  "cancel_only_drawdown_pct": 0.18,
  "kill_switch_drawdown_pct": 0.25,
  "emergency_volatility_bps": 110.0,
  "emergency_toxicity_score": 0.95
}
```
