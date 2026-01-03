from __future__ import annotations

import struct
import os
import time
from pathlib import Path
from typing import Callable, Dict, Iterator, Optional

from bmxbt.engine.replay import iter_snapshot_events, iter_trade_events
from bmxbt.engine.replay.event_stream import merge_event_stream
from bmxbt.engine.replay.models import SnapshotEvent, TradeEvent
from bmxbt.utils import parse_datetime_range, to_ms

HEADER_FMT = "<4sHHIQQQ"
EVENT_FMT = "<QbbHff"
HEADER_SIZE = struct.calcsize(HEADER_FMT)


def _read_event_bin_header(path: Path) -> Optional[Dict[str, int]]:
    try:
        with path.open("rb") as handle:
            blob = handle.read(HEADER_SIZE)
    except FileNotFoundError:
        return None
    if len(blob) != HEADER_SIZE:
        return None
    magic, version, depth_levels, record_size, event_count, start_ms, end_ms = struct.unpack(HEADER_FMT, blob)
    if magic != b"BMXE":
        return None
    return {
        "version": int(version),
        "depth_levels": int(depth_levels),
        "record_size": int(record_size),
        "event_count": int(event_count),
        "start_ms": int(start_ms),
        "end_ms": int(end_ms),
    }


def _event_bin_complete(path: Path) -> bool:
    header = _read_event_bin_header(path)
    if not header or header["event_count"] <= 0:
        return False
    expected = HEADER_SIZE + header["event_count"] * header["record_size"]
    try:
        return path.stat().st_size >= expected
    except FileNotFoundError:
        return False


def _acquire_lock(lock_path: Path, out_path: Path, timeout_s: float = 120.0) -> bool:
    start = time.time()
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("utf-8"))
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            if out_path.exists() and _event_bin_complete(out_path):
                return False
            if timeout_s and (time.time() - start) > timeout_s:
                return False
            time.sleep(0.25)


def build_event_bin(
    settings,
    symbol: str,
    start: str,
    end: str,
    out_path: Path,
) -> int:
    start_dt, end_dt = parse_datetime_range(start, end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    return build_event_bin_ms(settings, symbol, start_ms, end_ms, out_path)


def build_event_bin_ms(
    settings,
    symbol: str,
    start_ms: int,
    end_ms: int,
    out_path: Path,
    progress_cb: Optional[Callable[[int], None]] = None,
    progress_every: int = 200_000,
) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = out_path.with_suffix(out_path.suffix + ".lock")
    acquired = _acquire_lock(lock_path, out_path)
    if not acquired:
        existing = _read_event_bin_header(out_path)
        if existing:
            if progress_cb:
                progress_cb(existing["event_count"])
            return existing["event_count"]
        raise RuntimeError(f"Event bin is locked for {out_path}")

    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    try:
        if _event_bin_complete(out_path):
            existing = _read_event_bin_header(out_path)
            if existing:
                if progress_cb:
                    progress_cb(existing["event_count"])
                return existing["event_count"]
        if tmp_path.exists():
            tmp_path.unlink()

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
        with tmp_path.open("wb") as handle:
            handle.write(header)
            trades = iter_trade_events(settings, symbol, start_ms, end_ms)
            snapshots = iter_snapshot_events(settings, symbol, start_ms, end_ms)
            for event in merge_event_stream(trades, snapshots):
                if event.ts < start_ms or event.ts > end_ms:
                    continue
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
                    handle.write(
                        struct.pack(
                            "<" + "f" * levels_count, *(bids_px + bids_qty + asks_px + asks_qty)
                        )
                    )
                else:
                    continue
                event_count += 1
                if progress_cb and progress_every > 0 and event_count % progress_every == 0:
                    progress_cb(event_count)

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

        tmp_path.replace(out_path)
        if progress_cb:
            progress_cb(event_count)
        return event_count
    finally:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass
