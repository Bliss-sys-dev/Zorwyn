"""
Leveling - text + voice XP, levels, rank cards, leaderboards (all-time, weekly, monthly,
seasons), prestige, timed XP events, role rewards, multipliers, blacklist and daily streaks.

XP needed for level n (total) = sum over l < n of (5*l^2 + 50*l + 100), the common
"mee6 style" curve, so level 1 = 100 XP, level 2 = 255 XP, level 10 = 4,675 XP, level 50 = 268,375 XP.
"""
from __future__ import annotations

import asyncio
import io
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Union

import aiohttp
import aiosqlite
import discord
from discord import ui
from utils import levelup_card
from utils.custom_emoji import emojify
from vision.emojis import E
from discord.ext import commands, tasks

DB_DIR = Path("db")
DB_PATH = DB_DIR / "leveling.db"
ACCENT = discord.Colour(0x000000)
MAX_LEVEL = 500
MAX_EVENT_SECONDS = 30 * 86400

DEFAULTS = {
    "enabled": 0, "xp_min": 15, "xp_max": 25, "cooldown": 60,
    "voice_enabled": 1, "voice_xp": 10, "stack": 1,
    "announce": "same",  # same | channel | dm | off
    "channel_id": 0,
    "message": "{user} reached **level {level}**!",
    "prestige_level": 50,   # level needed to prestige
    "prestige_bonus": 5,    # permanent extra XP, in percent, per prestige
    "prestige_max": 10,     # 0 turns prestige off
}


# ---------------------------------------------------------------- maths
def total_xp(level: int) -> int:
    n = level
    return 5 * (n - 1) * n * (2 * n - 1) // 6 + 25 * n * (n - 1) + 100 * n


def level_for(xp: int) -> int:
    lo, hi = 0, MAX_LEVEL
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if total_xp(mid) <= xp:
            lo = mid
        else:
            hi = mid - 1
    return lo


def progress(xp: int) -> tuple[int, int, int]:
    """(level, xp into this level, xp needed for the next level)."""
    lvl = level_for(xp)
    base = total_xp(lvl)
    return lvl, xp - base, total_xp(lvl + 1) - base


def fmt_num(n: int) -> str:
    return f"{n:,}"


def fmt_dur(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    return f"{h}h {m}m" if h else f"{m}m"


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(emojify(text)), accent_color=ACCENT))
    return v


# ---------------------------------------------------------------- periods / durations
def period_keys(now: Optional[datetime] = None) -> tuple[str, str]:
    """(weekly key, monthly key) in UTC. Weeks are ISO weeks (Monday start)."""
    now = now or datetime.now(timezone.utc)
    iso = now.isocalendar()
    return f"w:{iso.year}-{iso.week:02d}", f"m:{now.year}-{now.month:02d}"


def next_reset(kind: str) -> int:
    now = datetime.now(timezone.utc)
    if kind == "weekly":
        nxt = datetime.combine(now.date() + timedelta(days=7 - now.weekday()), datetime.min.time(), tzinfo=timezone.utc)
    else:
        y, m = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
        nxt = datetime(y, m, 1, tzinfo=timezone.utc)
    return int(nxt.timestamp())


_DUR_FULL = re.compile(r"(?:\d+[smhdw])+")
_DUR_PART = re.compile(r"(\d+)([smhdw])")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(text: str) -> Optional[int]:
    """'90m', '2h', '1d12h' -> seconds (None when it is not a duration)."""
    t = (text or "").strip().lower().replace(" ", "")
    if not _DUR_FULL.fullmatch(t):
        return None
    return sum(int(n) * _UNIT[u] for n, u in _DUR_PART.findall(t))


