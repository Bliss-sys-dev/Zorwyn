"""
Activity stats - server stats and user stats.

  serverstats [days]            messages, active members, voice time, joins/leaves,
                                top members / channels / voice, daily chart
  userstats [member] [days]     messages, rank, active days, top channels, voice time, daily chart

Messages and voice time are counted from the moment this cog is loaded (per UTC day).
Only counts are stored (never message content).
"""
from __future__ import annotations

import asyncio
import io
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import app_commands, ui
from discord.ext import commands, tasks

from utils import emojis as E
from utils.stats_chart import render_bar_chart

DB_PATH = Path("db") / "activity.db"
ACCENT = discord.Colour(0x000000)
NO_PINGS = discord.AllowedMentions.none()
MAX_DAYS = 90


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _since(days: int) -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()


def _dur(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    return f"{h:,}h {m}m" if h else f"{m}m"


def _msg(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


class Activity(commands.Cog):
    """Server and user activity statistics."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self._msgs: Counter = Counter()           # (guild, user, channel, day) -> count
        self._voice_start: dict[tuple[int, int], float] = {}
        self._voice_add: Counter = Counter()      # (guild, user, day) -> seconds
        self._events: Counter = Counter()         # (guild, day, "joins"/"leaves") -> n

    # ---------------------------------------------------------------- lifecycle
    async def cog_load(self):
        DB_PATH.parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS msgs (
                guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
                day TEXT NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id, channel_id, day)
            );
            CREATE INDEX IF NOT EXISTS idx_msgs_day ON msgs (guild_id, day);
            CREATE TABLE IF NOT EXISTS voice (
                guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, seconds INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id, day)
            );
            CREATE TABLE IF NOT EXISTS member_events (
                guild_id INTEGER NOT NULL, day TEXT NOT NULL, joins INTEGER NOT NULL DEFAULT 0,
                leaves INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, day)
            );
        """)
        await self.db.commit()
        self._flusher.start()
        if self.bot.is_ready():
            self._start_existing_voice()

    async def cog_unload(self):
        self._flusher.cancel()
        self._close_voice_sessions()
        await self._flush()
        if self.db:
            await self.db.close()

    def _start_existing_voice(self):
        now = time.time()
        for guild in self.bot.guilds:
            for vc in guild.voice_channels:
                for m in vc.members:
                    if not m.bot:
                        self._voice_start.setdefault((guild.id, m.id), now)

    def _close_voice_sessions(self, only: Optional[tuple[int, int]] = None):
        now = time.time()
        for key in ([only] if only else list(self._voice_start)):
            start = self._voice_start.pop(key, None)
            if start:
                self._voice_add[(key[0], key[1], _today())] += int(now - start)

    # ---------------------------------------------------------------- collecting
    @commands.Cog.listener()
    async def on_ready(self):
        self._start_existing_voice()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild and not message.author.bot:
            self._msgs[(message.guild.id, message.author.id, message.channel.id, _today())] += 1

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        key = (member.guild.id, member.id)
        if after.channel and key not in self._voice_start:
            self._voice_start[key] = time.time()
        elif not after.channel and key in self._voice_start:
            self._close_voice_sessions(key)
            # a session can span midnight: keep it simple and credit it to the day it ended

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        self._events[(member.guild.id, _today(), "joins")] += 1

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        self._events[(member.guild.id, _today(), "leaves")] += 1

    @tasks.loop(seconds=30)
    async def _flusher(self):
        # credit running voice sessions regularly so nothing is lost on a crash
        now = time.time()
        for key, start in list(self._voice_start.items()):
            self._voice_add[(key[0], key[1], _today())] += int(now - start)
            self._voice_start[key] = now
        await self._flush()

    async def _flush(self):
        if not self.db:
            return
        msgs, voice, events = self._msgs, self._voice_add, self._events
        self._msgs, self._voice_add, self._events = Counter(), Counter(), Counter()
        if msgs:
            await self.db.executemany(
                "INSERT INTO msgs (guild_id,user_id,channel_id,day,count) VALUES (?,?,?,?,?) "
                "ON CONFLICT(guild_id,user_id,channel_id,day) DO UPDATE SET count=count+excluded.count",
                [(*k, v) for k, v in msgs.items()])
        if voice:
            await self.db.executemany(
                "INSERT INTO voice (guild_id,user_id,day,seconds) VALUES (?,?,?,?) "
                "ON CONFLICT(guild_id,user_id,day) DO UPDATE SET seconds=seconds+excluded.seconds",
                [(*k, v) for k, v in voice.items()])
        for (g, day, kind), v in events.items():
            col = "joins" if kind == "joins" else "leaves"
            await self.db.execute(
                f"INSERT INTO member_events (guild_id,day,{col}) VALUES (?,?,?) "
                f"ON CONFLICT(guild_id,day) DO UPDATE SET {col}={col}+excluded.{col}", (g, day, v))
        await self.db.commit()

    @_flusher.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------------- helpers
    async def _one(self, sql: str, args: tuple):
        cur = await self.db.execute(sql, args)
        return await cur.fetchone()

    async def _all(self, sql: str, args: tuple):
        cur = await self.db.execute(sql, args)
        return await cur.fetchall()

    async def _daily(self, where: str, args: tuple, days: int) -> tuple[list[str], list[int]]:
        rows = await self._all(f"SELECT day, SUM(count) c FROM msgs WHERE {where} GROUP BY day", args)
        by_day = {r["day"]: r["c"] for r in rows}
        today = datetime.now(timezone.utc).date()
        labels, values = [], []
        for i in range(days - 1, -1, -1):
            d = today - timedelta(days=i)
            labels.append(d.strftime("%d %b"))
            values.append(int(by_day.get(d.isoformat(), 0)))
        return labels, values

    async def _chart(self, labels: list[str], values: list[int], title: str) -> discord.File:
        data = await asyncio.to_thread(render_bar_chart, labels, values, title)
        return discord.File(io.BytesIO(data), filename="activity.png")

    def _name(self, guild: discord.Guild, uid: int) -> str:
        m = guild.get_member(uid)
        return discord.utils.escape_markdown(m.display_name) if m else f"<@{uid}>"

    # ---------------------------------------------------------------- server stats
    @commands.hybrid_group(name="serverstats", aliases=["sstats", "guildstats"], fallback="activity",
                           invoke_without_command=True,
                           description="Activity statistics for this server")
    @app_commands.describe(days=f"How many days to look back (1-{MAX_DAYS}, default 7)")
    @commands.guild_only()
    async def serverstats(self, ctx: commands.Context, days: commands.Range[int, 1, MAX_DAYS] = 7):
        await ctx.defer()
        await self._flush()
        g, since = ctx.guild, _since(days)
        base = (g.id, since)

        tot = await self._one("SELECT COALESCE(SUM(count),0) m, COUNT(DISTINCT user_id) u FROM msgs "
                              "WHERE guild_id=? AND day>=?", base)
        vtot = await self._one("SELECT COALESCE(SUM(seconds),0) s, COUNT(DISTINCT user_id) u FROM voice "
                               "WHERE guild_id=? AND day>=?", base)
        ev = await self._one("SELECT COALESCE(SUM(joins),0) j, COALESCE(SUM(leaves),0) l FROM member_events "
                             "WHERE guild_id=? AND day>=?", base)
        top_users = await self._all("SELECT user_id, SUM(count) c FROM msgs WHERE guild_id=? AND day>=? "
                                    "GROUP BY user_id ORDER BY c DESC LIMIT 5", base)
        top_chans = await self._all("SELECT channel_id, SUM(count) c FROM msgs WHERE guild_id=? AND day>=? "
                                    "GROUP BY channel_id ORDER BY c DESC LIMIT 5", base)
        top_voice = await self._all("SELECT user_id, SUM(seconds) s FROM voice WHERE guild_id=? AND day>=? "
                                    "GROUP BY user_id ORDER BY s DESC LIMIT 5", base)
        labels, values = await self._daily("guild_id=? AND day>=?", base, days)

        medals = ["\U0001F947", "\U0001F948", "\U0001F949", "4.", "5."]
        users = "\n".join(f"{medals[i]} {self._name(g, r['user_id'])} \u2014 **{r['c']:,}**" for i, r in enumerate(top_users)) or "No data yet"
        chans = "\n".join(f"{E.GREY_ARROW} <#{r['channel_id']}> \u2014 **{r['c']:,}**" for r in top_chans) or "No data yet"
        voices = "\n".join(f"{medals[i]} {self._name(g, r['user_id'])} \u2014 **{_dur(r['s'])}**" for i, r in enumerate(top_voice)) or "No data yet"
        net = ev["j"] - ev["l"]

        file = await self._chart(labels, values, f"Messages per day \u2022 last {days} day{'s' if days != 1 else ''}")
        c = ui.Container(accent_color=ACCENT)
        head = ui.TextDisplay(f"## {discord.utils.escape_markdown(g.name)} \u2014 Server Stats\n-# Last {days} day{'s' if days != 1 else ''} (UTC)")
        c.add_item(ui.Section(head, accessory=ui.Thumbnail(g.icon.url)) if g.icon else head)
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.TextDisplay(
            f"{E.STATS} **Messages:** {tot['m']:,}  \u2022  **Active chatters:** {tot['u']:,}\n"
            f"{E.GREY_ARROW} **Avg/day:** {tot['m'] // days:,}  \u2022  **Voice time:** {_dur(vtot['s'])} ({vtot['u']:,} users)\n"
            f"{E.GREY_ARROW} **Members:** {g.member_count:,}  \u2022  **Joined:** {ev['j']:,}  \u2022  **Left:** {ev['l']:,}  ({net:+,})"
        ))
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.TextDisplay(f"**Top Chatters**\n{users}"))
        c.add_item(ui.TextDisplay(f"**Top Channels**\n{chans}"))
        c.add_item(ui.TextDisplay(f"**Top Voice**\n{voices}"))
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(media="attachment://activity.png")))
        c.add_item(ui.TextDisplay("-# Counts start from when stats tracking was enabled. Only counts are stored, never message content."))
        v = ui.LayoutView(timeout=None)
        v.add_item(c)
        await ctx.send(view=v, file=file, allowed_mentions=NO_PINGS)

    # ---------------------------------------------------------------- user stats
    @commands.hybrid_command(name="userstats", aliases=["ustats", "memberstats"],
                             description="Activity statistics for a member")
    @app_commands.describe(member="Member to look up (default: you)",
                           days=f"How many days to look back (1-{MAX_DAYS}, default 30)")
    @commands.guild_only()
    async def userstats(self, ctx: commands.Context, member: Optional[discord.Member] = None,
                        days: commands.Range[int, 1, MAX_DAYS] = 30):
        await ctx.defer()
        await self._flush()
        member = member or ctx.author
        g, since = ctx.guild, _since(days)
        base = (g.id, since)
        mine = (g.id, member.id, since)

        m = await self._one("SELECT COALESCE(SUM(count),0) m, COUNT(DISTINCT day) d FROM msgs "
                            "WHERE guild_id=? AND user_id=? AND day>=?", mine)
        rank = None
        if m["m"]:
            better = await self._one(
                "SELECT COUNT(*) n FROM (SELECT user_id FROM msgs WHERE guild_id=? AND day>=? GROUP BY user_id "
                "HAVING SUM(count) > ?)", (*base, m["m"]))
            rank = better["n"] + 1
        chans = await self._all("SELECT channel_id, SUM(count) c FROM msgs WHERE guild_id=? AND user_id=? AND day>=? "
                                "GROUP BY channel_id ORDER BY c DESC LIMIT 3", mine)
        vs = await self._one("SELECT COALESCE(SUM(seconds),0) s FROM voice WHERE guild_id=? AND user_id=? AND day>=?", mine)
        labels, values = await self._daily("guild_id=? AND user_id=? AND day>=?", mine, days)
        best = max(values) if values else 0
        best_day = labels[values.index(best)] if best else "-"

        chan_txt = "\n".join(f"{E.GREY_ARROW} <#{r['channel_id']}> \u2014 **{r['c']:,}**" for r in chans) or "No data yet"
        joined = f"<t:{int(member.joined_at.timestamp())}:R>" if member.joined_at else "unknown"
        created = f"<t:{int(member.created_at.timestamp())}:R>"

        file = await self._chart(labels, values, f"{member.display_name} \u2022 messages per day \u2022 last {days}d")
        c = ui.Container(accent_color=ACCENT)
        c.add_item(ui.Section(
            ui.TextDisplay(f"## {discord.utils.escape_markdown(member.display_name)} \u2014 User Stats\n-# Last {days} day{'s' if days != 1 else ''} (UTC)"),
            accessory=ui.Thumbnail(member.display_avatar.replace(size=128).url)))
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.TextDisplay(
            f"{E.STATS} **Messages:** {m['m']:,}" + (f"  \u2022  **Server rank:** #{rank}" if rank else "") + "\n"
            f"{E.GREY_ARROW} **Active days:** {m['d']}/{days}  \u2022  **Avg/active day:** {m['m'] // m['d'] if m['d'] else 0:,}\n"
            f"{E.GREY_ARROW} **Best day:** {best:,} ({best_day})  \u2022  **Voice time:** {_dur(vs['s'])}"
        ))
        c.add_item(ui.TextDisplay(f"**Favorite Channels**\n{chan_txt}"))
        c.add_item(ui.TextDisplay(f"{E.GREY_ARROW} **Joined server:** {joined}  \u2022  **Account created:** {created}"))
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(media="attachment://activity.png")))
        v = ui.LayoutView(timeout=None)
        v.add_item(c)
        await ctx.send(view=v, file=file, allowed_mentions=NO_PINGS)


async def setup(bot: commands.Bot):
    await bot.add_cog(Activity(bot))
