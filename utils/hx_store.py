"""Tiny async key/value store (aiosqlite) used by the Zorwyn-parity cogs:
lastfm, feedback, staff, autopost, roleplay, liveleaderboard. Values are JSON."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
from typing import Any

import aiosqlite

DB_PATH = Path("db") / "hx_store.db"


@asynccontextmanager
async def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS kv(ns TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL, PRIMARY KEY(ns, k))")
        yield db


async def get(ns: str, key: str, default: Any = None) -> Any:
    async with _connect() as db:
        cur = await db.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, str(key)))
        row = await cur.fetchone()
    return json.loads(row[0]) if row else default


async def put(ns: str, key: str, value: Any) -> None:
    async with _connect() as db:
        await db.execute("INSERT OR REPLACE INTO kv(ns,k,v) VALUES(?,?,?)", (ns, str(key), json.dumps(value)))
        await db.commit()


async def delete(ns: str, key: str) -> None:
    async with _connect() as db:
        await db.execute("DELETE FROM kv WHERE ns=? AND k=?", (ns, str(key)))
        await db.commit()


async def items(ns: str, prefix: str = "") -> list[tuple[str, Any]]:
    async with _connect() as db:
        cur = await db.execute("SELECT k, v FROM kv WHERE ns=? AND k LIKE ?", (ns, prefix + "%"))
        rows = await cur.fetchall()
    return [(k, json.loads(v)) for k, v in rows]
