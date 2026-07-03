import base64
from pathlib import Path

from fastapi.testclient import TestClient

from bmxbt.http.app import create_app


def test_trading_memory_trade_flow(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "trading-memory.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    client = TestClient(create_app())

    create_resp = client.post(
        "/trading-memory/trades",
        json={
            "trade_id": "trade-001",
            "exchange": "deepcoin",
            "account_label": "paper",
            "symbol": "BTCUSDT",
            "side": "long",
            "status": "closed",
            "opened_at": "2026-03-17T13:00:00+00:00",
            "closed_at": "2026-03-17T13:25:00+00:00",
            "entry_price": 82150.0,
            "exit_price": 82420.0,
            "qty": 0.25,
            "realized_pnl": 67.5,
            "fees": 4.2,
            "scale_in_count": 1,
            "scale_out_count": 1,
            "holding_seconds": 1500.0,
            "source_event_count": 5,
            "last_event_id": "evt-005",
        },
    )
    assert create_resp.status_code == 200
    created_trade = create_resp.json()["data"]["trade"]
    assert created_trade["trade_id"] == "trade-001"
    assert created_trade["exchange"] == "deepcoin"

    journal_resp = client.put(
        "/trading-memory/trades/trade-001/journal",
        json={
            "setup_tag": "opening-range-breakout",
            "thesis": "Continuation after reclaim and impulse hold.",
            "confidence": 4,
            "emotion": "calm",
            "followed_plan": True,
            "session_tag": "us",
            "mistake_tags": ["late-scale-out"],
            "notes": "Good location, but first target was a little late.",
        },
    )
    assert journal_resp.status_code == 200
    journal = journal_resp.json()["data"]["journal"]
    assert journal["setup_tag"] == "opening-range-breakout"
    assert journal["followed_plan"] is True
    assert journal["mistake_tags"] == ["late-scale-out"]

    list_resp = client.get("/trading-memory/trades", params={"status": "closed", "limit": 10})
    assert list_resp.status_code == 200
    rows = list_resp.json()["data"]["rows"]
    assert len(rows) == 1
    assert rows[0]["trade"]["trade_id"] == "trade-001"
    assert rows[0]["journal"]["setup_tag"] == "opening-range-breakout"

    summary_resp = client.get("/trading-memory/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()["data"]
    assert summary["trade_count"] == 1
    assert summary["closed_trade_count"] == 1
    assert summary["net_realized_pnl"] == 67.5
    assert summary["gross_fees"] == 4.2
    assert summary["win_rate"] == 1.0
    assert summary["followed_plan_rate"] == 1.0
    assert summary["top_setup_tags"][0]["tag"] == "opening-range-breakout"
    assert summary["top_mistake_tags"][0]["tag"] == "late-scale-out"

    attachment_resp = client.post(
        "/trading-memory/trades/trade-001/attachments",
        json={
            "kind": "chart",
            "label": "Execution chart",
            "timeframe": "5m",
            "uri": "captures/2026-03-17/trade-001-5m.png",
            "note": "Entry and exit annotated.",
        },
    )
    assert attachment_resp.status_code == 200
    assert attachment_resp.json()["data"]["attachments"][0]["timeframe"] == "5m"

    review_resp = client.post("/trading-memory/trades/trade-001/review/auto")
    assert review_resp.status_code == 200
    reviews = review_resp.json()["data"]["reviews"]
    assert len(reviews) == 1
    assert reviews[0]["model_name"] == "heuristic-playbook-v1"

    day_resp = client.put(
        "/trading-memory/days/2026-03-17",
        json={
            "market_regime": "trend-day",
            "session_tags": ["us-open", "btc"],
            "pre_market_plan": "Focus on opening range continuation only.",
            "post_market_reflection": "Good process, late on the first scale-out.",
            "lessons_learned": "Take first partial sooner.",
        },
    )
    assert day_resp.status_code == 200
    assert day_resp.json()["data"]["market_regime"] == "trend-day"

    days_resp = client.get("/trading-memory/days")
    assert days_resp.status_code == 200
    days = days_resp.json()["data"]["rows"]
    assert len(days) == 1
    assert days[0]["session_date"] == "2026-03-17"
    assert days[0]["metrics"]["trade_count"] == 1

    day_detail_resp = client.get("/trading-memory/days/2026-03-17")
    assert day_detail_resp.status_code == 200
    day_detail = day_detail_resp.json()["data"]
    assert day_detail["journal"]["session_tags"] == ["us-open", "btc"]
    assert day_detail["trades"][0]["trade"]["trade_id"] == "trade-001"

    analytics_resp = client.get("/trading-memory/analytics")
    assert analytics_resp.status_code == 200
    analytics = analytics_resp.json()["data"]
    assert analytics["equity_curve"][0]["day_pnl"] == 67.5
    assert analytics["setup_expectancy"][0]["label"] == "opening-range-breakout"


def test_trading_memory_deepcoin_sync(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "trading-memory-sync.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    class FakeDeepcoinClient:
        account_label = "Cz-01"

        def __init__(self, settings) -> None:
            self.settings = settings

        def fetch_recent_orders(self, *, inst_id=None, limit=250):
            return [
                {
                    "order_id": "open-001",
                    "client_order_id": "",
                    "instrument_id": "BTC-USDT-SWAP",
                    "side": "buy",
                    "position_side": "long",
                    "status": "filled",
                    "order_type": "limit",
                    "price": 82150.0,
                    "average_fill_price": 82150.0,
                    "size": 0.25,
                    "filled_size": 0.25,
                    "realized_pnl": 0.0,
                    "fee": 2.0,
                    "fee_currency": "USDT",
                    "leverage": 10.0,
                    "created_at_ms": 1773742800000,
                    "updated_at_ms": 1773742800000,
                },
                {
                    "order_id": "close-001",
                    "client_order_id": "",
                    "instrument_id": "BTC-USDT-SWAP",
                    "side": "sell",
                    "position_side": "long",
                    "status": "filled",
                    "order_type": "limit",
                    "price": 82420.0,
                    "average_fill_price": 82420.0,
                    "size": 0.25,
                    "filled_size": 0.25,
                    "realized_pnl": 67.5,
                    "fee": 2.2,
                    "fee_currency": "USDT",
                    "leverage": 10.0,
                    "created_at_ms": 1773744300000,
                    "updated_at_ms": 1773744300000,
                },
            ]

        def fetch_recent_fills(self, *, inst_id=None, limit=250):
            return [
                {
                    "trade_id": "fill-open-001",
                    "order_id": "open-001",
                    "instrument_id": "BTC-USDT-SWAP",
                    "side": "buy",
                    "position_side": "long",
                    "price": 82150.0,
                    "size": 0.25,
                    "fee": 2.0,
                    "fee_currency": "USDT",
                    "ts_ms": 1773742800000,
                },
                {
                    "trade_id": "fill-close-001",
                    "order_id": "close-001",
                    "instrument_id": "BTC-USDT-SWAP",
                    "side": "sell",
                    "position_side": "long",
                    "price": 82420.0,
                    "size": 0.25,
                    "fee": 2.2,
                    "fee_currency": "USDT",
                    "ts_ms": 1773744300000,
                },
            ]

    monkeypatch.setattr("bmxbt.trading_memory.service.DeepcoinClient", FakeDeepcoinClient)

    client = TestClient(create_app())
    sync_resp = client.post("/trading-memory/sync/deepcoin", params={"limit": 50})
    assert sync_resp.status_code == 200
    report = sync_resp.json()["data"]
    assert report["connector"] == "deepcoin"
    assert report["account_label"] == "Cz-01"
    assert report["orders_scanned"] == 2
    assert report["fills_scanned"] == 2
    assert report["raw_event_count"] == 4
    assert report["upserted_trade_count"] == 1
    assert report["closed_trade_count"] == 1
    assert report["open_trade_count"] == 0

    trades_resp = client.get("/trading-memory/trades", params={"limit": 10})
    assert trades_resp.status_code == 200
    rows = trades_resp.json()["data"]["rows"]
    assert len(rows) == 1
    trade = rows[0]["trade"]
    assert trade["symbol"] == "BTC-USDT-SWAP"
    assert trade["side"] == "long"
    assert trade["status"] == "closed"
    assert trade["entry_price"] == 82150.0
    assert trade["exit_price"] == 82420.0
    assert trade["realized_pnl"] == 67.5
    assert trade["fees"] == 4.2

    summary_resp = client.get("/trading-memory/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()["data"]
    assert summary["trade_count"] == 1
    assert summary["closed_trade_count"] == 1
    assert summary["net_realized_pnl"] == 67.5


def test_trading_memory_deepcoin_sync_reconciles_existing_open_trade(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "trading-memory-sync-reconcile.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    class FakeDeepcoinClient:
        account_label = "Cz-01"
        orders: list[dict[str, object]] = []
        fills: list[dict[str, object]] = []

        def __init__(self, settings) -> None:
            self.settings = settings

        def fetch_recent_orders(self, *, inst_id=None, limit=250):
            return list(self.orders)

        def fetch_recent_fills(self, *, inst_id=None, limit=250):
            return list(self.fills)

    monkeypatch.setattr("bmxbt.trading_memory.service.DeepcoinClient", FakeDeepcoinClient)

    client = TestClient(create_app())

    FakeDeepcoinClient.orders = [
        {
            "order_id": "open-101",
            "client_order_id": "",
            "instrument_id": "HYPE-USDT-SWAP",
            "side": "buy",
            "position_side": "long",
            "status": "filled",
            "order_type": "limit",
            "price": 42.007,
            "average_fill_price": 42.007,
            "size": 64.0,
            "filled_size": 64.0,
            "realized_pnl": 0.0,
            "fee": 1.4,
            "fee_currency": "USDT",
            "leverage": 25.0,
            "created_at_ms": 1773835867000,
            "updated_at_ms": 1773835867000,
        }
    ]
    FakeDeepcoinClient.fills = [
        {
            "trade_id": "fill-open-101",
            "order_id": "open-101",
            "instrument_id": "HYPE-USDT-SWAP",
            "side": "buy",
            "position_side": "long",
            "price": 42.007,
            "size": 64.0,
            "fee": 1.4,
            "fee_currency": "USDT",
            "ts_ms": 1773835867000,
        }
    ]

    first_sync = client.post("/trading-memory/sync/deepcoin", params={"limit": 50})
    assert first_sync.status_code == 200
    first_report = first_sync.json()["data"]
    assert first_report["open_trade_count"] == 1
    assert first_report["closed_trade_count"] == 0

    trades_resp = client.get("/trading-memory/trades", params={"limit": 10})
    assert trades_resp.status_code == 200
    rows = trades_resp.json()["data"]["rows"]
    assert len(rows) == 1
    assert rows[0]["trade"]["status"] == "open"
    trade_id = rows[0]["trade"]["trade_id"]

    FakeDeepcoinClient.orders = [
        {
            "order_id": "close-101",
            "client_order_id": "",
            "instrument_id": "HYPE-USDT-SWAP",
            "side": "sell",
            "position_side": "long",
            "status": "filled",
            "order_type": "limit",
            "price": 42.432,
            "average_fill_price": 42.432,
            "size": 64.0,
            "filled_size": 64.0,
            "realized_pnl": 26.304917,
            "fee": 1.6,
            "fee_currency": "USDT",
            "leverage": 25.0,
            "created_at_ms": 1773838395000,
            "updated_at_ms": 1773838395000,
        }
    ]
    FakeDeepcoinClient.fills = [
        {
            "trade_id": "fill-close-101",
            "order_id": "close-101",
            "instrument_id": "HYPE-USDT-SWAP",
            "side": "sell",
            "position_side": "long",
            "price": 42.432,
            "size": 64.0,
            "fee": 1.6,
            "fee_currency": "USDT",
            "ts_ms": 1773838395000,
        }
    ]

    second_sync = client.post("/trading-memory/sync/deepcoin", params={"limit": 50})
    assert second_sync.status_code == 200
    second_report = second_sync.json()["data"]
    assert second_report["closed_trade_count"] == 1
    assert second_report["open_trade_count"] == 0

    trade_resp = client.get(f"/trading-memory/trades/{trade_id}")
    assert trade_resp.status_code == 200
    trade = trade_resp.json()["data"]["trade"]
    assert trade["status"] == "closed"
    assert trade["exit_price"] == 42.432
    assert trade["realized_pnl"] == 26.304917


def test_trading_memory_snapshot_generation(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "trading-memory-snapshot.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    def fake_history(symbol: str, interval: str, limit: int):
        rows = []
        base = 82000.0
        for idx in range(120):
            close = base + (idx * 12)
            rows.append(
                {
                    "ts": 1773742800000 + idx * 300000,
                    "open": close - 20,
                    "high": close + 35,
                    "low": close - 40,
                    "close": close,
                    "volume": 1000 + idx * 10,
                }
            )
        closes = [row["close"] for row in rows]
        return {
            "symbol": symbol,
            "interval": interval,
            "bars": rows,
            "indicators": {"ema20": closes, "ema50": closes},
            "analytics": {},
            "source": "test-history",
        }

    monkeypatch.setattr("bmxbt.trading_memory.snapshot_renderer._build_history", fake_history)

    client = TestClient(create_app())
    create_resp = client.post(
        "/trading-memory/trades",
        json={
            "trade_id": "trade-snap-001",
            "exchange": "deepcoin",
            "account_label": "paper",
            "symbol": "BTC-USDT-SWAP",
            "side": "long",
            "status": "closed",
            "opened_at": "2026-03-17T13:00:00+00:00",
            "closed_at": "2026-03-17T13:25:00+00:00",
            "entry_price": 82150.0,
            "exit_price": 82420.0,
            "qty": 0.25,
            "realized_pnl": 67.5,
            "fees": 4.2,
            "scale_in_count": 1,
            "scale_out_count": 1,
            "holding_seconds": 1500.0,
            "source_event_count": 5,
            "last_event_id": "evt-005",
        },
    )
    assert create_resp.status_code == 200

    journal_resp = client.put(
        "/trading-memory/trades/trade-snap-001/journal",
        json={
            "setup_tag": "opening-range-breakout",
            "stop_price": 81920.0,
            "target_price": 82680.0,
            "notes": "Structured stop and target for the snapshot overlay.",
        },
    )
    assert journal_resp.status_code == 200

    snapshot_resp = client.post(
        "/trading-memory/trades/trade-snap-001/snapshot",
        json={"timeframe": "5m", "limit": 120, "attach": True, "force": True},
    )
    assert snapshot_resp.status_code == 200
    payload = snapshot_resp.json()["data"]
    assert payload["attachments"]
    snapshot_attachment = payload["attachments"][0]
    assert snapshot_attachment["kind"] == "snapshot"
    assert snapshot_attachment["timeframe"] == "5m"
    assert snapshot_attachment["uri"].startswith("data:image/svg+xml;base64,")


def test_trading_memory_snapshot_backfill(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "trading-memory-backfill.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    def fake_history(symbol: str, interval: str, limit: int):
        rows = []
        base = 71000.0
        for idx in range(180):
            close = base + (idx * 5)
            rows.append(
                {
                    "ts": 1773742800000 + idx * 300000,
                    "open": close - 10,
                    "high": close + 18,
                    "low": close - 14,
                    "close": close,
                    "volume": 900 + idx * 8,
                }
            )
        closes = [row["close"] for row in rows]
        return {
            "symbol": symbol,
            "interval": interval,
            "bars": rows,
            "indicators": {"ema20": closes, "ema50": closes},
            "analytics": {},
            "source": "test-history",
        }

    monkeypatch.setattr("bmxbt.trading_memory.snapshot_renderer._build_history", fake_history)

    client = TestClient(create_app())
    create_resp = client.post(
        "/trading-memory/trades",
        json={
            "trade_id": "trade-snap-002",
            "exchange": "deepcoin",
            "account_label": "paper",
            "symbol": "BTC-USDT-SWAP",
            "side": "long",
            "status": "closed",
            "opened_at": "2026-03-17T10:00:00+00:00",
            "closed_at": "2026-03-17T10:20:00+00:00",
            "entry_price": 71300.0,
            "exit_price": 71640.0,
            "qty": 0.4,
            "realized_pnl": 102.0,
            "fees": 3.7,
            "scale_in_count": 0,
            "scale_out_count": 0,
            "holding_seconds": 1200.0,
            "source_event_count": 2,
            "last_event_id": "evt-011",
        },
    )
    assert create_resp.status_code == 200

    backfill_resp = client.post(
        "/trading-memory/snapshots/backfill",
        json={
            "timeframe": "5m",
            "trade_limit": 20,
            "bar_limit": 120,
            "status": "closed",
            "only_missing": True,
            "attach": True,
            "force": False,
        },
    )
    assert backfill_resp.status_code == 200
    report = backfill_resp.json()["data"]
    assert report["generated_count"] == 1
    assert report["failed_count"] == 0
    assert report["trade_ids"] == ["trade-snap-002"]

    detail_resp = client.get("/trading-memory/trades/trade-snap-002")
    assert detail_resp.status_code == 200
    attachments = detail_resp.json()["data"]["attachments"]
    assert attachments
    assert attachments[0]["kind"] == "snapshot"


def test_trading_memory_snapshot_generation_labels_profitable_short_correctly(
    monkeypatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "trading-memory-snapshot-short.db"
    monkeypatch.setenv("BMXBT_JOURNAL_DB_PATH", str(db_path))

    def fake_history(symbol: str, interval: str, limit: int):
        rows = []
        base = 42.8
        for idx in range(120):
            close = base + ((idx - 70) * 0.01) + (0.12 if 90 <= idx <= 100 else 0.0)
            rows.append(
                {
                    "ts": 1773832800000 + idx * 300000,
                    "open": close + (0.03 if idx % 2 else -0.04),
                    "high": close + 0.08,
                    "low": close - 0.09,
                    "close": close,
                    "volume": 1000 + idx * 3,
                }
            )
        closes = [row["close"] for row in rows]
        return {
            "symbol": symbol,
            "interval": interval,
            "bars": rows,
            "indicators": {"ema20": closes, "ema50": closes},
            "analytics": {},
            "source": "test-history",
        }

    monkeypatch.setattr("bmxbt.trading_memory.snapshot_renderer._build_history", fake_history)

    client = TestClient(create_app())
    create_resp = client.post(
        "/trading-memory/trades",
        json={
            "trade_id": "trade-snap-short-001",
            "exchange": "deepcoin",
            "account_label": "paper",
            "symbol": "HYPE-USDT-SWAP",
            "side": "short",
            "status": "closed",
            "opened_at": "2026-03-18T18:19:00+00:00",
            "closed_at": "2026-03-18T18:53:00+00:00",
            "entry_price": 43.51,
            "exit_price": 42.93,
            "qty": 64,
            "realized_pnl": 26.304917,
            "fees": 0.0,
            "scale_in_count": 0,
            "scale_out_count": 1,
            "holding_seconds": 2040.0,
            "source_event_count": 2,
            "last_event_id": "evt-short-001",
        },
    )
    assert create_resp.status_code == 200

    journal_resp = client.put(
        "/trading-memory/trades/trade-snap-short-001/journal",
        json={
            "setup_tag": "rejection-fade",
            "stop_price": 44.04,
            "target_price": 42.19,
            "notes": "Short into resistance and cover into the trend base.",
        },
    )
    assert journal_resp.status_code == 200

    snapshot_resp = client.post(
        "/trading-memory/trades/trade-snap-short-001/snapshot",
        json={"timeframe": "5m", "limit": 120, "attach": True, "force": True},
    )
    assert snapshot_resp.status_code == 200
    snapshot_attachment = snapshot_resp.json()["data"]["attachments"][0]
    svg = base64.b64decode(snapshot_attachment["uri"].split(",", 1)[1]).decode("utf-8")

    assert "SHORT" in svg
    assert "Result +1.33%" in svg
    assert "Exit: 42.93 (+1.33%)" in svg
    assert "Target: 42.19 (+3.03%)" in svg
