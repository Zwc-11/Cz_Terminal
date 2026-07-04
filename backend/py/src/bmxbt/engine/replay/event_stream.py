from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

import polars as pl

from bmxbt.config import Settings
from bmxbt.engine.replay.market_state import BookLevel
from bmxbt.engine.replay.models import SnapshotEvent, TradeEvent, FundingEvent
from bmxbt.io.coverage import coverage_summary
from bmxbt.io.discover import discover_raw_files, lake_partition_path
from bmxbt.io.ingest import _normalize_book_depth, _normalize_trades, _read_zip_csv
from bmxbt.utils import date_range, parse_datetime_range


@dataclass(frozen=True)
class EventStreamStats:
    trades: int
    snapshots: int


def _partition_paths(
    lake_root: Path, dataset: str, symbol: str, start_date: date, end_date: date
) -> List[Path]:
    paths: List[Path] = []
    for day in date_range(start_date, end_date):
        part_dir = lake_partition_path(lake_root, dataset, symbol, day)
        if part_dir.exists():
            parts = sorted(part_dir.glob("*.parquet"))
            paths.extend(parts)
    return paths


def _iter_parquet_rows(paths: List[Path]) -> Iterator[Dict[str, object]]:
    for path in paths:
        df = pl.read_parquet(path)
        for row in df.iter_rows(named=True):
            yield row


def _iter_zip_rows(
    zip_paths: List[Path], dataset: str, settings: Settings
) -> Iterator[Dict[str, object]]:
    for path in zip_paths:
        df = _read_zip_csv(path)
        if dataset in {"trades", "aggTrades"}:
            norm = _normalize_trades(df, settings.timestamp_unit)
        elif dataset == "bookDepth":
            norm = _normalize_book_depth(df, settings.depth_levels, settings.timestamp_unit)
        else:
            continue
        for row in norm.iter_rows(named=True):
            yield row


def _filter_rows(rows: Iterable[Dict[str, object]], start_ms: int, end_ms: int) -> Iterator[Dict[str, object]]:
    for row in rows:
        ts = int(row.get("ts", 0))
        if ts < start_ms or ts > end_ms:
            continue
        yield row


def _choose_trade_dataset(settings: Settings, symbol: str, start_date: date, end_date: date) -> Optional[str]:
    for dataset in ("trades", "aggTrades"):
        if _partition_paths(settings.lake_root, dataset, symbol, start_date, end_date):
            return dataset
    return None


def _iter_trade_rows(settings: Settings, symbol: str, start_ms: int, end_ms: int) -> Iterator[Dict[str, object]]:
    start_dt, end_dt = parse_datetime_range(
        datetime_from_ms(start_ms), datetime_from_ms(end_ms)
    )
    dataset = _choose_trade_dataset(settings, symbol, start_dt.date(), end_dt.date())
    if dataset:
        paths = _partition_paths(settings.lake_root, dataset, symbol, start_dt.date(), end_dt.date())
        yield from _filter_rows(_iter_parquet_rows(paths), start_ms, end_ms)
        return
    raw_dataset = "trades"
    raw = discover_raw_files(settings.raw_root, dataset="trades", symbol=symbol, year=start_dt.year)
    if not raw:
        raw_dataset = "aggTrades"
        raw = discover_raw_files(settings.raw_root, dataset="aggTrades", symbol=symbol, year=start_dt.year)
    zip_paths = [path for (_, _, day), path in raw.items() if start_dt.date() <= day <= end_dt.date()]
    yield from _filter_rows(_iter_zip_rows(sorted(zip_paths), raw_dataset, settings), start_ms, end_ms)


def _iter_funding_rows(settings: Settings, symbol: str, start_ms: int, end_ms: int) -> Iterator[Dict[str, object]]:
    start_dt, end_dt = parse_datetime_range(
        datetime_from_ms(start_ms), datetime_from_ms(end_ms)
    )
    paths = _partition_paths(settings.lake_root, "fundingRate", symbol, start_dt.date(), end_dt.date())
    yield from _filter_rows(_iter_parquet_rows(paths), start_ms, end_ms)


def _iter_snapshot_rows(settings: Settings, symbol: str, start_ms: int, end_ms: int) -> Iterator[Dict[str, object]]:
    start_dt, end_dt = parse_datetime_range(
        datetime_from_ms(start_ms), datetime_from_ms(end_ms)
    )
    paths = _partition_paths(settings.lake_root, "bookDepth", symbol, start_dt.date(), end_dt.date())
    if paths:
        yield from _filter_rows(_iter_parquet_rows(paths), start_ms, end_ms)
        return
    raw = discover_raw_files(settings.raw_root, dataset="bookDepth", symbol=symbol, year=start_dt.year)
    zip_paths = [path for (_, _, day), path in raw.items() if start_dt.date() <= day <= end_dt.date()]
    yield from _filter_rows(_iter_zip_rows(sorted(zip_paths), "bookDepth", settings), start_ms, end_ms)


