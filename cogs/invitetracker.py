"""Invite Tracker: who invited whom, per server.

Commands (prefix):
  invitetracker setup | enable | disable | logchannel | welcomemsg | minage | config | reset
  invites | inviter | invited | invitecodes | inviteleaderboard | invitelogs | invitestats
  addinvites | removeinvites | resetinvites | resetallinvites
  inviterewards add | remove | list

How a join is matched: the cog keeps a cache of every invite's use count. When a member
joins, the invite list is fetched again and the code whose count went up is the one used.
Single-use invites that vanish right after use and the server's vanity URL are handled too.
This needs the "Manage Server" permission for the bot (to read invites) and the Members
intent (already on).

Counting rules (same as most invite bots):
  real   = joined via the inviter, account old enough, still in the server
  fake   = account younger than `minage` days (or the member invited themselves)
  left   = was a real invite, member has since left
  bonus  = added by staff with `addinvites` (can be negative)
  total  = max(0, real + bonus)   <- this is the number shown and used for rewards
A member is counted once, under whoever invited them last (a rejoin replaces the old row).
"""
from __future__ import annotations

import asyncio
import logging as _logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from vision.emojis import E as _EMGR

log = _logging.getLogger(__name__)

DB_DIR = Path("db")
DB_PATH = DB_DIR / "invitetracker.db"
LEGACY_DB = DB_DIR / "tracker.db"          # invites used to live inside the Tracker cog
BLACK = discord.Colour(0x000000)
NO_PING = discord.AllowedMentions.none()

DEFAULT_MIN_AGE = 7                        # days; accounts younger than this count as fake
PAGE_SIZE = 10
LOG_KEEP_DAYS = 90
MAX_WELCOME_LEN = 500


def ES(key: str) -> str:
    return _EMGR[key.upper()]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ts(iso: str | None) -> str:
    """ISO string -> Discord relative timestamp."""
    try:
        return f"<t:{int(datetime.fromisoformat(iso).timestamp())}:R>"
    except Exception:
        return "unknown"


# --------------------------------------------------------------------------- #
#  Pure helpers (unit-testable, no Discord objects)
# --------------------------------------------------------------------------- #

# invite cache entry: code -> (uses, inviter_id or None, max_uses)
Cache = dict[str, tuple[int, Optional[int], int]]


def detect_used(old: Cache, new: Cache) -> tuple[str | None, int | None]:
    """Work out which invite a new member used.

    Returns (code, inviter_id); (None, None) if no invite explains the join.
    """
    best, best_delta = None, 0
    for code, (uses, _inviter, _max) in new.items():
        delta = uses - old.get(code, (0, None, 0))[0]
        if delta > best_delta:
            best, best_delta = code, delta
    if best:
        return best, new[best][1]

    # A limited-use invite is deleted by Discord the moment its last use is spent, so it is
    # missing from the new list. Match it by "one use left before it was removed".
    for code, (uses, inviter, mx) in old.items():
        if code not in new and mx and uses + 1 >= mx:
            return code, inviter
    return None, None


def clean_total(real: int, bonus: int) -> int:
    return max(0, int(real) + int(bonus))


def render_template(text: str, **vals: str) -> str:
    """Replace {name} placeholders without str.format (so stray braces never crash)."""
    for k, v in vals.items():
        text = text.replace("{" + k + "}", str(v))
    return text


VARIABLES: list[tuple[str, str]] = [
    ("{user}", "mention of the new member"),
    ("{username}", "their username"),
    ("{userid}", "their ID"),
    ("{created}", "account created, relative (3 years ago)"),
    ("{created_date}", "account created, full date and time"),
    ("{age}", "account age in days"),
    ("{inviter}", "mention of who invited them"),
    ("{inviter_name}", "inviter's username"),
    ("{inviter_id}", "inviter's ID"),
    ("{invites}", "inviter's total invites"),
    ("{code}", "invite code that was used"),
    ("{fake}", "yes / no, flagged as a new account"),
    ("{server}", "server name"),
    ("{count}", "member count"),
]
DEFAULT_PREVIEW_MSG = (
    "{user} joined, invited by {inviter} ({invites} invites)\n"
    "Account created {created} ({created_date})"
)


def account_age_days(created_at: datetime) -> int:
    return max(0, (utcnow() - created_at).days)


def join_vars(member: discord.abc.User, guild: discord.Guild, inviter_id: int | None,
              inviter_name: str, code: str | None, invites: int, fake: bool,
              kind: str = "invite") -> dict[str, str]:
    """Every {variable} usable in the join message."""
    stamp = int(member.created_at.timestamp())
    if inviter_id is not None:
        inviter = f"<@{inviter_id}>"
    else:
        inviter = "vanity URL" if kind == "vanity" else "Unknown"
    return {
        "user": member.mention, "username": member.name, "userid": member.id,
        "created": f"<t:{stamp}:R>", "created_date": f"<t:{stamp}:F>",
        "age": account_age_days(member.created_at),
        "inviter": inviter, "inviter_name": inviter_name or inviter,
        "inviter_id": inviter_id or "unknown",
        "invites": invites, "code": code or "unknown",
        "fake": "yes" if fake else "no",
        "server": guild.name, "count": guild.member_count,
    }


def variables_text() -> str:
    return "\n".join(f"`{k}`  {v}" for k, v in VARIABLES)


# --------------------------------------------------------------------------- #
#  Database
# --------------------------------------------------------------------------- #

