from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import List
import json
import shutil

import typer
import typer.core as typer_core

# Avoid rich help formatting to keep click/typer compatible on 3.14.
typer_core.rich = None

from bmxbt.artifacts import RunRegistry
from bmxbt.backtest.engine import run_bar_backtest
from bmxbt.backtest.report import merge_summary, summary_from_equity
from bmxbt.config import load_settings
from bmxbt.features.bars import build_bars, load_bars_cache
from bmxbt.features.footprint import build_footprint_cache, load_footprint_cache
from bmxbt.io.coverage import coverage_summary, missing_days
from bmxbt.io.discover import discover_raw_files
from bmxbt.io.ingest import ingest_dataset
from bmxbt.io.binance_um_sync import DATASETS_DEFAULT, sync_binance_daily
from bmxbt.io.scan import scan_lake_ts
from bmxbt.logging_utils import configure_logging
from bmxbt.trading_memory.service import TradingMemoryService
from bmxbt.utils import parse_datetime_range
from bmxbt.viz.bars_plot import plot_bars, plot_multi_bars
from bmxbt.viz.equity import plot_equity
from bmxbt.viz.footprint_plot import plot_footprint


app = typer.Typer(add_completion=False)


def _split_csv(values: List[str]) -> List[str]:
    merged = list(values)
    if len(merged) == 1 and "," in merged[0]:
        merged = [item.strip() for item in merged[0].split(",") if item.strip()]
    return merged


@app.command("trading-memory-init")
def trading_memory_init() -> None:
    """Create or migrate the local trading-memory SQLite database."""
    db_path = TradingMemoryService().initialize()
    typer.echo(f"initialized trading memory db at {db_path}")


@app.command("trading-memory-sync-deepcoin")
def trading_memory_sync_deepcoin(
    limit: int = typer.Option(100, "--limit", min=20, max=100, help="Recent Deepcoin orders to scan."),
    inst_id: str = typer.Option("", "--inst-id", help="Optional instrument filter like BTC-USDT-SWAP."),
) -> None:
    """Pull recent Deepcoin executions into the local trading-memory journal."""
    report = TradingMemoryService().sync_from_deepcoin(limit=limit, inst_id=inst_id or None)
    typer.echo(
        "synced deepcoin "
        f"orders={report.orders_scanned} fills={report.fills_scanned} "
        f"upserted={report.upserted_trade_count} closed={report.closed_trade_count} open={report.open_trade_count}"
    )
    for warning in report.warnings:
        typer.echo(f"warning: {warning}")


