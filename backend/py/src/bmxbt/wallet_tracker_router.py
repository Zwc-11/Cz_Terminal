from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from bmxbt.config import load_settings


router = APIRouter()
API_VERSION = "v1"

_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Any]] = {}
_WATCHLIST_LOCK = threading.Lock()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_ms() -> int:
    return int(_now_utc().timestamp() * 1000)


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        out = float(v)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except Exception:
        return default


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        return default


def _envelope(data: Any, warnings: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        "version": API_VERSION,
        "data": data,
        "warnings": warnings or [],
    }


def _cached(key: str, ttl_s: float, loader: Callable[[], Any]) -> Any:
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            ts, value = hit
            if now - ts < ttl_s:
                return value
    value = loader()
    with _CACHE_LOCK:
        _CACHE[key] = (now, value)
    return value


def _http_json(
    *,
    method: str,
    url: str,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    payload: Optional[Dict[str, Any]] = None,
    timeout_s: float = 8.0,
) -> Any:
    if params:
        qs = urlencode({k: v for k, v in params.items() if v is not None})
        if qs:
            url = f"{url}?{qs}"
    req_headers = {
        "Accept": "application/json",
        "User-Agent": "cz-terminal-wallet-tracker/1.0",
    }
    if headers:
        req_headers.update(headers)
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = Request(url=url, method=method.upper(), headers=req_headers, data=body)
    with urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def _watchlist_path() -> Path:
    settings = load_settings()
    return settings.data_root / "wallet_tracker" / "watchlist.json"


def _ensure_watchlist_file() -> Path:
    path = _watchlist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        seed = {
            "watchlist": [
                {
                    "id": "hyperliquid:0x31ca8395cf837de08b24da3f660e77761dfb974b",
                    "name": "Sample HL Wallet",
                    "address": "0x31ca8395cf837de08b24da3f660e77761dfb974b",
                    "provider": "hyperliquid",
                    "chain": "hyperliquid",
                    "tags": ["sample"],
                    "added_at_utc": _now_utc().isoformat(),
                }
            ]
        }
        path.write_text(json.dumps(seed, indent=2), encoding="utf-8")
    return path


def _read_watchlist() -> List[Dict[str, Any]]:
    path = _ensure_watchlist_file()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = payload.get("watchlist", [])
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "id": str(row.get("id", "")),
                "name": str(row.get("name", "")).strip() or str(row.get("address", "")),
                "address": str(row.get("address", "")).strip(),
                "provider": str(row.get("provider", "hyperliquid")).strip().lower(),
                "chain": str(row.get("chain", "hyperliquid")).strip().lower(),
                "tags": list(row.get("tags", [])) if isinstance(row.get("tags", []), list) else [],
                "added_at_utc": str(row.get("added_at_utc", _now_utc().isoformat())),
            }
        )
    return [r for r in out if r["address"]]


def _write_watchlist(rows: List[Dict[str, Any]]) -> None:
    path = _ensure_watchlist_file()
    payload = {"watchlist": rows}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _normalize_wallet_id(provider: str, address: str) -> str:
    return f"{provider.lower()}:{address.lower()}"


class AddWalletRequest(BaseModel):
    name: str = Field(default="")
    address: str
    provider: str = Field(default="hyperliquid")
    chain: str = Field(default="hyperliquid")
    tags: List[str] = Field(default_factory=list)


class DiscoveryRequest(BaseModel):
    provider: str = Field(default="nansen")
    token_symbol: str = Field(default="BTC")
    limit: int = Field(default=50, ge=5, le=250)
    only_new_positions: bool = Field(default=True)


def _hyperliquid_user_fills(address: str, start_ms: int, end_ms: int) -> List[Dict[str, Any]]:
    payload = {
        "type": "userFillsByTime",
        "user": address,
        "startTime": int(start_ms),
        "endTime": int(end_ms),
        "aggregateByTime": True,
    }
    data = _http_json(
        method="POST",
        url="https://api.hyperliquid.xyz/info",
        payload=payload,
        timeout_s=10.0,
    )
    return data if isinstance(data, list) else []


