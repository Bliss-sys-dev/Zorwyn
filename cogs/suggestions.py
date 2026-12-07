"""
Suggestions - turn messages in a channel (or /suggest) into suggestion cards with
Yes/No vote buttons, a discussion thread, a logs channel for popular ideas and
staff moderation (approve / deny / consider).

Original implementation for this bot (aiosqlite + discord.py Components V2).
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

import aiosqlite
import discord
from discord import app_commands, ui
from discord.ext import commands

from utils import emojis as E

DB_DIR = Path("db")
DB_PATH = DB_DIR / "suggestions.db"
ACCENT = discord.Colour(0x000000)
MAX_LEN = 1500
NO_PINGS = discord.AllowedMentions.none()

STATUS_TEXT = {
    "approved": lambda m: f"{E.SUCCESS} **Approved** by {m}",
    "denied": lambda m: f"{E.DENIED} **Denied** by {m}",
    "considered": lambda m: f"{E.IDLE} **Under Consideration** \u2014 reviewed by {m}",
}


def _pe(value: str) -> discord.PartialEmoji:
    return discord.PartialEmoji.from_str(str(value))


def _msg(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines() or [""])


def _ts(iso: str) -> str:
    return f"<t:{int(datetime.fromisoformat(iso).timestamp())}:F>"


def build_card(s: aiosqlite.Row, up: int, down: int, *, title: str = "New Suggestion",
               voting: bool = True, footer: Optional[str] = None) -> ui.LayoutView:
    c = ui.Container(accent_color=ACCENT)
    c.add_item(ui.Section(
        ui.TextDisplay(f"## {title}\n{_quote(s['text'])}"),
        accessory=ui.Thumbnail(s["author_avatar"]),
    ))
    c.add_item(ui.TextDisplay(
        f"**Suggested by:** {discord.utils.escape_markdown(s['author_name'])}\n"
        f"**Date:** {_ts(s['created_at'])}\n**User ID:** {s['author_id']}"
    ))
    c.add_item(ui.Separator(visible=True))
    if voting:
        c.add_item(ui.TextDisplay(f"{E.STATS} **Cast Your Vote**\nWhat do you think about this suggestion? Vote below!"))
        c.add_item(ui.Separator(visible=True))
        c.add_item(ui.ActionRow(VoteButton("up", up), VoteButton("down", down)))
    else:
        c.add_item(ui.TextDisplay(f"{footer}\n{E.STATS} Upvotes: **{up}**  \u2022  Downvotes: **{down}**"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v


class VoteButton(ui.DynamicItem[ui.Button], template=r"sug:(?P<dir>up|down)"):
    """Persistent vote button - survives restarts because it is rebuilt from its custom_id."""

    def __init__(self, direction: str, count: int = 0):
        up = direction == "up"
        super().__init__(ui.Button(
            style=discord.ButtonStyle.success if up else discord.ButtonStyle.danger,
            label=f"{'Yes' if up else 'No'} ({count})",
            emoji=_pe(E.SUCCESS if up else E.DENIED),
            custom_id=f"sug:{direction}",
        ))
        self.direction = direction

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match):
        return cls(match["dir"])

    async def callback(self, interaction: discord.Interaction):
        cog: Optional[Suggestions] = interaction.client.get_cog("Suggestions")
        if cog:
            await cog.handle_vote(interaction, self.direction)


class Suggestions(commands.Cog):
    """Suggestion system."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None

    # ---------------------------------------------------------------- lifecycle
    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS config (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER, logs_id INTEGER,
                threshold INTEGER, slowmode INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS suggestions (
                message_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL, author_name TEXT NOT NULL, author_avatar TEXT NOT NULL,
                text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                moderator TEXT, logged INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS votes (
                message_id INTEGER NOT NULL, user_id INTEGER NOT NULL, up INTEGER NOT NULL,
                PRIMARY KEY (message_id, user_id)
            );
        """)
        await self.db.commit()
        self.bot.add_dynamic_items(VoteButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(VoteButton)
        if self.db:
            await self.db.close()

    # ---------------------------------------------------------------- helpers
    async def _cfg(self, guild_id: int) -> aiosqlite.Row:
        await self.db.execute("INSERT OR IGNORE INTO config (guild_id) VALUES (?)", (guild_id,))
        cur = await self.db.execute("SELECT * FROM config WHERE guild_id = ?", (guild_id,))
        return await cur.fetchone()

    async def _set(self, guild_id: int, column: str, value) -> None:
        await self._cfg(guild_id)
        await self.db.execute(f"UPDATE config SET {column} = ? WHERE guild_id = ?", (value, guild_id))
        await self.db.commit()

    async def _counts(self, message_id: int) -> tuple[int, int]:
        cur = await self.db.execute(
            "SELECT COALESCE(SUM(up),0), COALESCE(SUM(1-up),0) FROM votes WHERE message_id = ?", (message_id,))
        up, down = await cur.fetchone()
        return int(up), int(down)

    async def _suggestion(self, message_id: int) -> Optional[aiosqlite.Row]:
        cur = await self.db.execute("SELECT * FROM suggestions WHERE message_id = ?", (message_id,))
        return await cur.fetchone()

    async def create_suggestion(self, guild: discord.Guild, author: discord.abc.User, text: str) -> Optional[str]:
        """Post a suggestion card. Returns an error string, or None on success."""
        cfg = await self._cfg(guild.id)
        if not cfg["channel_id"]:
            return "No suggestion channel is set. An admin must run `/setsuggestions` first."
        channel = guild.get_channel(cfg["channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return "The suggestion channel no longer exists. Ask an admin to run `/setsuggestions` again."

        now = datetime.now(timezone.utc).isoformat()
        row = {
            "author_id": author.id, "author_name": author.name,
            "author_avatar": author.display_avatar.replace(size=128).url,
            "text": text, "created_at": now,
        }
        try:
            message = await channel.send(view=build_card(row, 0, 0), allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            return "I can't send messages in the suggestion channel."

        await self.db.execute(
            "INSERT INTO suggestions (message_id, guild_id, author_id, author_name, author_avatar, text, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (message.id, guild.id, author.id, author.name, row["author_avatar"], text, now))
        await self.db.commit()

        perms = channel.permissions_for(guild.me)
        if perms.create_public_threads:
            try:
                thread = await message.create_thread(
                    name="Suggestion Discussion", auto_archive_duration=1440,
                    slowmode_delay=cfg["slowmode"] or None, reason="New suggestion")
                await thread.send(view=_msg("Discuss your suggestion here."))
            except discord.HTTPException:
                pass
        return None

    # ---------------------------------------------------------------- voting
    async def handle_vote(self, interaction: discord.Interaction, direction: str):
        s = await self._suggestion(interaction.message.id)
        if not s or s["status"] != "pending":
            return await interaction.response.send_message(
                view=_msg(f"{E.DENIED} Voting is closed for this suggestion."), ephemeral=True)

        cur = await self.db.execute(
            "INSERT OR IGNORE INTO votes (message_id, user_id, up) VALUES (?,?,?)",
            (s["message_id"], interaction.user.id, 1 if direction == "up" else 0))
        await self.db.commit()
        if cur.rowcount == 0:  # votes are permanent: one per user, no switching
            return await interaction.response.send_message(
                view=_msg(f"{E.WARNING} You already voted on this suggestion."), ephemeral=True)

        up, down = await self._counts(s["message_id"])
        await interaction.response.edit_message(view=build_card(s, up, down))
        await self._maybe_log(interaction.guild, s, up, down)

    async def _maybe_log(self, guild: discord.Guild, s: aiosqlite.Row, up: int, down: int):
        cfg = await self._cfg(guild.id)
        if s["logged"] or not cfg["threshold"] or not cfg["logs_id"] or up < cfg["threshold"]:
            return
        logs = guild.get_channel(cfg["logs_id"])
        if not isinstance(logs, discord.TextChannel):
            return
        card = build_card(s, up, down, title="Popular Suggestion", voting=False,
                          footer=f"{E.STATS} **{up} upvotes** \u2014 threshold of **{cfg['threshold']}** reached")
        try:
            await logs.send(view=card, allowed_mentions=NO_PINGS)
        except discord.HTTPException:
            return
        await self.db.execute("UPDATE suggestions SET logged = 1 WHERE message_id = ?", (s["message_id"],))
        await self.db.commit()

    # ---------------------------------------------------------------- auto-suggest
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not message.content.strip():
            return
        cfg = await self._cfg(message.guild.id)
        if cfg["channel_id"] != message.channel.id:
            return
        ctx = await self.bot.get_context(message)
        if ctx.valid:  # a real bot command - leave it alone
            return
        text = message.content.strip()[:MAX_LEN]
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        err = await self.create_suggestion(message.guild, message.author, text)
        if err:
            try:
                await message.channel.send(f"{message.author.mention} {err}", delete_after=7)
            except discord.HTTPException:
                pass

    # ---------------------------------------------------------------- commands
    @commands.hybrid_command(name="suggest", description="Submit a suggestion to the server")
    @app_commands.describe(text="Your suggestion")
    @commands.guild_only()
    async def suggest(self, ctx: commands.Context, *, text: str):
        if len(text) > MAX_LEN:
            return await ctx.send(view=_msg(f"{E.DENIED} Suggestions can be at most {MAX_LEN} characters."), ephemeral=True)
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        err = await self.create_suggestion(ctx.guild, ctx.author, text)
        if not ctx.interaction:
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
        await ctx.send(view=_msg(f"{E.DENIED} {err}" if err else f"{E.SUCCESS} Your suggestion has been submitted!"),
                       ephemeral=True, delete_after=None if ctx.interaction else 8)

    @commands.hybrid_command(name="setsuggestions", description="Set the suggestion channel")
    @app_commands.describe(channel="Channel where suggestions are posted")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def setsuggestions(self, ctx: commands.Context, channel: discord.TextChannel):
        await self._set(ctx.guild.id, "channel_id", channel.id)
        await ctx.send(view=_msg(f"{E.SUCCESS} Suggestion channel set to {channel.mention}. "
                                 "Messages sent there become suggestions automatically."))

    @commands.hybrid_command(name="removesuggestions", description="Remove the suggestion channel")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def removesuggestions(self, ctx: commands.Context):
        cfg = await self._cfg(ctx.guild.id)
        if not cfg["channel_id"]:
            return await ctx.send(view=_msg(f"{E.DENIED} No suggestion channel is configured."))
        await self._set(ctx.guild.id, "channel_id", None)
        await ctx.send(view=_msg(f"{E.SUCCESS} Suggestion channel removed."))

    @commands.hybrid_command(name="setlogs", description="Set the channel for popular suggestions")
    @app_commands.describe(channel="Channel that receives suggestions reaching the vote threshold")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def setlogs(self, ctx: commands.Context, channel: discord.TextChannel):
        await self._set(ctx.guild.id, "logs_id", channel.id)
        await ctx.send(view=_msg(f"{E.SUCCESS} Suggestion logs channel set to {channel.mention}."))

    @commands.hybrid_command(name="votethreshold", description="Upvotes needed to forward a suggestion to the logs")
    @app_commands.describe(amount="Number of upvotes (at least 1)")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def votethreshold(self, ctx: commands.Context, amount: commands.Range[int, 1, 100000]):
        await self._set(ctx.guild.id, "threshold", amount)
        await ctx.send(view=_msg(f"{E.SUCCESS} Vote threshold set to **{amount}**. Suggestions reaching "
                                 f"{amount} upvotes are forwarded to the logs channel."))

    @commands.hybrid_command(name="threadconfig", description="Slowmode for suggestion discussion threads")
    @app_commands.describe(seconds="Slowmode in seconds (0-21600). Leave empty to view the current value")
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def threadconfig(self, ctx: commands.Context, seconds: Optional[commands.Range[int, 0, 21600]] = None):
        if seconds is None:
            cfg = await self._cfg(ctx.guild.id)
            return await ctx.send(view=_msg(f"{E.INFO} Current thread slowmode: **{cfg['slowmode']}** seconds."))
        await self._set(ctx.guild.id, "slowmode", seconds)
        await ctx.send(view=_msg(f"{E.SUCCESS} Thread slowmode updated to **{seconds}** seconds."))

    @commands.hybrid_command(name="moderate", description="Approve, deny or consider a suggestion")
    @app_commands.describe(message_id="ID of the suggestion message", status="New status")
    @app_commands.default_permissions(manage_messages=True)
    @commands.has_permissions(manage_messages=True)
    @commands.guild_only()
    async def moderate(self, ctx: commands.Context, message_id: str,
                       status: Literal["approved", "denied", "considered"]):
        if not message_id.isdigit():
            return await ctx.send(view=_msg(f"{E.DENIED} Give the suggestion's message ID."), ephemeral=True)
        s = await self._suggestion(int(message_id))
        if not s or s["guild_id"] != ctx.guild.id:
            return await ctx.send(view=_msg(f"{E.DENIED} No suggestion found with message ID `{message_id}`."),
                                  ephemeral=True)
        mod = ctx.author.name
        await self.db.execute("UPDATE suggestions SET status = ?, moderator = ? WHERE message_id = ?",
                              (status, mod, s["message_id"]))
        await self.db.commit()

        up, down = await self._counts(s["message_id"])
        cfg = await self._cfg(ctx.guild.id)
        channel = ctx.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
        if channel:
            try:
                msg = await channel.fetch_message(s["message_id"])
                await msg.edit(view=build_card(s, up, down, voting=False,
                                               footer=f"**Status:** {STATUS_TEXT[status](mod)}"))
            except discord.HTTPException:
                pass
        label = {"approved": "Approved", "denied": "Denied", "considered": "marked as Under Consideration"}[status]
        await ctx.send(view=_msg(f"{E.SUCCESS} Suggestion **{label}**."), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Suggestions(bot))
