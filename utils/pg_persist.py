"""Persist the bot's local `db/` and `data/` folders in Postgres (Supabase).

Render (and similar hosts) have an ephemeral filesystem, so SQLite databases and JSON
settings are wiped on every deploy/restart. When ``DATABASE_URL`` is set, this module
mirrors those files into a Postgres table on shutdown/periodically and restores them on
startup, so no cog code has to change.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from pathlib import Path
from typing import Iterable

log = logging.getLogger("zorwyn.pg_persist")

DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip()
TABLE = "zorwyn_file_store"

try:
    import asyncpg  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    asyncpg = None  # type: ignore


def enabled() -> bool:
    return bool(DATABASE_URL) and asyncpg is not None


def _connect_kwargs() -> dict:
    kw = {}
    if "supabase" in DATABASE_URL.lower():
        kw["ssl"] = "require"
    return kw


async def _connect():
    if asyncpg is None:
        raise RuntimeError("asyncpg not installed")
    try:
        return await asyncpg.connect(DATABASE_URL, timeout=10, **_connect_kwargs())
    except Exception:
        # Retry without forcing SSL for non-Supabase / local Postgres.
        return await asyncpg.connect(DATABASE_URL, timeout=10)


async def _ensure_table(conn) -> None:
    await conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            path TEXT PRIMARY KEY,
            data BYTEA NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def _iter_files() -> Iterable[Path]:
    for folder in ("db", "data"):
        root = Path(folder)
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file():
                yield p


def _checkpoint_sqlite() -> None:
    for db in Path("db").glob("*.db"):
        try:
            conn = sqlite3.connect(str(db))
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()
        except Exception as err:
            log.debug("checkpoint failed for %s: %s", db, err)


async def restore() -> bool:
    """Download stored files into the local filesystem. Returns True on success."""
    if not enabled():
        return False
    try:
        conn = await _connect()
    except Exception as err:
        log.warning("pg_persist restore: cannot connect (%s)", err)
        return False
    try:
        await _ensure_table(conn)
        rows = await conn.fetch(f"SELECT path, data FROM {TABLE}")
        for row in rows:
            p = Path(row["path"])
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(bytes(row["data"]))
            except OSError as err:
                log.warning("pg_persist restore: cannot write %s (%s)", p, err)
        log.info("pg_persist: restored %d file(s) from database", len(rows))
        return True
    except Exception as err:
        log.warning("pg_persist restore failed: %s", err)
        return False
    finally:
        try:
            await conn.close()
        except Exception:
            pass


async def save() -> bool:
    """Upload local files to the database. Returns True on success."""
    if not enabled():
        return False
    _checkpoint_sqlite()
    files = list(_iter_files())
    try:
        conn = await _connect()
    except Exception as err:
        log.warning("pg_persist save: cannot connect (%s)", err)
        return False
    try:
        await _ensure_table(conn)
        current = set()
        for p in files:
            try:
                data = p.read_bytes()
            except OSError:
                continue
            key = str(p)
            current.add(key)
            await conn.execute(
                f"""
                INSERT INTO {TABLE} (path, data, updated_at)
                VALUES ($1, $2, now())
                ON CONFLICT (path) DO UPDATE
                SET data = EXCLUDED.data, updated_at = now()
                """,
                key,
                data,
            )
        # Remove stale entries for files that no longer exist locally.
        rows = await conn.fetch(f"SELECT path FROM {TABLE}")
        for row in rows:
            if row["path"] not in current:
                await conn.execute(f"DELETE FROM {TABLE} WHERE path = $1", row["path"])
        log.debug("pg_persist: saved %d file(s) to database", len(current))
        return True
    except Exception as err:
        log.warning("pg_persist save failed: %s", err)
        return False
    finally:
        try:
            await conn.close()
        except Exception:
            pass


def _file_signature() -> tuple:
    """Lightweight signature of the db/ and data/ trees for change detection."""
    sig = []
    for folder in ("db", "data"):
        root = Path(folder)
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file():
                try:
                    st = p.stat()
                    sig.append((str(p), st.st_size, int(st.st_mtime * 1000)))
                except OSError:
                    pass
    return tuple(sig)


async def autosave_loop(interval_seconds: int = 300) -> None:
    """Save files to Postgres shortly after they change, plus a periodic full save."""
    if not enabled():
        return
    # Initial delay to let startup finish.
    await asyncio.sleep(60)
    last_sig = _file_signature()
    last_full = asyncio.get_event_loop().time()
    while True:
        try:
            await asyncio.sleep(30)
            sig = _file_signature()
            now = asyncio.get_event_loop().time()
            changed = sig != last_sig
            full_due = (now - last_full) >= interval_seconds
            if changed or full_due:
                ok = await save()
                if ok:
                    last_sig = _file_signature()
                    last_full = now
        except Exception as err:
            log.debug("pg_persist autosave error: %s", err)
            await asyncio.sleep(5)
