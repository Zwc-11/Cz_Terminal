from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import statistics
import threading
import time
from typing import Any, Callable, Dict, List, Tuple
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import load_settings


router = APIRouter()

API_VERSION = "v1"
BINANCE_FAPI_BASE = "https://fapi.binance.com"
HTTP_TIMEOUT_S = 4.0

_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Tuple[float, Any]] = {}


def _envelope(data: Any, warnings: List[str] | None = None) -> Dict[str, Any]:
    return {
        "version": API_VERSION,
        "data": data,
        "warnings": warnings or [],
    }


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except Exception:
        return default


def _fetch_json(path: str, params: Dict[str, Any] | None = None) -> Any:
    query = f"?{urlencode(params)}" if params else ""
    url = f"{BINANCE_FAPI_BASE}{path}{query}"
    req = Request(
        url=url,
        headers={
            "User-Agent": "cz-terminal/1.0",
            "Accept": "application/json",
        },
    )
    with urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
        payload = resp.read()
    return json.loads(payload.decode("utf-8"))


def _cached(key: str, ttl_s: float, loader: Callable[[], Any]) -> Any:
    now = time.time()
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item is not None:
            ts, value = item
            if now - ts < ttl_s:
                return value
    value = loader()
    with _CACHE_LOCK:
        _CACHE[key] = (now, value)
    return value


def _fallback_overview_local(symbol: str = "BTCUSDT") -> Dict[str, Any]:
    settings = load_settings()
    end_day = datetime.now(timezone.utc).date()
    start_day = end_day - timedelta(days=3)
    bars, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        symbol,
        "1m",
        start_day.isoformat(),
        end_day.isoformat(),
    )
    if bars.is_empty():
        return {
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "rows": [],
            "breadth": {
                "advancers": 0,
                "decliners": 0,
                "unchanged": 0,
                "mean_change_24h": 0.0,
                "median_change_24h": 0.0,
                "top_gainers": [],
                "top_losers": [],
            },
            "source": "local_fallback",
        }
    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    last = _safe_float(df["close"].iloc[-1])
    ago = _safe_float(df["close"].iloc[max(0, len(df) - 1440)])
    change = ((last / ago) - 1.0) * 100.0 if ago > 0 else 0.0
    row = {
        "symbol": symbol,
        "last_price": last,
        "change_pct_24h": change,
        "high_price_24h": float(df["high"].iloc[-1440:].max()) if len(df) >= 2 else last,
        "low_price_24h": float(df["low"].iloc[-1440:].min()) if len(df) >= 2 else last,
        "volume_quote_24h": float((df["close"].iloc[-1440:] * df["volume"].iloc[-1440:]).sum()),
        "funding_rate": 0.0,
        "mark_price": last,
        "bid_price": last,
        "ask_price": last,
        "spread_bps": 0.0,
        "liquidity_score": 0.0,
    }
    return {
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "rows": [row],
        "breadth": {
            "advancers": 1 if change > 0 else 0,
            "decliners": 1 if change < 0 else 0,
            "unchanged": 1 if abs(change) < 1e-12 else 0,
            "mean_change_24h": change,
            "median_change_24h": change,
            "top_gainers": [row],
            "top_losers": [row],
        },
        "source": "local_fallback",
    }


