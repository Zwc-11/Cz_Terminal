from __future__ import annotations

import argparse
import struct
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "py" / "src"))

from bmxbt.config import load_settings
import polars as pl

from bmxbt.engine.replay import iter_snapshot_events, iter_trade_events
from bmxbt.engine.replay.event_stream import merge_event_stream
from bmxbt.engine.replay.models import SnapshotEvent, TradeEvent
from bmxbt.io.coverage import coverage_summary
from bmxbt.utils import parse_datetime_range, to_ms

HEADER_FMT = "<4sHHIQQQ"
EVENT_FMT = "<QbbHff"


def _iter_events(settings, symbol: str, start_ms: int, end_ms: int):
    trades = iter_trade_events(settings, symbol, start_ms, end_ms)
    snapshots = iter_snapshot_events(settings, symbol, start_ms, end_ms)
    yield from merge_event_stream(trades, snapshots)


def _range_from_coverage(df: pl.DataFrame) -> tuple[int, int] | None:
    if df.is_empty():
        return None
    return int(df.get_column("min_ts").min()), int(df.get_column("max_ts").max())


def _available_range(settings, symbol: str) -> tuple[int, int] | None:
    summary = coverage_summary(settings.lake_root, symbol=symbol)
    if summary.is_empty():
        fallback = _range_from_lake_paths(settings.lake_root, symbol)
        if fallback:
            return fallback
        return None
    trades = summary.filter(pl.col("dataset").is_in(["trades", "aggTrades"]))
    depth = summary.filter(pl.col("dataset") == "bookDepth")
    trades_range = _range_from_coverage(trades)
    depth_range = _range_from_coverage(depth)
    if trades_range and depth_range:
        start = max(trades_range[0], depth_range[0])
        end = min(trades_range[1], depth_range[1])
        if start <= end:
            return start, end
    return trades_range or depth_range


def _range_from_lake_paths(lake_root: Path, symbol: str) -> tuple[int, int] | None:
    dates = []
    for path in lake_root.glob(f"dataset=*/symbol={symbol}/date=*"):
        name = path.name
        if not name.startswith("date="):
            continue
        date_str = name.split("date=", 1)[1]
        try:
            dt = parse_datetime_range(date_str, date_str)[0].date()
        except Exception:
            continue
        dates.append(dt)
    if not dates:
        return None
    start_date = min(dates)
    end_date = max(dates)
    start_dt, end_dt = parse_datetime_range(start_date.isoformat(), end_date.isoformat())
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    return start_ms, end_ms


