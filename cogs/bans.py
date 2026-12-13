"""
Bans & Restrictions.

vcban / vcunban        - user is kicked from voice and cannot stay in any voice channel
chatban / chatunban    - user's messages are deleted in every text channel
reactban / reactunban  - user's reactions are removed
banlog                 - list restrictions of a server (or one user) / set a log channel

Restrictions are stored in SQLite and enforced by listeners, so no channel permissions are touched.
"""
from __future__ import annotations

import time
from pathlib import Path

import aiosqlite
import discord
from utils.modcard import panel as _clone_panel
from discord import ui
from discord.ext import commands

from utils.perms import guild_perms

ACCENT = discord.Colour(0x000000)
DB_DIR = Path("db")
DB_PATH = DB_DIR / "bans.db"
KINDS = {"vc": "VC ban", "chat": "Chat ban", "react": "React ban"}


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    v.add_item(_clone_panel(text))
    return v


class Bans(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._cache: set[tuple[int, int, str]] = set()   # (guild, user, kind)

    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("""CREATE TABLE IF NOT EXISTS restrictions (
                guild_id INTEGER, user_id INTEGER, kind TEXT, reason TEXT,
                moderator_id INTEGER, created_at INTEGER,
                PRIMARY KEY (guild_id, user_id, kind))""")
            await db.execute("""CREATE TABLE IF NOT EXISTS banlog_channel (
                guild_id INTEGER PRIMARY KEY, channel_id INTEGER)""")
            await db.commit()
            async with db.execute("SELECT guild_id, user_id, kind FROM restrictions") as cur:
                self._cache = {(g, u, k) async for g, u, k in cur}

    # ---------- helpers ----------

    async def _log(self, guild: discord.Guild, text: str):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute("SELECT channel_id FROM banlog_channel WHERE guild_id=?",
                                  (guild.id,)) as cur:
                row = await cur.fetchone()
        ch = guild.get_channel(row[0]) if row else None
        if ch:
            try:
                await ch.send(view=_view(text))
            except discord.HTTPException:
                pass

    async def _add(self, ctx: commands.Context, member: discord.Member, kind: str, reason: str):
        if member.id == ctx.author.id or member.bot:
            return await ctx.send(view=_view("You can't do that to this user."))
        if member.top_role >= ctx.author.top_role and ctx.author.id != ctx.guild.owner_id:
            return await ctx.send(view=_view("That user's top role is above or equal to yours."))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT OR REPLACE INTO restrictions VALUES (?,?,?,?,?,?)",
                (ctx.guild.id, member.id, kind, reason, ctx.author.id, int(time.time())))
            await db.commit()
        self._cache.add((ctx.guild.id, member.id, kind))
        if kind == "vc" and member.voice:
            try:
                await member.move_to(None, reason="VC ban")
            except discord.HTTPException:
                pass
        msg = f"**{KINDS[kind]}** applied to {member.mention}.\nReason: {reason}"
        await ctx.send(view=_view(msg))
        await self._log(ctx.guild, f"{msg}\nBy {ctx.author.mention}")

    async def _remove(self, ctx: commands.Context, member: discord.Member, kind: str):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute(
                "DELETE FROM restrictions WHERE guild_id=? AND user_id=? AND kind=?",
                (ctx.guild.id, member.id, kind))
            await db.commit()
        self._cache.discard((ctx.guild.id, member.id, kind))
        if cur.rowcount == 0:
            return await ctx.send(view=_view(f"{member.mention} has no {KINDS[kind]}."))
        msg = f"**{KINDS[kind]}** removed from {member.mention}."
        await ctx.send(view=_view(msg))
        await self._log(ctx.guild, f"{msg}\nBy {ctx.author.mention}")

    # ---------- commands ----------

    @commands.group(name="vcban", invoke_without_command=True)
    @commands.guild_only()
    @guild_perms(move_members=True)
    async def vcban(self, ctx, member: discord.Member, *, reason: str = "No reason given"):
        await self._add(ctx, member, "vc", reason)

    @commands.command(name="vcunban")
    @commands.guild_only()
    @guild_perms(move_members=True)
    async def vcunban(self, ctx, member: discord.Member):
        await self._remove(ctx, member, "vc")

    @commands.group(name="chatban", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def chatban(self, ctx, member: discord.Member, *, reason: str = "No reason given"):
        await self._add(ctx, member, "chat", reason)

    @commands.command(name="chatunban")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def chatunban(self, ctx, member: discord.Member):
        await self._remove(ctx, member, "chat")

    @commands.group(name="reactban", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def reactban(self, ctx, member: discord.Member, *, reason: str = "No reason given"):
        await self._add(ctx, member, "react", reason)

    @commands.command(name="reactunban")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def reactunban(self, ctx, member: discord.Member):
        await self._remove(ctx, member, "react")

    @commands.group(name="banlog", invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def banlog(self, ctx, member: discord.Member = None):
        q = "SELECT user_id, kind, reason, created_at FROM restrictions WHERE guild_id=?"
        args = [ctx.guild.id]
        if member:
            q += " AND user_id=?"
            args.append(member.id)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(q + " ORDER BY created_at DESC LIMIT 25", args) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view("No active restrictions."))
        lines = [f"<@{u}> · **{KINDS[k]}** · <t:{t}:R> · {r}" for u, k, r, t in rows]
        await ctx.send(view=_view("## Ban log\n" + "\n".join(lines)))

    @banlog.command(name="channel")
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def banlog_channel(self, ctx, channel: discord.TextChannel):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("INSERT OR REPLACE INTO banlog_channel VALUES (?,?)",
                             (ctx.guild.id, channel.id))
            await db.commit()
        await ctx.send(view=_view(f"Ban log channel set to {channel.mention}."))

    # ---------- enforcement ----------

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if after.channel and (member.guild.id, member.id, "vc") in self._cache:
            try:
                await member.move_to(None, reason="VC ban")
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if (message.guild.id, message.author.id, "chat") in self._cache:
            try:
                await message.delete()
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if not payload.guild_id:
            return
        if (payload.guild_id, payload.user_id, "react") in self._cache:
            ch = self.bot.get_channel(payload.channel_id)
            if not ch:
                return
            try:
                msg = await ch.fetch_message(payload.message_id)
                await msg.remove_reaction(payload.emoji, discord.Object(id=payload.user_id))
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Bans(bot))
