from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable

import aiohttp
from aiohttp import WSMsgType

from .reconnect import ExponentialBackoff


EventHandler = Callable[[str, dict, int], Awaitable[None]]
StatusHandler = Callable[[str], Awaitable[None]]


class BinanceCombinedWSClient:
    """Combined-stream websocket client with reconnect and ping/pong handling."""

    def __init__(
        self,
        url: str,
        on_event: EventHandler,
        on_status: StatusHandler | None = None,
        backoff: ExponentialBackoff | None = None,
        receive_timeout_s: float = 70.0,
    ) -> None:
        self.url = url
        self.on_event = on_event
        self.on_status = on_status
        self.backoff = backoff or ExponentialBackoff()
        self.receive_timeout_s = receive_timeout_s

    async def _emit_status(self, message: str) -> None:
        if self.on_status is None:
            return
        await self.on_status(message)

    async def run(self, stop_event: asyncio.Event) -> None:
        timeout = aiohttp.ClientTimeout(total=None)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            while not stop_event.is_set():
                try:
                    await self._emit_status(f"connecting: {self.url}")
                    async with session.ws_connect(
                        self.url,
                        autoping=False,
                        receive_timeout=self.receive_timeout_s,
                        heartbeat=None,
                        max_msg_size=0,
                    ) as ws:
                        self.backoff.reset()
                        await self._emit_status("connected")

                        async for msg in ws:
                            if stop_event.is_set():
                                await ws.close()
                                break

                            if msg.type == WSMsgType.TEXT:
                                recv_ts_ms = int(time.time() * 1000)
                                try:
                                    payload = json.loads(msg.data)
                                except json.JSONDecodeError:
                                    continue

                                stream = payload.get("stream")
                                data = payload.get("data")
                                if isinstance(stream, str) and isinstance(data, dict):
                                    await self.on_event(stream, data, recv_ts_ms)

                            elif msg.type == WSMsgType.BINARY:
                                # Combined stream should be JSON text; ignore binary.
                                continue

                            elif msg.type == WSMsgType.PING:
                                # Explicitly echo payload in pong.
                                await ws.pong(msg.data)

                            elif msg.type == WSMsgType.PONG:
                                continue

                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                                await self._emit_status(f"socket_closed: {msg.type.name}")
                                break

                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._emit_status(f"socket_error: {exc}")

                if stop_event.is_set():
                    break

                delay = self.backoff.next_sleep()
                await self._emit_status(f"reconnect_in: {delay:.2f}s")
                await asyncio.sleep(delay)