def _build_overview(limit: int, quote_asset: str, min_quote_volume: float) -> Dict[str, Any]:
    quote_asset = quote_asset.upper().strip()
    key = f"overview:{limit}:{quote_asset}:{min_quote_volume:.2f}"

    def load() -> Dict[str, Any]:
        ticker_24h = _fetch_json("/fapi/v1/ticker/24hr")
        book = _fetch_json("/fapi/v1/ticker/bookTicker")
        premium = _fetch_json("/fapi/v1/premiumIndex")

        book_map = {str(r.get("symbol")): r for r in (book if isinstance(book, list) else [])}
        premium_map = {str(r.get("symbol")): r for r in (premium if isinstance(premium, list) else [])}

        rows: List[Dict[str, Any]] = []
        for row in ticker_24h if isinstance(ticker_24h, list) else []:
            symbol = str(row.get("symbol", "")).upper()
            if not symbol.endswith(quote_asset):
                continue
            quote_volume = _safe_float(row.get("quoteVolume"))
            if quote_volume < min_quote_volume:
                continue

            book_row = book_map.get(symbol, {})
            premium_row = premium_map.get(symbol, {})
            bid = _safe_float(book_row.get("bidPrice"))
            ask = _safe_float(book_row.get("askPrice"))
            mark = _safe_float(premium_row.get("markPrice"), _safe_float(row.get("lastPrice")))
            funding_rate = _safe_float(premium_row.get("lastFundingRate"))

            spread_bps = 0.0
            if bid > 0 and ask > 0:
                mid = (bid + ask) / 2.0
                spread_bps = ((ask - bid) / mid) * 10000.0 if mid > 0 else 0.0

            liq_score = math.log10(max(quote_volume, 1.0)) * (1.0 / max(spread_bps, 0.25))
            rows.append(
                {
                    "symbol": symbol,
                    "last_price": _safe_float(row.get("lastPrice")),
                    "change_pct_24h": _safe_float(row.get("priceChangePercent")),
                    "high_price_24h": _safe_float(row.get("highPrice")),
                    "low_price_24h": _safe_float(row.get("lowPrice")),
                    "volume_quote_24h": quote_volume,
                    "funding_rate": funding_rate,
                    "mark_price": mark,
                    "bid_price": bid,
                    "ask_price": ask,
                    "spread_bps": spread_bps,
                    "liquidity_score": liq_score,
                }
            )

        rows.sort(key=lambda r: (r["volume_quote_24h"], abs(r["change_pct_24h"])), reverse=True)
        rows = rows[: max(1, limit)]

        changes = [r["change_pct_24h"] for r in rows]
        advancers = sum(1 for c in changes if c > 0)
        decliners = sum(1 for c in changes if c < 0)
        unchanged = len(changes) - advancers - decliners
        sorted_by_change = sorted(rows, key=lambda r: r["change_pct_24h"], reverse=True)
        breadth = {
            "advancers": int(advancers),
            "decliners": int(decliners),
            "unchanged": int(unchanged),
            "mean_change_24h": float(statistics.fmean(changes)) if changes else 0.0,
            "median_change_24h": float(statistics.median(changes)) if changes else 0.0,
            "top_gainers": sorted_by_change[:5],
            "top_losers": sorted_by_change[-5:] if sorted_by_change else [],
        }
        return {
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "rows": rows,
            "breadth": breadth,
            "source": "binance_futures",
        }

    return _cached(key, ttl_s=8.0, loader=load)


def _build_depth(symbol: str, depth_limit: int, trades_limit: int) -> Dict[str, Any]:
    symbol = symbol.upper().strip()
    key = f"depth:{symbol}:{depth_limit}:{trades_limit}"

    def load() -> Dict[str, Any]:
        depth = _fetch_json("/fapi/v1/depth", {"symbol": symbol, "limit": depth_limit})
        trades = _fetch_json("/fapi/v1/aggTrades", {"symbol": symbol, "limit": trades_limit})

        bids_raw = depth.get("bids", []) if isinstance(depth, dict) else []
        asks_raw = depth.get("asks", []) if isinstance(depth, dict) else []
        bids = [
            {
                "price": _safe_float(item[0]),
                "qty": _safe_float(item[1]),
            }
            for item in bids_raw
            if isinstance(item, list) and len(item) >= 2
        ]
        asks = [
            {
                "price": _safe_float(item[0]),
                "qty": _safe_float(item[1]),
            }
            for item in asks_raw
            if isinstance(item, list) and len(item) >= 2
        ]
        for row in bids:
            row["notional"] = row["price"] * row["qty"]
        for row in asks:
            row["notional"] = row["price"] * row["qty"]

        bid_price = bids[0]["price"] if bids else 0.0
        ask_price = asks[0]["price"] if asks else 0.0
        mid = (bid_price + ask_price) / 2.0 if bid_price > 0 and ask_price > 0 else max(bid_price, ask_price)
        spread_bps = ((ask_price - bid_price) / mid) * 10000.0 if mid > 0 and ask_price > 0 and bid_price > 0 else 0.0

        top_n = min(10, len(bids), len(asks))
        bid_vol = float(sum(b["qty"] for b in bids[:top_n])) if top_n > 0 else 0.0
        ask_vol = float(sum(a["qty"] for a in asks[:top_n])) if top_n > 0 else 0.0
        imbalance = ((bid_vol - ask_vol) / (bid_vol + ask_vol)) if (bid_vol + ask_vol) > 0 else 0.0

        tape = []
        for item in trades if isinstance(trades, list) else []:
            qty = _safe_float(item.get("q"))
            price = _safe_float(item.get("p"))
            tape.append(
                {
                    "ts": int(item.get("T", 0)),
                    "price": price,
                    "qty": qty,
                    "notional": price * qty,
                    "side": "sell" if bool(item.get("m")) else "buy",
                }
            )
        tape.sort(key=lambda r: r["ts"], reverse=True)

        return {
            "symbol": symbol,
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "mid_price": float(mid),
            "spread_bps": float(spread_bps),
            "imbalance_l10": float(imbalance),
            "bids": bids[:depth_limit],
            "asks": asks[:depth_limit],
            "trades": tape[:trades_limit],
            "source": "binance_futures",
        }

    return _cached(key, ttl_s=2.0, loader=load)


