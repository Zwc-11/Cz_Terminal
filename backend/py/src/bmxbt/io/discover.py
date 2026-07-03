from __future__ import annotations

from datetime import date
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from bmxbt.logging_utils import get_logger


logger = get_logger(__name__)

ZipKey = Tuple[str, str, date]

_INTERVAL_RE = re.compile(
    r"^(?P<symbol>[^-]+)-(?P<interval>\d+[smhd])-(?P<day>\d{4}-\d{2}-\d{2})\.zip$"
)
_ZIP_RE = re.compile(
    r"^(?P<symbol>[^-]+)-(?P<dataset>[^-]+)-(?P<day>\d{4}-\d{2}-\d{2})\.zip$"
)
_INDEX_INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d"}


def _parse_zip_name(name: str) -> Optional[Tuple[str, str, date]]:
    match = _INTERVAL_RE.match(name)
    if match:
        interval = match.group("interval")
        if interval in _INDEX_INTERVALS:
            try:
                day = date.fromisoformat(match.group("day"))
            except ValueError:
                return None
            return "indexPriceKlines", match.group("symbol"), day
    match = _ZIP_RE.match(name)
    if not match:
        return None
    try:
        day = date.fromisoformat(match.group("day"))
    except ValueError:
        return None
    return match.group("dataset"), match.group("symbol"), day


def discover_raw_files(
    raw_root: Path,
    dataset: str | None = None,
    symbol: str | None = None,
    year: int | None = None,
) -> Dict[ZipKey, Path]:
    if not raw_root.exists():
        return {}
    results: Dict[ZipKey, Path] = {}
    for path in raw_root.rglob("*.zip"):
        parsed = _parse_zip_name(path.name)
        if not parsed:
            continue
        ds, sym, day = parsed
        if dataset and ds != dataset:
            continue
        if symbol and sym != symbol:
            continue
        if year is not None and day.year != year:
            continue
        key = (ds, sym, day)
        if key in results:
            logger.warning(
                "duplicate_zip dataset=%s symbol=%s date=%s first=%s second=%s",
                ds,
                sym,
                day.isoformat(),
                results[key],
                path,
            )
            continue
        results[key] = path
    return results


def list_lake_partitions(
    lake_root: Path, dataset: str, symbol: str, year: int | None = None
) -> List[Path]:
    base = lake_root / f"dataset={dataset}" / f"symbol={symbol}"
    if not base.exists():
        return []
    paths = []
    for partition in base.glob("date=*"):
        if not partition.is_dir():
            continue
        date_str = partition.name.split("date=")[-1]
        if year is not None and not date_str.startswith(f"{year}-"):
            continue
        paths.append(partition)
    return sorted(paths)


def lake_partition_path(lake_root: Path, dataset: str, symbol: str, day: date) -> Path:
    return (
        lake_root
        / f"dataset={dataset}"
        / f"symbol={symbol}"
        / f"date={day.isoformat()}"
    )