def _nansen_perp_trades(
    *,
    api_key: str,
    token_symbol: str,
    limit: int,
    only_new_positions: bool,
) -> List[Dict[str, Any]]:
    payload = {
        "filters": {"token_symbol": token_symbol.upper()},
        "only_new_positions": bool(only_new_positions),
        "pagination": {"page": 1, "per_page": int(min(max(limit, 10), 200))},
        "order_by": [{"field": "block_timestamp", "direction": "DESC"}],
    }
    data = _http_json(
        method="POST",
        url="https://api.nansen.ai/api/v1/smart-money/perp-trades",
        headers={"apiKey": api_key},
        payload=payload,
        timeout_s=12.0,
    )
    if isinstance(data, dict):
        rows = data.get("data", [])
        return rows if isinstance(rows, list) else []
    return []


def _debank_total_balance(address: str, access_key: str) -> Dict[str, Any]:
    return _http_json(
        method="GET",
        url="https://pro-openapi.debank.com/v1/user/total_balance",
        params={"id": address},
        headers={"AccessKey": access_key},
        timeout_s=10.0,
    )


def _debank_history(address: str, access_key: str, chain_id: str = "eth") -> List[Dict[str, Any]]:
    data = _http_json(
        method="GET",
        url="https://pro-openapi.debank.com/v1/user/history_list",
        params={"id": address, "chain_id": chain_id},
        headers={"AccessKey": access_key},
        timeout_s=10.0,
    )
    return data if isinstance(data, list) else []


def _ethplorer_address_info(address: str, api_key: str) -> Dict[str, Any]:
    return _http_json(
        method="GET",
        url=f"https://api.ethplorer.io/getAddressInfo/{address}",
        params={"apiKey": api_key},
        timeout_s=10.0,
    )


def _ethplorer_history(address: str, api_key: str, limit: int = 120) -> Dict[str, Any]:
    return _http_json(
        method="GET",
        url=f"https://api.ethplorer.io/getAddressHistory/{address}",
        params={"apiKey": api_key, "limit": int(min(max(limit, 10), 500))},
        timeout_s=10.0,
    )


def _etherscan_txlist(address: str, api_key: str, limit: int = 200) -> List[Dict[str, Any]]:
    data = _http_json(
        method="GET",
        url="https://api.etherscan.io/v2/api",
        params={
            "chainid": 1,
            "module": "account",
            "action": "txlist",
            "address": address,
            "startblock": 0,
            "endblock": 99999999,
            "page": 1,
            "offset": int(min(max(limit, 20), 1000)),
            "sort": "desc",
            "apikey": api_key,
        },
        timeout_s=10.0,
    )
    if isinstance(data, dict):
        result = data.get("result", [])
        return result if isinstance(result, list) else []
    return []


