from __future__ import annotations

import json
from pathlib import Path


class JsonlJournal:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)

        self._files = {
            "events": (self.run_dir / "events.jsonl").open("a", encoding="utf-8"),
            "decisions": (self.run_dir / "decisions.jsonl").open("a", encoding="utf-8"),
            "trades": (self.run_dir / "trades.jsonl").open("a", encoding="utf-8"),
            "model_updates": (self.run_dir / "model_updates.jsonl").open("a", encoding="utf-8"),
            "reflections": (self.run_dir / "reflections.jsonl").open("a", encoding="utf-8"),
        }

    def close(self) -> None:
        for f in self._files.values():
            f.close()

    def _write(self, channel: str, payload: dict) -> None:
        line = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        f = self._files[channel]
        f.write(line + "\n")
        f.flush()

    def log_event(self, payload: dict) -> None:
        self._write("events", payload)

    def log_decision(self, payload: dict) -> None:
        self._write("decisions", payload)

    def log_trade(self, payload: dict) -> None:
        self._write("trades", payload)

    def log_model_update(self, payload: dict) -> None:
        self._write("model_updates", payload)

    def log_reflection(self, payload: dict) -> None:
        self._write("reflections", payload)
