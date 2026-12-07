"""Console + rotating file logging."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup() -> None:
    Path("logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO))
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = RotatingFileHandler("logs/zorwyn.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(sh)
    root.addHandler(fh)
    # Mirror plain print() output (used by many cogs) into logs/zorwyn.log as well
    out_log = logging.getLogger("stdout")
    out_log.propagate = False
    out_log.setLevel(logging.INFO)
    out_log.addHandler(fh)

    class _Tee:
        def __init__(self, stream):
            self._s = stream
            self._buf = ""

        def write(self, text):
            n = self._s.write(text)
            self._buf += text
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                if line.strip():
                    out_log.info(line)
            return n

        def flush(self):
            self._s.flush()

        def __getattr__(self, name):
            return getattr(self._s, name)

    sys.stdout = _Tee(sys.stdout)
    logging.getLogger("discord").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