@app.command()
def ingest(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    year: int = typer.Option(..., "--year", help="Year of data"),
    datasets: List[str] = typer.Option(
        [],
        "--datasets",
        help="Datasets to ingest (repeat or comma-separated)",
    ),
    sample: bool = typer.Option(
        False,
        "--sample",
        is_flag=True,
        help="Use synthetic sample data instead of ZIPs",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        is_flag=True,
        help="Overwrite existing lake partitions",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    merged = _split_csv(datasets)
    if not merged:
        raise typer.BadParameter("At least one dataset is required.")
    for dataset in merged:
        ingest_dataset(
            settings, dataset, symbol, year, sample=sample, overwrite=overwrite
        )


@app.command("sync-binance-um")
def sync_binance_um_cmd(
    symbol: str = typer.Option("BTCUSDT", "--symbol", help="Symbol, default: BTCUSDT"),
    datasets: List[str] = typer.Option(
        list(DATASETS_DEFAULT),
        "--datasets",
        help="Datasets to sync (repeat or comma-separated)",
    ),
    market: str = typer.Option("um", "--market", help="Binance futures market"),
    bootstrap_start_date: str = typer.Option(
        "",
        "--bootstrap-start-date",
        help="If no local data exists, start from this date (YYYY-MM-DD).",
    ),
    end_date: str = typer.Option(
        "",
        "--end-date",
        help="Inclusive end date (YYYY-MM-DD). Default: yesterday UTC.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        is_flag=True,
        help="Re-download files even if they already exist in raw_root.",
    ),
    checksum_mode: str = typer.Option(
        "required",
        "--checksum-mode",
        help="required, optional, or off.",
    ),
    timeout_s: int = typer.Option(45, "--timeout-s", help="HTTP timeout seconds"),
    max_retries: int = typer.Option(4, "--max-retries", help="HTTP retry attempts"),
    max_days: int = typer.Option(
        0,
        "--max-days",
        help="Optional max number of days to sync per dataset for this run.",
    ),
    ingest: bool = typer.Option(
        True,
        "--ingest/--no-ingest",
        help="Ingest downloaded ZIPs into lake after sync.",
    ),
    build_bars: bool = typer.Option(
        True,
        "--build-bars/--no-build-bars",
        help="Build bars cache for aggTrades years after ingest.",
    ),
    bar_tfs: List[str] = typer.Option(
        ["1m", "5m", "15m"],
        "--bar-tfs",
        help="Bar timeframes to build (repeat or comma-separated).",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", is_flag=True, help="Plan only."),
) -> None:
    configure_logging()
    exit_code = sync_binance_daily(
        symbol=symbol,
        datasets=_split_csv(datasets),
        market=market,
        bootstrap_start_date=bootstrap_start_date,
        end_date=end_date,
        overwrite=overwrite,
        checksum_mode=checksum_mode,
        timeout_s=timeout_s,
        max_retries=max_retries,
        max_days=max_days,
        ingest=ingest,
        build_bars=build_bars,
        bar_tfs=_split_csv(bar_tfs),
        dry_run=dry_run,
    )
    if exit_code != 0:
        raise typer.Exit(code=exit_code)


@app.command("build-bars")
def build_bars_cmd(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    year: int = typer.Option(..., "--year", help="Year of data"),
    base_tf: str = typer.Option("1s", "--base-tf", help="Base timeframe"),
    tfs: List[str] = typer.Option(
        ["1m", "5m", "15m", "1h", "4h"],
        "--tfs",
        help="Resample timeframes (repeat or comma-separated)",
    ),
    sample: bool = typer.Option(
        False,
        "--sample",
        is_flag=True,
        help="Ensure sample aggTrades data exists before building bars",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        is_flag=True,
        help="Overwrite existing bars cache files",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    if sample:
        ingest_dataset(settings, "aggTrades", symbol, year, sample=True, overwrite=overwrite)
    merged_tfs = _split_csv(tfs)
    build_bars(settings, symbol, year, base_tf, merged_tfs, overwrite=overwrite)


@app.command("build-footprint")
def build_footprint_cmd(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    year: int = typer.Option(..., "--year", help="Year of data"),
    tf: str = typer.Option("5m", "--tf", help="Timeframe"),
    tick_size: float = typer.Option(0.1, "--tick-size", help="Tick size"),
    no_rust: bool = typer.Option(
        False,
        "--no-rust",
        is_flag=True,
        help="Disable Rust acceleration",
    ),
    sample: bool = typer.Option(
        False,
        "--sample",
        is_flag=True,
        help="Ensure sample aggTrades data exists before building footprint",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        is_flag=True,
        help="Overwrite existing footprint cache files",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    if sample:
        ingest_dataset(settings, "aggTrades", symbol, year, sample=True, overwrite=overwrite)
    build_footprint_cache(
        settings,
        symbol,
        year,
        tf,
        tick_size,
        use_rust=not no_rust,
        overwrite=overwrite,
    )


@app.command()
def backtest(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    start: str = typer.Option(..., "--start", help="Start date/time"),
    end: str = typer.Option(..., "--end", help="End date/time"),
    tf: str = typer.Option("5m", "--tf", help="Timeframe"),
    fees_bps: float = typer.Option(2.0, "--fees-bps", help="Fees in bps"),
    qty: float = typer.Option(1.0, "--qty", help="Order quantity"),
    no_rust: bool = typer.Option(
        False,
        "--no-rust",
        is_flag=True,
        help="Disable Rust acceleration",
    ),
    plot: bool = typer.Option(
        False,
        "--plot",
        is_flag=True,
        help="Display equity plot",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    bars = load_bars_cache(settings.cache_root, symbol, tf, start, end)
    if bars is None or bars.is_empty():
        raise typer.BadParameter("Bars cache not found for the requested range.")
    book_lf = scan_lake_ts(
        settings.lake_root, "bookDepth", symbol, start, end, columns=None
    )
    if book_lf is None:
        raise typer.BadParameter("bookDepth data not found for the requested range.")
    book_df = book_lf.collect()
    result = run_bar_backtest(
        bars,
        book_df,
        settings.depth_levels,
        fees_bps,
        qty,
        use_rust=not no_rust,
    )
    summary = merge_summary(result.summary, summary_from_equity(result.equity))
    typer.echo(summary)
    if plot:
        plot_equity(result.equity, output_path=None)


@app.command("plot-footprint")
def plot_footprint_cmd(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    date: str = typer.Option("", "--date", help="YYYY-MM-DD"),
    start: str = typer.Option("", "--start", help="Start date/time"),
    end: str = typer.Option("", "--end", help="End date/time"),
    tf: str = typer.Option("5m", "--tf", help="Timeframe"),
    tick_size: float = typer.Option(0.1, "--tick-size", help="Tick size"),
    bars: int = typer.Option(100, "--bars", help="Number of bars to plot (0=all)"),
    no_bars: bool = typer.Option(
        False,
        "--no-bars",
        is_flag=True,
        help="Disable price bars next to footprint",
    ),
    no_annotate: bool = typer.Option(
        False,
        "--no-annotate",
        is_flag=True,
        help="Disable bid/ask volume annotations",
    ),
    annotate_mode: str = typer.Option(
        "count",
        "--annotate-mode",
        help="Annotation mode: count, volume, or both",
    ),
    output: str = typer.Option(
        "",
        "--output",
        help="Optional output image path",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    if start and end:
        day_start, day_end = parse_datetime_range(start, end)
    elif date:
        day_start = datetime.fromisoformat(date)
        day_end = day_start + timedelta(days=1, seconds=-1)
    else:
        raise typer.BadParameter("Provide --date or --start/--end.")
    footprint = load_footprint_cache(
        settings.cache_root,
        symbol,
        tf,
        tick_size,
        day_start.isoformat(),
        day_end.isoformat(),
    )
    if footprint is None or footprint.is_empty():
        raise typer.BadParameter("Footprint cache not found for the requested date.")
    bars_df = None
    if not no_bars:
        bars_df = load_bars_cache(
            settings.cache_root,
            symbol,
            tf,
            day_start.isoformat(),
            day_end.isoformat(),
        )
        if bars_df is None or bars_df.is_empty():
            raise typer.BadParameter(
                "Bars cache not found for the requested range. Build bars cache first or pass --no-bars."
            )
    output_path = Path(output) if output else None
    plot_footprint(
        footprint,
        bars=bars,
        output_path=output_path,
        bars_df=bars_df,
        annotate=not no_annotate,
        annotate_mode=annotate_mode.lower(),
    )


@app.command("plot-bars")
def plot_bars_cmd(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    start: str = typer.Option(..., "--start", help="Start date/time"),
    end: str = typer.Option(..., "--end", help="End date/time"),
    tf: str = typer.Option("5m", "--tf", help="Timeframe"),
    tfs: List[str] = typer.Option(
        [],
        "--tfs",
        help="Multiple timeframes to plot (repeat or comma-separated)",
    ),
    output: str = typer.Option(
        "",
        "--output",
        help="Optional output image path",
    ),
) -> None:
    configure_logging()
    settings = load_settings()
    merged_tfs = _split_csv(tfs)
    output_path = Path(output) if output else None
    if merged_tfs:
        bars_by_tf = {}
        for item in merged_tfs:
            bars_df = load_bars_cache(settings.cache_root, symbol, item, start, end)
            if bars_df is None or bars_df.is_empty():
                raise typer.BadParameter(
                    f"Bars cache not found for the requested range: tf={item}"
                )
            bars_by_tf[item] = bars_df
        plot_multi_bars(bars_by_tf, output_path=output_path)
        return
    bars_df = load_bars_cache(settings.cache_root, symbol, tf, start, end)
    if bars_df is None or bars_df.is_empty():
        raise typer.BadParameter("Bars cache not found for the requested range.")
    plot_bars(bars_df, output_path=output_path)


@app.command()
def doctor(
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    year: int = typer.Option(..., "--year", help="Year of data"),
) -> None:
    configure_logging()
    settings = load_settings()
    core = ["aggTrades", "trades", "bookDepth"]
    optional = ["indexPriceKlines"]
    datasets = core + optional
    typer.echo(f"raw_root={settings.raw_root}")
    typer.echo(f"lake_root={settings.lake_root}")
    typer.echo(f"cache_root={settings.cache_root}")
    missing_core = []
    for dataset in datasets:
        found = discover_raw_files(
            settings.raw_root, dataset=dataset, symbol=symbol, year=year
        )
        count = len(found)
        typer.echo(f"{dataset}: {count} zip(s)")
        if count == 0:
            if dataset in core:
                missing_core.append(dataset)
            continue
        days = sorted(key[2] for key in found.keys())
        typer.echo(f"{dataset}: first={days[0].isoformat()} last={days[-1].isoformat()}")
        examples = list(found.values())[:3]
        for idx, path in enumerate(examples, start=1):
            typer.echo(f"{dataset}: example[{idx}]={path}")
    if missing_core:
        raise typer.BadParameter(
            "No ZIPs found for dataset(s): "
            f"{', '.join(missing_core)}. Check raw_root and file layout."
        )


@app.command()
def reset(
    yes: bool = typer.Option(
        False,
        "--yes",
        is_flag=True,
        help="Confirm deletion of lake/cache/coverage data",
    ),
) -> None:
    configure_logging()
    if not yes:
        raise typer.BadParameter("Pass --yes to confirm reset.")
    settings = load_settings()
    for path in (settings.lake_root, settings.cache_root):
        if path.exists():
            shutil.rmtree(path)
    typer.echo("reset_done")


@app.command()
def coverage(
    dataset: str = typer.Option(..., "--dataset", help="Dataset name"),
    symbol: str = typer.Option(..., "--symbol", help="Symbol, e.g. BTCUSDT"),
    year: int = typer.Option(..., "--year", help="Year of data"),
) -> None:
    configure_logging()
    settings = load_settings()
    summary = coverage_summary(settings.lake_root, dataset=dataset, symbol=symbol, year=year)
    typer.echo(summary)
    missing = missing_days(settings.lake_root, dataset, symbol, year)
    if missing:
        typer.echo(f"Missing days: {', '.join(missing[:10])}")
        if len(missing) > 10:
            typer.echo(f"... and {len(missing) - 10} more")


@app.command("runs-list")
def runs_list_cmd(
    limit: int = typer.Option(20, "--limit", help="Maximum runs to show."),
) -> None:
    """List persisted backtest/strategy runs from the run registry."""
    configure_logging()
    settings = load_settings()
    runs = RunRegistry(settings.data_root / "runs").list_runs()
    if not runs:
        typer.echo("no runs found")
        return
    for row in runs[:limit]:
        metrics = row.get("metrics", {})
        typer.echo(
            f"{row.get('run_id')}  {str(row.get('type') or '?'):9} "
            f"{str(row.get('symbol') or '-'):10} {str(row.get('tf') or '-'):5} "
            f"sharpe={metrics.get('sharpe', '-')} ret={metrics.get('total_return', '-')} "
            f"created={row.get('created_at', '-')}"
        )


@app.command("runs-show")
def runs_show_cmd(
    run_id: str = typer.Argument(..., help="Run id to inspect."),
) -> None:
    """Show a persisted run's provenance (config + data manifest) and metrics."""
    configure_logging()
    settings = load_settings()
    record = RunRegistry(settings.data_root / "runs").load(run_id)
    if record is None:
        raise typer.BadParameter(f"run not found: {run_id}")
    payload = {
        "run_id": run_id,
        "config": record.get("config", {}),
        "metrics": record.get("metrics", {}),
    }
    typer.echo(json.dumps(payload, indent=2, default=str))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