def datetime_from_ms(ts: int):
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc)


def iter_trade_events(
    settings: Settings, symbol: str, start_ms: int, end_ms: int
) -> Iterator[TradeEvent]:
    for row in _iter_trade_rows(settings, symbol, start_ms, end_ms):
        yield TradeEvent(
            ts=int(row["ts"]),
            price=float(row["price"]),
            qty=float(row["qty"]),
            side=int(row["side"]),
            raw=row,
        )


def iter_funding_events(
    settings: Settings, symbol: str, start_ms: int, end_ms: int
) -> Iterator[FundingEvent]:
    for row in _iter_funding_rows(settings, symbol, start_ms, end_ms):
        yield FundingEvent(ts=int(row["ts"]), rate=float(row["rate"]))


def _extract_levels(row: Dict[str, object], depth_levels: int) -> Tuple[List[BookLevel], List[BookLevel]]:
    bids: List[BookLevel] = []
    asks: List[BookLevel] = []
    for level in range(1, depth_levels + 1):
        bid_px = row.get(f"bid_px_{level}")
        bid_qty = row.get(f"bid_qty_{level}")
        ask_px = row.get(f"ask_px_{level}")
        ask_qty = row.get(f"ask_qty_{level}")
        if bid_px is not None and bid_qty is not None:
            bids.append(BookLevel(price=float(bid_px), qty=float(bid_qty)))
        if ask_px is not None and ask_qty is not None:
            asks.append(BookLevel(price=float(ask_px), qty=float(ask_qty)))
    return bids, asks


def iter_snapshot_events(
    settings: Settings, symbol: str, start_ms: int, end_ms: int
) -> Iterator[SnapshotEvent]:
    for row in _iter_snapshot_rows(settings, symbol, start_ms, end_ms):
        bids, asks = _extract_levels(row, settings.depth_levels)
        yield SnapshotEvent(ts=int(row["ts"]), bids=[(b.price, b.qty) for b in bids], asks=[(a.price, a.qty) for a in asks])


def merge_event_stream(
    trades: Iterator[TradeEvent],
    snapshots: Iterator[SnapshotEvent],
    snapshot_first: bool = True,
) -> Iterator[object]:
    trade = next(trades, None)
    snap = next(snapshots, None)
    while trade is not None or snap is not None:
        if trade is None:
            yield snap
            snap = next(snapshots, None)
            continue
        if snap is None:
            yield trade
            trade = next(trades, None)
            continue
        if trade.ts < snap.ts:
            yield trade
            trade = next(trades, None)
            continue
        if snap.ts < trade.ts:
            yield snap
            snap = next(snapshots, None)
            continue
        if snapshot_first:
            yield snap
            snap = next(snapshots, None)
            yield trade
            trade = next(trades, None)
        else:
            yield trade
            trade = next(trades, None)
            yield snap
            snap = next(snapshots, None)


def merge_funding_events(
    events: Iterator[object],
    funding: Iterator[object],
) -> Iterator[object]:
    """Interleave FUNDING events into an already ts-ordered event stream.

    At an equal timestamp, funding settles AFTER the market events (it accrues
    against the latest mark), so a market event is emitted before a funding
    event sharing its timestamp.
    """
    event = next(events, None)
    fund = next(funding, None)
    while event is not None or fund is not None:
        if fund is None:
            yield event
            event = next(events, None)
            continue
        if event is None:
            yield fund
            fund = next(funding, None)
            continue
        if fund.ts < event.ts:
            yield fund
            fund = next(funding, None)
        else:
            yield event
            event = next(events, None)


def estimate_event_counts(
    settings: Settings, symbol: str, start_ms: int, end_ms: int
) -> EventStreamStats:
    start_dt, end_dt = parse_datetime_range(
        datetime_from_ms(start_ms), datetime_from_ms(end_ms)
    )
    summary = coverage_summary(settings.lake_root, symbol=symbol)
    trades = summary.filter(pl.col("dataset").is_in(["trades", "aggTrades"]))
    depth = summary.filter(pl.col("dataset") == "bookDepth")
    trades_count = int(
        trades.filter(
            (pl.col("date") >= start_dt.date().isoformat())
            & (pl.col("date") <= end_dt.date().isoformat())
        )
        .get_column("rows")
        .sum()
    ) if trades.height > 0 else 0
    depth_count = int(
        depth.filter(
            (pl.col("date") >= start_dt.date().isoformat())
            & (pl.col("date") <= end_dt.date().isoformat())
        )
        .get_column("rows")
        .sum()
    ) if depth.height > 0 else 0
    return EventStreamStats(trades=trades_count, snapshots=depth_count)
