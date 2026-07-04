from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import hashlib
import re
from typing import Iterable, List


_TF_RE = re.compile(r"^(\d+)([smhd])$")


def parse_tf_to_ms(tf: str) -> int:
    match = _TF_RE.match(tf)
    if not match:
        raise ValueError(f"Invalid timeframe: {tf}")
    value = int(match.group(1))
    unit = match.group(2)
    if unit == "s":
        return value * 1000
    if unit == "m":
        return value * 60_000
    if unit == "h":
        return value * 3_600_000
    if unit == "d":
        return value * 86_400_000
    raise ValueError(f"Invalid timeframe unit: {tf}")


def parse_date(value: str) -> date:
    return datetime.fromisoformat(value).date()


def parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def parse_datetime_range(
    start: datetime | str, end: datetime | str
) -> tuple[datetime, datetime]:
    start_dt = start if isinstance(start, datetime) else parse_datetime(start)
    end_dt = end if isinstance(end, datetime) else parse_datetime(end)
    if isinstance(end, str) and len(end) == 10:
        end_dt = end_dt + timedelta(days=1) - timedelta(milliseconds=1)
    return start_dt, end_dt


def to_ms(dt: datetime) -> int:
    # The lake stores UTC epoch-ms. A naive datetime (e.g. from a date-only string
    # like "2025-01-01") must be interpreted as UTC, not local time; otherwise
    # scan_lake_ts clips the first offset-hours of the requested UTC day.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def date_range(start: date, end: date) -> Iterable[date]:
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def day_bounds_ms(day: date, tf_ms: int) -> tuple[int, int]:
    start_dt = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = start_ms + 86_400_000 - tf_ms
    return start_ms, end_ms


def hash_file(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def detect_ts_unit(max_ts: int) -> str:
    if max_ts > 1e17:
        return "ns"
    if max_ts > 1e14:
        return "us"
    return "ms"


def normalize_ts_values(values: List[int], unit: str) -> List[int]:
    if unit == "ms":
        return values
    if unit == "us":
        return [v // 1000 for v in values]
    if unit == "ns":
        return [v // 1_000_000 for v in values]
    raise ValueError(f"Invalid timestamp unit: {unit}")
