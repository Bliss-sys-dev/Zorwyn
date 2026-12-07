"""Safe JSON file helpers shared by cogs that keep their settings in data/*.json.

* Writes are atomic (temp file + os.replace), so a crash or full disk can never leave a
  half-written file behind.
* The previous good copy is kept as ``<name>.bak``; if the main file is ever unreadable the
  backup is used instead of silently starting from an empty dict (which would erase data on
  the next save).
* ``CachedJSON`` keeps the parsed data in memory and only re-reads the file when it changed
  on disk, so hot paths (prefix lookup on every message) don't touch the disk.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from typing import Any, Callable

log = logging.getLogger("zorwyn.jsonstore")


def atomic_write_json(path: str, data: Any, *, indent: int | None = 2) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=indent, ensure_ascii=False)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)


def read_json(path: str, default_factory: Callable[[], Any] = dict) -> Any:
    """Read JSON; fall back to the .bak copy, then to default_factory()."""
    for candidate in (path, path + ".bak"):
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as err:
            log.error("Could not read %s (%s)", candidate, err)
            if candidate == path and os.path.exists(path):
                # keep the broken file for inspection instead of overwriting it silently
                try:
                    shutil.copyfile(path, path + ".corrupt")
                except OSError:
                    pass
    return default_factory()


class CachedJSON:
    """In-memory view of a JSON file that reloads only when the file's mtime changes."""

    def __init__(self, path: str, default_factory: Callable[[], Any] = dict):
        self.path = path
        self._factory = default_factory
        self._data: Any = None
        self._mtime: float | None = None
        self._lock = threading.Lock()

    def _stamp(self) -> float | None:
        try:
            return os.stat(self.path).st_mtime_ns
        except OSError:
            return None

    def get(self) -> Any:
        """Return the live parsed object. Treat it as read-only; use save() to change it."""
        with self._lock:
            stamp = self._stamp()
            if self._data is None or stamp != self._mtime:
                self._data = read_json(self.path, self._factory)
                self._mtime = stamp
            return self._data

    def save(self, data: Any = None) -> None:
        with self._lock:
            if data is not None:
                self._data = data
            atomic_write_json(self.path, self._data)
            self._mtime = self._stamp()
