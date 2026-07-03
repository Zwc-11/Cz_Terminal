from __future__ import annotations

from types import ModuleType
from typing import Any


def inject(namespace: dict[str, Any], *modules: ModuleType) -> None:
    for module in modules:
        for key, value in module.__dict__.items():
            if key.startswith("__"):
                continue
            namespace.setdefault(key, value)