def main() -> None:
    parser = argparse.ArgumentParser(description="Build binary event stream for C++ replay")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--out-trades", default="", help="Optional trades-only binary output")
    parser.add_argument("--out-snapshots", default="", help="Optional snapshots-only binary output")
    parser.add_argument("--split", action="store_true", help="Write separate trades/snapshots binaries")
    parser.add_argument("--no-auto-range", action="store_true", help="Fail when requested range has no data")
    args = parser.parse_args()

    settings = load_settings()
    start_dt, end_dt = parse_datetime_range(args.start, args.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    available = _available_range(settings, args.symbol)
    if available:
        avail_start, avail_end = available
        if end_ms < avail_start or start_ms > avail_end:
            if args.no_auto_range:
                raise SystemExit(
                    f"[event_bin] no data in requested range. Available: {avail_start}-{avail_end} (ms)"
                )
            start_ms, end_ms = avail_start, avail_end
            print(f"[event_bin] requested range empty, using available range {avail_start}-{avail_end}")
        else:
            start_ms = max(start_ms, avail_start)
            end_ms = min(end_ms, avail_end)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    out_trades = Path(args.out_trades) if args.out_trades else None
    out_snaps = Path(args.out_snapshots) if args.out_snapshots else None
    if args.split and (out_trades is None or out_snaps is None):
        stem = out_path.stem
        suffix = out_path.suffix or ".bin"
        out_trades = out_trades or out_path.with_name(f"{stem}_trades{suffix}")
        out_snaps = out_snaps or out_path.with_name(f"{stem}_snapshots{suffix}")
    if out_trades:
        out_trades.parent.mkdir(parents=True, exist_ok=True)
    if out_snaps:
        out_snaps.parent.mkdir(parents=True, exist_ok=True)

    trade_tmp = out_trades.with_suffix(out_trades.suffix + ".tmp") if out_trades else None
    snap_tmp = out_snaps.with_suffix(out_snaps.suffix + ".tmp") if out_snaps else None
    if trade_tmp and trade_tmp.exists():
        trade_tmp.unlink()
    if snap_tmp and snap_tmp.exists():
        snap_tmp.unlink()

    depth_levels = settings.depth_levels
    levels_count = depth_levels * 4
    record_size = struct.calcsize(EVENT_FMT) + (levels_count * 4)
    header = struct.pack(
        HEADER_FMT,
        b"BMXE",
        1,
        depth_levels,
        record_size,
        0,
        start_ms,
        end_ms,
    )

    event_count = 0
    trades_count = 0
    snaps_count = 0

    def write_record(handle, event) -> None:
        if isinstance(event, TradeEvent):
            record = struct.pack(
                EVENT_FMT,
                int(event.ts),
                1,
                int(event.side),
                0,
                float(event.price),
                float(event.qty),
            )
            handle.write(record)
            handle.write(struct.pack("<" + "f" * levels_count, *([0.0] * levels_count)))
        elif isinstance(event, SnapshotEvent):
            bids = event.bids[:depth_levels]
            asks = event.asks[:depth_levels]
            bids_px = [float(x[0]) for x in bids] + [0.0] * (depth_levels - len(bids))
            bids_qty = [float(x[1]) for x in bids] + [0.0] * (depth_levels - len(bids))
            asks_px = [float(x[0]) for x in asks] + [0.0] * (depth_levels - len(asks))
            asks_qty = [float(x[1]) for x in asks] + [0.0] * (depth_levels - len(asks))
            record = struct.pack(
                EVENT_FMT,
                int(event.ts),
                2,
                0,
                0,
                0.0,
                0.0,
            )
            handle.write(record)
            handle.write(struct.pack("<" + "f" * levels_count, *(bids_px + bids_qty + asks_px + asks_qty)))

    with tmp_path.open("wb") as handle:
        handle.write(header)
        trade_handle = trade_tmp.open("wb") if trade_tmp else None
        snap_handle = snap_tmp.open("wb") if snap_tmp else None
        if trade_handle:
            trade_handle.write(header)
        if snap_handle:
            snap_handle.write(header)

        for event in _iter_events(settings, args.symbol, start_ms, end_ms):
            if event.ts < start_ms or event.ts > end_ms:
                continue
            write_record(handle, event)
            event_count += 1
            if trade_handle and isinstance(event, TradeEvent):
                write_record(trade_handle, event)
                trades_count += 1
            if snap_handle and isinstance(event, SnapshotEvent):
                write_record(snap_handle, event)
                snaps_count += 1

        handle.seek(0)
        header = struct.pack(
            HEADER_FMT,
            b"BMXE",
            1,
            depth_levels,
            record_size,
            event_count,
            start_ms,
            end_ms,
        )
        handle.write(header)

        if trade_handle:
            trade_handle.seek(0)
            trade_header = struct.pack(
                HEADER_FMT,
                b"BMXE",
                1,
                depth_levels,
                record_size,
                trades_count,
                start_ms,
                end_ms,
            )
            trade_handle.write(trade_header)
            trade_handle.close()
        if snap_handle:
            snap_handle.seek(0)
            snap_header = struct.pack(
                HEADER_FMT,
                b"BMXE",
                1,
                depth_levels,
                record_size,
                snaps_count,
                start_ms,
                end_ms,
            )
            snap_handle.write(snap_header)
            snap_handle.close()

    tmp_path.replace(out_path)
    if trade_tmp and out_trades:
        trade_tmp.replace(out_trades)
    if snap_tmp and out_snaps:
        snap_tmp.replace(out_snaps)

    print(f"[event_bin] wrote {event_count} events to {out_path}")
    if out_trades:
        print(f"[event_bin] wrote {trades_count} trade events to {out_trades}")
    if out_snaps:
        print(f"[event_bin] wrote {snaps_count} snapshot events to {out_snaps}")


if __name__ == "__main__":
    main()
