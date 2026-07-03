from __future__ import annotations

import base64
from datetime import datetime
from html import escape
from typing import Any

from bmxbt.terminal_router import _build_history
from bmxbt.trading_memory.models import JournalEntry, TradeLifecycle, TradeSnapshotData


def _market_symbol(symbol: str) -> str:
    raw = str(symbol or "").strip().upper()
    if not raw:
        return "BTCUSDT"
    if raw.endswith("-USDT-SWAP"):
        return raw.replace("-USDT-SWAP", "USDT")
    if raw.endswith("USDT"):
        return raw.replace("-", "")
    return raw.replace("-", "")


def _format_price(value: float | None) -> str:
    if value is None:
        return "--"
    abs_value = abs(value)
    decimals = 4 if abs_value < 10 else 2
    return f"{value:,.{decimals}f}"


def _format_pct(base: float | None, target: float | None) -> str:
    if not base or not target:
        return "--"
    return f"{((target - base) / base) * 100:+.2f}%"


def _format_trade_pct(base: float | None, target: float | None, side: str) -> str:
    if not base or not target:
        return "--"
    raw_pct = ((target - base) / base) * 100
    if side == "short":
        raw_pct *= -1
    return f"{raw_pct:+.2f}%"


def _nearest_index(bars: list[dict[str, Any]], dt: datetime | None) -> int:
    if not bars or dt is None:
        return 0
    target_ms = int(dt.timestamp() * 1000)
    return min(range(len(bars)), key=lambda idx: abs(int(bars[idx]["ts"]) - target_ms))


def _line_path(values: list[float], x_for_index, y_for_price) -> str:
    if not values:
        return ""
    commands: list[str] = []
    for idx, value in enumerate(values):
        x = x_for_index(idx)
        y = y_for_price(value)
        commands.append(f"{'M' if idx == 0 else 'L'} {x:.2f} {y:.2f}")
    return " ".join(commands)