async def init_db() -> None:
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS it_settings (
                guild_id    INTEGER PRIMARY KEY,
                enabled     INTEGER DEFAULT 1,
                log_channel INTEGER,
                welcome_msg TEXT,
                min_age     INTEGER DEFAULT 7
            );
            CREATE TABLE IF NOT EXISTS it_joins (
                guild_id   INTEGER NOT NULL,
                member_id  INTEGER NOT NULL,
                inviter_id INTEGER NOT NULL,
                code       TEXT,
                joined_at  TEXT NOT NULL,
                fake       INTEGER DEFAULT 0,
                left       INTEGER DEFAULT 0,
                left_at    TEXT,
                PRIMARY KEY (guild_id, member_id)
            );
            CREATE INDEX IF NOT EXISTS it_joins_inviter ON it_joins (guild_id, inviter_id);
            CREATE TABLE IF NOT EXISTS it_logs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                member_id  INTEGER NOT NULL,
                inviter_id INTEGER,
                code       TEXT,
                event      TEXT NOT NULL,
                kind       TEXT,
                ts         TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS it_logs_guild ON it_logs (guild_id, ts);
            CREATE TABLE IF NOT EXISTS it_bonus (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                amount   INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS it_rewards (
                guild_id INTEGER NOT NULL,
                invites  INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                PRIMARY KEY (guild_id, invites)
            );
            CREATE TABLE IF NOT EXISTS it_meta (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
        """)
        cutoff = (utcnow() - timedelta(days=LOG_KEEP_DAYS)).isoformat()
        await db.execute("DELETE FROM it_logs WHERE ts < ?", (cutoff,))
        await db.commit()


async def migrate_legacy() -> None:
    """One-time copy of the invite data the old Tracker cog stored in db/tracker.db."""
    async with aiosqlite.connect(str(DB_PATH)) as db:
        async with db.execute("SELECT value FROM it_meta WHERE key='legacy_migrated'") as cur:
            if await cur.fetchone():
                return
        if LEGACY_DB.exists():
            try:
                async with aiosqlite.connect(str(LEGACY_DB)) as old:
                    async with old.execute(
                        "SELECT guild_id, invited_id, inviter_id, joined_at, fake, left FROM invites"
                    ) as cur:
                        joins = await cur.fetchall()
                    async with old.execute(
                        "SELECT guild_id, invites, role_id FROM invite_rewards"
                    ) as cur:
                        rewards = await cur.fetchall()
                await db.executemany(
                    "INSERT OR IGNORE INTO it_joins (guild_id, member_id, inviter_id, joined_at, fake, left) "
                    "VALUES (?,?,?,?,?,?)", joins)
                await db.executemany(
                    "INSERT OR IGNORE INTO it_rewards (guild_id, invites, role_id) VALUES (?,?,?)", rewards)
            except Exception:
                log.debug("No legacy invite data to migrate", exc_info=True)
        await db.execute("INSERT OR REPLACE INTO it_meta (key, value) VALUES ('legacy_migrated', '1')")
        await db.commit()


async def get_stats(db: aiosqlite.Connection, gid: int, uid: int) -> dict:
    async with db.execute(
        "SELECT COUNT(*), "
        "COALESCE(SUM(fake), 0), "
        "COALESCE(SUM(CASE WHEN fake=0 AND left=1 THEN 1 ELSE 0 END), 0), "
        "COALESCE(SUM(CASE WHEN fake=0 AND left=0 THEN 1 ELSE 0 END), 0) "
        "FROM it_joins WHERE guild_id=? AND inviter_id=?", (gid, uid),
    ) as cur:
        joins, fake, left, real = await cur.fetchone()
    async with db.execute(
        "SELECT amount FROM it_bonus WHERE guild_id=? AND user_id=?", (gid, uid)
    ) as cur:
        row = await cur.fetchone()
    bonus = row[0] if row else 0
    return {"joins": joins, "fake": fake, "left": left, "real": real,
            "bonus": bonus, "total": clean_total(real, bonus)}


# --------------------------------------------------------------------------- #
#  Views
# --------------------------------------------------------------------------- #

def _msg_view(emoji_key: str, text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=BLACK)
    c.add_item(ui.TextDisplay(f"{ES(emoji_key)} {text}"))
    v.add_item(c)
    return v


def _ok(text: str) -> ui.LayoutView:
    return _msg_view("SUCCESS", text)


def _err(text: str) -> ui.LayoutView:
    return _msg_view("ERROR", text)


def _card(title: str, lines: list[str], member: discord.abc.User | None = None,
          footer: str | None = None) -> ui.LayoutView:
    v = ui.LayoutView()
    c = ui.Container(accent_color=BLACK)
    head = ui.TextDisplay(f"{ES('INVITE')} **{title}**")
    if member is not None and getattr(member, "display_avatar", None):
        c.add_item(ui.Section(head, accessory=ui.Thumbnail(
            media=discord.UnfurledMediaItem(url=member.display_avatar.url))))
    else:
        c.add_item(head)
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay("\n".join(lines)))
    if footer:
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(f"-# {footer}"))
    v.add_item(c)
    return v


class _Pager(ui.LayoutView):
    """Paged list with Previous / Next buttons. Only the command author can press them."""

    def __init__(self, author_id: int, title: str, lines: list[str], empty: str,
                 per_page: int = PAGE_SIZE):
        super().__init__(timeout=120)
        self.author_id = author_id
        self.title = title
        self.lines = lines
        self.empty = empty
        self.per_page = per_page
        self.page = 0
        self.message: discord.Message | None = None
        self._dead = False
        self._build()

    @property
    def pages(self) -> int:
        return max(1, -(-len(self.lines) // self.per_page))

    def _build(self) -> None:
        self.clear_items()
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(f"{ES('INVITE')} **{self.title}**"))
        c.add_item(ui.Separator())
        if not self.lines:
            c.add_item(ui.TextDisplay(f"-# {self.empty}"))
        else:
            start = self.page * self.per_page
            c.add_item(ui.TextDisplay("\n".join(self.lines[start:start + self.per_page])))
            c.add_item(ui.Separator(visible=False))
            c.add_item(ui.TextDisplay(
                f"-# Page {self.page + 1}/{self.pages} \u00b7 {len(self.lines)} entries"))
            if self.pages > 1 and not self._dead:
                prev = ui.Button(label="Previous", style=discord.ButtonStyle.secondary,
                                 disabled=self.page == 0)
                nxt = ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                                disabled=self.page >= self.pages - 1)
                prev.callback = self._prev
                nxt.callback = self._next
                c.add_item(ui.ActionRow(prev, nxt))
        self.add_item(c)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the person who ran the command can use these buttons.", ephemeral=True)
            return False
        return True

    async def _prev(self, interaction: discord.Interaction) -> None:
        self.page = max(0, self.page - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction) -> None:
        self.page = min(self.pages - 1, self.page + 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def on_timeout(self) -> None:
        self._dead = True
        self._build()
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                log.debug("Ignored error", exc_info=True)


# --------------------------------------------------------------------------- #
#  Setup panel (select menus + buttons, same look as the premium panels)
# --------------------------------------------------------------------------- #

class _MsgModal(ui.Modal, title="Join / Invite Message"):
    def __init__(self, panel: "InviteSetupView"):
        super().__init__()
        self.panel = panel
        self.text = ui.TextInput(
            label="Message (variables allowed)", style=discord.TextStyle.paragraph,
            max_length=MAX_WELCOME_LEN, required=True,
            default=panel.settings.get("welcome_msg") or None,
            placeholder="{user} joined! Invited by {inviter} ({invites} invites). Account made {created}")
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        await self.panel.cog._set(self.panel.guild.id, welcome_msg=str(self.text.value))
        await self.panel.refresh(interaction)


class InviteSetupView(ui.LayoutView):
    """Interactive Invite Tracker panel: channel, on/off, message, variables, fake-age."""

    AGE_CHOICES = (0, 1, 3, 7, 14, 30)

    def __init__(self, cog: "InviteTracker", author_id: int, guild: discord.Guild, settings: dict):
        super().__init__(timeout=300)
        self.cog, self.author_id, self.guild, self.settings = cog, author_id, guild, settings
        self.show_vars = False
        self.message: discord.Message | None = None
        self._build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the person who opened this panel can use it.", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.settings = await self.cog.settings(self.guild.id)
        self._build()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    def _preview(self) -> str:
        msg = self.settings.get("welcome_msg")
        if not msg:
            return "-# Default card (shows inviter, account created time, invite code, invites)"
        sample = render_template(
            msg, user="@NewUser", username="NewUser", userid="123456789", created="3 years ago",
            created_date="1 Jan 2023, 12:00", age="1100", inviter="@Inviter", inviter_name="Inviter",
            inviter_id="987654321", invites="5", code="abc123", fake="no",
            server=self.guild.name, count=self.guild.member_count)
        return f"```\n{sample[:400]}\n```"

    def _build(self) -> None:
        self.clear_items()
        s = self.settings
        ch = self.guild.get_channel(s["log_channel"]) if s["log_channel"] else None
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(f"## {ES('INVITE')} Invite Tracker Setup"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"{ES('DOT')} **Tracking:** `{'on' if s['enabled'] else 'off'}`\n"
            f"{ES('DOT')} **Channel:** {ch.mention if ch else '`not set`'}\n"
            f"{ES('DOT')} **Fake account age:** younger than `{s['min_age']}` days\n\n"
            f"{ES('INVITE')} **Join Message**\n{self._preview()}"))
        c.add_item(ui.Separator(visible=False))

        if self.show_vars:
            c.add_item(ui.TextDisplay(f"**Variables**\n{variables_text()}"))
            c.add_item(ui.Separator(visible=False))

        sel = ui.ChannelSelect(
            placeholder="1. Pick the invite log channel...", min_values=1, max_values=1,
            channel_types=[discord.ChannelType.text, discord.ChannelType.news])
        sel.callback = self._on_channel
        c.add_item(ui.ActionRow(sel))

        age = ui.Select(
            placeholder="2. Fake account age...", min_values=1, max_values=1,
            options=[discord.SelectOption(
                label="Never mark by age" if d == 0 else f"Younger than {d} day{'s' if d != 1 else ''}",
                value=str(d), default=s["min_age"] == d) for d in self.AGE_CHOICES])
        age.callback = self._on_age
        c.add_item(ui.ActionRow(age))

        toggle = ui.Button(
            label="Turn Off" if s["enabled"] else "Turn On",
            style=discord.ButtonStyle.danger if s["enabled"] else discord.ButtonStyle.success)
        toggle.callback = self._on_toggle
        edit = ui.Button(label="Edit Message", style=discord.ButtonStyle.primary)
        edit.callback = self._on_edit
        reset = ui.Button(label="Reset Message", style=discord.ButtonStyle.secondary,
                          disabled=not s.get("welcome_msg"))
        reset.callback = self._on_reset_msg
        c.add_item(ui.ActionRow(toggle, edit, reset))

        varb = ui.Button(label="Hide Variables" if self.show_vars else "Variables",
                         style=discord.ButtonStyle.secondary)
        varb.callback = self._on_vars
        test = ui.Button(label="Test Join", style=discord.ButtonStyle.secondary)
        test.callback = self._on_test
        close = ui.Button(label="Close", style=discord.ButtonStyle.danger)
        close.callback = self._on_close
        c.add_item(ui.ActionRow(varb, test, close))

        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay("-# Needs Manage Server for the bot  \u2022  Powered by Nex CodeX Development"))
        self.add_item(c)

    # ------------------------------------------------------------ callbacks
    async def _on_channel(self, interaction: discord.Interaction):
        ch = self.guild.get_channel(int(interaction.data["values"][0]))
        if ch is None or not ch.permissions_for(self.guild.me).send_messages:
            return await interaction.response.send_message(
                f"I can't send messages in {ch.mention if ch else 'that channel'}.", ephemeral=True)
        await self.cog._set(self.guild.id, log_channel=ch.id, enabled=1)
        await self.cog._prime(self.guild)
        await self.refresh(interaction)

    async def _on_age(self, interaction: discord.Interaction):
        await self.cog._set(self.guild.id, min_age=int(interaction.data["values"][0]))
        await self.refresh(interaction)

    async def _on_toggle(self, interaction: discord.Interaction):
        on = not self.settings["enabled"]
        await self.cog._set(self.guild.id, enabled=int(on))
        if on:
            await self.cog._prime(self.guild)
        await self.refresh(interaction)

    async def _on_edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_MsgModal(self))

    async def _on_reset_msg(self, interaction: discord.Interaction):
        await self.cog._set(self.guild.id, welcome_msg=None)
        await self.refresh(interaction)

    async def _on_vars(self, interaction: discord.Interaction):
        self.show_vars = not self.show_vars
        await self.refresh(interaction)

    async def _on_test(self, interaction: discord.Interaction):
        me = interaction.user
        msg = self.settings.get("welcome_msg") or DEFAULT_PREVIEW_MSG
        text = render_template(msg, **join_vars(
            me, self.guild, self.guild.me.id, self.guild.me.name, "abc123", 5, False))
        v = ui.LayoutView()
        v.add_item(ui.Container(ui.TextDisplay(text[:3900]), accent_color=BLACK))
        await interaction.response.send_message(view=v, ephemeral=True, allowed_mentions=NO_PING)

    async def _on_close(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(view=_msg_view("SUCCESS", "Invite Tracker panel closed."))

    async def on_timeout(self) -> None:
        if self.message:
            try:
                await self.message.edit(view=_msg_view("DOT", "Panel timed out. Run the command again."))
            except Exception:
                log.debug("Ignored error", exc_info=True)


# --------------------------------------------------------------------------- #
#  Cog
# --------------------------------------------------------------------------- #

class InviteTracker(commands.Cog):
    """Invite tracking: who invited whom, leaderboards, rewards."""

    def __init__(self, bot):
        self.bot = bot
        self.cache: dict[int, Cache] = {}
        self.vanity: dict[int, int] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._settings_cache: dict[int, dict] = {}

    # ------------------------------------------------------------ lifecycle
    async def cog_load(self):
        await init_db()
        await migrate_legacy()

    def _lock(self, gid: int) -> asyncio.Lock:
        return self._locks.setdefault(gid, asyncio.Lock())

    async def _snapshot(self, guild: discord.Guild) -> Cache | None:
        """Current invites of a server, or None if the bot may not read them."""
        try:
            invs = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            return None
        return {i.code: (i.uses or 0, i.inviter.id if i.inviter else None, i.max_uses or 0)
                for i in invs}

    async def _prime(self, guild: discord.Guild) -> None:
        snap = await self._snapshot(guild)
        if snap is not None:
            self.cache[guild.id] = snap
        if "VANITY_URL" in guild.features:
            try:
                v = await guild.vanity_invite()
                if v is not None:
                    self.vanity[guild.id] = v.uses or 0
            except (discord.Forbidden, discord.HTTPException):
                pass

    # ------------------------------------------------------------ settings
    async def settings(self, gid: int) -> dict:
        s = self._settings_cache.get(gid)
        if s is not None:
            return s
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT enabled, log_channel, welcome_msg, min_age FROM it_settings WHERE guild_id=?",
                (gid,),
            ) as cur:
                row = await cur.fetchone()
        s = ({"enabled": bool(row[0]), "log_channel": row[1], "welcome_msg": row[2],
              "min_age": DEFAULT_MIN_AGE if row[3] is None else row[3]}
             if row else
             {"enabled": True, "log_channel": None, "welcome_msg": None, "min_age": DEFAULT_MIN_AGE})
        self._settings_cache[gid] = s
        return s

    async def _set(self, gid: int, **fields) -> None:
        cols = {"enabled", "log_channel", "welcome_msg", "min_age"}
        assert set(fields) <= cols
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("INSERT OR IGNORE INTO it_settings (guild_id) VALUES (?)", (gid,))
            for col, val in fields.items():
                await db.execute(f"UPDATE it_settings SET {col}=? WHERE guild_id=?", (val, gid))
            await db.commit()
        self._settings_cache.pop(gid, None)

    # ------------------------------------------------------------ logging out
    async def _send(self, guild: discord.Guild, view: ui.LayoutView) -> None:
        s = await self.settings(guild.id)
        if s["log_channel"]:
            ch = guild.get_channel(s["log_channel"])
            if ch is not None:
                try:
                    await ch.send(view=view, allowed_mentions=NO_PING)
                except Exception:
                    log.debug("Ignored error", exc_info=True)
                return
        # no channel of our own: fall back to the Logging cog's "invite" log type
        try:
            from cogs.logging import send_log
            await send_log(self.bot, guild.id, "invite", view)
        except Exception:
            log.debug("Ignored error", exc_info=True)

    # ------------------------------------------------------------ listeners
    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self._prime(guild)

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self._prime(guild)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        self.cache.pop(guild.id, None)
        self.vanity.pop(guild.id, None)
        self._settings_cache.pop(guild.id, None)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild is None:
            return
        self.cache.setdefault(invite.guild.id, {})[invite.code] = (
            invite.uses or 0, invite.inviter.id if invite.inviter else None, invite.max_uses or 0)

    # NOTE: on_invite_delete is deliberately not used. A single-use invite is deleted right
    # after its last use, and detect_used() needs the old entry to still be in the cache.

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        guild = member.guild
        if member.bot:
            return
        s = await self.settings(guild.id)
        if not s["enabled"]:
            return

        async with self._lock(guild.id):
            new = await self._snapshot(guild)
            if new is None:
                return                                   # no permission; setup command warns about it
            code, inviter_id = detect_used(self.cache.get(guild.id, {}), new)
            self.cache[guild.id] = new

            kind = "invite"
            if code is None and "VANITY_URL" in guild.features:
                try:
                    v = await guild.vanity_invite()
                    if v is not None and (v.uses or 0) > self.vanity.get(guild.id, v.uses or 0):
                        code, kind = v.code, "vanity"
                    if v is not None:
                        self.vanity[guild.id] = v.uses or 0
                except (discord.Forbidden, discord.HTTPException):
                    pass
            if code is None:
                kind = "unknown"
            elif inviter_id is None and kind == "invite":
                kind = "unknown"                         # e.g. a widget or discovery invite

        now = utcnow().isoformat()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT INTO it_logs (guild_id, member_id, inviter_id, code, event, kind, ts) "
                "VALUES (?,?,?,?,?,?,?)",
                (guild.id, member.id, inviter_id, code, "join", kind, now))
            fake = 0
            st = {"total": 0}
            if kind == "invite" and inviter_id is not None:
                age_days = account_age_days(member.created_at)
                fake = 1 if (age_days < s["min_age"] or inviter_id == member.id) else 0
                await db.execute(
                    "INSERT OR REPLACE INTO it_joins "
                    "(guild_id, member_id, inviter_id, code, joined_at, fake, left, left_at) "
                    "VALUES (?,?,?,?,?,?,0,NULL)",
                    (guild.id, member.id, inviter_id, code, now, fake))
                await db.commit()
                st = await get_stats(db, guild.id, inviter_id)
            else:
                await db.commit()

        inviter_name = ""
        if inviter_id is not None:
            iu = guild.get_member(inviter_id) or self.bot.get_user(inviter_id)
            inviter_name = getattr(iu, "name", "") or ""
        created = int(member.created_at.timestamp())

        if s["welcome_msg"]:
            text = render_template(s["welcome_msg"], **join_vars(
                member, guild, inviter_id, inviter_name, code, st["total"], bool(fake), kind))
            v = ui.LayoutView()
            c = ui.Container(accent_color=BLACK)
            c.add_item(ui.TextDisplay(text[:3900]))
            v.add_item(c)
            await self._send(guild, v)
        elif kind == "invite" and inviter_id is not None:
            await self._send(guild, _card("Member Joined", [
                f"{ES('USER')} **Member:** {member.mention} (`{member.id}`)",
                f"{ES('DOT')} **Invited by:** <@{inviter_id}>",
                f"{ES('DOT')} **Account created:** <t:{created}:F> (<t:{created}:R>)",
                f"{ES('DOT')} **Invite code:** `{code}`",
                f"{ES('DOT')} **Inviter's invites:** **{st['total']}**",
                f"{ES('DOT')} **Flagged fake:** {'yes (new account)' if fake else 'no'}",
            ], member))
        else:
            await self._send(guild, _card("Member Joined", [
                f"{ES('USER')} **Member:** {member.mention} (`{member.id}`)",
                f"{ES('DOT')} **Invited by:** " + (
                    f"vanity URL `{code}`" if kind == "vanity"
                    else "unknown (widget, discovery or an expired invite)"),
                f"{ES('DOT')} **Account created:** <t:{created}:F> (<t:{created}:R>)",
                f"{ES('DOT')} **Members now:** `{guild.member_count}`",
            ], member))
        if kind == "invite" and inviter_id is not None:
            await self._apply_rewards(guild, inviter_id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        guild = member.guild
        now = utcnow().isoformat()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT inviter_id, code FROM it_joins WHERE guild_id=? AND member_id=?",
                (guild.id, member.id),
            ) as cur:
                row = await cur.fetchone()
            await db.execute(
                "UPDATE it_joins SET left=1, left_at=? WHERE guild_id=? AND member_id=?",
                (now, guild.id, member.id))
            await db.execute(
                "INSERT INTO it_logs (guild_id, member_id, inviter_id, code, event, kind, ts) "
                "VALUES (?,?,?,?,?,?,?)",
                (guild.id, member.id, row[0] if row else None, row[1] if row else None,
                 "leave", "invite" if row else "unknown", now))
            await db.commit()
            st = await get_stats(db, guild.id, row[0]) if row else None

        s = await self.settings(guild.id)
        if not s["enabled"]:
            return
        lines = [f"{ES('USER')} **Member:** {member.mention} (`{member.id}`)"]
        if row:
            lines.append(f"{ES('DOT')} **Was invited by:** <@{row[0]}>")
            lines.append(f"{ES('DOT')} **Inviter's invites now:** **{st['total']}**")
        else:
            lines.append(f"{ES('DOT')} **Was invited by:** unknown")
        await self._send(guild, _card("Member Left", lines, member))

    # ------------------------------------------------------------ rewards
    async def _apply_rewards(self, guild: discord.Guild, user_id: int) -> None:
        try:
            async with aiosqlite.connect(str(DB_PATH)) as db:
                st = await get_stats(db, guild.id, user_id)
                async with db.execute(
                    "SELECT role_id FROM it_rewards WHERE guild_id=? AND invites<=?",
                    (guild.id, st["total"]),
                ) as cur:
                    role_ids = [r[0] for r in await cur.fetchall()]
            member = guild.get_member(user_id)
            if member is None or not role_ids:
                return
            roles = [r for r in (guild.get_role(i) for i in role_ids)
                     if r and r not in member.roles and r < guild.me.top_role and not r.managed]
            if roles:
                await member.add_roles(*roles, reason=f"Invite reward ({st['total']} invites)")
        except Exception:
            log.debug("Ignored error", exc_info=True)

    # ------------------------------------------------------------ setup group
    @commands.group(name="invitetracker", aliases=["invtracker", "invitetrack", "invsetup"],
                    invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def invitetracker(self, ctx: commands.Context):
        """Open the Invite Tracker setup panel."""
        s = await self.settings(ctx.guild.id)
        view = InviteSetupView(self, ctx.author.id, ctx.guild, s)
        view.message = await ctx.send(view=view, allowed_mentions=NO_PING)

    @invitetracker.command(name="help", aliases=["commands"])
    async def it_help(self, ctx: commands.Context):
        p = ctx.clean_prefix
        await ctx.send(view=_card("Invite Tracker Commands", [
            f"`{p}invitetracker`  -  interactive setup panel",
            f"`{p}invitetracker setup [#channel]`  -  turn it on and pick the log channel",
            f"`{p}invitetracker enable` / `disable`",
            f"`{p}invitetracker logchannel <#channel|off>`",
            f"`{p}invitetracker welcomemsg <text|reset>`  -  custom join message",
            f"`{p}invitetracker variables`  -  list every {{variable}}",
            f"`{p}invitetracker minage <days>`  -  accounts younger than this count as fake",
            f"`{p}invitetracker config`  -  show settings",
            f"`{p}invitetracker reset confirm`  -  settings and rewards back to default",
        ], footer=f"Stats: {p}invites, {p}inviteleaderboard, {p}invitestats"))

    @invitetracker.command(name="variables", aliases=["vars", "variable"])
    async def it_variables(self, ctx: commands.Context):
        await ctx.send(view=_card("Join Message Variables", [variables_text()],
                                  footer="Use them inside the Edit Message box or welcomemsg"))

    @invitetracker.command(name="setup")
    async def it_setup(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        channel = channel or ctx.channel
        me = ctx.guild.me
        perms = channel.permissions_for(me)
        await self._set(ctx.guild.id, enabled=1, log_channel=channel.id)
        await self._prime(ctx.guild)

        can_read = me.guild_permissions.manage_guild or me.guild_permissions.administrator
        can_post = perms.view_channel and perms.send_messages
        lines = [
            f"{ES('DOT')} **Tracking:** enabled",
            f"{ES('DOT')} **Log channel:** {channel.mention}",
            f"{ES('SUCCESS') if can_read else ES('ERROR')} **Manage Server permission:** "
            + ("ok" if can_read else "MISSING, the bot cannot read invites without it"),
            f"{ES('SUCCESS') if can_post else ES('ERROR')} **Send messages in log channel:** "
            + ("ok" if can_post else "MISSING"),
            f"{ES('DOT')} **Fake account age:** younger than `{(await self.settings(ctx.guild.id))['min_age']}` days",
        ]
        p = ctx.clean_prefix
        await ctx.send(view=_card("Invite Tracker Ready" if can_read and can_post else "Invite Tracker: fix needed",
                                  lines,
                                  footer=f"Invites made from now on are tracked. Try {p}invites"))

    @invitetracker.command(name="enable", aliases=["on"])
    async def it_enable(self, ctx: commands.Context):
        await self._set(ctx.guild.id, enabled=1)
        await self._prime(ctx.guild)
        await ctx.send(view=_ok("Invite tracking is **on**."))

    @invitetracker.command(name="disable", aliases=["off"])
    async def it_disable(self, ctx: commands.Context):
        await self._set(ctx.guild.id, enabled=0)
        await ctx.send(view=_ok("Invite tracking is **off**. Existing data is kept."))

    @invitetracker.command(name="logchannel", aliases=["channel", "log"])
    async def it_logchannel(self, ctx: commands.Context, channel: str):
        if channel.lower() in ("off", "none", "reset", "remove"):
            await self._set(ctx.guild.id, log_channel=None)
            return await ctx.send(view=_ok("Log channel removed. Logs go to the Logging module's invite channel, if set."))
        try:
            ch = await commands.TextChannelConverter().convert(ctx, channel)
        except commands.BadArgument:
            return await ctx.send(view=_err("I couldn't find that text channel."))
        if not ch.permissions_for(ctx.guild.me).send_messages:
            return await ctx.send(view=_err(f"I can't send messages in {ch.mention}."))
        await self._set(ctx.guild.id, log_channel=ch.id)
        await ctx.send(view=_ok(f"Invite logs will be sent to {ch.mention}."))

    @invitetracker.command(name="welcomemsg", aliases=["welcome", "joinmsg"])
    async def it_welcomemsg(self, ctx: commands.Context, *, text: str):
        if text.lower() in ("reset", "default", "off", "none"):
            await self._set(ctx.guild.id, welcome_msg=None)
            return await ctx.send(view=_ok("Join message reset to the default card."))
        if len(text) > MAX_WELCOME_LEN:
            return await ctx.send(view=_err(f"Keep it under {MAX_WELCOME_LEN} characters."))
        await self._set(ctx.guild.id, welcome_msg=text)
        preview = render_template(text, **join_vars(
            ctx.author, ctx.guild, ctx.me.id, ctx.me.name, "abc123", 5, False))
        v = _ok("Join message saved. Preview:")
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(preview))
        v.add_item(c)
        v.add_item(ui.Container(ui.TextDisplay(
            f"-# More: `{ctx.clean_prefix}invitetracker variables`"),
            accent_color=BLACK))
        await ctx.send(view=v, allowed_mentions=NO_PING)

    @invitetracker.command(name="minage", aliases=["fakeage"])
    async def it_minage(self, ctx: commands.Context, days: int):
        if not 0 <= days <= 365:
            return await ctx.send(view=_err("Days must be between 0 and 365 (0 = never mark by age)."))
        await self._set(ctx.guild.id, min_age=days)
        await ctx.send(view=_ok(
            f"Accounts younger than **{days}** days will count as fake invites." if days
            else "Accounts are no longer marked fake by age."))

    @invitetracker.command(name="config", aliases=["settings", "status"])
    async def it_config(self, ctx: commands.Context):
        s = await self.settings(ctx.guild.id)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute("SELECT COUNT(*) FROM it_rewards WHERE guild_id=?", (ctx.guild.id,)) as cur:
                n_rewards = (await cur.fetchone())[0]
        can_read = ctx.guild.me.guild_permissions.manage_guild or ctx.guild.me.guild_permissions.administrator
        await ctx.send(view=_card("Invite Tracker Settings", [
            f"{ES('DOT')} **Tracking:** {'on' if s['enabled'] else 'off'}",
            f"{ES('DOT')} **Log channel:** " + (f"<#{s['log_channel']}>" if s["log_channel"] else "not set"),
            f"{ES('DOT')} **Fake account age:** `{s['min_age']}` days",
            f"{ES('DOT')} **Join message:** " + ("custom" if s["welcome_msg"] else "default"),
            f"{ES('DOT')} **Rewards:** `{n_rewards}`",
            f"{ES('DOT')} **Bot can read invites:** {'yes' if can_read else 'NO (needs Manage Server)'}",
        ]), allowed_mentions=NO_PING)

    @invitetracker.command(name="reset")
    async def it_reset(self, ctx: commands.Context, confirm: str = ""):
        if confirm.lower() != "confirm":
            return await ctx.send(view=_err(
                f"This resets settings and rewards to default (counts are kept). "
                f"Run `{ctx.clean_prefix}invitetracker reset confirm` to continue."))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM it_settings WHERE guild_id=?", (ctx.guild.id,))
            await db.execute("DELETE FROM it_rewards WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        self._settings_cache.pop(ctx.guild.id, None)
        await ctx.send(view=_ok("Invite tracker settings and rewards were reset."))

    # ------------------------------------------------------------ user commands
    @commands.command(name="invites", aliases=["in", "invs", "invitecount"])
    @commands.guild_only()
    async def invites(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """Invite stats of a user: total, joins, left, fake, bonus."""
        member = member or ctx.author
        async with aiosqlite.connect(str(DB_PATH)) as db:
            st = await get_stats(db, ctx.guild.id, member.id)
        await ctx.send(view=_card("Invites", [
            f"{ES('USER')} **User:** {member.mention}",
            f"{ES('DOT')} **Total invites:** `{st['total']}`",
            f"{ES('DOT')} **Joins:** `{st['joins']}`  \u00b7  **Left:** `{st['left']}`  \u00b7  "
            f"**Fake:** `{st['fake']}`  \u00b7  **Bonus:** `{st['bonus']}`",
        ], member), allowed_mentions=NO_PING)

    @commands.command(name="inviter", aliases=["whoinvited", "invitedby"])
    @commands.guild_only()
    async def inviter(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """Who invited a user."""
        member = member or ctx.author
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT inviter_id, code, joined_at, fake FROM it_joins WHERE guild_id=? AND member_id=?",
                (ctx.guild.id, member.id),
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return await ctx.send(view=_card("Inviter", [
                f"{ES('USER')} **User:** {member.mention}",
                f"{ES('DOT')} **Invited by:** unknown (joined before tracking, via vanity URL, or unknown invite)",
            ], member), allowed_mentions=NO_PING)
        lines = [
            f"{ES('USER')} **User:** {member.mention}",
            f"{ES('DOT')} **Invited by:** <@{row[0]}>",
            f"{ES('DOT')} **Invite code:** `{row[1] or 'unknown'}`",
            f"{ES('DOT')} **Joined:** {ts(row[2])}",
        ]
        if row[3]:
            lines.append(f"{ES('DOT')} **Flagged fake:** yes")
        await ctx.send(view=_card("Inviter", lines, member), allowed_mentions=NO_PING)

    @commands.command(name="invited", aliases=["invitedlist", "myinvited"])
    @commands.guild_only()
    async def invited(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """List of the people a user invited."""
        member = member or ctx.author
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT member_id, joined_at, fake, left FROM it_joins "
                "WHERE guild_id=? AND inviter_id=? ORDER BY joined_at DESC",
                (ctx.guild.id, member.id),
            ) as cur:
                rows = await cur.fetchall()
        lines = []
        for i, (mid, joined, fake, left) in enumerate(rows, 1):
            tag = "fake" if fake else ("left" if left else "active")
            lines.append(f"`{i}.` <@{mid}> \u00b7 `{tag}` \u00b7 {ts(joined)}")
        pager = _Pager(ctx.author.id, f"Invited by {member.display_name}", lines,
                       f"{member.display_name} hasn't invited anyone yet.")
        pager.message = await ctx.send(view=pager, allowed_mentions=NO_PING)

    @commands.command(name="invitecodes", aliases=["invitelinks", "mycodes"])
    @commands.guild_only()
    async def invitecodes(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """Active invite links of a user and how often each was used."""
        member = member or ctx.author
        try:
            invs = await ctx.guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            return await ctx.send(view=_err("I need the **Manage Server** permission to read invite links."))
        mine = sorted((i for i in invs if i.inviter and i.inviter.id == member.id),
                      key=lambda i: i.uses or 0, reverse=True)
        lines = []
        for i in mine:
            extra = []
            if i.max_uses:
                extra.append(f"max {i.max_uses}")
            if i.expires_at:
                extra.append(f"expires <t:{int(i.expires_at.timestamp())}:R>")
            ch = f" in {i.channel.mention}" if i.channel else ""
            lines.append(f"`{i.code}` \u00b7 **{i.uses or 0}** uses{ch}"
                         + (f" \u00b7 {', '.join(extra)}" if extra else ""))
        pager = _Pager(ctx.author.id, f"Invite codes of {member.display_name}", lines,
                       f"{member.display_name} has no active invite links.")
        pager.message = await ctx.send(view=pager, allowed_mentions=NO_PING)

    @commands.command(name="inviteleaderboard", aliases=["invitetop", "invlb", "topinviters", "ilb"])
    @commands.guild_only()
    async def inviteleaderboard(self, ctx: commands.Context):
        """Top inviters of this server."""
        gid = ctx.guild.id
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT inviter_id, "
                "SUM(CASE WHEN fake=0 AND left=0 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN fake=0 AND left=1 THEN 1 ELSE 0 END), "
                "SUM(fake) FROM it_joins WHERE guild_id=? GROUP BY inviter_id", (gid,),
            ) as cur:
                agg = {r[0]: [r[1], r[2], r[3]] for r in await cur.fetchall()}
            async with db.execute("SELECT user_id, amount FROM it_bonus WHERE guild_id=?", (gid,)) as cur:
                bonus = dict(await cur.fetchall())
        rows = []
        for uid in set(agg) | set(bonus):
            real, left, fake = agg.get(uid, [0, 0, 0])
            total = clean_total(real, bonus.get(uid, 0))
            if total or left or fake:
                rows.append((uid, total, left, fake))
        rows.sort(key=lambda r: (-r[1], -r[2], r[0]))
        medals = ["\U0001f947", "\U0001f948", "\U0001f949"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{uid}> \u00b7 **{total}** invites "
                 f"(-# {left} left, {fake} fake)"
                 for i, (uid, total, left, fake) in enumerate(rows)]
        pager = _Pager(ctx.author.id, f"Invite Leaderboard \u00b7 {ctx.guild.name}", lines,
                       "No invites tracked yet.")
        pager.message = await ctx.send(view=pager, allowed_mentions=NO_PING)

    @commands.command(name="invitelogs", aliases=["invlogs", "invitehistory"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def invitelogs(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        """Recent join/leave history (whole server, or one user)."""
        async with aiosqlite.connect(str(DB_PATH)) as db:
            if member:
                q = ("SELECT member_id, inviter_id, code, event, kind, ts FROM it_logs "
                     "WHERE guild_id=? AND (member_id=? OR inviter_id=?) ORDER BY id DESC LIMIT 100")
                args = (ctx.guild.id, member.id, member.id)
            else:
                q = ("SELECT member_id, inviter_id, code, event, kind, ts FROM it_logs "
                     "WHERE guild_id=? ORDER BY id DESC LIMIT 100")
                args = (ctx.guild.id,)
            async with db.execute(q, args) as cur:
                rows = await cur.fetchall()
        lines = []
        for mid, inv, code, event, kind, when in rows:
            who = f"<@{inv}>" if inv else ("vanity URL" if kind == "vanity" else "unknown")
            if event == "join":
                lines.append(f"{ES('JOIN')} <@{mid}> joined via `{code or '?'}` by {who} \u00b7 {ts(when)}")
            else:
                lines.append(f"{ES('LEAVE')} <@{mid}> left (invited by {who}) \u00b7 {ts(when)}")
        title = f"Invite Logs \u00b7 {member.display_name}" if member else "Invite Logs"
        pager = _Pager(ctx.author.id, title, lines, "No invite history yet.")
        pager.message = await ctx.send(view=pager, allowed_mentions=NO_PING)

    @commands.command(name="invitestats", aliases=["invstats", "invitesinfo"])
    @commands.guild_only()
    async def invitestats(self, ctx: commands.Context):
        """Server-wide invite numbers."""
        gid = ctx.guild.id
        day = (utcnow() - timedelta(days=1)).isoformat()
        week = (utcnow() - timedelta(days=7)).isoformat()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT COUNT(*), COALESCE(SUM(fake),0), "
                "COALESCE(SUM(CASE WHEN fake=0 AND left=1 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN fake=0 AND left=0 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN joined_at>=? THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN joined_at>=? THEN 1 ELSE 0 END),0), "
                "COUNT(DISTINCT inviter_id) FROM it_joins WHERE guild_id=?", (day, week, gid),
            ) as cur:
                joins, fake, left, real, d1, d7, inviters = await cur.fetchone()
            async with db.execute("SELECT COALESCE(SUM(amount),0) FROM it_bonus WHERE guild_id=?", (gid,)) as cur:
                bonus = (await cur.fetchone())[0]
            async with db.execute(
                "SELECT COUNT(*) FROM it_logs WHERE guild_id=? AND event='join' AND kind!='invite'", (gid,)
            ) as cur:
                untracked = (await cur.fetchone())[0]
            async with db.execute(
                "SELECT inviter_id, COUNT(*) c FROM it_joins WHERE guild_id=? AND fake=0 AND left=0 "
                "GROUP BY inviter_id ORDER BY c DESC LIMIT 1", (gid,),
            ) as cur:
                top = await cur.fetchone()
        await ctx.send(view=_card(f"Invite Stats \u00b7 {ctx.guild.name}", [
            f"{ES('DOT')} **Tracked joins:** `{joins}`",
            f"{ES('DOT')} **Active real invites:** `{real}`",
            f"{ES('DOT')} **Left:** `{left}`  \u00b7  **Fake:** `{fake}`  \u00b7  **Bonus given:** `{bonus}`",
            f"{ES('DOT')} **Joins last 24h:** `{d1}`  \u00b7  **last 7 days:** `{d7}`",
            f"{ES('DOT')} **People who invited:** `{inviters}`",
            f"{ES('DOT')} **Vanity / unknown joins:** `{untracked}`",
            f"{ES('DOT')} **Top inviter:** " + (f"<@{top[0]}> (`{top[1]}`)" if top else "none yet"),
        ]), allowed_mentions=NO_PING)

    # ------------------------------------------------------------ admin manage
    @commands.command(name="addinvites", aliases=["addinv", "giveinvites"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def addinvites(self, ctx: commands.Context, member: discord.Member, amount: int):
        """Give bonus invites to a user."""
        if not 1 <= amount <= 100000:
            return await ctx.send(view=_err("Amount must be between 1 and 100000."))
        await self._bonus(ctx.guild.id, member.id, amount)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            st = await get_stats(db, ctx.guild.id, member.id)
        await ctx.send(view=_ok(f"Added **{amount}** bonus invites to {member.mention}. "
                                f"They now have **{st['total']}**."), allowed_mentions=NO_PING)
        await self._apply_rewards(ctx.guild, member.id)

    @commands.command(name="removeinvites", aliases=["removeinv", "takeinvites"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def removeinvites(self, ctx: commands.Context, member: discord.Member, amount: int):
        """Remove bonus invites from a user."""
        if not 1 <= amount <= 100000:
            return await ctx.send(view=_err("Amount must be between 1 and 100000."))
        await self._bonus(ctx.guild.id, member.id, -amount)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            st = await get_stats(db, ctx.guild.id, member.id)
        await ctx.send(view=_ok(f"Removed **{amount}** invites from {member.mention}. "
                                f"They now have **{st['total']}**."), allowed_mentions=NO_PING)

    async def _bonus(self, gid: int, uid: int, delta: int) -> None:
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT INTO it_bonus (guild_id, user_id, amount) VALUES (?,?,?) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET amount = amount + excluded.amount",
                (gid, uid, delta))
            await db.commit()

    @commands.command(name="resetinvites", aliases=["resetinv", "clearinvites"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def resetinvites(self, ctx: commands.Context, member: discord.Member):
        """Reset the invite data of one user."""
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM it_joins WHERE guild_id=? AND inviter_id=?", (ctx.guild.id, member.id))
            await db.execute("DELETE FROM it_bonus WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id))
            await db.commit()
        await ctx.send(view=_ok(f"Invite data of {member.mention} was reset."), allowed_mentions=NO_PING)

    @commands.command(name="resetallinvites", aliases=["resetallinv", "clearallinvites"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def resetallinvites(self, ctx: commands.Context, confirm: str = ""):
        """Reset invite data of everyone in this server."""
        if confirm.lower() != "confirm":
            return await ctx.send(view=_err(
                f"This deletes **all** invite counts, bonus invites and history of this server. "
                f"Run `{ctx.clean_prefix}resetallinvites confirm` to continue."))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            for table in ("it_joins", "it_bonus", "it_logs"):
                await db.execute(f"DELETE FROM {table} WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        await ctx.send(view=_ok("All invite data of this server was reset."))

    # ------------------------------------------------------------ rewards
    @commands.group(name="inviterewards", aliases=["invitereward", "invreward", "invrewards", "invrw"],
                    invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def inviterewards(self, ctx: commands.Context):
        """Give a role automatically when someone reaches N invites."""
        p = ctx.clean_prefix
        await ctx.send(view=_card("Invite Rewards", [
            f"`{p}inviterewards add <invites> @role`  -  give the role at N invites",
            f"`{p}inviterewards remove <invites>`",
            f"`{p}inviterewards list`",
        ], footer="Roles are given automatically when a member reaches the number. They are not taken back."))

    @inviterewards.command(name="add", aliases=["set"])
    async def ir_add(self, ctx: commands.Context, invites: int, role: discord.Role):
        if invites < 1:
            return await ctx.send(view=_err("Invites must be 1 or more."))
        if role >= ctx.guild.me.top_role or role.managed or role.is_default():
            return await ctx.send(view=_err(
                "I can't give that role (it is above my highest role, managed, or @everyone)."))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("INSERT OR REPLACE INTO it_rewards (guild_id, invites, role_id) VALUES (?,?,?)",
                             (ctx.guild.id, invites, role.id))
            await db.commit()
        await ctx.send(view=_ok(f"Members get {role.mention} at **{invites}** invites."),
                       allowed_mentions=NO_PING)

    @inviterewards.command(name="remove", aliases=["delete"])
    async def ir_remove(self, ctx: commands.Context, invites: int):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute("DELETE FROM it_rewards WHERE guild_id=? AND invites=?", (ctx.guild.id, invites))
            await db.commit()
        if cur.rowcount:
            await ctx.send(view=_ok(f"Removed the reward for **{invites}** invites."))
        else:
            await ctx.send(view=_err(f"No reward is set for **{invites}** invites."))

    @inviterewards.command(name="list")
    async def ir_list(self, ctx: commands.Context):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT invites, role_id FROM it_rewards WHERE guild_id=? ORDER BY invites", (ctx.guild.id,)
            ) as cur:
                rows = await cur.fetchall()
        lines = [f"{ES('DOT')} **{n}** invites \u2192 <@&{r}>" for n, r in rows]
        pager = _Pager(ctx.author.id, "Invite Rewards", lines, "No invite rewards set.")
        pager.message = await ctx.send(view=pager, allowed_mentions=NO_PING)


async def setup(bot):
    await bot.add_cog(InviteTracker(bot))
