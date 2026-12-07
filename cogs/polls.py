"""
Polls
=====
Button-voting polls that survive restarts.

Slash:   /poll question option1 option2 [... option10] [duration] [choices] [anonymous]
Prefix:  poll <question> | <option 1> | <option 2> ... [--time 1h] [--multi 3] [--anon]
         poll <question>                      -> quick Yes / No poll
         endpoll [message id | reply]         -> close a poll early (or use the End poll button)
         polls                                -> active polls in this server

Features: 2-10 options, single or multi choice, click again to un-vote, clear-my-vote button,
anonymous or public ("Who voted" list), optional timer, live bars, winner / tie summary when it ends.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import app_commands, ui
from discord.ext import commands, tasks

from utils import emojis as E
from utils.ui import action_container, denied_container, info_container
from utils.result_settings import ResultSettingsView, deliver

log = logging.getLogger("zorwyn.polls")

DB_PATH = Path("db") / "polls.db"
ACCENT = discord.Colour(0x000000)
NO_PINGS = discord.AllowedMentions.none()

BAR = 12
MIN_OPTIONS = 2
MAX_OPTIONS = 10
MAX_QUESTION = 200
MAX_OPTION = 70
MIN_SECONDS = 60
MAX_SECONDS = 30 * 24 * 3600

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_FLAG_TIME = re.compile(r"--(?:time|duration|d)\s+(\S+)", re.I)
_FLAG_MULTI = re.compile(r"--(?:multi|choices|max)\s+(\d+)", re.I)
_FLAG_ANON = re.compile(r"--(?:anon|anonymous)\b", re.I)


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #

def _msg(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


def _g(row, key: str, default=None):
    """Read a key from an aiosqlite.Row or a dict."""
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _bar(n: int, total: int) -> str:
    if not total or not n:
        filled = 0
    else:
        filled = min(BAR, max(1, round(BAR * n / total)))
    return "\u25B0" * filled + "\u25B1" * (BAR - filled)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse_duration(text: str) -> Optional[timedelta]:
    """'30m', '2h', '1d12h', '90' (minutes) -> timedelta, or None if it doesn't parse."""
    text = (text or "").strip().lower().replace(" ", "")
    if not text:
        return None
    pos = total = 0
    for m in re.finditer(r"(\d+)([smhdw]?)", text):
        if m.start() != pos:
            return None
        total += int(m.group(1)) * _UNITS[m.group(2) or "m"]
        pos = m.end()
    if pos != len(text) or total <= 0:
        return None
    return timedelta(seconds=total)


def _summary(options: list[str], counts: list[int], voters: int) -> str:
    top = max(counts) if counts else 0
    if not voters or not top:
        return f"{E.STATS} **Poll ended** - nobody voted."
    winners = [discord.utils.escape_markdown(options[i]) for i, c in enumerate(counts) if c == top]
    pct = round(100 * top / voters)
    if len(winners) == 1:
        return f"{E.TROPHY} **Poll ended** - **{winners[0]}** wins with **{top}** vote{'s' if top != 1 else ''} ({pct}%)."
    return (f"{E.TROPHY} **Poll ended** - it's a tie between {', '.join(f'**{w}**' for w in winners)} "
            f"with **{top}** vote{'s' if top != 1 else ''} each.")


def build_poll(poll, counts: list[int], voters: int, *, closed: bool) -> ui.LayoutView:
    options = json.loads(poll["options"])
    max_choices = int(_g(poll, "max_choices", 1))
    anonymous = bool(_g(poll, "anonymous", 0))
    ends_at = _g(poll, "ends_at")
    top = max(counts) if counts else 0

    lines = []
    for i, opt in enumerate(options):
        c = counts[i]
        pct = round(100 * c / voters) if voters else 0
        crown = f" {E.TROPHY}" if closed and top and c == top else ""
        lines.append(f"**{i + 1}. {discord.utils.escape_markdown(opt)}**{crown}\n{_bar(c, voters)}  {c} ({pct}%)")

    mode = "Single choice" if max_choices == 1 else f"Up to {max_choices} choices"
    parts = [f"{voters} voter{'s' if voters != 1 else ''}", mode, "Anonymous" if anonymous else "Public votes"]
    if closed:
        parts.append("Poll closed")
    elif ends_at:
        parts.append(f"Ends <t:{int(datetime.fromisoformat(ends_at).timestamp())}:R>")
    parts.append(f"By <@{poll['author_id']}>")

    c = ui.Container(accent_color=ACCENT)
    c.add_item(ui.TextDisplay(f"## {E.STATS} {discord.utils.escape_markdown(poll['question'])}"))
    c.add_item(ui.Separator(visible=True))
    c.add_item(ui.TextDisplay("\n\n".join(lines)))
    c.add_item(ui.Separator(visible=True))
    c.add_item(ui.TextDisplay("-# " + " \u2022 ".join(parts)))

    if not closed:
        buttons = [PollButton(str(i), opt, len(options)) for i, opt in enumerate(options)]
        for k in range(0, len(buttons), 5):
            c.add_item(ui.ActionRow(*buttons[k:k + 5]))
        controls = [PollButton("clear")]
        if not anonymous:
            controls.append(PollButton("voters"))
        controls.append(PollButton("end"))
        c.add_item(ui.ActionRow(*controls))

    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v


