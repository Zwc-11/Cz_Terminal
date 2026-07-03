from __future__ import annotations


def normalize_symbol(symbol: str) -> str:
    return symbol.strip().lower()


def build_streams(symbol: str, include_klines: bool = False) -> list[str]:
    s = normalize_symbol(symbol)
    streams = [
        f"{s}@aggTrade",
        f"{s}@depth@100ms",
        f"{s}@markPrice@1s",
    ]
    if include_klines:
        streams.extend([f"{s}@kline_1m", f"{s}@kline_5m"])
    return streams


def build_combined_url(base_url: str, streams: list[str]) -> str:
    stream_path = "/".join(streams)
    return f"{base_url}?streams={stream_path}"
