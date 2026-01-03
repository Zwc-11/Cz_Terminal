from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Dict, List


def _load_config(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Bridge config must be a JSON object")
    return data


def _load_strategy(source: str, params: Dict[str, Any]):
    env: Dict[str, Any] = {}
    if params:
        env.update(params)
        env["params"] = params
    exec(source, env)
    return env.get("on_bar")


def _normalize_order(order: Dict[str, Any]) -> Dict[str, Any] | None:
    action = str(order.get("action", "")).lower()
    if action in {"cancel", "replace"}:
        order_id = order.get("order_id")
        if order_id is None:
            return None
        payload: Dict[str, Any] = {
            "action": action,
            "order_id": float(order_id),
        }
        if action == "replace":
            if order.get("qty") is not None:
                payload["qty"] = float(order.get("qty"))
            if order.get("price") is not None:
                payload["price"] = float(order.get("price"))
        return payload

    side = order.get("side")
    qty = order.get("qty")
    if side is None or qty is None:
        return None
    side_norm = str(side).lower()
    if side_norm in {"buy", "long", "1"}:
        side_val = 1
    elif side_norm in {"sell", "short", "-1"}:
        side_val = -1
    else:
        return None
    order_type = str(order.get("type", "market")).lower()
    price = order.get("price")
    payload = {
        "side": side_val,
        "qty": float(qty),
        "type": "limit" if order_type == "limit" else "market",
        "price": float(price) if price is not None else 0.0,
    }
    if order.get("order_id") is not None:
        payload["order_id"] = float(order.get("order_id"))
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Python strategy bridge (bar-driven)")
    parser.add_argument("--config", required=True, help="Path to JSON config")
    args = parser.parse_args()

    cfg = _load_config(Path(args.config))
    bar_feed = Path(cfg.get("bar_feed", "bar_feed.jsonl"))
    orders_out = Path(cfg.get("orders_out", "orders.json"))
    strategy_source = cfg.get("strategy_source", "")
    params = cfg.get("params", {}) or {}

    on_bar = _load_strategy(strategy_source, params)
    bars: List[Dict[str, Any]] = []

    bar_feed.parent.mkdir(parents=True, exist_ok=True)
    orders_out.parent.mkdir(parents=True, exist_ok=True)

    if not bar_feed.exists():
        bar_feed.touch()

    with bar_feed.open("r", encoding="utf-8") as handle:
        handle.seek(0, 2)
        while True:
            line = handle.readline()
            if not line:
                time.sleep(0.05)
                continue
            try:
                bar = json.loads(line)
            except json.JSONDecodeError:
                continue
            bars.append(bar)
            if not callable(on_bar):
                continue
            try:
                result = on_bar(bars)
            except Exception:
                continue
            orders: List[Dict[str, Any]] = []
            if isinstance(result, dict):
                normalized = _normalize_order(result)
                if normalized:
                    orders.append(normalized)
            elif isinstance(result, list):
                for item in result:
                    if isinstance(item, dict):
                        normalized = _normalize_order(item)
                        if normalized:
                            orders.append(normalized)
            if not orders:
                continue
            payload = {"ts": bar.get("ts"), "orders": orders}
            orders_out.write_text(json.dumps(payload), encoding="utf-8")


if __name__ == "__main__":
    main()