class PollButton(ui.DynamicItem[ui.Button], template=r"poll:(?P<k>\d+|clear|voters|end)"):
    """key = option index ('0'..'9') or 'clear' / 'voters' / 'end'."""

    def __init__(self, key: str, label: str = "", total: int = 0):
        if key.isdigit():
            text = f"{int(key) + 1}. {_clip(label, 28 if total <= 5 else 12)}" if label else str(int(key) + 1)
            button = ui.Button(style=discord.ButtonStyle.secondary, label=text[:80], custom_id=f"poll:{key}")
        elif key == "clear":
            button = ui.Button(style=discord.ButtonStyle.secondary, label="Clear my vote", custom_id="poll:clear")
        elif key == "voters":
            button = ui.Button(style=discord.ButtonStyle.secondary, label="Who voted", custom_id="poll:voters")
        else:
            button = ui.Button(style=discord.ButtonStyle.danger, label="End poll", custom_id="poll:end")
        super().__init__(button)
        self.key = key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match):
        return cls(match["k"])

    async def callback(self, interaction: discord.Interaction):
        cog: Optional[Polls] = interaction.client.get_cog("Polls")
        if cog:
            await cog.handle_button(interaction, self.key)


# --------------------------------------------------------------------------- #
#  Cog
# --------------------------------------------------------------------------- #

