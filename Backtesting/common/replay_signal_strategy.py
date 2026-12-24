"""
Generic target-position strategy for bmxbt replay.

The loader injects `params` with:
- signal_changes: list[[ts_ms, target_qty]], ts_ms = the moment of the decision (common/schedule.py)
- stop_loss_pct: float | None
"""

state = {
    "changes": [],
    "next_idx": 0,
    "stop_loss_pct": None,
    "entry_price": None,
}


def _get_mid(market):
    if market.best_bid is not None and market.best_ask is not None:
        return (market.best_bid + market.best_ask) / 2.0
    if market.last_price:
        return float(market.last_price)
    return None


def _apply_target(target_qty, market, portfolio, orders):
    current = float(portfolio.position.qty)
    delta = float(target_qty) - current
    if abs(delta) < 1e-9:
        return
    if delta > 0:
        orders.buy_market(abs(delta))
    else:
        orders.sell_market(abs(delta))


def _check_stop_loss(market, portfolio, orders):
    stop_loss_pct = state.get("stop_loss_pct")
    if not stop_loss_pct:
        return
    qty = float(portfolio.position.qty)
    if abs(qty) < 1e-9:
        state["entry_price"] = None
        return
    entry = state.get("entry_price")
    price = _get_mid(market)
    if entry is None or price is None or entry <= 0:
        return
    if qty > 0 and price <= entry * (1.0 - stop_loss_pct):
        orders.sell_market(abs(qty))
    elif qty < 0 and price >= entry * (1.0 + stop_loss_pct):
        orders.buy_market(abs(qty))


def on_init(market, portfolio, orders):
    raw_changes = params.get("signal_changes", [])
    changes = []
    for item in raw_changes:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        ts = int(item[0])
        target = float(item[1])
        changes.append((ts, target))
    changes.sort(key=lambda x: x[0])
    state["changes"] = changes
    state["next_idx"] = 0
    stop_loss_pct = params.get("stop_loss_pct")
    state["stop_loss_pct"] = float(stop_loss_pct) if stop_loss_pct is not None else None
    state["entry_price"] = None


def on_bar(bar, market, portfolio, orders):
    # This runs at the first trade after the bar has closed. The clock is the market's, not the
    # opening time of the bar.
    ts = int(market.ts)
    idx = int(state.get("next_idx", 0))
    changes = state.get("changes", [])
    target = None
    while idx < len(changes) and int(changes[idx][0]) <= ts:
        target = float(changes[idx][1])
        idx += 1
    state["next_idx"] = idx
    if target is not None:
        _apply_target(target, market, portfolio, orders)


def on_trade(event, market, portfolio, orders):
    _check_stop_loss(market, portfolio, orders)


def on_fill(fill, market, portfolio, orders):
    qty = float(portfolio.position.qty)
    if abs(qty) < 1e-9:
        state["entry_price"] = None
        return
    # Average entry in portfolio is already maintained by engine.
    state["entry_price"] = float(portfolio.position.avg_price)
