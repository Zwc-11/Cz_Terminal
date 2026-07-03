from __future__ import annotations


class EventClock:
    """Converts irregular event timestamps into exact 1-second ticks."""

    def __init__(self) -> None:
        self._last_second: int | None = None

    def advance(self, ts_ms: int) -> list[int]:
        sec = ts_ms // 1000
        if self._last_second is None:
            self._last_second = sec
            return []

        if sec <= self._last_second:
            return []

        ticks: list[int] = []
        for s in range(self._last_second + 1, sec + 1):
            ticks.append(s * 1000)

        self._last_second = sec
        return ticks