class Polls(commands.Cog):
    """Polls."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()
        self._ids: set[int] = set()

    async def cog_load(self):
        DB_PATH.parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS polls (
                message_id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL, guild_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL, question TEXT NOT NULL, options TEXT NOT NULL,
                ends_at TEXT, closed INTEGER NOT NULL DEFAULT 0,
                max_choices INTEGER NOT NULL DEFAULT 1, anonymous INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS poll_votes (
                message_id INTEGER NOT NULL, user_id INTEGER NOT NULL, option INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id, option)
            );
        """)
        # Upgrade polls made by the older version of this cog
        cur = await self.db.execute("PRAGMA table_info(polls)")
        cols = {r["name"] for r in await cur.fetchall()}
        if "max_choices" not in cols:
            await self.db.execute("ALTER TABLE polls ADD COLUMN max_choices INTEGER NOT NULL DEFAULT 1")
        if "anonymous" not in cols:
            await self.db.execute("ALTER TABLE polls ADD COLUMN anonymous INTEGER NOT NULL DEFAULT 0")
        cur = await self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='votes'")
        if await cur.fetchone():
            await self.db.execute(
                "INSERT OR IGNORE INTO poll_votes (message_id, user_id, option) "
                "SELECT message_id, user_id, option FROM votes")
            await self.db.execute("DROP TABLE votes")
        await self.db.commit()
        cur = await self.db.execute("SELECT message_id FROM polls")
        self._ids = {r[0] for r in await cur.fetchall()}

        self.bot.add_dynamic_items(PollButton)
        self.closer.start()

    async def cog_unload(self):
        self.closer.cancel()
        self.bot.remove_dynamic_items(PollButton)
        if self.db:
            await self.db.close()
            self.db = None

    # ----------------------------------------------------------------- data
    async def _poll(self, message_id: int) -> Optional[aiosqlite.Row]:
        cur = await self.db.execute("SELECT * FROM polls WHERE message_id=?", (message_id,))
        return await cur.fetchone()

    async def _tally(self, message_id: int, n: int) -> tuple[list[int], int]:
        cur = await self.db.execute(
            "SELECT option, COUNT(*) c FROM poll_votes WHERE message_id=? GROUP BY option", (message_id,))
        counts = [0] * n
        for r in await cur.fetchall():
            if 0 <= r["option"] < n:
                counts[r["option"]] = r["c"]
        cur = await self.db.execute(
            "SELECT COUNT(DISTINCT user_id) FROM poll_votes WHERE message_id=?", (message_id,))
        voters = (await cur.fetchone())[0]
        return counts, voters

    async def _render(self, poll, *, closed: bool = False) -> ui.LayoutView:
        n = len(json.loads(poll["options"]))
        counts, voters = await self._tally(poll["message_id"], n)
        return build_poll(poll, counts, voters, closed=closed)

    async def _store(self, msg: discord.Message, row: dict) -> None:
        await self.db.execute(
            "INSERT INTO polls (message_id, channel_id, guild_id, author_id, question, options, ends_at, "
            "max_choices, anonymous) VALUES (?,?,?,?,?,?,?,?,?)",
            (msg.id, msg.channel.id, row["guild_id"], row["author_id"], row["question"], row["options"],
             row["ends_at"], row["max_choices"], row["anonymous"]))
        await self.db.commit()
        self._ids.add(msg.id)

    # ------------------------------------------------------------- listeners
    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        if self.db is None or payload.message_id not in self._ids:
            return
        self._ids.discard(payload.message_id)
        await self.db.execute("DELETE FROM polls WHERE message_id=?", (payload.message_id,))
        await self.db.execute("DELETE FROM poll_votes WHERE message_id=?", (payload.message_id,))
        await self.db.commit()

    # --------------------------------------------------------------- buttons
    async def handle_button(self, interaction: discord.Interaction, key: str):
        poll = await self._poll(interaction.message.id) if interaction.message else None
        if not poll or poll["closed"]:
            return await interaction.response.send_message(view=_msg(f"{E.DENIED} This poll is closed."), ephemeral=True)
        if key.isdigit():
            return await self._vote(interaction, poll, int(key))
        if key == "clear":
            return await self._clear(interaction, poll)
        if key == "voters":
            return await self._voters(interaction, poll)
        return await self._end(interaction, poll)

    async def _vote(self, interaction: discord.Interaction, poll, index: int):
        options = json.loads(poll["options"])
        if index >= len(options):
            return await interaction.response.send_message(view=_msg(f"{E.DENIED} That option doesn't exist."), ephemeral=True)
        max_choices = int(_g(poll, "max_choices", 1))
        mid, uid = poll["message_id"], interaction.user.id
        name = discord.utils.escape_markdown(options[index])

        async with self._lock:
            cur = await self.db.execute("SELECT option FROM poll_votes WHERE message_id=? AND user_id=?", (mid, uid))
            mine = {r[0] for r in await cur.fetchall()}
            if index in mine:
                await self.db.execute("DELETE FROM poll_votes WHERE message_id=? AND user_id=? AND option=?",
                                      (mid, uid, index))
                note = f"{E.SUCCESS} Vote removed from **{name}**."
            elif max_choices == 1:
                await self.db.execute("DELETE FROM poll_votes WHERE message_id=? AND user_id=?", (mid, uid))
                await self.db.execute("INSERT INTO poll_votes (message_id, user_id, option) VALUES (?,?,?)",
                                      (mid, uid, index))
                note = (f"{E.SUCCESS} Vote changed to **{name}**." if mine
                        else f"{E.SUCCESS} You voted for **{name}**.")
            elif len(mine) >= max_choices:
                return await interaction.response.send_message(
                    view=_msg(f"{E.DENIED} You can pick up to **{max_choices}** options. "
                              f"Click one of your choices again to remove it first."),
                    ephemeral=True)
            else:
                await self.db.execute("INSERT INTO poll_votes (message_id, user_id, option) VALUES (?,?,?)",
                                      (mid, uid, index))
                note = f"{E.SUCCESS} You voted for **{name}** ({len(mine) + 1}/{max_choices})."
            await self.db.commit()

        await interaction.response.edit_message(view=await self._render(poll))
        try:
            await interaction.followup.send(view=_msg(note), ephemeral=True)
        except discord.HTTPException:
            pass

    async def _clear(self, interaction: discord.Interaction, poll):
        async with self._lock:
            cur = await self.db.execute("DELETE FROM poll_votes WHERE message_id=? AND user_id=?",
                                        (poll["message_id"], interaction.user.id))
            await self.db.commit()
            removed = cur.rowcount
        if not removed:
            return await interaction.response.send_message(view=_msg(f"{E.DENIED} You haven't voted yet."), ephemeral=True)
        await interaction.response.edit_message(view=await self._render(poll))
        try:
            await interaction.followup.send(view=_msg(f"{E.SUCCESS} Your vote was cleared."), ephemeral=True)
        except discord.HTTPException:
            pass

    async def _voters(self, interaction: discord.Interaction, poll):
        if _g(poll, "anonymous", 0):
            return await interaction.response.send_message(view=_msg(f"{E.DENIED} This poll is anonymous."), ephemeral=True)
        options = json.loads(poll["options"])
        cur = await self.db.execute(
            "SELECT option, user_id FROM poll_votes WHERE message_id=? ORDER BY option", (poll["message_id"],))
        by_option: dict[int, list[int]] = {}
        for r in await cur.fetchall():
            by_option.setdefault(r["option"], []).append(r["user_id"])
        blocks = []
        for i, opt in enumerate(options):
            ids = by_option.get(i, [])
            shown = " ".join(f"<@{u}>" for u in ids[:20]) or "-# nobody yet"
            more = f" +{len(ids) - 20} more" if len(ids) > 20 else ""
            blocks.append(f"**{i + 1}. {discord.utils.escape_markdown(_clip(opt, 60))}** ({len(ids)})\n{shown}{more}")
        text = "\n\n".join(blocks)
        await interaction.response.send_message(view=_msg(_clip(text, 3900)), ephemeral=True)

    async def _end(self, interaction: discord.Interaction, poll):
        perms = getattr(interaction.user, "guild_permissions", None)
        if interaction.user.id != poll["author_id"] and not (perms and perms.manage_messages):
            return await interaction.response.send_message(
                view=_msg(f"{E.DENIED} Only the poll creator or a moderator can end this poll."), ephemeral=True)
        await self.close_poll(poll, interaction=interaction)

    # ---------------------------------------------------------------- closing
    async def close_poll(self, poll, *, interaction: Optional[discord.Interaction] = None) -> bool:
        await self.db.execute("UPDATE polls SET closed=1 WHERE message_id=?", (poll["message_id"],))
        await self.db.commit()
        options = json.loads(poll["options"])
        counts, voters = await self._tally(poll["message_id"], len(options))
        view = build_poll(poll, counts, voters, closed=True)

        message: Optional[discord.Message] = None
        if interaction is not None:
            await interaction.response.edit_message(view=view)
            message = interaction.message
        else:
            channel = self.bot.get_channel(poll["channel_id"])
            if channel is None:
                return False
            try:
                message = await channel.fetch_message(poll["message_id"])
                await message.edit(view=view)
            except discord.HTTPException:
                return False
        summary = _summary(options, counts, voters)

        async def _send(dest):
            if dest is message.channel:
                await message.reply(view=_msg(summary), allowed_mentions=NO_PINGS)
            else:  # fixed channel / DM: add a link back to the poll
                await dest.send(view=_msg(f"{summary}\n\n[Jump to poll]({message.jump_url})"),
                                allowed_mentions=NO_PINGS)
        try:
            if message.guild is not None:
                await deliver(self.bot, message.guild, "poll", message.channel, poll["author_id"], _send)
            else:
                await _send(message.channel)
        except discord.HTTPException:
            pass
        return True

    @tasks.loop(seconds=20)
    async def closer(self):
        try:
            cur = await self.db.execute(
                "SELECT * FROM polls WHERE closed=0 AND ends_at IS NOT NULL AND ends_at <= ?",
                (_now().isoformat(),))
            for poll in await cur.fetchall():
                try:
                    await self.close_poll(poll)
                except Exception:
                    log.exception("Could not close poll %s", poll["message_id"])
        except Exception:
            log.exception("Poll closer failed")

    @closer.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------- creating
    @staticmethod
    def _prepare(question: str, options: list[str], duration: Optional[str],
                 choices: Optional[int], anonymous: bool):
        """Validate everything. Returns (error, row) - exactly one of them is None."""
        question = question.strip()
        options = [o.strip() for o in options if o and o.strip()]
        if not question:
            return "The poll needs a question.", None
        if len(question) > MAX_QUESTION:
            return f"The question can be at most **{MAX_QUESTION}** characters.", None
        if len(options) < MIN_OPTIONS:
            return f"A poll needs at least **{MIN_OPTIONS}** options.", None
        if len(options) > MAX_OPTIONS:
            return f"A poll can have at most **{MAX_OPTIONS}** options.", None
        if any(len(o) > MAX_OPTION for o in options):
            return f"Each option can be at most **{MAX_OPTION}** characters.", None
        if len({o.lower() for o in options}) != len(options):
            return "Every option must be different.", None

        ends = None
        if duration:
            delta = _parse_duration(duration)
            if delta is None:
                return "I couldn't read that duration. Try `30m`, `2h`, `1d` or `1d12h`.", None
            if not MIN_SECONDS <= delta.total_seconds() <= MAX_SECONDS:
                return "A poll must run between **1 minute** and **30 days**.", None
            ends = (_now() + delta).isoformat()

        max_choices = max(1, min(choices or 1, len(options)))
        return None, {
            "question": question, "options": json.dumps(options), "ends_at": ends,
            "max_choices": max_choices, "anonymous": int(bool(anonymous)),
        }

    @app_commands.command(name="poll", description="Create a poll with button voting")
    @app_commands.describe(
        question="What are you asking?",
        option1="Option 1", option2="Option 2", option3="Option 3", option4="Option 4", option5="Option 5",
        option6="Option 6", option7="Option 7", option8="Option 8", option9="Option 9", option10="Option 10",
        duration="How long it runs, e.g. 30m, 2h, 1d (empty = until someone ends it)",
        choices="How many options one person may pick (default 1)",
        anonymous="Hide who voted for what",
    )
    @app_commands.guild_only()
    async def poll_slash(
        self, interaction: discord.Interaction,
        question: app_commands.Range[str, 1, MAX_QUESTION],
        option1: app_commands.Range[str, 1, MAX_OPTION],
        option2: app_commands.Range[str, 1, MAX_OPTION],
        option3: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option4: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option5: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option6: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option7: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option8: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option9: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        option10: Optional[app_commands.Range[str, 1, MAX_OPTION]] = None,
        duration: Optional[str] = None,
        choices: Optional[app_commands.Range[int, 1, MAX_OPTIONS]] = None,
        anonymous: Optional[bool] = False,
    ):
        options = [option1, option2, option3, option4, option5, option6, option7, option8, option9, option10]
        error, row = self._prepare(question, options, duration, choices, bool(anonymous))
        if error:
            return await interaction.response.send_message(view=_msg(f"{E.DENIED} {error}"), ephemeral=True)
        row.update(guild_id=interaction.guild_id, author_id=interaction.user.id)
        n = len(json.loads(row["options"]))
        await interaction.response.send_message(
            view=build_poll(row, [0] * n, 0, closed=False), allowed_mentions=NO_PINGS)
        msg = await interaction.original_response()
        await self._store(msg, row)

    @commands.command(name="poll", aliases=["createpoll", "quickpoll"])
    @commands.guild_only()
    async def poll_prefix(self, ctx: commands.Context, *, text: str):
        duration = choices = None
        m = _FLAG_TIME.search(text)
        if m:
            duration, text = m.group(1), text.replace(m.group(0), " ")
        m = _FLAG_MULTI.search(text)
        if m:
            choices, text = int(m.group(1)), text.replace(m.group(0), " ")
        anonymous = bool(_FLAG_ANON.search(text))
        text = _FLAG_ANON.sub(" ", text)

        parts = [p.strip() for p in re.split(r"[|\n]", text) if p.strip()]
        if not parts:
            raise commands.MissingRequiredArgument(ctx.command.clean_params["text"])
        question, options = parts[0], parts[1:]
        if not options:  # just a question -> quick Yes / No poll
            options = ["Yes", "No"]

        error, row = self._prepare(question, options, duration, choices, anonymous)
        if error:
            return await ctx.send(**denied_container(error))
        row.update(guild_id=ctx.guild.id, author_id=ctx.author.id)
        n = len(json.loads(row["options"]))
        msg = await ctx.send(view=build_poll(row, [0] * n, 0, closed=False), allowed_mentions=NO_PINGS)
        await self._store(msg, row)

    # --------------------------------------------------------- end / list
    async def _find_to_end(self, ctx: commands.Context, message_id: Optional[str]):
        if message_id:
            m = re.search(r"(\d{15,25})\s*$", message_id)
            return await self._poll(int(m.group(1))) if m else None
        ref = getattr(ctx.message, "reference", None)
        if not ctx.interaction and ref and ref.message_id:
            return await self._poll(ref.message_id)
        cur = await self.db.execute(
            "SELECT * FROM polls WHERE guild_id=? AND channel_id=? AND closed=0 AND author_id=? "
            "ORDER BY message_id DESC LIMIT 1", (ctx.guild.id, ctx.channel.id, ctx.author.id))
        row = await cur.fetchone()
        if not row and ctx.author.guild_permissions.manage_messages:
            cur = await self.db.execute(
                "SELECT * FROM polls WHERE guild_id=? AND channel_id=? AND closed=0 "
                "ORDER BY message_id DESC LIMIT 1", (ctx.guild.id, ctx.channel.id))
            row = await cur.fetchone()
        return row

    @commands.hybrid_command(name="endpoll", aliases=["closepoll", "pollend"],
                             description="Close a poll early (give its ID or link, reply to it, or leave empty for your latest)")
    @app_commands.describe(message_id="ID or link of the poll message (empty = your latest poll in this channel)")
    @commands.guild_only()
    async def endpoll(self, ctx: commands.Context, message_id: Optional[str] = None):
        poll = await self._find_to_end(ctx, message_id)
        if not poll or poll["guild_id"] != ctx.guild.id or poll["closed"]:
            return await ctx.send(**denied_container(
                "I couldn't find an open poll. Reply to the poll, give its message ID, or use the **End poll** button."),
                ephemeral=True)
        if ctx.author.id != poll["author_id"] and not ctx.author.guild_permissions.manage_messages:
            return await ctx.send(**denied_container("Only the poll creator or a moderator can end it."), ephemeral=True)
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        if not await self.close_poll(poll):
            return await ctx.send(**denied_container(
                "The poll is marked as closed, but I couldn't edit its message (deleted, or I can't see the channel)."),
                ephemeral=True)
        if ctx.interaction:
            await ctx.send(**action_container("Poll closed", ["The results were posted under the poll."]), ephemeral=True)
        else:
            try:
                await ctx.message.add_reaction("\u2705")
            except discord.HTTPException:
                pass

    @commands.command(name="pollresult", aliases=["pollsettings", "pollresults"])
    @commands.guild_only()
    async def pollresult(self, ctx: commands.Context):
        """Choose where poll results are posted (same channel / fixed channel / DM)."""
        if not ctx.author.guild_permissions.manage_guild:
            return await ctx.send(**denied_container("You need **Manage Server** permission."))
        await ResultSettingsView.open(ctx, "poll")

    @commands.hybrid_command(name="polls", aliases=["activepolls", "pollist"],
                             description="List the polls that are still running in this server")
    @commands.guild_only()
    async def polls(self, ctx: commands.Context):
        cur = await self.db.execute(
            "SELECT p.*, (SELECT COUNT(DISTINCT user_id) FROM poll_votes v WHERE v.message_id = p.message_id) AS voters "
            "FROM polls p WHERE p.guild_id=? AND p.closed=0 ORDER BY p.message_id DESC LIMIT 10", (ctx.guild.id,))
        rows = await cur.fetchall()
        if not rows:
            return await ctx.send(**info_container(
                "Active polls", f"No polls are running. Start one with `{ctx.clean_prefix}poll <question> | <option> | <option>`."),
                ephemeral=True)
        lines = []
        for i, r in enumerate(rows, 1):
            url = f"https://discord.com/channels/{r['guild_id']}/{r['channel_id']}/{r['message_id']}"
            ends = (f"ends <t:{int(datetime.fromisoformat(r['ends_at']).timestamp())}:R>"
                    if r["ends_at"] else "no end time")
            n = r["voters"]
            lines.append(f"**{i}.** [{discord.utils.escape_markdown(_clip(r['question'], 70))}]({url})\n"
                         f"> {n} voter{'s' if n != 1 else ''} \u2022 {ends} \u2022 <@{r['author_id']}>")
        await ctx.send(**info_container(f"Active polls ({len(rows)})", "\n".join(lines)), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Polls(bot))
