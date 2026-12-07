"""Tiny bounded TTL cache for hot event handlers (on_message etc.)."""
from __future__ import annotations

import time
from typing import Any

_MISS = object()


class TTLCache:
    def __init__(self, ttl: float = 60.0, max_size: int = 5000):
        self.ttl = ttl
        self.max_size = max_size
        self._data: dict[Any, tuple[float, Any]] = {}

    def get(self, key, default=_MISS):
        item = self._data.get(key)
        if item is not None and time.monotonic() - item[0] < self.ttl:
            return item[1]
        if item is not None:
            self._data.pop(key, None)
        return default

    def set(self, key, value):
        if len(self._data) >= self.max_size:
            now = time.monotonic()
            for k in [k for k, (t, _) in self._data.items() if now - t >= self.ttl]:
                self._data.pop(k, None)
            if len(self._data) >= self.max_size:  # still full: drop oldest quarter
                for k in sorted(self._data, key=lambda k: self._data[k][0])[: self.max_size // 4]:
                    self._data.pop(k, None)
        self._data[key] = (time.monotonic(), value)
        return value

    def pop(self, key):
        self._data.pop(key, None)

    def clear(self):
        self._data.clear()

    @staticmethod
    def missed(value) -> bool:
        return value is _MISS
