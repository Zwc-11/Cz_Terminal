from fastapi.testclient import TestClient

from bmxbt.config import Settings
from bmxbt.exchanges.deepcoin import DeepcoinClient
from bmxbt.exchanges.deepcoin import DeepcoinAPIError
from bmxbt.http.app import create_app


def test_deepcoin_account_overview_not_configured(monkeypatch) -> None:
    monkeypatch.setenv("DEEPCOIN_UID", "9338843")
    monkeypatch.setattr(
        "bmxbt.http.routers.deepcoin_account.DeepcoinClient.is_configured",
        lambda self: False,
    )

    client = TestClient(create_app())
    response = client.get("/exchange/deepcoin/account/overview")

    assert response.status_code == 200
    payload = response.json()
    assert payload["data"]["configured"] is False
    assert payload["data"]["connected"] is False
    assert payload["data"]["status"] == "not_configured"
    assert payload["data"]["uid"] == "9338843"
    assert "deepcoin_not_configured" in payload["warnings"]


def test_deepcoin_account_overview_connected(monkeypatch) -> None:
    monkeypatch.setattr(
        "bmxbt.http.routers.deepcoin_account.DeepcoinClient.is_configured",
        lambda self: True,
    )
    monkeypatch.setattr(
        "bmxbt.http.routers.deepcoin_account.DeepcoinClient.fetch_account_overview",
        lambda self, **kwargs: {
            "as_of_utc": "2026-03-18T12:00:00Z",
            "provider": "deepcoin",
            "uid": "9338843",
            "account_label": "main",
            "inst_type": "SWAP",
            "rest_base": "https://api.deepcoin.com",
            "private_ws_url": "wss://stream.deepcoin.com/v1/private",
            "configured": True,
            "connected": True,
            "status": "connected",
            "selected_instrument_id": "BTC-USDT-SWAP",
            "primary_currency": "USDT",
            "primary_equity": 15234.5,
            "primary_available": 12003.25,
            "primary_frozen": 3231.25,
            "primary_unrealized_pnl": 84.1,
            "balances": [
                {
                    "currency": "USDT",
                    "equity": 15234.5,
                    "available": 12003.25,
                    "frozen": 3231.25,
                    "unrealized_pnl": 84.1,
                }
            ],
            "positions": [
                {
                    "instrument_id": "BTC-USDT-SWAP",
                    "side": "long",
                    "size": 0.2,
                    "entry_price": 81200.0,
                    "mark_price": 81425.5,
                    "liquidation_price": 75600.0,
                    "leverage": 3.0,
                    "unrealized_pnl": 45.0,
                    "margin_mode": "cross",
                    "updated_at_ms": 1710763200000,
                }
            ],
            "recent_orders": [],
            "recent_fills": [],
            "error": None,
        },
    )

    client = TestClient(create_app())
    response = client.get("/exchange/deepcoin/account/overview", params={"inst_id": "BTC-USDT-SWAP"})

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["configured"] is True
    assert payload["connected"] is True
    assert payload["uid"] == "9338843"
    assert payload["account_label"] == "main"
    assert payload["positions"][0]["instrument_id"] == "BTC-USDT-SWAP"


def test_deepcoin_account_overview_error(monkeypatch) -> None:
    monkeypatch.setattr(
        "bmxbt.http.routers.deepcoin_account.DeepcoinClient.is_configured",
        lambda self: True,
    )
    monkeypatch.setattr(
        "bmxbt.http.routers.deepcoin_account.DeepcoinClient.fetch_account_overview",
        lambda self, **kwargs: (_ for _ in ()).throw(DeepcoinAPIError("invalid signature")),
    )

    client = TestClient(create_app())
    response = client.get("/exchange/deepcoin/account/overview")

    assert response.status_code == 200
    payload = response.json()
    assert payload["data"]["configured"] is True
    assert payload["data"]["connected"] is False
    assert payload["data"]["status"] == "error"
    assert payload["data"]["error"] == "invalid signature"


def test_deepcoin_balance_normalization_uses_inst_type_fields() -> None:
    client = DeepcoinClient(Settings())

    params = client._balance_param_candidates()
    assert params[0]["instType"] == "SWAP"
    assert params[0]["ccy"] == "USDT"

    rows = client._normalize_balances(
        [
            {
                "ccy": "USDT",
                "bal": "1198.51",
                "frozenBal": "10",
                "availBal": "1188.51",
                "unrealizedProfit": "19.71",
                "equity": "1218.22",
            }
        ]
    )

    assert rows[0]["currency"] == "USDT"
    assert rows[0]["equity"] == 1218.22
    assert rows[0]["available"] == 1188.51
    assert rows[0]["frozen"] == 10.0
    assert rows[0]["unrealized_pnl"] == 19.71


def test_deepcoin_history_limit_is_clamped_to_supported_range() -> None:
    client = DeepcoinClient(Settings())

    params = client._instrument_param_candidates(None, limit=250)

    assert params == ({"instType": "SWAP", "limit": 100},)


def test_deepcoin_http_error_marks_frequency_limit_retryable() -> None:
    error = DeepcoinClient._build_http_error(
        '{"code":"50000","msg":"Trigger the api frequency limiting"}',
        status_code=401,
    )

    assert isinstance(error, DeepcoinAPIError)
    assert error.api_code == "50000"
    assert error.retryable is True
    assert "frequency" in str(error).lower()
