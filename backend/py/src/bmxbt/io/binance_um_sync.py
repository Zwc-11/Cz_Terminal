from __future__ import annotations

import argparse
import hashlib
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, Optional, Sequence, Set, Tuple

from bmxbt.config import load_settings


DATASETS_DEFAULT = ("aggTrades", "trades", "bookDepth")
BINANCE_BASE = "https://data.binance.vision"


class RemoteNotFound(Exception):
    pass


@dataclass
class DownloadCounters:
    downloaded: int = 0
    skipped_existing: int = 0
    unavailable: int = 0
    failed: int = 0


def _parse_day(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def _iter_days(start_day: date, end_day: date) -> Iterable[date]:
    curr = start_day
    while curr <= end_day:
        yield curr
        curr += timedelta(days=1)


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _latest_day_from_raw(raw_root: Path, symbol: str, dataset: str) -> Optional[date]:
    if not raw_root.exists():
        return None
    patt = re.compile(
        rf"^{re.escape(symbol)}-{re.escape(dataset)}-(\d{{4}}-\d{{2}}-\d{{2}})\.zip$"
    )
    latest: Optional[date] = None
    for path in raw_root.rglob("*.zip"):
        m = patt.match(path.name)
        if not m:
            continue
        day = _parse_day(m.group(1))
        if latest is None or day > latest:
            latest = day
    return latest


def _latest_day_from_lake(lake_root: Path, symbol: str, dataset: str) -> Optional[date]:
    base = lake_root / f"dataset={dataset}" / f"symbol={symbol}"
    if not base.exists():
        return None
    latest: Optional[date] = None
    for part in base.glob("date=*"):
        if not part.is_dir():
            continue
        day_txt = part.name.split("date=", 1)[1]
        try:
            day = _parse_day(day_txt)
        except ValueError:
            continue
        if latest is None or day > latest:
            latest = day
    return latest


def _latest_local_day(raw_root: Path, lake_root: Path, symbol: str, dataset: str) -> Optional[date]:
    candidates = [
        _latest_day_from_raw(raw_root, symbol, dataset),
        _latest_day_from_lake(lake_root, symbol, dataset),
    ]
    vals = [x for x in candidates if x is not None]
    if not vals:
        return None
    return max(vals)


def _download_zip_name(symbol: str, dataset: str, day: date) -> str:
    return f"{symbol}-{dataset}-{day.isoformat()}.zip"


def _remote_zip_url(market: str, dataset: str, symbol: str, day: date) -> str:
    zip_name = _download_zip_name(symbol, dataset, day)
    return f"{BINANCE_BASE}/data/futures/{market}/daily/{dataset}/{symbol}/{zip_name}"


def _with_retries_download(url: str, out_path: Path, timeout_s: int, max_retries: int) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            digest = hashlib.sha256()
            req = urllib.request.Request(url=url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                with out_path.open("wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        fh.write(chunk)
                        digest.update(chunk)
            return digest.hexdigest()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise RemoteNotFound(url) from exc
            last_err = exc
            if exc.code not in {429, 500, 502, 503, 504}:
                break
        except urllib.error.URLError as exc:
            last_err = exc
        if attempt < max_retries:
            sleep_s = min(30.0, 1.5 * (2 ** (attempt - 1)))
            time.sleep(sleep_s)
    if out_path.exists():
        out_path.unlink(missing_ok=True)
    if last_err is None:
        raise RuntimeError(f"Download failed with unknown error: {url}")
    raise RuntimeError(f"Download failed: {url}: {last_err}") from last_err


def _with_retries_fetch_text(url: str, timeout_s: int, max_retries: int) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            req = urllib.request.Request(url=url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise RemoteNotFound(url) from exc
            last_err = exc
            if exc.code not in {429, 500, 502, 503, 504}:
                break
        except urllib.error.URLError as exc:
            last_err = exc
        if attempt < max_retries:
            sleep_s = min(30.0, 1.5 * (2 ** (attempt - 1)))
            time.sleep(sleep_s)
    if last_err is None:
        raise RuntimeError(f"Fetch text failed with unknown error: {url}")
    raise RuntimeError(f"Fetch text failed: {url}: {last_err}") from last_err


def _parse_checksum_text(payload: str) -> str:
    first_line = payload.strip().splitlines()[0].strip()
    token = first_line.split()[0].strip()
    if not token:
        raise ValueError("Empty checksum payload")
    return token.lower()


def _verify_with_remote_checksum(
    zip_url: str,
    local_sha256: str,
    timeout_s: int,
    max_retries: int,
    checksum_mode: str,
) -> Tuple[bool, str]:
    checksum_url = f"{zip_url}.CHECKSUM"
    try:
        text = _with_retries_fetch_text(checksum_url, timeout_s=timeout_s, max_retries=max_retries)
    except RemoteNotFound:
        if checksum_mode == "required":
            return False, f"missing checksum file: {checksum_url}"
        return True, "checksum missing (optional mode)"
    expected = _parse_checksum_text(text)
    if expected != local_sha256.lower():
        return False, f"checksum mismatch expected={expected} got={local_sha256.lower()}"
    return True, "checksum ok"


def _download_one_day(
    *,
    raw_root: Path,
    market: str,
    dataset: str,
    symbol: str,
    day: date,
    overwrite: bool,
    timeout_s: int,
    max_retries: int,
    checksum_mode: str,
    dry_run: bool,
) -> str:
    raw_root.mkdir(parents=True, exist_ok=True)
    zip_name = _download_zip_name(symbol, dataset, day)
    dst = raw_root / zip_name
    if dst.exists() and not overwrite:
        return "exists"
    zip_url = _remote_zip_url(market=market, dataset=dataset, symbol=symbol, day=day)
    if dry_run:
        return "dry-run"

    tmp = raw_root / f".{zip_name}.part"
    tmp.unlink(missing_ok=True)
    sha = _with_retries_download(
        url=zip_url,
        out_path=tmp,
        timeout_s=timeout_s,
        max_retries=max_retries,
    )
    if checksum_mode != "off":
        ok, reason = _verify_with_remote_checksum(
            zip_url=zip_url,
            local_sha256=sha,
            timeout_s=timeout_s,
            max_retries=max_retries,
            checksum_mode=checksum_mode,
        )
        if not ok:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"{zip_name}: {reason}")
    tmp.replace(dst)
    return "downloaded"


def _run_ingest(
    *,
    symbol: str,
    datasets: Sequence[str],
    years_by_dataset: Dict[str, Set[int]],
    build_bars_enabled: bool,
    bar_tfs: Sequence[str],
) -> None:
    from bmxbt.features.bars import build_bars as build_bars_cache
    from bmxbt.io.ingest import ingest_dataset

    settings = load_settings()
    for dataset in datasets:
        years = sorted(years_by_dataset.get(dataset, set()))
        for year in years:
            print(f"[ingest] dataset={dataset} symbol={symbol} year={year}")
            ingest_dataset(settings, dataset, symbol, year, sample=False, overwrite=False)

    if build_bars_enabled and "aggTrades" in datasets:
        for year in sorted(years_by_dataset.get("aggTrades", set())):
            print(f"[bars] symbol={symbol} year={year} tfs={','.join(bar_tfs)}")
            build_bars_cache(
                settings,
                symbol,
                year,
                base_tf="1s",
                tfs=bar_tfs,
                overwrite=False,
            )


def sync_binance_daily(
    *,
    symbol: str = "BTCUSDT",
    datasets: Sequence[str] = DATASETS_DEFAULT,
    market: str = "um",
    bootstrap_start_date: str = "",
    end_date: str = "",
    overwrite: bool = False,
    checksum_mode: str = "required",
    timeout_s: int = 45,
    max_retries: int = 4,
    max_days: int = 0,
    ingest: bool = True,
    build_bars: bool = True,
    bar_tfs: Sequence[str] = ("1m", "5m", "15m"),
    dry_run: bool = False,
) -> int:
    settings = load_settings()
    raw_root = Path(settings.raw_root)
    lake_root = Path(settings.lake_root)

    end_day = _parse_day(end_date) if end_date else (_utc_today() - timedelta(days=1))
    bootstrap_start = _parse_day(bootstrap_start_date) if bootstrap_start_date else None

    clean_symbol = str(symbol).upper().strip()
    clean_datasets = [str(x).strip() for x in datasets if str(x).strip()]
    if not clean_datasets:
        raise ValueError("At least one dataset is required.")

    years_by_dataset: Dict[str, Set[int]] = {dataset: set() for dataset in clean_datasets}
    counters: Dict[str, DownloadCounters] = {
        dataset: DownloadCounters() for dataset in clean_datasets
    }
    any_failed = False

    print(f"[sync] raw_root={raw_root}")
    print(f"[sync] lake_root={lake_root}")
    print(f"[sync] symbol={clean_symbol} market={market}")
    print(f"[sync] end_date={end_day.isoformat()}")

    for dataset in clean_datasets:
        latest_local = _latest_local_day(raw_root, lake_root, clean_symbol, dataset)
        if latest_local is not None:
            start_day = latest_local + timedelta(days=1)
        else:
            if bootstrap_start is None:
                raise ValueError(
                    f"No local day found for dataset={dataset}. "
                    "Provide --bootstrap-start-date YYYY-MM-DD for first sync."
                )
            start_day = bootstrap_start

        dataset_end_day = end_day
        if max_days > 0:
            dataset_end_day = min(end_day, start_day + timedelta(days=max_days - 1))

        if start_day > dataset_end_day:
            print(
                f"[sync:{dataset}] up-to-date. latest_local="
                f"{latest_local.isoformat() if latest_local else 'none'}"
            )
            continue

        print(f"[sync:{dataset}] start={start_day.isoformat()} end={dataset_end_day.isoformat()}")
        for day in _iter_days(start_day, dataset_end_day):
            try:
                status = _download_one_day(
                    raw_root=raw_root,
                    market=market,
                    dataset=dataset,
                    symbol=clean_symbol,
                    day=day,
                    overwrite=overwrite,
                    timeout_s=timeout_s,
                    max_retries=max_retries,
                    checksum_mode=checksum_mode,
                    dry_run=dry_run,
                )
            except RemoteNotFound:
                counters[dataset].unavailable += 1
                print(f"[sync:{dataset}] {day.isoformat()} unavailable")
                continue
            except Exception as exc:
                counters[dataset].failed += 1
                any_failed = True
                print(f"[sync:{dataset}] {day.isoformat()} failed: {exc}")
                continue

            if status in {"downloaded", "dry-run"}:
                counters[dataset].downloaded += 1
                years_by_dataset[dataset].add(day.year)
                print(f"[sync:{dataset}] {day.isoformat()} {status}")
            elif status == "exists":
                counters[dataset].skipped_existing += 1

    print("[summary]")
    for dataset in clean_datasets:
        counter = counters[dataset]
        print(
            f"  {dataset}: downloaded={counter.downloaded} "
            f"skipped_existing={counter.skipped_existing} "
            f"unavailable={counter.unavailable} failed={counter.failed}"
        )

    if ingest and not dry_run:
        touched = {name: years for name, years in years_by_dataset.items() if years}
        if touched:
            _run_ingest(
                symbol=clean_symbol,
                datasets=clean_datasets,
                years_by_dataset=touched,
                build_bars_enabled=build_bars,
                bar_tfs=list(bar_tfs),
            )
        else:
            print("[ingest] skipped (no newly downloaded files)")

    return 2 if any_failed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Sync Binance UM daily ZIP datasets into local raw_root, starting from the last day found "
            "in raw_root/lake partitions, with optional ingest and bars build."
        )
    )
    parser.add_argument("--symbol", default="BTCUSDT", help="Symbol, default: BTCUSDT")
    parser.add_argument(
        "--datasets",
        nargs="*",
        default=list(DATASETS_DEFAULT),
        help="Datasets to sync, default: aggTrades trades bookDepth",
    )
    parser.add_argument("--market", default="um", choices=["um", "cm"], help="Binance futures market")
    parser.add_argument(
        "--bootstrap-start-date",
        default="",
        help="If no local data exists for a dataset, start from this date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end-date",
        default="",
        help="Inclusive end date (YYYY-MM-DD). Default: yesterday UTC.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-download files even if they already exist in raw_root.",
    )
    parser.add_argument(
        "--checksum-mode",
        choices=["required", "optional", "off"],
        default="required",
        help="required: fail if checksum missing/mismatch; optional: skip when checksum missing; off: no checksum.",
    )
    parser.add_argument("--timeout-s", type=int, default=45, help="HTTP timeout seconds")
    parser.add_argument("--max-retries", type=int, default=4, help="HTTP retry attempts")
    parser.add_argument(
        "--max-days",
        type=int,
        default=0,
        help="Optional max number of days to sync per dataset for this run (0 = no limit).",
    )
    parser.add_argument(
        "--ingest",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Ingest downloaded ZIPs into lake after sync (default: true).",
    )
    parser.add_argument(
        "--build-bars",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Build bars cache for aggTrades years after ingest (default: true).",
    )
    parser.add_argument(
        "--bar-tfs",
        nargs="*",
        default=["1m", "5m", "15m"],
        help="Bar timeframes to build when --build-bars is enabled.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Plan only, no download or ingest.")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return sync_binance_daily(
        symbol=args.symbol,
        datasets=args.datasets,
        market=args.market,
        bootstrap_start_date=args.bootstrap_start_date,
        end_date=args.end_date,
        overwrite=bool(args.overwrite),
        checksum_mode=str(args.checksum_mode),
        timeout_s=int(args.timeout_s),
        max_retries=int(args.max_retries),
        max_days=int(args.max_days),
        ingest=bool(args.ingest),
        build_bars=bool(args.build_bars),
        bar_tfs=list(args.bar_tfs),
        dry_run=bool(args.dry_run),
    )