def _map_hyperliquid_feed(wallet_id: str, name: str, address: str, fills: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for row in fills:
        ts = _safe_int(row.get("time"))
        coin = str(row.get("coin", "")).upper()
        px = _safe_float(row.get("px"))
        sz = abs(_safe_float(row.get("sz")))
        value = px * sz
        pnl = _safe_float(row.get("closedPnl"))
        direction = str(row.get("dir", ""))
        side = "long" if "Long" in direction else ("short" if "Short" in direction else "flat")
        out.append(
            {
                "wallet_id": wallet_id,
                "wallet_name": name,
                "address": address,
                "provider": "hyperliquid",
                "source": "hyperliquid_info",
                "ts": ts,
                "symbol": coin,
                "side": side,
                "action": direction or "trade",
                "price": px,
                "size": sz,
                "value_usd": value,
                "pnl_usd": pnl,
                "tx_hash": str(row.get("hash", "")),
            }
        )
    return out


def _wallet_metrics_from_feed(wallet: Dict[str, Any], feed_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    pnl = [r.get("pnl_usd", 0.0) for r in feed_rows]
    realized = float(sum(_safe_float(v) for v in pnl))
    win_count = sum(1 for v in pnl if _safe_float(v) > 0)
    closed_count = sum(1 for v in pnl if abs(_safe_float(v)) > 1e-12)
    win_rate = (win_count / closed_count) if closed_count > 0 else 0.0
    traded_value = float(sum(_safe_float(r.get("value_usd")) for r in feed_rows))
    last_ts = max((_safe_int(r.get("ts")) for r in feed_rows), default=0)
    recency_score = 0.0
    if last_ts > 0:
        age_h = max((_now_ms() - last_ts) / 3_600_000.0, 0.0)
        recency_score = max(0.0, 1.0 - min(age_h / 72.0, 1.0))
    score = (
        (math.tanh(realized / 5000.0) * 35.0)
        + (win_rate * 35.0)
        + (math.tanh(traded_value / 100_000.0) * 20.0)
        + (recency_score * 10.0)
    )
    return {
        "wallet_id": wallet["id"],
        "wallet_name": wallet["name"],
        "address": wallet["address"],
        "provider": wallet["provider"],
        "chain": wallet["chain"],
        "tags": wallet.get("tags", []),
        "score": float(score),
        "realized_pnl_usd": float(realized),
        "win_rate": float(win_rate),
        "trade_count": int(len(feed_rows)),
        "closed_trade_count": int(closed_count),
        "traded_value_usd": float(traded_value),
        "last_activity_ts": int(last_ts),
        "last_activity_utc": datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).isoformat()
        if last_ts
        else None,
    }


def _discover_from_nansen(token_symbol: str, limit: int, only_new_positions: bool) -> Tuple[List[Dict[str, Any]], List[str]]:
    api_key = os.getenv("NANSEN_API_KEY", "").strip()
    if not api_key:
        return [], ["NANSEN_API_KEY not configured"]
    rows = _nansen_perp_trades(
        api_key=api_key,
        token_symbol=token_symbol,
        limit=max(limit * 2, 40),
        only_new_positions=only_new_positions,
    )
    agg: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        addr = str(row.get("trader_address", "")).lower()
        if not addr.startswith("0x") or len(addr) < 10:
            continue
        entry = agg.setdefault(
            addr,
            {
                "address": addr,
                "provider": "nansen",
                "chain": "hyperliquid",
                "name": str(row.get("trader_address_label", "")).strip() or "Nansen Smart Money",
                "trade_count": 0,
                "notional_usd": 0.0,
                "symbols": set(),
            },
        )
        entry["trade_count"] += 1
        entry["notional_usd"] += _safe_float(row.get("value_usd"))
        sym = str(row.get("token_symbol", "")).upper().strip()
        if sym:
            entry["symbols"].add(sym)
    out = []
    for item in agg.values():
        symbols = sorted(item["symbols"])
        notional = float(item["notional_usd"])
        score = math.log10(max(notional, 1.0)) * 20.0 + min(item["trade_count"], 60) * 0.75
        out.append(
            {
                "address": item["address"],
                "provider": item["provider"],
                "chain": item["chain"],
                "name": item["name"],
                "trade_count": int(item["trade_count"]),
                "notional_usd": notional,
                "symbols": symbols,
                "score": float(score),
                "source": "nansen_smart_money_perp_trades",
            }
        )
    out.sort(key=lambda r: r["score"], reverse=True)
    return out[: max(1, limit)], []


def _discover_static(token_symbol: str, limit: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    defaults = [
        {
            "address": "0x31ca8395cf837de08b24da3f660e77761dfb974b",
            "provider": "hyperliquid",
            "chain": "hyperliquid",
            "name": "Sample HL Wallet",
            "trade_count": 0,
            "notional_usd": 0.0,
            "symbols": [token_symbol.upper()],
            "score": 10.0,
            "source": "static_seed",
        }
    ]
    return defaults[: max(1, limit)], ["Using static fallback discovery. Add NANSEN_API_KEY for live smart-wallet discovery."]


def _wallet_feed_for_entry(entry: Dict[str, Any], start_ms: int, end_ms: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    warnings: List[str] = []
    provider = entry.get("provider", "").lower()
    address = entry.get("address", "")
    wallet_id = entry.get("id", _normalize_wallet_id(provider, address))
    wallet_name = entry.get("name", address)

    if provider in {"hyperliquid", "hl"}:
        try:
            fills = _hyperliquid_user_fills(address, start_ms, end_ms)
            return _map_hyperliquid_feed(wallet_id, wallet_name, address, fills), warnings
        except Exception as exc:
            return [], [f"{wallet_id}: hyperliquid fetch failed: {exc}"]

    if provider == "nansen":
        api_key = os.getenv("NANSEN_API_KEY", "").strip()
        if not api_key:
            return [], [f"{wallet_id}: NANSEN_API_KEY missing"]
        try:
            rows = _nansen_perp_trades(
                api_key=api_key,
                token_symbol="BTC",
                limit=200,
                only_new_positions=False,
            )
            feed = []
            for row in rows:
                if str(row.get("trader_address", "")).lower() != address.lower():
                    continue
                ts_raw = row.get("block_timestamp")
                ts = 0
                if isinstance(ts_raw, str):
                    try:
                        ts = int(datetime.fromisoformat(ts_raw.replace("Z", "+00:00")).timestamp() * 1000)
                    except Exception:
                        ts = 0
                feed.append(
                    {
                        "wallet_id": wallet_id,
                        "wallet_name": wallet_name,
                        "address": address,
                        "provider": "nansen",
                        "source": "nansen_smart_money_perp_trades",
                        "ts": ts,
                        "symbol": str(row.get("token_symbol", "")).upper(),
                        "side": str(row.get("side", "")).lower(),
                        "action": str(row.get("action", "")),
                        "price": _safe_float(row.get("price_usd")),
                        "size": _safe_float(row.get("token_amount")),
                        "value_usd": _safe_float(row.get("value_usd")),
                        "pnl_usd": 0.0,
                        "tx_hash": str(row.get("transaction_hash", "")),
                    }
                )
            return feed, warnings
        except Exception as exc:
            return [], [f"{wallet_id}: nansen fetch failed: {exc}"]

    if provider == "ethplorer":
        api_key = os.getenv("ETHPLORER_API_KEY", "freekey").strip() or "freekey"
        try:
            hist = _ethplorer_history(address, api_key=api_key, limit=120)
            operations = hist.get("operations", []) if isinstance(hist, dict) else []
            feed = []
            for row in operations if isinstance(operations, list) else []:
                ts = _safe_int(row.get("timestamp")) * 1000
                value = _safe_float(row.get("value"))
                price = _safe_float(row.get("price", {}).get("rate", 0.0)) if isinstance(row.get("price"), dict) else 0.0
                feed.append(
                    {
                        "wallet_id": wallet_id,
                        "wallet_name": wallet_name,
                        "address": address,
                        "provider": "ethplorer",
                        "source": "ethplorer_history",
                        "ts": ts,
                        "symbol": str(row.get("tokenInfo", {}).get("symbol", "")).upper() if isinstance(row.get("tokenInfo"), dict) else "",
                        "side": "unknown",
                        "action": str(row.get("type", "transfer")),
                        "price": price,
                        "size": value,
                        "value_usd": abs(value * price),
                        "pnl_usd": 0.0,
                        "tx_hash": str(row.get("transactionHash", "")),
                    }
                )
            return feed, warnings
        except Exception as exc:
            return [], [f"{wallet_id}: ethplorer fetch failed: {exc}"]

    if provider == "etherscan":
        api_key = os.getenv("ETHERSCAN_API_KEY", "").strip()
        if not api_key:
            return [], [f"{wallet_id}: ETHERSCAN_API_KEY missing"]
        try:
            txs = _etherscan_txlist(address, api_key=api_key, limit=200)
            feed = []
            for row in txs:
                ts = _safe_int(row.get("timeStamp")) * 1000
                value_eth = _safe_float(row.get("value")) / 1e18
                gas = _safe_float(row.get("gasUsed"))
                gas_price = _safe_float(row.get("gasPrice"))
                fee_eth = (gas * gas_price) / 1e18
                feed.append(
                    {
                        "wallet_id": wallet_id,
                        "wallet_name": wallet_name,
                        "address": address,
                        "provider": "etherscan",
                        "source": "etherscan_txlist",
                        "ts": ts,
                        "symbol": "ETH",
                        "side": "unknown",
                        "action": "transfer",
                        "price": 0.0,
                        "size": abs(value_eth),
                        "value_usd": 0.0,
                        "pnl_usd": -fee_eth,
                        "tx_hash": str(row.get("hash", "")),
                    }
                )
            return feed, warnings
        except Exception as exc:
            return [], [f"{wallet_id}: etherscan fetch failed: {exc}"]

    if provider == "debank":
        access_key = os.getenv("DEBANK_ACCESS_KEY", "").strip()
        if not access_key:
            return [], [f"{wallet_id}: DEBANK_ACCESS_KEY missing"]
        try:
            history = _debank_history(address, access_key, chain_id="eth")
            feed = []
            for row in history:
                ts = _safe_int(row.get("time_at")) * 1000
                value = _safe_float(row.get("usd_value"))
                feed.append(
                    {
                        "wallet_id": wallet_id,
                        "wallet_name": wallet_name,
                        "address": address,
                        "provider": "debank",
                        "source": "debank_history",
                        "ts": ts,
                        "symbol": str(row.get("token", {}).get("symbol", "")) if isinstance(row.get("token"), dict) else "",
                        "side": "unknown",
                        "action": str(row.get("cate_id", "history")),
                        "price": 0.0,
                        "size": 0.0,
                        "value_usd": abs(value),
                        "pnl_usd": 0.0,
                        "tx_hash": str(row.get("id", "")),
                    }
                )
            return feed, warnings
        except Exception as exc:
            return [], [f"{wallet_id}: debank fetch failed: {exc}"]

    return [], [f"{wallet_id}: provider '{provider}' not supported"]


def _build_follow_signals(feed_rows: List[Dict[str, Any]], wallet_metrics: Dict[str, Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    by_symbol: Dict[str, Dict[str, Any]] = {}
    recent_cut_ms = _now_ms() - (6 * 3600 * 1000)
    for row in feed_rows:
        ts = _safe_int(row.get("ts"))
        if ts < recent_cut_ms:
            continue
        symbol = str(row.get("symbol", "")).upper()
        if not symbol:
            continue
        side = str(row.get("side", "")).lower()
        if side not in {"long", "short", "buy", "sell"}:
            continue
        wallet_id = str(row.get("wallet_id", ""))
        score = _safe_float(wallet_metrics.get(wallet_id, {}).get("score", 0.0))
        bucket = by_symbol.setdefault(
            symbol,
            {
                "symbol": symbol,
                "buy_score": 0.0,
                "sell_score": 0.0,
                "buy_wallets": set(),
                "sell_wallets": set(),
                "last_ts": 0,
            },
        )
        if side in {"long", "buy"}:
            bucket["buy_score"] += score
            bucket["buy_wallets"].add(wallet_id)
        else:
            bucket["sell_score"] += score
            bucket["sell_wallets"].add(wallet_id)
        bucket["last_ts"] = max(bucket["last_ts"], ts)

    out: List[Dict[str, Any]] = []
    for sym, bucket in by_symbol.items():
        buy_score = _safe_float(bucket["buy_score"])
        sell_score = _safe_float(bucket["sell_score"])
        net = buy_score - sell_score
        direction = "long" if net >= 0 else "short"
        confidence = min(abs(net) / 200.0, 1.0)
        out.append(
            {
                "symbol": sym,
                "direction": direction,
                "confidence": float(confidence),
                "net_score": float(net),
                "buy_score": float(buy_score),
                "sell_score": float(sell_score),
                "buy_wallet_count": len(bucket["buy_wallets"]),
                "sell_wallet_count": len(bucket["sell_wallets"]),
                "last_activity_ts": int(bucket["last_ts"]),
            }
        )
    out.sort(key=lambda r: (abs(r["net_score"]), r["confidence"]), reverse=True)
    return out[: max(1, limit)]


def _provider_catalog() -> List[Dict[str, Any]]:
    return [
        {
            "id": "hyperliquid",
            "name": "Hyperliquid",
            "kind": "public",
            "auth_env": None,
            "rest": True,
            "websocket": True,
            "status": "ready",
            "docs_url": "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint",
            "notes": "Public user fills via /info (type=userFills/userFillsByTime).",
        },
        {
            "id": "nansen",
            "name": "Nansen API",
            "kind": "paid",
            "auth_env": "NANSEN_API_KEY",
            "rest": True,
            "websocket": False,
            "status": "ready" if os.getenv("NANSEN_API_KEY", "").strip() else "needs_key",
            "docs_url": "https://docs.nansen.ai/api/smart-money/perp-trades",
            "notes": "Smart Money endpoints incl. perp trades and DEX trades.",
        },
        {
            "id": "arkham",
            "name": "Arkham Intel API",
            "kind": "paid",
            "auth_env": "ARKHAM_API_KEY",
            "rest": True,
            "websocket": True,
            "status": "research_mode",
            "docs_url": "https://docs.intel.arkm.com/",
            "notes": "Entity/address intelligence + transfers WebSocket; integration blueprint included.",
        },
        {
            "id": "debank",
            "name": "DeBank OpenAPI",
            "kind": "paid",
            "auth_env": "DEBANK_ACCESS_KEY",
            "rest": True,
            "websocket": False,
            "status": "ready" if os.getenv("DEBANK_ACCESS_KEY", "").strip() else "needs_key",
            "docs_url": "https://docs.cloud.debank.com/en/readme/api-pro-reference/user",
            "notes": "Portfolio, history, protocol positions; AccessKey header required.",
        },
        {
            "id": "ethplorer",
            "name": "Ethplorer",
            "kind": "freemium",
            "auth_env": "ETHPLORER_API_KEY",
            "rest": True,
            "websocket": False,
            "status": "ready",
            "docs_url": "https://github.com/EverexIO/Ethplorer/wiki/ethplorer-api",
            "notes": "Supports freekey for dev/testing with strict rate limits.",
        },
        {
            "id": "etherscan",
            "name": "Etherscan v2",
            "kind": "freemium",
            "auth_env": "ETHERSCAN_API_KEY",
            "rest": True,
            "websocket": False,
            "status": "ready" if os.getenv("ETHERSCAN_API_KEY", "").strip() else "needs_key",
            "docs_url": "https://docs.etherscan.io/api-reference/endpoint/txlist",
            "notes": "Address tx/internals/token transfers, requires API key.",
        },
        {
            "id": "solscan",
            "name": "Solscan Pro API",
            "kind": "paid",
            "auth_env": "SOLSCAN_API_KEY",
            "rest": True,
            "websocket": False,
            "status": "research_mode",
            "docs_url": "https://docs.solscan.io/solscan-pro-api-data-coverage",
            "notes": "Account portfolio/transactions endpoints; Pro plan key required.",
        },
        {
            "id": "chaininsight",
            "name": "ChainInsight API (CN)",
            "kind": "paid",
            "auth_env": "CHAININSIGHT_API_KEY",
            "rest": True,
            "websocket": True,
            "status": "research_mode",
            "docs_url": "https://chaininsight-3.gitbook.io/api/documentation",
            "notes": "Chinese-language KOL trade push + wallet tags API.",
        },
    ]


@router.get("/wallet-tracker/providers")
def wallet_tracker_providers() -> Dict[str, Any]:
    data = {
        "as_of_utc": _now_utc().isoformat(),
        "providers": _provider_catalog(),
    }
    return _envelope(data)


@router.get("/wallet-tracker/watchlist")
def wallet_tracker_watchlist() -> Dict[str, Any]:
    with _WATCHLIST_LOCK:
        rows = _read_watchlist()
    data = {
        "as_of_utc": _now_utc().isoformat(),
        "count": len(rows),
        "rows": rows,
    }
    return _envelope(data)


@router.post("/wallet-tracker/watchlist")
def wallet_tracker_add_wallet(request: AddWalletRequest) -> Dict[str, Any]:
    addr = request.address.strip().lower()
    if len(addr) < 8:
        raise HTTPException(status_code=400, detail="Address looks too short")
    provider = request.provider.strip().lower() or "hyperliquid"
    wallet_id = _normalize_wallet_id(provider, addr)
    row = {
        "id": wallet_id,
        "name": request.name.strip() or addr,
        "address": addr,
        "provider": provider,
        "chain": request.chain.strip().lower() or provider,
        "tags": sorted({str(t).strip() for t in request.tags if str(t).strip()}),
        "added_at_utc": _now_utc().isoformat(),
    }
    with _WATCHLIST_LOCK:
        rows = _read_watchlist()
        by_id = {r["id"]: r for r in rows}
        by_id[wallet_id] = row
        merged = sorted(by_id.values(), key=lambda r: r["added_at_utc"])
        _write_watchlist(merged)
    return _envelope({"wallet": row, "count": len(merged)})


@router.delete("/wallet-tracker/watchlist/{wallet_id}")
def wallet_tracker_remove_wallet(wallet_id: str) -> Dict[str, Any]:
    with _WATCHLIST_LOCK:
        rows = _read_watchlist()
        kept = [r for r in rows if r.get("id") != wallet_id]
        _write_watchlist(kept)
    return _envelope({"removed": wallet_id, "count": len(kept)})


@router.post("/wallet-tracker/discovery")
def wallet_tracker_discovery(request: DiscoveryRequest) -> Dict[str, Any]:
    provider = request.provider.strip().lower()
    warnings: List[str] = []
    rows: List[Dict[str, Any]] = []
    try:
        if provider == "nansen":
            rows, warn = _discover_from_nansen(
                token_symbol=request.token_symbol,
                limit=request.limit,
                only_new_positions=request.only_new_positions,
            )
            warnings.extend(warn)
        else:
            rows, warn = _discover_static(request.token_symbol, request.limit)
            warnings.extend(warn)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Discovery failed: {exc}")
    return _envelope(
        {
            "provider": provider,
            "token_symbol": request.token_symbol.upper(),
            "count": len(rows),
            "rows": rows,
            "as_of_utc": _now_utc().isoformat(),
        },
        warnings,
    )


@router.get("/wallet-tracker/feed")
def wallet_tracker_feed(
    hours: int = Query(default=72, ge=1, le=24 * 30),
    limit: int = Query(default=300, ge=20, le=2000),
) -> Dict[str, Any]:
    start_ms = _now_ms() - int(hours * 3600 * 1000)
    end_ms = _now_ms()
    with _WATCHLIST_LOCK:
        watchlist = _read_watchlist()
    if not watchlist:
        return _envelope(
            {
                "as_of_utc": _now_utc().isoformat(),
                "count": 0,
                "rows": [],
                "hours": hours,
            },
            ["Watchlist is empty. Add wallets first."],
        )

    all_rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    with ThreadPoolExecutor(max_workers=min(8, len(watchlist))) as pool:
        futures = [pool.submit(_wallet_feed_for_entry, entry, start_ms, end_ms) for entry in watchlist]
        for fut in as_completed(futures):
            rows, warn = fut.result()
            if rows:
                all_rows.extend(rows)
            if warn:
                warnings.extend(warn)

    all_rows.sort(key=lambda r: _safe_int(r.get("ts")), reverse=True)
    return _envelope(
        {
            "as_of_utc": _now_utc().isoformat(),
            "count": len(all_rows[:limit]),
            "hours": hours,
            "rows": all_rows[:limit],
        },
        warnings,
    )


@router.get("/wallet-tracker/metrics")
def wallet_tracker_metrics(
    hours: int = Query(default=72, ge=1, le=24 * 30),
) -> Dict[str, Any]:
    start_ms = _now_ms() - int(hours * 3600 * 1000)
    end_ms = _now_ms()
    with _WATCHLIST_LOCK:
        watchlist = _read_watchlist()
    if not watchlist:
        return _envelope(
            {
                "as_of_utc": _now_utc().isoformat(),
                "hours": hours,
                "rows": [],
            },
            ["Watchlist is empty. Add wallets first."],
        )

    metrics_rows: List[Dict[str, Any]] = []
    warnings: List[str] = []
    with ThreadPoolExecutor(max_workers=min(8, len(watchlist))) as pool:
        futures = [pool.submit(_wallet_feed_for_entry, entry, start_ms, end_ms) for entry in watchlist]
        for entry, fut in zip(watchlist, futures):
            rows, warn = fut.result()
            metrics_rows.append(_wallet_metrics_from_feed(entry, rows))
            if warn:
                warnings.extend(warn)
    metrics_rows.sort(key=lambda r: r["score"], reverse=True)
    return _envelope(
        {
            "as_of_utc": _now_utc().isoformat(),
            "hours": hours,
            "count": len(metrics_rows),
            "rows": metrics_rows,
        },
        warnings,
    )


@router.get("/wallet-tracker/signals")
def wallet_tracker_signals(
    hours: int = Query(default=72, ge=1, le=24 * 30),
    limit: int = Query(default=20, ge=3, le=80),
) -> Dict[str, Any]:
    start_ms = _now_ms() - int(hours * 3600 * 1000)
    end_ms = _now_ms()
    with _WATCHLIST_LOCK:
        watchlist = _read_watchlist()
    if not watchlist:
        return _envelope(
            {"as_of_utc": _now_utc().isoformat(), "rows": [], "count": 0, "hours": hours},
            ["Watchlist is empty. Add wallets first."],
        )

    all_rows: List[Dict[str, Any]] = []
    wallet_metrics_map: Dict[str, Dict[str, Any]] = {}
    warnings: List[str] = []
    with ThreadPoolExecutor(max_workers=min(8, len(watchlist))) as pool:
        futures = [pool.submit(_wallet_feed_for_entry, entry, start_ms, end_ms) for entry in watchlist]
        for entry, fut in zip(watchlist, futures):
            rows, warn = fut.result()
            all_rows.extend(rows)
            wallet_metrics_map[entry["id"]] = _wallet_metrics_from_feed(entry, rows)
            if warn:
                warnings.extend(warn)

    all_rows.sort(key=lambda r: _safe_int(r.get("ts")), reverse=True)
    signals = _build_follow_signals(all_rows, wallet_metrics_map, limit=limit)
    return _envelope(
        {
            "as_of_utc": _now_utc().isoformat(),
            "hours": hours,
            "count": len(signals),
            "rows": signals,
        },
        warnings,
    )
