from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl

from bmxbt.config import Settings
from bmxbt.research import polymarket_15m_direction as pm


def _make_1m_bars() -> pl.DataFrame:
    ts = np.arange(0, 30 * 60_000, 60_000)
    open_px = np.full(ts.size, 100.0)
    close_px = np.concatenate([np.full(15, 101.0), np.full(15, 99.0)])
    high = np.maximum(open_px, close_px) + 1.0
    low = np.minimum(open_px, close_px) - 1.0
    volume = np.full(ts.size, 1.0)
    return pl.DataFrame(
        {
            "ts": ts,
            "open": open_px,
            "high": high,
            "low": low,
            "close": close_px,
            "volume": volume,
        }
    )


def test_build_15m_windows_alignment() -> None:
    bars = _make_1m_bars()
    windows = pm.build_15m_windows(bars, require_full_window=True)
    assert windows.height == 2
    first = windows.row(0, named=True)
    second = windows.row(1, named=True)
    assert first["window_start"] == 0
    assert second["window_start"] == 900_000
    assert first["label"] == 1
    assert second["label"] == -1


def test_cme_closed_flag_edges() -> None:
    ny = ZoneInfo("America/New_York")
    friday_open = datetime(2025, 11, 7, 16, 59, tzinfo=ny)
    friday_closed = datetime(2025, 11, 7, 17, 0, tzinfo=ny)
    sunday_closed = datetime(2025, 11, 9, 17, 59, tzinfo=ny)
    sunday_open = datetime(2025, 11, 9, 18, 0, tzinfo=ny)
    stamps = [
        int(friday_open.astimezone(timezone.utc).timestamp() * 1000),
        int(friday_closed.astimezone(timezone.utc).timestamp() * 1000),
        int(sunday_closed.astimezone(timezone.utc).timestamp() * 1000),
        int(sunday_open.astimezone(timezone.utc).timestamp() * 1000),
    ]
    flags = pm._compute_time_flags(np.array(stamps, dtype=np.int64))
    assert bool(flags["cme_closed"][0]) is False
    assert bool(flags["cme_closed"][1]) is True
    assert bool(flags["cme_closed"][2]) is True
    assert bool(flags["cme_closed"][3]) is False


def test_run_backtest_synthetic(monkeypatch) -> None:
    bars = _make_1m_bars()

    def fake_build_1m_bars(settings, symbol, start, end):
        return bars, {"source": "synthetic"}

    monkeypatch.setattr(pm, "build_1m_bars", fake_build_1m_bars)
    result = pm.run_backtest(
        settings=Settings(),
        symbol="BTCUSDT",
        start="1970-01-01",
        end="1970-01-01",
        k=0,
        min_body_bps=0.0,
        min_volume_quantile=0.0,
        weekday_mode="utc_weekend",
    )
    metrics = result["segments"]["ALL"]
    assert metrics["n"] == 2
    assert metrics["accuracy"] == 1.0
