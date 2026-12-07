"""Global SQLite tuning for every aiosqlite connection in the bot.

Applies WAL, a busy timeout and sane pragmas right after each connection opens, so the
200+ short-lived connections across cogs stop throwing "database is locked".
Defensive: if aiosqlite internals change, this silently does nothing.
"""
from __future__ import annotations

import logging

log = logging.getLogger("zorwyn.db")
_PATCHED = False


def apply() -> None:
    global _PATCHED
    if _PATCHED:
        return
    try:
        import aiosqlite
        from aiosqlite.core import Connection
    except Exception as err:  # pragma: no cover
        log.warning("db tuning skipped: %s", err)
        return
    orig = getattr(Connection, "_connect", None)
    if orig is None:
        log.warning("db tuning skipped: Connection._connect not found")
        return

    async def _connect(self, *a, **kw):
        conn = await orig(self, *a, **kw)
        try:
            await conn.execute("PRAGMA busy_timeout=8000")
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA synchronous=NORMAL")
            await conn.execute("PRAGMA foreign_keys=ON")
        except Exception as err:
            log.debug("pragma failed: %s", err)
        return conn

    Connection._connect = _connect
    _PATCHED = True
    log.info("SQLite tuning active (WAL, busy_timeout=8s)")
