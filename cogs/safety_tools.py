"""Stability + security helpers.

* Global per-user command rate limit (stops command spam / API abuse; owners are exempt)
* Automatic database backups (every 12h, last 5 kept) + `backup` command
* `health` command for the developer: latency, memory, cog failures, DB sizes
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

import discord
from discord import ui
from discord.ext import commands, tasks

from utils.config import OWNER_IDS
from utils.errors import HandledCheckFailure

log = logging.getLogger("zorwyn.safety")

DB_DIR = Path("db")
BACKUP_DIR = Path("backups")
KEEP_BACKUPS = 5

# 6 commands per 8 seconds per user. Over that, commands are ignored until the window clears.
RATE_MAX = 6
RATE_WINDOW = 8.0


def dev_only(ctx: commands.Context) -> bool:
    if ctx.author.id not in OWNER_IDS:
        raise commands.NotOwner()
    return True


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=discord.Colour(0x000000)))
    return v


def _backup_sync() -> tuple[Path, int]:
    """Copy every .db with SQLite's online backup API (safe while the bot is writing)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = BACKUP_DIR / stamp
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    for src in DB_DIR.glob("*.db"):
        try:
            with sqlite3.connect(src) as s, sqlite3.connect(dest / src.name) as d:
                s.backup(d)
            count += 1
        except Exception:
            log.exception("backup failed for %s", src)
    folders = sorted(p for p in BACKUP_DIR.iterdir() if p.is_dir())
    for old in folders[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest, count


class SafetyTools(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._hits: dict[int, deque] = defaultdict(deque)
        self._warned: dict[int, float] = {}
        self.last_backup: str = "never"
        bot.add_check(self._rate_check)

    async def cog_load(self):
        self.backup_loop.start()

    async def cog_unload(self):
        self.backup_loop.cancel()
        self.bot.remove_check(self._rate_check)

    # ------------------------------------------------------------ rate limit
    async def _rate_check(self, ctx: commands.Context) -> bool:
        uid = ctx.author.id
        if uid in OWNER_IDS:
            return True
        now = time.monotonic()
        q = self._hits[uid]
        while q and now - q[0] > RATE_WINDOW:
            q.popleft()
        if len(q) >= RATE_MAX:
            if now - self._warned.get(uid, 0) > RATE_WINDOW:
                self._warned[uid] = now
                try:
                    await ctx.send(view=_view("\u23f3 Slow down a little, you're sending commands too fast."),
                                   delete_after=6)
                except discord.HTTPException:
                    pass
            raise HandledCheckFailure()
        q.append(now)
        if len(self._hits) > 5000:  # keep memory bounded
            for k in [k for k, v in self._hits.items() if not v]:
                self._hits.pop(k, None)
        return True

    # --------------------------------------------------------------- backups
    @tasks.loop(hours=12)
    async def backup_loop(self):
        dest, n = await asyncio.to_thread(_backup_sync)
        self.last_backup = datetime.now().strftime("%Y-%m-%d %H:%M")
        log.info("Auto backup: %d database(s) -> %s", n, dest)

    @backup_loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(120)  # let the bot settle after startup

    @commands.command(name="backup")
    @commands.check(dev_only)
    async def backup(self, ctx):
        """Back up every database right now."""
        async with ctx.typing():
            dest, n = await asyncio.to_thread(_backup_sync)
        self.last_backup = datetime.now().strftime("%Y-%m-%d %H:%M")
        await ctx.send(view=_view(f"\u2705 Backed up **{n}** database(s) to `{dest}` (last {KEEP_BACKUPS} kept)."))

    # ---------------------------------------------------------------- health
    @commands.command(name="health", aliases=["botstatus"])
    @commands.check(dev_only)
    async def health(self, ctx):
        """Bot health: latency, memory, failed cogs, database sizes."""
        try:
            import psutil
            mem = psutil.Process().memory_info().rss / 1024 / 1024
            cpu = psutil.Process().cpu_percent(interval=0.2)
            sysline = f"RAM `{mem:.0f} MB` \u2022 CPU `{cpu:.0f}%`"
        except Exception:
            sysline = "RAM/CPU unavailable"
        up = int(time.time() - self.bot.start_time)
        d, r = divmod(up, 86400)
        h, r = divmod(r, 3600)
        m = r // 60
        failed = getattr(self.bot, "failed_cogs", [])
        dbs = sorted(DB_DIR.glob("*.db"), key=lambda p: p.stat().st_size, reverse=True)[:6]
        db_lines = "\n".join(f"\u2022 `{p.name}` {p.stat().st_size / 1024:.0f} KB" for p in dbs) or "\u2022 none"
        text = (
            f"## Health\n"
            f"Latency `{round(self.bot.latency * 1000)} ms` \u2022 Uptime `{d}d {h}h {m}m`\n"
            f"{sysline}\n"
            f"Guilds `{len(self.bot.guilds)}` \u2022 Commands `{len(self.bot.commands)}` \u2022 Cogs `{len(self.bot.cogs)}`\n"
            f"Failed cogs: {', '.join(f'`{c}`' for c in failed) if failed else '`none`'}\n"
            f"Last backup: `{self.last_backup}`\n\n**Biggest databases**\n{db_lines}"
        )
        await ctx.send(view=_view(text))


async def setup(bot: commands.Bot):
    await bot.add_cog(SafetyTools(bot))