def _build_history(symbol: str, interval: str, limit: int) -> Dict[str, Any]:
    symbol = symbol.upper().strip()
    key = f"history:{symbol}:{interval}:{limit}"

    def load() -> Dict[str, Any]:
        rows = _fetch_json("/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": limit})
        bars = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, list) or len(row) < 6:
                continue
            bars.append(
                {
                    "ts": int(row[0]),
                    "open": _safe_float(row[1]),
                    "high": _safe_float(row[2]),
                    "low": _safe_float(row[3]),
                    "close": _safe_float(row[4]),
                    "volume": _safe_float(row[5]),
                }
            )
        if not bars:
            raise ValueError("No kline bars returned")

        close = np.asarray([b["close"] for b in bars], dtype=float)
        volume = np.asarray([b["volume"] for b in bars], dtype=float)
        ret = np.diff(np.log(np.maximum(close, 1e-12)), prepend=np.log(max(close[0], 1e-12)))

        def ema(arr: np.ndarray, span: int) -> np.ndarray:
            alpha = 2.0 / (span + 1.0)
            out = np.zeros_like(arr, dtype=float)
            out[0] = arr[0]
            for i in range(1, len(arr)):
                out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
            return out

        ema20 = ema(close, 20)
        ema50 = ema(close, 50)

        rv_30 = np.zeros_like(close)
        for i in range(len(close)):
            lo = max(0, i - 29)
            window = ret[lo : i + 1]
            rv_30[i] = float(np.std(window) * math.sqrt(365.0 * 24.0 * 60.0))

        cum_pv = np.cumsum(close * volume)
        cum_v = np.cumsum(np.maximum(volume, 1e-12))
        vwap = cum_pv / cum_v

        latest = len(close) - 1
        momentum_5 = float((close[latest] / close[max(0, latest - 5)]) - 1.0) if latest >= 1 else 0.0
        momentum_30 = float((close[latest] / close[max(0, latest - 30)]) - 1.0) if latest >= 1 else 0.0
        trend_score = float((ema20[latest] - ema50[latest]) / max(close[latest], 1e-9))
        vwap_distance = float((close[latest] - vwap[latest]) / max(vwap[latest], 1e-9))

        vol_now = float(rv_30[latest])
        vol_med = float(np.median(rv_30[max(0, latest - 200) : latest + 1]))
        if vol_now > vol_med * 1.35:
            vol_regime = "high"
        elif vol_now < vol_med * 0.75:
            vol_regime = "low"
        else:
            vol_regime = "normal"

        return {
            "symbol": symbol,
            "interval": interval,
            "as_of_utc": datetime.now(timezone.utc).isoformat(),
            "bars": bars,
            "indicators": {
                "ema20": [float(v) for v in ema20],
                "ema50": [float(v) for v in ema50],
                "rv30": [float(v) for v in rv_30],
                "vwap": [float(v) for v in vwap],
            },
            "analytics": {
                "trend_score": trend_score,
                "volatility_regime": vol_regime,
                "momentum_5": momentum_5,
                "momentum_30": momentum_30,
                "vwap_distance": vwap_distance,
                "last_price": float(close[latest]),
            },
            "source": "binance_futures",
        }

    return _cached(key, ttl_s=5.0, loader=load)