def fmt_left(seconds: int) -> str:
    seconds = max(0, int(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return " ".join(x for x in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if (m or not (d or h)) else "") if x)


MEDALS = {1: "\U0001f947", 2: "\U0001f948", 3: "\U0001f949"}


# ---------------------------------------------------------------- prestige confirmation
class PrestigeConfirm(ui.LayoutView):
    def __init__(self, cog: "Leveling", member: discord.Member, new: int, cfg: dict):
        super().__init__(timeout=60)
        self.cog, self.member, self.new = cog, member, new
        yes = ui.Button(label=f"Prestige {new}", style=discord.ButtonStyle.danger)
        no = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        yes.callback, no.callback = self._yes, self._no
        self.add_item(ui.Container(ui.TextDisplay(
            f"### \u2b50 Prestige {new}?\nYou go back to **level 0** and lose your level reward roles, and you get a "
            f"**Prestige {new}** badge with **+{cfg['prestige_bonus'] * new}% XP** forever.\nMessages, voice time and streaks are kept."),
            ui.ActionRow(yes, no), accent_color=ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.member.id:
            await interaction.response.send_message("Only the member who ran the command can choose.", ephemeral=True)
            return False
        return True

    async def _no(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(view=_view("Prestige cancelled."))

    async def _yes(self, interaction: discord.Interaction):
        self.stop()
        gid = self.member.guild.id
        cfg = await self.cog.settings(gid)
        xp, _, _ = await self.cog.get_user(gid, self.member.id)
        if level_for(xp) < cfg["prestige_level"] or await self.cog.get_prestige(gid, self.member.id) + 1 != self.new:
            return await interaction.response.edit_message(view=_view("\u274c You no longer qualify for this prestige."))
        new = await self.cog.do_prestige(self.member)
        await interaction.response.edit_message(view=_view(
            f"\u2b50 {self.member.mention} reached **Prestige {new}**! XP bonus is now **+{cfg['prestige_bonus'] * new}%**."))


# ---------------------------------------------------------------- cog
class Leveling(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self.cfg: dict[int, dict] = {}
        self.blacklist: dict[int, dict[str, set[int]]] = {}
        self.mult: dict[int, dict] = {}
        self.last_xp: dict[tuple[int, int], float] = {}
        self.prestige: dict[tuple[int, int], int] = {}
        self.events: dict[int, list[dict]] = {}
        self.season_ids: dict[int, Optional[int]] = {}
        self.session: Optional[aiohttp.ClientSession] = None
        self._maint_runs = 0

    # ---------------- lifecycle ----------------
    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER PRIMARY KEY, enabled INTEGER, xp_min INTEGER,
                xp_max INTEGER, cooldown INTEGER, voice_enabled INTEGER, voice_xp INTEGER, stack INTEGER,
                announce TEXT, channel_id INTEGER, message TEXT);
            CREATE TABLE IF NOT EXISTS users (guild_id INTEGER, user_id INTEGER, xp INTEGER DEFAULT 0,
                messages INTEGER DEFAULT 0, voice_seconds INTEGER DEFAULT 0, PRIMARY KEY (guild_id, user_id));
            CREATE INDEX IF NOT EXISTS idx_users_xp ON users (guild_id, xp DESC);
            CREATE TABLE IF NOT EXISTS rewards (guild_id INTEGER, level INTEGER, role_id INTEGER, PRIMARY KEY (guild_id, level));
            CREATE TABLE IF NOT EXISTS blacklist (guild_id INTEGER, kind TEXT, target_id INTEGER, PRIMARY KEY (guild_id, kind, target_id));
            CREATE TABLE IF NOT EXISTS multipliers (guild_id INTEGER, kind TEXT, target_id INTEGER, value REAL,
                PRIMARY KEY (guild_id, kind, target_id));
            CREATE TABLE IF NOT EXISTS streaks (guild_id INTEGER, user_id INTEGER, streak INTEGER DEFAULT 0,
                best INTEGER DEFAULT 0, last_claim TEXT, PRIMARY KEY (guild_id, user_id));
            CREATE TABLE IF NOT EXISTS period_xp (guild_id INTEGER, user_id INTEGER, period TEXT, xp INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, period));
            CREATE INDEX IF NOT EXISTS idx_period_top ON period_xp (guild_id, period, xp DESC);
            CREATE TABLE IF NOT EXISTS seasons (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT,
                started_at INTEGER, ends_at INTEGER DEFAULT 0, ended_at INTEGER DEFAULT 0, active INTEGER DEFAULT 1,
                channel_id INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS season_results (season_id INTEGER, rank INTEGER, user_id INTEGER, xp INTEGER,
                PRIMARY KEY (season_id, rank));
            CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, name TEXT,
                multiplier REAL, ends_at INTEGER, channel_id INTEGER DEFAULT 0, ended INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS prestige_roles (guild_id INTEGER, prestige INTEGER, role_id INTEGER,
                PRIMARY KEY (guild_id, prestige));
        """)
        for stmt in ("ALTER TABLE users ADD COLUMN prestige INTEGER DEFAULT 0",
                     "ALTER TABLE settings ADD COLUMN prestige_level INTEGER",
                     "ALTER TABLE settings ADD COLUMN prestige_bonus INTEGER",
                     "ALTER TABLE settings ADD COLUMN prestige_max INTEGER"):
            try:
                await self.db.execute(stmt)
            except aiosqlite.OperationalError:   # column already there
                pass
        await self.db.commit()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        self.voice_loop.start()
        self.maint_loop.start()

    async def cog_unload(self):
        self.voice_loop.cancel()
        self.maint_loop.cancel()
        if self.session:
            await self.session.close()
        if self.db:
            await self.db.close()

    # ---------------- settings / caches ----------------
    async def settings(self, gid: int) -> dict:
        if gid in self.cfg:
            return self.cfg[gid]
        async with self.db.execute("SELECT * FROM settings WHERE guild_id=?", (gid,)) as cur:
            row = await cur.fetchone()
            cols = [c[0] for c in cur.description]
        cfg = dict(DEFAULTS)
        if row:
            cfg.update({k: v for k, v in zip(cols, row) if k != "guild_id" and v is not None})
        self.cfg[gid] = cfg
        return cfg

    async def set_setting(self, gid: int, **changes):
        cfg = await self.settings(gid)
        cfg.update(changes)
        cols = ["enabled", "xp_min", "xp_max", "cooldown", "voice_enabled", "voice_xp", "stack",
                "announce", "channel_id", "message", "prestige_level", "prestige_bonus", "prestige_max"]
        await self.db.execute(
            f"INSERT OR REPLACE INTO settings (guild_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
            (gid, *[cfg[c] for c in cols]))
        await self.db.commit()

    async def _load_lists(self, gid: int):
        bl = {"user": set(), "role": set(), "channel": set()}
        async with self.db.execute("SELECT kind, target_id FROM blacklist WHERE guild_id=?", (gid,)) as cur:
            for kind, tid in await cur.fetchall():
                bl.setdefault(kind, set()).add(tid)
        mult = {"server": 1.0, "role": {}, "channel": {}}
        async with self.db.execute("SELECT kind, target_id, value FROM multipliers WHERE guild_id=?", (gid,)) as cur:
            for kind, tid, val in await cur.fetchall():
                if kind == "server":
                    mult["server"] = val
                else:
                    mult.setdefault(kind, {})[tid] = val
        self.blacklist[gid], self.mult[gid] = bl, mult

    async def _lists(self, gid: int):
        if gid not in self.blacklist:
            await self._load_lists(gid)
        return self.blacklist[gid], self.mult[gid]

    async def blocked(self, member: discord.Member, channel) -> bool:
        bl, _ = await self._lists(member.guild.id)
        if member.id in bl["user"] or any(r.id in bl["role"] for r in member.roles):
            return True
        if channel is not None:
            cat = getattr(channel, "category_id", None)
            if channel.id in bl["channel"] or (cat and cat in bl["channel"]):
                return True
        return False

    async def multiplier_for(self, member: discord.Member, channel) -> float:
        _, mult = await self._lists(member.guild.id)
        m = mult["server"]
        roles = [mult["role"][r.id] for r in member.roles if r.id in mult["role"]]
        if roles:
            m *= max(roles)
        if channel is not None:
            cat = getattr(channel, "category_id", None)
            m *= mult["channel"].get(channel.id, mult["channel"].get(cat, 1.0))
        m *= await self.event_mult(member.guild.id)
        cfg = await self.settings(member.guild.id)
        if cfg["prestige_max"] and cfg["prestige_bonus"]:
            m *= 1 + cfg["prestige_bonus"] / 100 * await self.get_prestige(member.guild.id, member.id)
        return m

    # ---------------- xp core ----------------
    async def get_user(self, gid: int, uid: int) -> tuple[int, int, int]:
        async with self.db.execute(
                "SELECT xp, messages, voice_seconds FROM users WHERE guild_id=? AND user_id=?", (gid, uid)) as cur:
            row = await cur.fetchone()
        return row or (0, 0, 0)

    async def get_rank(self, gid: int, xp: int) -> int:
        async with self.db.execute("SELECT COUNT(*)+1 FROM users WHERE guild_id=? AND xp>?", (gid, xp)) as cur:
            return (await cur.fetchone())[0]

    async def add_xp(self, member: discord.Member, amount: int, *, channel=None,
                     messages: int = 0, seconds: int = 0, announce: bool = True):
        gid = member.guild.id
        old_xp, _, _ = await self.get_user(gid, member.id)
        new_xp = max(0, old_xp + amount)
        if amount > 0:
            await self._bump_periods(gid, member.id, amount)
        await self.db.execute(
            "INSERT INTO users (guild_id, user_id, xp, messages, voice_seconds) VALUES (?,?,?,?,?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET xp=?, messages=messages+?, voice_seconds=voice_seconds+?",
            (gid, member.id, new_xp, messages, seconds, new_xp, messages, seconds))
        await self.db.commit()
        old_lvl, new_lvl = level_for(old_xp), level_for(new_xp)
        if new_lvl > old_lvl:
            await self.sync_rewards(member, new_lvl)
            if announce:
                await self.announce_level(member, new_lvl, channel)
        elif new_lvl < old_lvl:
            await self.sync_rewards(member, new_lvl)
        return old_lvl, new_lvl

    async def set_xp(self, member: discord.Member, xp: int):
        gid = member.guild.id
        await self.db.execute(
            "INSERT INTO users (guild_id, user_id, xp) VALUES (?,?,?) ON CONFLICT(guild_id, user_id) DO UPDATE SET xp=?",
            (gid, member.id, xp, xp))
        await self.db.commit()
        await self.sync_rewards(member, level_for(xp))

    async def announce_level(self, member: discord.Member, level: int, channel):
        cfg = await self.settings(member.guild.id)
        mode = cfg["announce"]
        if mode == "off":
            return
        text = f"{E['LEVEL']} " + (cfg["message"].replace("{user}", member.mention).replace("{username}", member.display_name)
                .replace("{level}", str(level)).replace("{server}", member.guild.name))
        target = None
        if mode == "dm":
            target = member
        elif mode == "channel" and cfg["channel_id"]:
            target = member.guild.get_channel(cfg["channel_id"])
        else:
            target = channel
        if target is None:
            return
        png = await self.build_levelup_card(member, level)
        try:
            if png is None:      # card could not be rendered -> old text message
                await target.send(view=_view(text), allowed_mentions=discord.AllowedMentions(users=True))
            else:                # plain message: mention + PNG, no container
                await target.send(content=member.mention,
                                  file=discord.File(io.BytesIO(png), filename="levelup.png"),
                                  allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass

    async def build_levelup_card(self, member: discord.Member, level: int, label: str = "LEVEL REACHED") -> Optional[bytes]:
        """PNG of the level-up card (banner or avatar background + equipped avatar decoration)."""
        async def grab(asset, size: int) -> Optional[bytes]:
            if asset is None:
                return None
            try:
                return await asset.replace(size=size, format="png").read()
            except Exception:
                try:
                    return await asset.read()
                except Exception:
                    return None

        # Banner and decoration are only reliable on a freshly fetched user, not the cached member.
        user = None
        try:
            user = await self.bot.fetch_user(member.id)
        except discord.HTTPException:
            pass
        banner_asset = getattr(user, "banner", None)
        deco_asset = getattr(user, "avatar_decoration", None) or getattr(member, "avatar_decoration", None)

        avatar = await grab(member.display_avatar, 256)
        banner = await grab(banner_asset, 1024)
        decoration = None
        if deco_asset is not None:
            try:
                decoration = await deco_asset.read()
            except Exception:
                decoration = None

        xp, _, _ = await self.get_user(member.guild.id, member.id)
        _, into, need = progress(xp)
        loop = asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(None, lambda: levelup_card.render(
                name=member.display_name, handle=member.name, guild_name=member.guild.name,
                level=level, into=into, need=need, total=xp,
                avatar=avatar, banner=banner, decoration=decoration, label=label))
        except Exception:
            import traceback
            print("[leveling] level-up card failed:")
            traceback.print_exc()
            return None

    async def sync_rewards(self, member: discord.Member, level: int):
        cfg = await self.settings(member.guild.id)
        async with self.db.execute("SELECT level, role_id FROM rewards WHERE guild_id=? ORDER BY level",
                                   (member.guild.id,)) as cur:
            rewards = await cur.fetchall()
        if not rewards:
            return
        earned = [(lv, rid) for lv, rid in rewards if lv <= level]
        should = {rid for _, rid in earned} if cfg["stack"] else ({earned[-1][1]} if earned else set())
        all_reward_roles = {rid for _, rid in rewards}
        me = member.guild.me
        add = [r for rid in should if (r := member.guild.get_role(rid)) and r not in member.roles and r < me.top_role]
        remove = [r for rid in all_reward_roles - should
                  if (r := member.guild.get_role(rid)) and r in member.roles and r < me.top_role]
        try:
            if add:
                await member.add_roles(*add, reason="Level reward")
            if remove:
                await member.remove_roles(*remove, reason="Level reward changed")
        except discord.HTTPException:
            pass

    # ---------------- prestige ----------------
    async def get_prestige(self, gid: int, uid: int) -> int:
        key = (gid, uid)
        if key not in self.prestige:
            async with self.db.execute("SELECT prestige FROM users WHERE guild_id=? AND user_id=?", key) as cur:
                row = await cur.fetchone()
            if len(self.prestige) > 50_000:
                self.prestige.clear()
            self.prestige[key] = (row[0] or 0) if row else 0
        return self.prestige[key]

    async def do_prestige(self, member: discord.Member) -> int:
        gid, uid = member.guild.id, member.id
        new = await self.get_prestige(gid, uid) + 1
        await self.db.execute("UPDATE users SET xp=0, prestige=? WHERE guild_id=? AND user_id=?", (new, gid, uid))
        await self.db.commit()
        self.prestige[(gid, uid)] = new
        await self.sync_rewards(member, 0)
        await self.sync_prestige_roles(member, new)
        return new

    async def sync_prestige_roles(self, member: discord.Member, prestige: int):
        async with self.db.execute("SELECT role_id FROM prestige_roles WHERE guild_id=? AND prestige<=?",
                                   (member.guild.id, prestige)) as cur:
            ids = [r[0] for r in await cur.fetchall()]
        me = member.guild.me
        roles = [r for rid in ids if (r := member.guild.get_role(rid)) and r not in member.roles and r < me.top_role]
        if roles:
            try:
                await member.add_roles(*roles, reason="Prestige reward")
            except discord.HTTPException:
                pass

    # ---------------- periods / seasons ----------------
    async def _season_id(self, gid: int) -> Optional[int]:
        if gid not in self.season_ids:
            async with self.db.execute("SELECT id FROM seasons WHERE guild_id=? AND active=1 ORDER BY id DESC LIMIT 1",
                                       (gid,)) as cur:
                row = await cur.fetchone()
            self.season_ids[gid] = row[0] if row else None
        return self.season_ids[gid]

    async def _bump_periods(self, gid: int, uid: int, amount: int):
        wk, mo = period_keys()
        keys = [wk, mo]
        sid = await self._season_id(gid)
        if sid:
            keys.append(f"s:{sid}")
        await self.db.executemany(
            "INSERT INTO period_xp (guild_id, user_id, period, xp) VALUES (?,?,?,?) "
            "ON CONFLICT(guild_id, user_id, period) DO UPDATE SET xp=xp+?",
            [(gid, uid, k, amount, amount) for k in keys])

    async def period_rank(self, gid: int, uid: int, period: str) -> tuple[int, int]:
        async with self.db.execute("SELECT xp FROM period_xp WHERE guild_id=? AND user_id=? AND period=?",
                                   (gid, uid, period)) as cur:
            row = await cur.fetchone()
        if not row or not row[0]:
            return 0, 0
        async with self.db.execute("SELECT COUNT(*)+1 FROM period_xp WHERE guild_id=? AND period=? AND xp>?",
                                   (gid, period, row[0])) as cur:
            return row[0], (await cur.fetchone())[0]

    async def period_top(self, gid: int, period: str, limit: int = 10, offset: int = 0) -> list[tuple[int, int]]:
        async with self.db.execute(
                "SELECT user_id, xp FROM period_xp WHERE guild_id=? AND period=? AND xp>0 ORDER BY xp DESC LIMIT ? OFFSET ?",
                (gid, period, limit, offset)) as cur:
            return await cur.fetchall()

    async def current_season(self, gid: int) -> Optional[dict]:
        async with self.db.execute(
                "SELECT id, name, started_at, ends_at, channel_id FROM seasons WHERE guild_id=? AND active=1 "
                "ORDER BY id DESC LIMIT 1", (gid,)) as cur:
            r = await cur.fetchone()
        return dict(id=r[0], name=r[1], started=r[2], ends=r[3], channel=r[4]) if r else None

    async def start_season(self, guild: discord.Guild, name: str, seconds: int = 0, channel_id: int = 0) -> dict:
        if await self.current_season(guild.id):
            raise ValueError("A season is already running. End it first.")
        now = int(time.time())
        cur = await self.db.execute(
            "INSERT INTO seasons (guild_id, name, started_at, ends_at, channel_id) VALUES (?,?,?,?,?)",
            (guild.id, name, now, now + seconds if seconds else 0, channel_id))
        await self.db.commit()
        self.season_ids[guild.id] = cur.lastrowid
        ends = f"\nEnds <t:{now + seconds}:R>." if seconds else ""
        await self._say(guild, channel_id, f"### \U0001f3c1 Season started: {discord.utils.escape_markdown(name)}\n"
                                           f"Everything you earn now counts for the season leaderboard.{ends}")
        return {"id": cur.lastrowid, "name": name}

    async def end_season(self, guild: discord.Guild) -> Optional[list[tuple[int, int]]]:
        season = await self.current_season(guild.id)
        if not season:
            return None
        top = await self.period_top(guild.id, f"s:{season['id']}", 10)
        await self.db.executemany("INSERT OR REPLACE INTO season_results (season_id, rank, user_id, xp) VALUES (?,?,?,?)",
                                  [(season["id"], i, uid, xp) for i, (uid, xp) in enumerate(top, 1)])
        await self.db.execute("UPDATE seasons SET active=0, ended_at=? WHERE id=?", (int(time.time()), season["id"]))
        await self.db.commit()
        self.season_ids[guild.id] = None
        podium = "\n".join(f"{MEDALS.get(i, f'`{i}.`')} <@{uid}> \u2014 {fmt_num(xp)} XP" for i, (uid, xp) in enumerate(top[:5], 1))
        await self._say(guild, season["channel"], f"### \U0001f3c6 Season ended: {discord.utils.escape_markdown(season['name'])}\n"
                        + (podium or "Nobody earned XP this season."))
        return top

    # ---------------- xp events ----------------
    async def active_events(self, gid: int) -> list[dict]:
        now = int(time.time())
        if gid not in self.events:
            async with self.db.execute(
                    "SELECT id, name, multiplier, ends_at, channel_id FROM events WHERE guild_id=? AND ended=0 AND ends_at>?",
                    (gid, now)) as cur:
                self.events[gid] = [dict(id=r[0], name=r[1], mult=r[2], ends=r[3], channel=r[4]) for r in await cur.fetchall()]
        return [e for e in self.events[gid] if e["ends"] > now]

    async def event_mult(self, gid: int) -> float:
        m = 1.0
        for e in await self.active_events(gid):
            m *= e["mult"]
        return min(m, 20.0)

    async def start_event(self, guild: discord.Guild, mult: float, seconds: int, name: str, channel_id: int = 0) -> dict:
        if not 1 < mult <= 10:
            raise ValueError("The event multiplier must be above 1 and at most 10.")
        if not 60 <= seconds <= MAX_EVENT_SECONDS:
            raise ValueError("The event must last between 1 minute and 30 days.")
        if len(await self.active_events(guild.id)) >= 5:
            raise ValueError("Up to 5 events can run at once.")
        name = (name or "XP Event").strip()[:60]
        ends = int(time.time()) + seconds
        cur = await self.db.execute("INSERT INTO events (guild_id, name, multiplier, ends_at, channel_id) VALUES (?,?,?,?,?)",
                                    (guild.id, name, mult, ends, channel_id))
        await self.db.commit()
        self.events.pop(guild.id, None)
        await self._say(guild, channel_id, f"### \u26a1 {discord.utils.escape_markdown(name)}\n"
                                           f"**x{mult:g} XP** for everyone, ends <t:{ends}:R>!")
        return {"id": cur.lastrowid, "name": name, "mult": mult, "ends": ends}

    async def stop_events(self, gid: int, event_id: Optional[int] = None) -> int:
        if event_id is None:
            cur = await self.db.execute("UPDATE events SET ended=1 WHERE guild_id=? AND ended=0", (gid,))
        else:
            cur = await self.db.execute("UPDATE events SET ended=1 WHERE guild_id=? AND id=? AND ended=0", (gid, event_id))
        await self.db.commit()
        self.events.pop(gid, None)
        return cur.rowcount

    async def _say(self, guild: discord.Guild, channel_id: int, text: str):
        ch = guild.get_channel(channel_id) if channel_id else None
        if ch is None:
            cfg = await self.settings(guild.id)
            ch = guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else guild.system_channel
        if ch is None or not ch.permissions_for(guild.me).send_messages:
            return
        try:
            await ch.send(view=_view(text), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def rank_text(self, member: discord.Member) -> tuple[str, str, int]:
        """(caption, plain-text fallback, xp) for the rank command."""
        gid = member.guild.id
        xp, msgs, voice = await self.get_user(gid, member.id)
        lvl, into, need = progress(xp)
        pos = await self.get_rank(gid, xp)
        prestige = await self.get_prestige(gid, member.id)
        wk_xp, wk_rank = await self.period_rank(gid, member.id, period_keys()[0])
        caption = (f"-# {fmt_num(msgs)} messages \u2022 {fmt_dur(voice)} in voice"
                   + (f" \u2022 this week {fmt_num(wk_xp)} XP (#{wk_rank})" if wk_xp else ""))
        stars = f" \u2022 Prestige {prestige}" if prestige else ""
        fallback = (f"### {member.display_name}\nRank **#{pos}** \u2022 Level **{lvl}**{stars}\n"
                    f"`{fmt_num(into)} / {fmt_num(need)} XP` \u2022 Total `{fmt_num(xp)}`")
        return caption, fallback, xp

    # ---------------- listeners / loops ----------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        gid, uid = message.guild.id, message.author.id
        cfg = await self.settings(gid)
        if not cfg["enabled"]:
            return
        now = time.monotonic()
        if now - self.last_xp.get((gid, uid), 0) < cfg["cooldown"]:
            return
        if await self.blocked(message.author, message.channel):
            return
        self.last_xp[(gid, uid)] = now
        if len(self.last_xp) > 20000:  # keep memory bounded on big bots
            cutoff = now - 3600
            self.last_xp = {k: v for k, v in self.last_xp.items() if v > cutoff}
        lo, hi = sorted((cfg["xp_min"], cfg["xp_max"]))
        gain = round(random.randint(lo, hi) * await self.multiplier_for(message.author, message.channel))
        await self.add_xp(message.author, gain, channel=message.channel, messages=1)

    @tasks.loop(seconds=60)
    async def voice_loop(self):
        for guild in self.bot.guilds:
            try:
                cfg = await self.settings(guild.id)
                if not cfg["enabled"] or not cfg["voice_enabled"]:
                    continue
                for vc in guild.voice_channels:
                    if vc == guild.afk_channel:
                        continue
                    humans = [m for m in vc.members if not m.bot]
                    if len(humans) < 2:
                        continue
                    for m in humans:
                        if m.voice and (m.voice.self_deaf or m.voice.deaf):
                            continue
                        if await self.blocked(m, vc):
                            continue
                        gain = round(cfg["voice_xp"] * await self.multiplier_for(m, vc))
                        await self.add_xp(m, gain, channel=None, seconds=60)
            except Exception as exc:  # never let one server stop the loop
                print(f"[leveling] voice loop error in {guild.id}: {exc}")

    @voice_loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=60)
    async def maint_loop(self):
        """Ends finished XP events and timed seasons; trims old weekly/monthly rows once an hour."""
        try:
            now = int(time.time())
            async with self.db.execute("SELECT id, guild_id, name, channel_id FROM events WHERE ended=0 AND ends_at<=?", (now,)) as cur:
                due = await cur.fetchall()
            for eid, gid, name, cid in due:
                await self.db.execute("UPDATE events SET ended=1 WHERE id=?", (eid,))
                await self.db.commit()
                self.events.pop(gid, None)
                if guild := self.bot.get_guild(gid):
                    await self._say(guild, cid, f"### \u26a1 {discord.utils.escape_markdown(name)} has ended\nXP is back to normal.")
            async with self.db.execute("SELECT guild_id FROM seasons WHERE active=1 AND ends_at>0 AND ends_at<=?", (now,)) as cur:
                seasons = [r[0] for r in await cur.fetchall()]
            for gid in seasons:
                if guild := self.bot.get_guild(gid):
                    await self.end_season(guild)
                else:
                    await self.db.execute("UPDATE seasons SET active=0, ended_at=? WHERE guild_id=? AND active=1", (now, gid))
                    await self.db.commit()
                    self.season_ids[gid] = None
            self._maint_runs += 1
            if self._maint_runs % 60 == 1:
                d = datetime.now(timezone.utc)
                wk = (d - timedelta(weeks=12)).isocalendar()
                await self.db.execute("DELETE FROM period_xp WHERE period LIKE 'w:%' AND period < ?", (f"w:{wk.year}-{wk.week:02d}",))
                await self.db.execute("DELETE FROM period_xp WHERE period LIKE 'm:%' AND period < ?", (f"m:{d.year - 1}-{d.month:02d}",))
                await self.db.commit()
        except Exception as exc:
            print(f"[leveling] maintenance error: {exc}")

    @maint_loop.before_loop
    async def _wait_maint(self):
        await self.bot.wait_until_ready()

    # ---------------- user commands ----------------
    @commands.command(name="rank", aliases=["level", "lvl", "xp"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def rank(self, ctx, member: Optional[discord.Member] = None):
        """Show your rank card."""
        member = member or ctx.author
        if member.bot:
            return await ctx.send(view=_view("\u274c Bots don't earn XP."))
        async with ctx.typing():
            caption, fallback, xp = await self.rank_text(member)
            pos = await self.get_rank(ctx.guild.id, xp)
            png = await self.build_levelup_card(member, level_for(xp), label=f"RANK #{fmt_num(pos)}")
        if png is None:
            return await ctx.send(view=_view(fallback))
        await ctx.send(content=caption, file=discord.File(io.BytesIO(png), filename="rank.png"),
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="leaderboard", aliases=["lb", "top"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def leaderboard(self, ctx, *args: str):
        """Top members: all-time (default), weekly, monthly, season, voice, messages, plus a page number."""
        names = {"xp": "xp", "alltime": "xp", "all": "xp", "voice": "voice", "messages": "messages", "msgs": "messages",
                 "week": "weekly", "weekly": "weekly", "month": "monthly", "monthly": "monthly", "season": "season"}
        mode, page = "xp", 1
        for a in args:
            if a.isdigit():
                page = int(a)
            elif a.lower() in names:
                mode = names[a.lower()]
        gid, per = ctx.guild.id, 10
        none = discord.AllowedMentions.none()

        def name_of(uid: int) -> str:
            m = ctx.guild.get_member(uid)
            return discord.utils.escape_markdown(m.display_name) if m else f"<@{uid}>"

        if mode in ("weekly", "monthly", "season"):
            if mode == "season":
                season = await self.current_season(gid)
                if not season:
                    return await ctx.send(view=_view(f"No season is running. An admin can start one with `{ctx.prefix}leveling season start`."))
                period, title = f"s:{season['id']}", f"Season \u2022 {discord.utils.escape_markdown(season['name'])}"
                foot = f"ends <t:{season['ends']}:R>" if season["ends"] else "ends when an admin ends it"
            else:
                wk, mo = period_keys()
                period, title = (wk, "Weekly") if mode == "weekly" else (mo, "Monthly")
                foot = f"resets <t:{next_reset(mode)}:R>"
            async with self.db.execute("SELECT COUNT(*) FROM period_xp WHERE guild_id=? AND period=? AND xp>0", (gid, period)) as cur:
                total = (await cur.fetchone())[0]
            if not total:
                return await ctx.send(view=_view(f"Nobody has earned XP in this {mode if mode != 'season' else 'season'} yet."))
            pages = max(1, -(-total // per))
            page = min(max(1, page), pages)
            rows = await self.period_top(gid, period, per, (page - 1) * per)
            lines = [f"{MEDALS.get(i, f'`{i}.`')} **{name_of(uid)}** \u2014 {E['LEVEL']} {fmt_num(xp)} XP"
                     for i, (uid, xp) in enumerate(rows, (page - 1) * per + 1)]
            return await ctx.send(view=_view(f"### {ctx.guild.name} \u2022 {title} Leaderboard\n" + "\n".join(lines)
                                             + f"\n-# Page {page}/{pages} \u2022 {foot}"), allowed_mentions=none)

        col = {"xp": "xp", "voice": "voice_seconds", "messages": "messages"}[mode]
        async with self.db.execute(f"SELECT COUNT(*) FROM users WHERE guild_id=? AND {col}>0", (gid,)) as cur:
            total = (await cur.fetchone())[0]
        if not total:
            return await ctx.send(view=_view("Nobody has earned anything here yet."))
        pages = max(1, -(-total // per))
        page = min(max(1, page), pages)
        async with self.db.execute(
                f"SELECT user_id, xp, messages, voice_seconds, COALESCE(prestige, 0) FROM users WHERE guild_id=? AND {col}>0 "
                f"ORDER BY {col} DESC LIMIT ? OFFSET ?", (gid, per, (page - 1) * per)) as cur:
            rows = await cur.fetchall()
        lines = []
        for i, (uid, xp, msgs, voice, pres) in enumerate(rows, (page - 1) * per + 1):
            value = {"xp": f"{E['LEVEL']} Level {level_for(xp)} \u2022 {fmt_num(xp)} XP",
                     "voice": fmt_dur(voice), "messages": f"{fmt_num(msgs)} messages"}[mode]
            star = f" \u2b50{pres}" if pres else ""
            lines.append(f"{MEDALS.get(i, f'`{i}.`')} **{name_of(uid)}**{star} \u2014 {value}")
        title = {"xp": "All-time XP", "voice": "Voice", "messages": "Messages"}[mode]
        await ctx.send(view=_view(f"### {ctx.guild.name} \u2022 {title} Leaderboard\n" + "\n".join(lines)
                                  + f"\n-# Page {page}/{pages} \u2022 try `{ctx.prefix}lb weekly`, `monthly` or `season`"),
                       allowed_mentions=none)

    # ---------------- prestige ----------------
    @commands.command(name="prestige")
    @commands.guild_only()
    async def prestige_cmd(self, ctx):
        """Reset to level 0 for a permanent XP bonus and a prestige badge."""
        cfg = await self.settings(ctx.guild.id)
        if not cfg["prestige_max"]:
            return await ctx.send(view=_view("Prestige is turned off on this server."))
        have = await self.get_prestige(ctx.guild.id, ctx.author.id)
        if have >= cfg["prestige_max"]:
            return await ctx.send(view=_view(f"\u2b50 You reached the maximum prestige (**{have}**). Impressive."))
        xp, _, _ = await self.get_user(ctx.guild.id, ctx.author.id)
        lvl = level_for(xp)
        if lvl < cfg["prestige_level"]:
            return await ctx.send(view=_view(
                f"\u2b50 **Prestige {have + 1}** needs level **{cfg['prestige_level']}**. You are level **{lvl}** "
                f"({fmt_num(total_xp(cfg['prestige_level']) - xp)} XP to go).\n"
                f"-# Each prestige gives +{cfg['prestige_bonus']}% XP forever and a badge on your rank card."))
        await ctx.send(view=PrestigeConfirm(self, ctx.author, have + 1, cfg))

    @commands.command(name="xpevent", aliases=["xpevents", "boost"])
    @commands.guild_only()
    async def xpevent(self, ctx):
        """Show running XP events."""
        events = await self.active_events(ctx.guild.id)
        if not events:
            return await ctx.send(view=_view("No XP event is running right now."))
        lines = [f"\u26a1 **{discord.utils.escape_markdown(e['name'])}** \u2014 x{e['mult']:g} XP, ends <t:{e['ends']}:R>" for e in events]
        await ctx.send(view=_view("### XP events\n" + "\n".join(lines)))

    @commands.group(name="season", invoke_without_command=True)
    @commands.guild_only()
    async def season_cmd(self, ctx):
        """The current season and its top members."""
        season = await self.current_season(ctx.guild.id)
        if not season:
            return await ctx.send(view=_view(f"No season is running. `{ctx.prefix}season history` shows past ones."))
        top = await self.period_top(ctx.guild.id, f"s:{season['id']}", 5)
        lines = [f"{MEDALS.get(i, f'`{i}.`')} <@{uid}> \u2014 {fmt_num(xp)} XP" for i, (uid, xp) in enumerate(top, 1)]
        ends = f"ends <t:{season['ends']}:R>" if season["ends"] else "ends when an admin ends it"
        await ctx.send(view=_view(f"### \U0001f3c1 {discord.utils.escape_markdown(season['name'])}\n"
                                  f"Started <t:{season['started']}:R> \u2022 {ends}\n" + ("\n".join(lines) or "No XP earned yet.")),
                       allowed_mentions=discord.AllowedMentions.none())

    @season_cmd.command(name="history")
    async def season_history(self, ctx):
        async with self.db.execute(
                "SELECT s.id, s.name, s.ended_at, r.user_id, r.xp FROM seasons s LEFT JOIN season_results r "
                "ON r.season_id=s.id AND r.rank=1 WHERE s.guild_id=? AND s.active=0 ORDER BY s.id DESC LIMIT 8",
                (ctx.guild.id,)) as cur:
            rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view("No finished seasons yet."))
        lines = [f"**{discord.utils.escape_markdown(n)}** \u2014 " + (f"\U0001f947 <@{u}> ({fmt_num(x)} XP)" if u else "no winner")
                 + f" \u2022 ended <t:{end}:d>" for _, n, end, u, x in rows]
        await ctx.send(view=_view("### Past seasons\n" + "\n".join(lines)), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="rewards", aliases=["levelrewards"])
    @commands.guild_only()
    async def rewards(self, ctx):
        """List the level role rewards."""
        async with self.db.execute("SELECT level, role_id FROM rewards WHERE guild_id=? ORDER BY level",
                                   (ctx.guild.id,)) as cur:
            rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view("No level rewards are set up."))
        await ctx.send(view=_view("### Level rewards\n" + "\n".join(f"Level **{lv}** \u2192 <@&{rid}>" for lv, rid in rows)),
                       allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="streak", aliases=["dailyxp"])
    @commands.guild_only()
    async def streak(self, ctx):
        """Claim your daily streak bonus."""
        gid, uid = ctx.guild.id, ctx.author.id
        today = datetime.now(timezone.utc).date()
        async with self.db.execute("SELECT streak, best, last_claim FROM streaks WHERE guild_id=? AND user_id=?",
                                   (gid, uid)) as cur:
            row = await cur.fetchone()
        streak, best, last = row if row else (0, 0, None)
        if last == today.isoformat():
            tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
            return await ctx.send(view=_view(
                f"\U0001f525 You already claimed today. Streak: **{streak}** day(s) (best {best}).\n"
                f"Next claim <t:{int(tomorrow.timestamp())}:R>."))
        streak = streak + 1 if last == (today - timedelta(days=1)).isoformat() else 1
        best = max(best, streak)
        bonus = 50 + 10 * min(streak, 30)
        await self.db.execute(
            "INSERT OR REPLACE INTO streaks (guild_id, user_id, streak, best, last_claim) VALUES (?,?,?,?,?)",
            (gid, uid, streak, best, today.isoformat()))
        await self.db.commit()
        await self.add_xp(ctx.author, bonus, channel=ctx.channel)
        await ctx.send(view=_view(f"\U0001f525 Day **{streak}** streak! You got **+{bonus} XP** (best: {best})."))

    # ---------------- admin commands ----------------
    @commands.group(name="leveling", aliases=["levels", "xpset"], invoke_without_command=True)
    @commands.guild_only()
    async def leveling(self, ctx):
        """Leveling settings overview."""
        cfg = await self.settings(ctx.guild.id)
        p = ctx.prefix
        announce = cfg["announce"] + (f" (<#{cfg['channel_id']}>)" if cfg["announce"] == "channel" and cfg["channel_id"] else "")
        await ctx.send(view=_view(
            f"# {E['LEVEL']} Leveling\n"
            f"**Status:** {'on' if cfg['enabled'] else 'off'} \u2022 **XP per message:** {cfg['xp_min']}-{cfg['xp_max']} "
            f"\u2022 **Cooldown:** {cfg['cooldown']}s\n"
            f"**Voice XP:** {'on' if cfg['voice_enabled'] else 'off'} ({cfg['voice_xp']}/min) \u2022 "
            f"**Stack rewards:** {'yes' if cfg['stack'] else 'no'}\n"
            f"**Level-up message:** {announce}\n\n"
            f"`{p}leveling enable|disable` \u2022 `range <min> <max>` \u2022 `cooldown <sec>` \u2022 `voice on|off` \u2022 `voicerate <xp>`\n"
            f"`{p}leveling announce same|dm|off|#channel` \u2022 `message <text>` \u2022 `stack on|off`\n"
            f"`{p}leveling reward add|remove|list` \u2022 `multiplier set|server|remove|list` \u2022 `blacklist add|remove|list`\n"
            f"`{p}leveling give|take <member> <xp>` \u2022 `setlevel <member> <level>` \u2022 `reset <member>` \u2022 `resetall confirm`\n"
            f"`{p}leveling prestige` \u2022 `event start <x> <time> [name]|stop|list` \u2022 `season start [time] [name]|end`\n"
            f"Members: `{p}rank` \u2022 `{p}lb weekly|monthly|season` \u2022 `{p}prestige` \u2022 `{p}xpevent` \u2022 `{p}season`\n"
            "-# Message variables: `{user}` `{username}` `{level}` `{server}`"))

    def _admin():
        return commands.has_permissions(manage_guild=True)

    async def _set_enabled(self, ctx, state: bool):
        await self.set_setting(ctx.guild.id, enabled=int(state))
        await ctx.send(view=_view(f"\u2705 Leveling is now **{'on' if state else 'off'}**."))

    @leveling.command(name="toggle")
    @_admin()
    async def l_toggle(self, ctx, state: Optional[bool] = None):
        cfg = await self.settings(ctx.guild.id)
        new = (not cfg["enabled"]) if state is None else state
        await self._set_enabled(ctx, bool(new))

    @leveling.command(name="enable", aliases=["on"])
    @_admin()
    async def l_enable(self, ctx):
        """Turn leveling on (message and voice XP)."""
        await self._set_enabled(ctx, True)

    @leveling.command(name="disable", aliases=["off"])
    @_admin()
    async def l_disable(self, ctx):
        """Turn leveling off. XP is paused; existing levels are kept."""
        await self._set_enabled(ctx, False)

    @leveling.command(name="range")
    @_admin()
    async def l_range(self, ctx, minimum: int, maximum: int):
        if not (1 <= minimum <= maximum <= 1000):
            return await ctx.send(view=_view("\u274c Use `1 \u2264 min \u2264 max \u2264 1000`."))
        await self.set_setting(ctx.guild.id, xp_min=minimum, xp_max=maximum)
        await ctx.send(view=_view(f"\u2705 XP per message: **{minimum}-{maximum}**."))

    @leveling.command(name="cooldown")
    @_admin()
    async def l_cooldown(self, ctx, seconds: int):
        if not 0 <= seconds <= 3600:
            return await ctx.send(view=_view("\u274c Use 0 to 3600 seconds."))
        await self.set_setting(ctx.guild.id, cooldown=seconds)
        await ctx.send(view=_view(f"\u2705 Message XP cooldown: **{seconds}s**."))

    @leveling.command(name="voice")
    @_admin()
    async def l_voice(self, ctx, state: bool):
        await self.set_setting(ctx.guild.id, voice_enabled=int(state))
        await ctx.send(view=_view(f"\u2705 Voice XP **{'on' if state else 'off'}**."))

    @leveling.command(name="voicerate")
    @_admin()
    async def l_voicerate(self, ctx, xp_per_minute: int):
        if not 1 <= xp_per_minute <= 500:
            return await ctx.send(view=_view("\u274c Use 1 to 500 XP per minute."))
        await self.set_setting(ctx.guild.id, voice_xp=xp_per_minute)
        await ctx.send(view=_view(f"\u2705 Voice XP: **{xp_per_minute}/min** (needs 2+ people, not deafened)."))

    @leveling.command(name="stack")
    @_admin()
    async def l_stack(self, ctx, state: bool):
        await self.set_setting(ctx.guild.id, stack=int(state))
        await ctx.send(view=_view(f"\u2705 Stacking rewards **{'on' if state else 'off'}**."))

    @leveling.command(name="announce")
    @_admin()
    async def l_announce(self, ctx, where: Union[discord.TextChannel, str]):
        if isinstance(where, discord.TextChannel):
            await self.set_setting(ctx.guild.id, announce="channel", channel_id=where.id)
            return await ctx.send(view=_view(f"\u2705 Level-ups go to {where.mention}."))
        where = where.lower()
        if where not in ("same", "dm", "off"):
            return await ctx.send(view=_view("\u274c Use `same`, `dm`, `off` or a channel."))
        await self.set_setting(ctx.guild.id, announce=where)
        await ctx.send(view=_view(f"\u2705 Level-up messages: **{where}**."))

    @leveling.command(name="message")
    @_admin()
    async def l_message(self, ctx, *, text: str):
        await self.set_setting(ctx.guild.id, message=text[:500])
        await ctx.send(view=_view("\u2705 Level-up message updated."))

    # ---- rewards ----
    @leveling.group(name="reward", aliases=["rewards"], invoke_without_command=True)
    @_admin()
    async def l_reward(self, ctx):
        await self.rewards(ctx)

    @l_reward.command(name="add")
    @_admin()
    async def l_reward_add(self, ctx, level: int, role: discord.Role):
        if not 1 <= level <= MAX_LEVEL:
            return await ctx.send(view=_view(f"\u274c Level must be 1-{MAX_LEVEL}."))
        if role.is_default() or role.managed or role >= ctx.guild.me.top_role:
            return await ctx.send(view=_view("\u274c I can't hand out that role (it must be below my top role)."))
        await self.db.execute("INSERT OR REPLACE INTO rewards VALUES (?,?,?)", (ctx.guild.id, level, role.id))
        await self.db.commit()
        await ctx.send(view=_view(f"\u2705 Level **{level}** now gives {role.mention}."),
                       allowed_mentions=discord.AllowedMentions.none())

    @l_reward.command(name="remove")
    @_admin()
    async def l_reward_remove(self, ctx, level: int):
        await self.db.execute("DELETE FROM rewards WHERE guild_id=? AND level=?", (ctx.guild.id, level))
        await self.db.commit()
        await ctx.send(view=_view(f"\u2705 Removed the reward for level {level}."))

    @l_reward.command(name="list")
    @_admin()
    async def l_reward_list(self, ctx):
        await self.rewards(ctx)

    # ---- multipliers ----
    @leveling.group(name="multiplier", aliases=["multi"], invoke_without_command=True)
    @_admin()
    async def l_mult(self, ctx):
        await self.l_mult_list(ctx)

    async def _save_mult(self, gid, kind, tid, value):
        if value is None:
            await self.db.execute("DELETE FROM multipliers WHERE guild_id=? AND kind=? AND target_id=?", (gid, kind, tid))
        else:
            await self.db.execute("INSERT OR REPLACE INTO multipliers VALUES (?,?,?,?)", (gid, kind, tid, value))
        await self.db.commit()
        await self._load_lists(gid)

    @l_mult.command(name="set")
    @_admin()
    async def l_mult_set(self, ctx, target: Union[discord.Role, discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel],
                         value: float):
        if not 0 <= value <= 20:
            return await ctx.send(view=_view("\u274c Multiplier must be between 0 and 20."))
        kind = "role" if isinstance(target, discord.Role) else "channel"
        await self._save_mult(ctx.guild.id, kind, target.id, value)
        await ctx.send(view=_view(f"\u2705 {target.mention} now earns **x{value:g}** XP."),
                       allowed_mentions=discord.AllowedMentions.none())

    @l_mult.command(name="server")
    @_admin()
    async def l_mult_server(self, ctx, value: float):
        if not 0 <= value <= 20:
            return await ctx.send(view=_view("\u274c Multiplier must be between 0 and 20."))
        await self._save_mult(ctx.guild.id, "server", 0, value)
        await ctx.send(view=_view(f"\u2705 Server-wide multiplier: **x{value:g}**."))

    @l_mult.command(name="remove")
    @_admin()
    async def l_mult_remove(self, ctx, target: Union[discord.Role, discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel, str]):
        if isinstance(target, str):
            if target.lower() != "server":
                return await ctx.send(view=_view("\u274c Give a role, channel or `server`."))
            await self._save_mult(ctx.guild.id, "server", 0, None)
        else:
            await self._save_mult(ctx.guild.id, "role" if isinstance(target, discord.Role) else "channel", target.id, None)
        await ctx.send(view=_view("\u2705 Multiplier removed."))

    @l_mult.command(name="list")
    @_admin()
    async def l_mult_list(self, ctx):
        _, mult = await self._lists(ctx.guild.id)
        lines = [f"Server: **x{mult['server']:g}**"]
        lines += [f"<@&{rid}>: **x{v:g}**" for rid, v in mult["role"].items()]
        lines += [f"<#{cid}>: **x{v:g}**" for cid, v in mult["channel"].items()]
        await ctx.send(view=_view("### Multipliers\n" + "\n".join(lines)),
                       allowed_mentions=discord.AllowedMentions.none())

    # ---- blacklist ----
    @leveling.group(name="blacklist", aliases=["ignore"], invoke_without_command=True)
    @_admin()
    async def l_bl(self, ctx):
        await self.l_bl_list(ctx)

    @l_bl.command(name="add")
    @_admin()
    async def l_bl_add(self, ctx, target: Union[discord.Member, discord.Role, discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel]):
        kind = "user" if isinstance(target, discord.Member) else "role" if isinstance(target, discord.Role) else "channel"
        await self.db.execute("INSERT OR IGNORE INTO blacklist VALUES (?,?,?)", (ctx.guild.id, kind, target.id))
        await self.db.commit()
        await self._load_lists(ctx.guild.id)
        await ctx.send(view=_view(f"\u2705 {target.mention} no longer earns XP."),
                       allowed_mentions=discord.AllowedMentions.none())

    @l_bl.command(name="remove")
    @_admin()
    async def l_bl_remove(self, ctx, target: Union[discord.Member, discord.Role, discord.TextChannel, discord.VoiceChannel, discord.CategoryChannel]):
        await self.db.execute("DELETE FROM blacklist WHERE guild_id=? AND target_id=?", (ctx.guild.id, target.id))
        await self.db.commit()
        await self._load_lists(ctx.guild.id)
        await ctx.send(view=_view(f"\u2705 {target.mention} earns XP again."),
                       allowed_mentions=discord.AllowedMentions.none())

    @l_bl.command(name="list")
    @_admin()
    async def l_bl_list(self, ctx):
        bl, _ = await self._lists(ctx.guild.id)
        if not any(bl.values()):
            return await ctx.send(view=_view("The XP blacklist is empty."))
        lines = [f"<@{u}>" for u in bl["user"]] + [f"<@&{r}>" for r in bl["role"]] + [f"<#{c}>" for c in bl["channel"]]
        await ctx.send(view=_view("### XP blacklist\n" + "\n".join(lines)),
                       allowed_mentions=discord.AllowedMentions.none())

    @leveling.command(name="testcard", aliases=["testlevelup"])
    @_admin()
    async def l_testcard(self, ctx, member: Optional[discord.Member] = None):
        """Sends the level-up card for a member (default: you) so you can check banner/decoration."""
        member = member or ctx.author
        xp, _, _ = await self.get_user(ctx.guild.id, member.id)
        png = await self.build_levelup_card(member, level_for(xp))
        if png is None:
            return await ctx.send(view=_view("❌ Card failed to render - check the bot console for `[leveling] level-up card failed`."))
        await ctx.send(content=member.mention, file=discord.File(io.BytesIO(png), filename="levelup.png"),
                       allowed_mentions=discord.AllowedMentions(users=True))

    # ---- manual xp ----
    @leveling.command(name="give", aliases=["addxp"])
    @_admin()
    async def l_give(self, ctx, member: discord.Member, amount: int):
        if member.bot or not 1 <= amount <= 10_000_000:
            return await ctx.send(view=_view("\u274c Pick a human and an amount from 1 to 10,000,000."))
        _, new = await self.add_xp(member, amount, channel=ctx.channel)
        await ctx.send(view=_view(f"\u2705 Gave **{fmt_num(amount)} XP** to {member.mention} (now {E['LEVEL']} level {new})."),
                       allowed_mentions=discord.AllowedMentions.none())

    @leveling.command(name="take", aliases=["removexp"])
    @_admin()
    async def l_take(self, ctx, member: discord.Member, amount: int):
        if member.bot or amount < 1:
            return await ctx.send(view=_view("\u274c Pick a human and a positive amount."))
        _, new = await self.add_xp(member, -amount, announce=False)
        await ctx.send(view=_view(f"\u2705 Took **{fmt_num(amount)} XP** from {member.mention} (now {E['LEVEL']} level {new})."),
                       allowed_mentions=discord.AllowedMentions.none())

    @leveling.command(name="setlevel")
    @_admin()
    async def l_setlevel(self, ctx, member: discord.Member, level: int):
        if member.bot or not 0 <= level <= MAX_LEVEL:
            return await ctx.send(view=_view(f"\u274c Pick a human and a level from 0 to {MAX_LEVEL}."))
        await self.set_xp(member, total_xp(level))
        await ctx.send(view=_view(f"\u2705 {member.mention} is now {E['LEVEL']} level **{level}**."),
                       allowed_mentions=discord.AllowedMentions.none())

    @leveling.command(name="reset")
    @_admin()
    async def l_reset(self, ctx, member: discord.Member):
        await self.set_xp(member, 0)
        await self.db.execute("UPDATE users SET messages=0, voice_seconds=0, prestige=0 WHERE guild_id=? AND user_id=?",
                              (ctx.guild.id, member.id))
        await self.db.execute("DELETE FROM period_xp WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id))
        await self.db.commit()
        self.prestige.pop((ctx.guild.id, member.id), None)
        await ctx.send(view=_view(f"\u2705 Reset {member.mention}."), allowed_mentions=discord.AllowedMentions.none())

    @leveling.command(name="resetall")
    @_admin()
    async def l_resetall(self, ctx, confirm: str = ""):
        if confirm.lower() != "confirm":
            return await ctx.send(view=_view(f"\u26a0\ufe0f This deletes **everyone's** XP here. Run `{ctx.prefix}leveling resetall confirm`."))
        await self.db.execute("DELETE FROM users WHERE guild_id=?", (ctx.guild.id,))
        await self.db.execute("DELETE FROM streaks WHERE guild_id=?", (ctx.guild.id,))
        await self.db.execute("DELETE FROM period_xp WHERE guild_id=?", (ctx.guild.id,))
        await self.db.commit()
        for key in [k for k in self.prestige if k[0] == ctx.guild.id]:
            self.prestige.pop(key, None)
        await ctx.send(view=_view("\u2705 All leveling data for this server was reset."))

    # ---- prestige settings ----
    @leveling.group(name="prestige", invoke_without_command=True)
    @_admin()
    async def l_prestige(self, ctx):
        cfg = await self.settings(ctx.guild.id)
        p = ctx.prefix
        async with self.db.execute("SELECT prestige, role_id FROM prestige_roles WHERE guild_id=? ORDER BY prestige", (ctx.guild.id,)) as cur:
            roles = await cur.fetchall()
        rl = ("\n" + "\n".join(f"Prestige **{n}** \u2192 <@&{r}>" for n, r in roles)) if roles else ""
        await ctx.send(view=_view(
            f"### \u2b50 Prestige\n**Max prestige:** {cfg['prestige_max'] or 'off'} \u2022 **Needs level:** {cfg['prestige_level']} "
            f"\u2022 **Bonus:** +{cfg['prestige_bonus']}% XP each{rl}\n"
            f"`{p}leveling prestige max <0-50>` (0 = off) \u2022 `level <n>` \u2022 `bonus <percent>` \u2022 `role <prestige> @role` \u2022 `unrole <prestige>`"),
            allowed_mentions=discord.AllowedMentions.none())

    @l_prestige.command(name="max")
    @_admin()
    async def l_prestige_max(self, ctx, value: int):
        if not 0 <= value <= 50:
            return await ctx.send(view=_view("\u274c Pick 0 (off) to 50."))
        await self.set_setting(ctx.guild.id, prestige_max=value)
        await ctx.send(view=_view("\u2705 Prestige is **off**." if not value else f"\u2705 Max prestige is **{value}**."))

    @l_prestige.command(name="level")
    @_admin()
    async def l_prestige_level(self, ctx, value: int):
        if not 1 <= value <= MAX_LEVEL:
            return await ctx.send(view=_view(f"\u274c Pick 1 to {MAX_LEVEL}."))
        await self.set_setting(ctx.guild.id, prestige_level=value)
        await ctx.send(view=_view(f"\u2705 Members can prestige at level **{value}**."))

    @l_prestige.command(name="bonus")
    @_admin()
    async def l_prestige_bonus(self, ctx, percent: int):
        if not 0 <= percent <= 100:
            return await ctx.send(view=_view("\u274c Pick 0 to 100."))
        await self.set_setting(ctx.guild.id, prestige_bonus=percent)
        await ctx.send(view=_view(f"\u2705 Each prestige now gives **+{percent}% XP**."))

    @l_prestige.command(name="role")
    @_admin()
    async def l_prestige_role(self, ctx, prestige: int, role: discord.Role):
        if not 1 <= prestige <= 50 or role.managed or role.is_default() or role >= ctx.guild.me.top_role:
            return await ctx.send(view=_view("\u274c Pick a prestige 1-50 and a role below mine that isn't managed."))
        await self.db.execute("INSERT OR REPLACE INTO prestige_roles VALUES (?,?,?)", (ctx.guild.id, prestige, role.id))
        await self.db.commit()
        await ctx.send(view=_view(f"\u2705 Prestige **{prestige}** now gives {role.mention}."),
                       allowed_mentions=discord.AllowedMentions.none())

    @l_prestige.command(name="unrole")
    @_admin()
    async def l_prestige_unrole(self, ctx, prestige: int):
        await self.db.execute("DELETE FROM prestige_roles WHERE guild_id=? AND prestige=?", (ctx.guild.id, prestige))
        await self.db.commit()
        await ctx.send(view=_view(f"\u2705 Removed the prestige {prestige} role reward."))

    # ---- events ----
    @leveling.group(name="event", aliases=["events"], invoke_without_command=True)
    @_admin()
    async def l_event(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(f"Start a timed boost: `{p}leveling event start 2 2h Weekend Boost`\n"
                                  f"`{p}leveling event list` \u2022 `{p}leveling event stop [id]`\n"
                                  "-# Time like `30m`, `2h`, `1d12h` (1 minute to 30 days). Multiplier 1.1 to 10."))

    @l_event.command(name="start")
    @_admin()
    async def l_event_start(self, ctx, multiplier: float, duration: str, *, name: str = "XP Event"):
        secs = parse_duration(duration)
        if secs is None:
            return await ctx.send(view=_view("\u274c Use a time like `30m`, `2h` or `1d12h`."))
        try:
            await self.start_event(ctx.guild, multiplier, secs, name, ctx.channel.id)
        except ValueError as exc:
            await ctx.send(view=_view(f"\u274c {exc}"))

    @l_event.command(name="list")
    @_admin()
    async def l_event_list(self, ctx):
        events = await self.active_events(ctx.guild.id)
        if not events:
            return await ctx.send(view=_view("No XP event is running."))
        await ctx.send(view=_view("### Running events\n" + "\n".join(
            f"`{e['id']}` **{discord.utils.escape_markdown(e['name'])}** \u2014 x{e['mult']:g}, ends <t:{e['ends']}:R>" for e in events)))

    @l_event.command(name="stop", aliases=["end"])
    @_admin()
    async def l_event_stop(self, ctx, event_id: Optional[int] = None):
        n = await self.stop_events(ctx.guild.id, event_id)
        await ctx.send(view=_view(f"\u2705 Stopped **{n}** event(s)." if n else "\u274c No matching running event."))

    # ---- seasons ----
    @leveling.group(name="season", invoke_without_command=True)
    @_admin()
    async def l_season(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(f"`{p}leveling season start [time] [name]` e.g. `start 30d Summer` \u2022 `{p}leveling season end`\n"
                                  "-# Seasons track XP separately from total XP. Nothing is reset; the final top 10 is saved."))

    @l_season.command(name="start")
    @_admin()
    async def l_season_start(self, ctx, *, text: str = ""):
        parts = text.split(maxsplit=1)
        secs, name = 0, text
        if parts and (d := parse_duration(parts[0])):
            secs, name = d, (parts[1] if len(parts) > 1 else "")
        if not name.strip():
            async with self.db.execute("SELECT COUNT(*) FROM seasons WHERE guild_id=?", (ctx.guild.id,)) as cur:
                name = f"Season {(await cur.fetchone())[0] + 1}"
        try:
            await self.start_season(ctx.guild, name.strip()[:60], secs, ctx.channel.id)
        except ValueError as exc:
            await ctx.send(view=_view(f"\u274c {exc}"))

    @l_season.command(name="end", aliases=["stop"])
    @_admin()
    async def l_season_end(self, ctx):
        if await self.end_season(ctx.guild) is None:
            await ctx.send(view=_view("\u274c No season is running."))

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        for t in ("users", "streaks", "rewards", "blacklist", "multipliers", "settings", "period_xp", "events", "prestige_roles"):
            await self.db.execute(f"DELETE FROM {t} WHERE guild_id=?", (guild.id,))
        await self.db.execute("DELETE FROM season_results WHERE season_id IN (SELECT id FROM seasons WHERE guild_id=?)", (guild.id,))
        await self.db.execute("DELETE FROM seasons WHERE guild_id=?", (guild.id,))
        await self.db.commit()
        for d in (self.cfg, self.blacklist, self.mult, self.events, self.season_ids):
            d.pop(guild.id, None)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leveling(bot))