def generate_trade_snapshot(
    *,
    trade: TradeLifecycle,
    journal: JournalEntry | None,
    timeframe: str,
    limit: int,
) -> TradeSnapshotData:
    source_symbol = _market_symbol(trade.symbol)
    history = _build_history(source_symbol, timeframe, limit)
    bars = history.get("bars", [])
    if not bars:
        raise ValueError("No market bars available for snapshot generation.")

    indicators = history.get("indicators", {})
    ema20 = [float(value) for value in indicators.get("ema20", [])][-len(bars) :]
    ema50 = [float(value) for value in indicators.get("ema50", [])][-len(bars) :]

    width = 1440
    height = 980
    margin_left = 72
    margin_right = 84
    margin_top = 292
    margin_bottom = 126
    chart_height = 470
    plot_left = margin_left
    plot_top = margin_top
    plot_right = width - margin_right
    plot_bottom = plot_top + chart_height
    plot_width = plot_right - plot_left
    body_width = max(4, min(10, plot_width / max(len(bars) * 2.1, 1)))

    entry_price = trade.entry_price
    exit_price = trade.exit_price
    stop_price = journal.stop_price if journal else None
    target_price = journal.target_price if journal else None

    reference_prices = [bar["high"] for bar in bars] + [bar["low"] for bar in bars]
    for level in (entry_price, exit_price, stop_price, target_price):
        if level is not None:
            reference_prices.append(level)

    low_price = min(reference_prices)
    high_price = max(reference_prices)
    price_span = max(high_price - low_price, max(high_price * 0.01, 1e-6))
    padded_low = low_price - price_span * 0.08
    padded_high = high_price + price_span * 0.08

    def x_for_index(idx: int) -> float:
        if len(bars) == 1:
            return plot_left + plot_width / 2
        return plot_left + (idx / (len(bars) - 1)) * plot_width

    def y_for_price(price: float) -> float:
        normalized = (price - padded_low) / max(padded_high - padded_low, 1e-9)
        return plot_bottom - normalized * chart_height

    open_idx = _nearest_index(bars, trade.opened_at)
    close_idx = _nearest_index(bars, trade.closed_at) if trade.closed_at else len(bars) - 1
    zone_left = max(plot_left, x_for_index(min(open_idx, close_idx)) - body_width * 1.5)
    zone_right = min(plot_right, x_for_index(max(open_idx, close_idx)) + body_width * 1.5)
    if zone_right <= zone_left:
        zone_right = min(plot_right, zone_left + max(body_width * 8, 80))
    zone_center = (zone_left + zone_right) / 2

    risk_rect = ""
    reward_rect = ""
    if entry_price is not None and stop_price is not None:
        risk_top = min(y_for_price(entry_price), y_for_price(stop_price))
        risk_bottom = max(y_for_price(entry_price), y_for_price(stop_price))
        risk_rect = (
            f'<rect x="{zone_left:.2f}" y="{risk_top:.2f}" width="{zone_right - zone_left:.2f}" '
            f'height="{max(risk_bottom - risk_top, 2):.2f}" rx="8" fill="rgba(239,68,68,0.22)" '
            f'stroke="rgba(248,113,113,0.46)" />'
        )
    if entry_price is not None and target_price is not None:
        reward_top = min(y_for_price(entry_price), y_for_price(target_price))
        reward_bottom = max(y_for_price(entry_price), y_for_price(target_price))
        reward_rect = (
            f'<rect x="{zone_left:.2f}" y="{reward_top:.2f}" width="{zone_right - zone_left:.2f}" '
            f'height="{max(reward_bottom - reward_top, 2):.2f}" rx="8" fill="rgba(34,197,94,0.20)" '
            f'stroke="rgba(74,222,128,0.40)" />'
        )

    min_label_y = plot_top + 12
    max_label_y = plot_bottom - 42
    min_label_gap = 42

    label_specs: list[dict[str, float | str]] = []
    for label_key, price in (
        ("stop", stop_price),
        ("entry", entry_price),
        ("exit", exit_price),
        ("target", target_price),
    ):
        if price is None:
            continue
        desired_y = max(min_label_y, min(y_for_price(price) - 18, max_label_y))
        label_specs.append({"key": label_key, "box_y": desired_y})

    label_specs.sort(key=lambda item: float(item["box_y"]))
    last_y: float | None = None
    for item in label_specs:
        box_y = float(item["box_y"])
        if last_y is not None:
            box_y = max(box_y, last_y + min_label_gap)
        item["box_y"] = box_y
        last_y = box_y

    if label_specs and float(label_specs[-1]["box_y"]) > max_label_y:
        shift = float(label_specs[-1]["box_y"]) - max_label_y
        for item in label_specs:
            item["box_y"] = float(item["box_y"]) - shift
        label_specs[0]["box_y"] = max(min_label_y, float(label_specs[0]["box_y"]))
        for idx in range(1, len(label_specs)):
            label_specs[idx]["box_y"] = max(
                float(label_specs[idx]["box_y"]),
                float(label_specs[idx - 1]["box_y"]) + min_label_gap,
            )

    label_box_y = {str(item["key"]): float(item["box_y"]) for item in label_specs}

    def level_line(
        level_key: str,
        price: float | None,
        color: str,
        label: str,
        *,
        pct_from_entry: bool = True,
    ) -> str:
        if price is None:
            return ""
        y = y_for_price(price)
        pct_label = _format_trade_pct(entry_price, price, trade.side) if pct_from_entry else "--"
        text = f"{label}: {_format_price(price)}"
        if pct_from_entry and entry_price is not None and price != entry_price:
            text += f" ({pct_label})"
        box_width = max(220, len(text) * 7.1)
        box_x = max(plot_left + 18, min(zone_center - (box_width / 2), plot_right - box_width - 18))
        box_y = label_box_y.get(level_key, max(min_label_y, min(y - 18, max_label_y)))
        return (
            f'<line x1="{plot_left}" y1="{y:.2f}" x2="{plot_right}" y2="{y:.2f}" '
            f'stroke="{color}" stroke-width="2" stroke-dasharray="8 6" />'
            f'<rect x="{box_x:.2f}" y="{box_y:.2f}" width="{box_width:.2f}" '
            f'height="32" rx="9" fill="{color}" fill-opacity="0.92" />'
            f'<text x="{box_x + 14:.2f}" y="{box_y + 21:.2f}" fill="#f8fafc" font-size="16" font-weight="700">{escape(text)}</text>'
        )

    rr_text = "--"
    if entry_price is not None and stop_price is not None and target_price is not None:
        risk = abs(entry_price - stop_price)
        reward = abs(target_price - entry_price)
        if risk > 1e-9:
            rr_text = f"{reward / risk:.2f}"

    candle_parts: list[str] = []
    volume_parts: list[str] = []
    max_volume = max(float(bar["volume"]) for bar in bars) or 1.0
    volume_top = plot_bottom + 28
    volume_bottom = height - margin_bottom
    volume_height = volume_bottom - volume_top
    for idx, bar in enumerate(bars):
        x = x_for_index(idx)
        open_y = y_for_price(float(bar["open"]))
        high_y = y_for_price(float(bar["high"]))
        low_y = y_for_price(float(bar["low"]))
        close_y = y_for_price(float(bar["close"]))
        up = float(bar["close"]) >= float(bar["open"])
        wick = "#22c55e" if up else "#ef4444"
        body = "#16a34a" if up else "#dc2626"
        candle_parts.append(
            f'<line x1="{x:.2f}" y1="{high_y:.2f}" x2="{x:.2f}" y2="{low_y:.2f}" stroke="{wick}" stroke-width="2" />'
        )
        candle_parts.append(
            f'<rect x="{x - body_width / 2:.2f}" y="{min(open_y, close_y):.2f}" width="{body_width:.2f}" '
            f'height="{max(abs(close_y - open_y), 2):.2f}" rx="2" fill="{body}" />'
        )
        volume_bar_height = (float(bar["volume"]) / max_volume) * volume_height
        volume_parts.append(
            f'<rect x="{x - body_width / 2:.2f}" y="{volume_bottom - volume_bar_height:.2f}" width="{body_width:.2f}" '
            f'height="{max(volume_bar_height, 2):.2f}" rx="2" fill="{wick}" fill-opacity="0.38" />'
        )

    time_markers = []
    for idx, label in [(open_idx, "Entry time"), (close_idx, "Exit time" if trade.closed_at else "Latest")]:
        x = x_for_index(idx)
        time_markers.append(
            f'<line x1="{x:.2f}" y1="{plot_top}" x2="{x:.2f}" y2="{plot_bottom}" stroke="rgba(148,163,184,0.34)" stroke-width="1.5" stroke-dasharray="4 6" />'
        )
        time_markers.append(
            f'<text x="{min(plot_right - 90, max(plot_left + 4, x - 24)):.2f}" y="{plot_bottom - 10:.2f}" fill="#cbd5e1" font-size="12">{label}</text>'
        )

    price_grid = []
    for step in range(6):
        price = padded_low + ((padded_high - padded_low) * step / 5)
        y = y_for_price(price)
        price_grid.append(
            f'<line x1="{plot_left}" y1="{y:.2f}" x2="{plot_right}" y2="{y:.2f}" stroke="rgba(148,163,184,0.08)" stroke-width="1" />'
        )
        price_grid.append(
            f'<text x="{plot_right + 12}" y="{y + 4:.2f}" fill="#94a3b8" font-size="12">{_format_price(price)}</text>'
        )

    ema20_path = _line_path(ema20, x_for_index, y_for_price)
    ema50_path = _line_path(ema50, x_for_index, y_for_price)

    summary_setup = journal.setup_tag if journal and journal.setup_tag else "Unlabeled setup"
    summary_notes = journal.notes if journal and journal.notes else "No extra execution note captured."
    instrument_label = escape(trade.symbol)
    header_time = trade.closed_at or trade.opened_at
    header_label = header_time.strftime("%Y-%m-%d %H:%M UTC")
    exit_label = _format_price(exit_price) if exit_price is not None else "--"
    stop_label = _format_price(stop_price) if stop_price is not None else "Not set"
    target_label = _format_price(target_price) if target_price is not None else "Not set"
    side_label = "SHORT" if trade.side == "short" else "LONG"
    side_fill = "#fb7185" if trade.side == "short" else "#14b8a6"
    result_pct = _format_trade_pct(entry_price, exit_price, trade.side)
    result_color = "#86efac" if (trade.realized_pnl or 0.0) >= 0 else "#fda4af"

    def stat_chip(x: float, y: float, label: str, value: str, *, accent: str | None = None) -> str:
        chip_fill = "rgba(13,20,31,0.92)" if accent is None else accent
        chip_stroke = "rgba(148,163,184,0.16)" if accent is None else accent
        return (
            f'<rect x="{x:.2f}" y="{y:.2f}" width="178" height="54" rx="14" fill="{chip_fill}" stroke="{chip_stroke}" />'
            f'<text x="{x + 14:.2f}" y="{y + 18:.2f}" fill="#94a3b8" font-size="12" font-weight="700">{escape(label)}</text>'
            f'<text x="{x + 14:.2f}" y="{y + 39:.2f}" fill="#f8fafc" font-size="19" font-weight="800">{escape(value)}</text>'
        )

    svg = f"""
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="bgGrad" x1="0" x2="0" y1="0" y2="1">
      <stop offset="0%" stop-color="#101826" />
      <stop offset="100%" stop-color="#070d15" />
    </linearGradient>
    <linearGradient id="sideGrad" x1="0" x2="1" y1="0" y2="1">
      <stop offset="0%" stop-color="rgba(29,78,216,0.18)" />
      <stop offset="100%" stop-color="rgba(8,13,22,0.92)" />
    </linearGradient>
  </defs>
  <rect width="{width}" height="{height}" fill="url(#bgGrad)" />
  <rect x="24" y="20" width="{width - 48}" height="{height - 40}" rx="24" fill="rgba(8,13,22,0.92)" stroke="rgba(148,163,184,0.16)" />
  <rect x="{plot_left - 24}" y="{plot_top - 26}" width="{plot_width + 48}" height="{chart_height + volume_height + 74}" rx="22" fill="rgba(11,17,28,0.82)" stroke="rgba(148,163,184,0.10)" />

  <text x="72" y="72" fill="#7dd3fc" font-size="15" font-weight="700" letter-spacing="1.4">AUTO TRADE SNAPSHOT</text>
  <text x="72" y="110" fill="#f8fafc" font-size="34" font-weight="800">{instrument_label} · {escape(timeframe)}</text>
  <text x="72" y="138" fill="#94a3b8" font-size="16">{escape(header_label)} · {escape(summary_setup)}</text>
  <rect x="72" y="152" width="118" height="34" rx="17" fill="{side_fill}" fill-opacity="0.18" stroke="{side_fill}" />
  <text x="104" y="174" fill="#f8fafc" font-size="15" font-weight="800">{side_label}</text>
  <text x="214" y="174" fill="#94a3b8" font-size="14">Status: {escape(trade.status.upper())} · Result {escape(result_pct)}</text>

  {stat_chip(72, 204, "ENTRY", _format_price(entry_price), accent="rgba(20,184,166,0.12)")}
  {stat_chip(266, 204, "EXIT", exit_label, accent="rgba(59,130,246,0.12)")}
  {stat_chip(460, 204, "STOP", stop_label, accent="rgba(239,68,68,0.12)")}
  {stat_chip(654, 204, "TARGET", target_label, accent="rgba(16,185,129,0.12)")}
  {stat_chip(848, 204, "R:R", rr_text)}
  {stat_chip(1042, 204, "REALIZED PNL", _format_price(trade.realized_pnl), accent="rgba(17,24,39,0.92)")}

  {''.join(price_grid)}
  {reward_rect}
  {risk_rect}
  {''.join(time_markers)}
  {''.join(candle_parts)}
  {f'<path d="{ema20_path}" fill="none" stroke="#60a5fa" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />' if ema20_path else ''}
  {f'<path d="{ema50_path}" fill="none" stroke="#eab308" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />' if ema50_path else ''}
  {''.join(volume_parts)}
  <line x1="{plot_left}" y1="{plot_bottom}" x2="{plot_right}" y2="{plot_bottom}" stroke="rgba(148,163,184,0.16)" />
  <line x1="{plot_left}" y1="{volume_top - 8}" x2="{plot_right}" y2="{volume_top - 8}" stroke="rgba(148,163,184,0.10)" />

  {level_line("stop", stop_price, "#ef4444", "Stop")}
  {level_line("entry", entry_price, "#14b8a6", "Entry", pct_from_entry=False)}
  {level_line("exit", exit_price, "#3b82f6", "Exit")}
  {level_line("target", target_price, "#10b981", "Target")}

  <text x="72" y="{height - 64}" fill="#94a3b8" font-size="14" font-weight="700">TRADE NOTE</text>
  <text x="72" y="{height - 38}" fill="#e2e8f0" font-size="14">{escape(summary_notes[:150])}</text>
  <text x="{width - 470}" y="{height - 38}" fill="#64748b" font-size="13">Source: {escape(str(history.get('source', 'market-history')))} · Generated automatically from saved trade levels.</text>
</svg>
""".strip()

    image_uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    label = f"Auto snapshot {timeframe}"
    note = f"Annotated {trade.side} trade snapshot with entry, stop, target, and exit for {trade.trade_id}."
    return TradeSnapshotData(
        trade_id=trade.trade_id,
        timeframe=timeframe,
        source_symbol=source_symbol,
        image_uri=image_uri,
        label=label,
        note=note,
    )