def _build_symbol_list(query: str, limit: int, quote_asset: str) -> Dict[str, Any]:
    q = (query or "").upper().strip()
    quote_asset = quote_asset.upper().strip()
    key = f"symbols:{q}:{limit}:{quote_asset}"

    def load() -> Dict[str, Any]:
        exchange = _fetch_json("/fapi/v1/exchangeInfo")
        symbols_raw = exchange.get("symbols", []) if isinstance(exchange, dict) else []
        rows = []
        for item in symbols_raw:
            status = str(item.get("status", ""))
            contract_type = str(item.get("contractType", ""))
            symbol = str(item.get("symbol", "")).upper()
            base_asset = str(item.get("baseAsset", "")).upper()
            quote = str(item.get("quoteAsset", "")).upper()
            if status != "TRADING" or contract_type != "PERPETUAL":
                continue
            if quote != quote_asset:
                continue
            if q and (q not in symbol and q not in base_asset):
                continue
            rows.append(
                {
                    "symbol": symbol,
                    "base_asset": base_asset,
                    "quote_asset": quote,
                }
            )
        rows.sort(key=lambda r: r["symbol"])
        return {
            "rows": rows[: max(1, limit)],
            "count": len(rows),
            "source": "binance_futures",
        }

    return _cached(key, ttl_s=30.0, loader=load)


@router.get("/terminal/overview")
def terminal_overview(
    limit: int = Query(default=40, ge=5, le=120),
    quote_asset: str = Query(default="USDT", min_length=3, max_length=8),
    min_quote_volume: float = Query(default=15_000_000.0, ge=0.0),
) -> Dict[str, Any]:
    warnings: List[str] = []
    try:
        data = _build_overview(limit, quote_asset, min_quote_volume)
    except Exception as exc:
        warnings.append(f"binance_overview_unavailable: {exc}")
        data = _fallback_overview_local()
    return _envelope(data, warnings)


@router.get("/terminal/depth")
def terminal_depth(
    symbol: str = Query(default="BTCUSDT", min_length=4, max_length=20),
    limit: int = Query(default=40, ge=10, le=100),
    trades_limit: int = Query(default=80, ge=20, le=200),
) -> Dict[str, Any]:
    try:
        data = _build_depth(symbol, limit, trades_limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Depth feed unavailable: {exc}")
    return _envelope(data)


@router.get("/terminal/history")
def terminal_history(
    symbol: str = Query(default="BTCUSDT", min_length=4, max_length=20),
    interval: str = Query(default="1m", min_length=2, max_length=4),
    limit: int = Query(default=400, ge=120, le=1200),
) -> Dict[str, Any]:
    allowed = {"1m", "3m", "5m", "15m", "30m", "1h", "4h", "1d"}
    if interval not in allowed:
        raise HTTPException(status_code=400, detail=f"Unsupported interval: {interval}")
    try:
        data = _build_history(symbol, interval, limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"History feed unavailable: {exc}")
    return _envelope(data)


@router.get("/terminal/symbols")
def terminal_symbols(
    query: str = Query(default="", max_length=20),
    limit: int = Query(default=50, ge=5, le=200),
    quote_asset: str = Query(default="USDT", min_length=3, max_length=8),
) -> Dict[str, Any]:
    warnings: List[str] = []
    try:
        data = _build_symbol_list(query, limit, quote_asset)
    except Exception as exc:
        warnings.append(f"symbol_directory_unavailable: {exc}")
        data = {
            "rows": [{"symbol": "BTCUSDT", "base_asset": "BTC", "quote_asset": "USDT"}],
            "count": 1,
            "source": "fallback",
        }
    return _envelope(data, warnings)
