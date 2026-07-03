from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import time
from typing import Any, Iterable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from bmxbt.config import Settings


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(out) or math.isinf(out):
        return default
    return out


def _safe_int(value: Any) -> int | None:
    try:
        out = int(float(value))
    except (TypeError, ValueError):
        return None
    return out


def _safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip() or default


def _iso_utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _compact_json(payload: Mapping[str, Any] | None) -> str:
    if payload is None:
        return ""
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


def _as_rows(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("list", "rows", "items", "data", "result"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        return [payload]
    return []


def _sort_desc(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: (row.get(key) is not None, row.get(key)), reverse=True)


def _normalize_symbol(symbol: str | None) -> str:
    raw = _safe_str(symbol).upper()
    if not raw:
        return ""
    if "-" in raw:
        return raw
    if raw.endswith("USDT"):
        base = raw[:-4]
        return f"{base}-USDT-SWAP"
    return raw


class DeepcoinConfigError(RuntimeError):
    pass


class DeepcoinAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        *,
        api_code: str | None = None,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.api_code = api_code
        self.retryable = retryable


@dataclass(frozen=True)
class DeepcoinCredentials:
    api_key: str
    secret_key: str
    passphrase: str


class DeepcoinClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.rest_base = settings.deepcoin_rest_base.rstrip("/")
        self.timeout_s = float(settings.deepcoin_timeout_s)
        self.inst_type = _safe_str(settings.deepcoin_inst_type, "SWAP").upper()
        self.primary_ccy = _safe_str(settings.deepcoin_default_ccy, "USDT").upper()
        self.account_label = _safe_str(settings.deepcoin_account_label, "primary")
        self.default_inst_id = _normalize_symbol(settings.deepcoin_default_inst_id)

    @staticmethod
    def _safe_history_limit(limit: int) -> int:
        try:
            normalized = int(limit)
        except (TypeError, ValueError):
            normalized = 100
        return max(1, min(normalized, 100))

    @property
    def credentials(self) -> DeepcoinCredentials | None:
        api_key = _safe_str(self.settings.deepcoin_api_key)
        secret_key = _safe_str(self.settings.deepcoin_secret_key)
        passphrase = _safe_str(self.settings.deepcoin_passphrase)
        if not (api_key and secret_key and passphrase):
            return None
        return DeepcoinCredentials(
            api_key=api_key,
            secret_key=secret_key,
            passphrase=passphrase,
        )

    def is_configured(self) -> bool:
        return self.credentials is not None

    def fetch_account_overview(
        self,
        *,
        inst_id: str | None = None,
        orders_limit: int = 20,
        fills_limit: int = 20,
    ) -> dict[str, Any]:
        if not self.is_configured():
            raise DeepcoinConfigError(
                "Deepcoin credentials are not configured on the backend. "
                "Set DEEPCOIN_API_KEY, DEEPCOIN_SECRET_KEY, and DEEPCOIN_PASSPHRASE."
        )

        selected_inst_id = _normalize_symbol(inst_id) or self.default_inst_id or None

        balances_payload = self._request_first(
            paths=("/deepcoin/account/balances",),
            params_list=self._balance_param_candidates(),
        )
        positions_payload = self._request_first(
            paths=("/deepcoin/account/positions", "/deepcoin/account/position"),
            params_list=self._instrument_param_candidates(None),
        )

        balances = self._normalize_balances(_as_rows(balances_payload))
        positions = self._normalize_positions(_as_rows(positions_payload))
        orders = self.fetch_recent_orders(inst_id=selected_inst_id, limit=orders_limit)
        fills = self.fetch_recent_fills(inst_id=selected_inst_id, limit=fills_limit)

        primary_balance = next(
            (row for row in balances if row["currency"] == self.primary_ccy),
            balances[0] if balances else None,
        )

        return {
            "as_of_utc": _iso_utc_now(),
            "provider": "deepcoin",
            "uid": self.settings.deepcoin_uid,
            "account_label": self.account_label,
            "inst_type": self.inst_type,
            "rest_base": self.rest_base,
            "private_ws_url": self.settings.deepcoin_private_ws_url,
            "configured": True,
            "connected": True,
            "status": "connected",
            "selected_instrument_id": selected_inst_id,
            "primary_currency": primary_balance["currency"] if primary_balance else self.primary_ccy,
            "primary_equity": primary_balance["equity"] if primary_balance else 0.0,
            "primary_available": primary_balance["available"] if primary_balance else 0.0,
            "primary_frozen": primary_balance["frozen"] if primary_balance else 0.0,
            "primary_unrealized_pnl": primary_balance["unrealized_pnl"] if primary_balance else 0.0,
            "balances": balances,
            "positions": positions,
            "recent_orders": _sort_desc(orders, "updated_at_ms")[: max(1, orders_limit)],
            "recent_fills": _sort_desc(fills, "ts_ms")[: max(1, fills_limit)],
            "error": None,
        }

    def fetch_recent_orders(
        self,
        *,
        inst_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = self._safe_history_limit(limit)
        selected_inst_id = _normalize_symbol(inst_id) or self.default_inst_id or None
        payload = self._request_first(
            paths=("/deepcoin/trade/orders-history",),
            params_list=self._instrument_param_candidates(selected_inst_id, limit=limit),
        )
        orders = self._normalize_orders(_as_rows(payload))
        if selected_inst_id:
            orders = [
                row
                for row in orders
                if row["instrument_id"] == selected_inst_id or not row["instrument_id"]
            ]
        return _sort_desc(orders, "updated_at_ms")[: max(1, limit)]

    def fetch_recent_fills(
        self,
        *,
        inst_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = self._safe_history_limit(limit)
        selected_inst_id = _normalize_symbol(inst_id) or self.default_inst_id or None
        payload = self._request_first(
            paths=("/deepcoin/trade/fills",),
            params_list=self._instrument_param_candidates(selected_inst_id, limit=limit),
        )
        fills = self._normalize_fills(_as_rows(payload))
        if selected_inst_id:
            fills = [
                row
                for row in fills
                if row["instrument_id"] == selected_inst_id or not row["instrument_id"]
            ]
        return _sort_desc(fills, "ts_ms")[: max(1, limit)]

    def _instrument_param_candidates(
        self,
        inst_id: str | None,
        *,
        limit: int | None = None,
    ) -> tuple[dict[str, Any], ...]:
        base = {"instType": self.inst_type}
        if limit is not None:
            base["limit"] = self._safe_history_limit(limit)
        with_inst = dict(base)
        if inst_id:
            with_inst["instId"] = inst_id
        candidates: list[dict[str, Any]] = [with_inst]
        if inst_id:
            candidates.append(base)
        return tuple(candidates)

    def _balance_param_candidates(self) -> tuple[dict[str, Any], ...]:
        return (
            {"instType": self.inst_type, "ccy": self.primary_ccy},
            {"instType": self.inst_type},
        )

    def _request_first(
        self,
        *,
        paths: Iterable[str],
        params_list: Iterable[dict[str, Any]],
    ) -> Any:
        last_error: DeepcoinAPIError | None = None
        for path in paths:
            for params in params_list:
                try:
                    return self._request("GET", path, params=params)
                except DeepcoinAPIError as exc:
                    last_error = exc
                    if exc.status_code in (401, 403):
                        raise
        if last_error is None:
            raise DeepcoinAPIError("Deepcoin request failed")
        raise last_error

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> Any:
        credentials = self.credentials
        if credentials is None:
            raise DeepcoinConfigError("Deepcoin credentials are not configured.")

        query = urlencode(
            [(key, value) for key, value in (params or {}).items() if value not in (None, "")]
        )
        request_path = path if not query else f"{path}?{query}"
        body_text = _compact_json(payload)
        timestamp = _iso_utc_now()
        signature = self._sign(
            credentials.secret_key,
            timestamp=timestamp,
            method=method,
            request_path=request_path,
            body=body_text,
        )

        req = Request(
            url=f"{self.rest_base}{request_path}",
            data=body_text.encode("utf-8") if body_text else None,
            method=method.upper(),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "cz-terminal/1.0",
                "DC-ACCESS-KEY": credentials.api_key,
                "DC-ACCESS-SIGN": signature,
                "DC-ACCESS-TIMESTAMP": timestamp,
                "DC-ACCESS-PASSPHRASE": credentials.passphrase,
            },
        )

        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                with urlopen(req, timeout=self.timeout_s) as resp:
                    raw = resp.read().decode("utf-8")
            except HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                api_error = self._build_http_error(raw, status_code=exc.code)
                if api_error.retryable and attempt < max_attempts - 1:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                raise api_error from exc
            except URLError as exc:
                raise DeepcoinAPIError(f"Deepcoin network error: {exc.reason}") from exc

            try:
                payload_obj = json.loads(raw) if raw else {}
            except json.JSONDecodeError as exc:
                raise DeepcoinAPIError("Deepcoin returned a non-JSON response") from exc

            try:
                return self._unwrap_response(payload_obj)
            except DeepcoinAPIError as exc:
                if exc.retryable and attempt < max_attempts - 1:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                raise

    @staticmethod
    def _sign(
        secret_key: str,
        *,
        timestamp: str,
        method: str,
        request_path: str,
        body: str,
    ) -> str:
        message = f"{timestamp}{method.upper()}{request_path}{body}"
        digest = hmac.new(
            secret_key.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

    @staticmethod
    def _unwrap_response(payload: Any) -> Any:
        if not isinstance(payload, dict):
            return payload
        code = payload.get("code")
        if code not in (None, 0, 200, "0", "200"):
            message = (
                payload.get("msg")
                or payload.get("message")
                or f"Deepcoin request failed with code {code}"
            )
            code_text = str(code)
            retryable = code_text == "50000" or "frequency" in str(message).lower()
            raise DeepcoinAPIError(
                str(message),
                api_code=code_text,
                retryable=retryable,
            )
        return payload.get("data", payload.get("result", payload))

    @staticmethod
    def _build_http_error(raw: str, *, status_code: int) -> DeepcoinAPIError:
        message = raw or f"Deepcoin request failed with HTTP {status_code}"
        api_code: str | None = None
        retryable = False
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            api_code = str(payload.get("code")) if payload.get("code") is not None else None
            message = str(payload.get("msg") or payload.get("message") or message)
            retryable = api_code == "50000" or "frequency" in message.lower()
        return DeepcoinAPIError(
            message,
            status_code=status_code,
            api_code=api_code,
            retryable=retryable,
        )

    def _normalize_balances(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            currency = _safe_str(
                row.get("ccy") or row.get("currency") or row.get("coin"),
                self.primary_ccy,
            ).upper()
            equity = _safe_float(
                row.get("eq") or row.get("equity") or row.get("bal") or row.get("balance")
            )
            available = _safe_float(
                row.get("availBal")
                or row.get("available")
                or row.get("availableBalance")
                or row.get("canWd")
            )
            unrealized_pnl = _safe_float(
                row.get("upl")
                or row.get("unPnl")
                or row.get("unrealizedPnl")
                or row.get("unrealizedProfit")
            )
            frozen = _safe_float(
                row.get("frozenBal") or row.get("frozen") or row.get("hold"),
                max(equity - available, 0.0),
            )
            out.append(
                {
                    "currency": currency,
                    "equity": equity,
                    "available": available,
                    "frozen": frozen,
                    "unrealized_pnl": unrealized_pnl,
                }
            )
        return sorted(out, key=lambda row: (row["currency"] != self.primary_ccy, -row["equity"]))

    def _normalize_positions(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            raw_size = _safe_float(row.get("pos") or row.get("sz") or row.get("qty"))
            if abs(raw_size) < 1e-12:
                continue
            side = _safe_str(row.get("posSide") or row.get("side")).lower()
            if not side:
                side = "long" if raw_size >= 0 else "short"
            if side == "buy":
                side = "long"
            if side == "sell":
                side = "short"
            out.append(
                {
                    "instrument_id": _normalize_symbol(
                        row.get("instId") or row.get("symbol") or row.get("instrument")
                    ),
                    "side": side,
                    "size": abs(raw_size),
                    "entry_price": _safe_float(row.get("avgPx") or row.get("avgPrice")),
                    "mark_price": _safe_float(row.get("markPx") or row.get("markPrice")),
                    "liquidation_price": _safe_float(row.get("liqPx") or row.get("liquidationPrice")),
                    "leverage": _safe_float(row.get("lever") or row.get("leverage")),
                    "unrealized_pnl": _safe_float(row.get("upl") or row.get("unPnl")),
                    "margin_mode": _safe_str(row.get("mgnMode") or row.get("marginMode")),
                    "updated_at_ms": _safe_int(row.get("uTime") or row.get("ts") or row.get("updatedTime")),
                }
            )
        return _sort_desc(out, "updated_at_ms")

    def _normalize_orders(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            position_side = _safe_str(row.get("posSide")).lower()
            if position_side == "buy":
                position_side = "long"
            elif position_side == "sell":
                position_side = "short"
            out.append(
                {
                    "order_id": _safe_str(row.get("ordId") or row.get("orderId") or row.get("id")),
                    "client_order_id": _safe_str(row.get("clOrdId") or row.get("clientId")),
                    "instrument_id": _normalize_symbol(
                        row.get("instId") or row.get("symbol") or row.get("instrument")
                    ),
                    "side": _safe_str(row.get("side")).lower(),
                    "position_side": position_side,
                    "status": _safe_str(row.get("state") or row.get("status")).lower(),
                    "order_type": _safe_str(row.get("ordType") or row.get("type")).lower(),
                    "price": _safe_float(row.get("px") or row.get("price")),
                    "average_fill_price": _safe_float(row.get("avgPx") or row.get("fillPx")),
                    "size": _safe_float(row.get("sz") or row.get("qty") or row.get("size")),
                    "filled_size": _safe_float(
                        row.get("accFillSz") or row.get("filledSz") or row.get("executedQty")
                    ),
                    "realized_pnl": _safe_float(row.get("pnl") or row.get("realizedPnl")),
                    "fee": _safe_float(row.get("fee") or row.get("fillFee")),
                    "fee_currency": _safe_str(row.get("feeCcy") or row.get("ccy") or row.get("currency")),
                    "leverage": _safe_float(row.get("lever") or row.get("leverage")),
                    "created_at_ms": _safe_int(row.get("cTime") or row.get("createdTime")),
                    "updated_at_ms": _safe_int(
                        row.get("uTime") or row.get("updatedTime") or row.get("ts")
                    ),
                }
            )
        return out

    def _normalize_fills(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for row in rows:
            position_side = _safe_str(row.get("posSide")).lower()
            if position_side == "buy":
                position_side = "long"
            elif position_side == "sell":
                position_side = "short"
            out.append(
                {
                    "trade_id": _safe_str(row.get("tradeId") or row.get("fillId") or row.get("id")),
                    "order_id": _safe_str(row.get("ordId") or row.get("orderId")),
                    "instrument_id": _normalize_symbol(
                        row.get("instId") or row.get("symbol") or row.get("instrument")
                    ),
                    "side": _safe_str(row.get("side")).lower(),
                    "position_side": position_side,
                    "price": _safe_float(row.get("fillPx") or row.get("px") or row.get("price")),
                    "size": _safe_float(row.get("fillSz") or row.get("sz") or row.get("qty")),
                    "fee": _safe_float(row.get("fillFee") or row.get("fee")),
                    "fee_currency": _safe_str(row.get("feeCcy") or row.get("ccy") or row.get("currency")),
                    "ts_ms": _safe_int(row.get("ts") or row.get("fillTime") or row.get("uTime")),
                }
            )
        return out
