"""
Tags (premium only) - registration channels where members must tag their teammates.

tagcheck  - a message is valid when it mentions at least N real members (not itself, no bots).
easytag   - same, and a member can only be tagged once; people already used in an earlier
            valid message make the new one invalid (stops duplicate teams in scrims).
tag       - shows the current tag setup of the server.

Valid messages get a check reaction, invalid ones a cross and a short notice.
This whole module is gated by Premium (guild premium, see cogs/premium.py).
"""
from __future__ import annotations

from pathlib import Path

import aiosqlite
from utils.ttl_cache import TTLCache
import discord
from utils.modcard import panel as _clone_panel
from discord import ui
from discord.ext import commands

ACCENT = discord.Colour(0x000000)
DB_DIR = Path("db")
DB_PATH = DB_DIR / "tags.db"
OK, BAD = "\u2705", "\u274c"


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    v.add_item(_clone_panel(text))
    return v


async def _is_premium(bot: commands.Bot, guild_id: int) -> bool:
    cog = bot.get_cog("Premium")
    if cog is None:
        return False
    try:
        return await cog.is_premium(guild_id)
    except Exception:
        return False


def premium_only():
    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        if await _is_premium(ctx.bot, ctx.guild.id):
            return True
        await ctx.send(view=_view(
            "**Premium required.** The Tags module is only for premium servers.\n"
            f"Use `{ctx.clean_prefix}premium` to check your status."))
        from utils.errors import HandledCheckFailure
        raise HandledCheckFailure("premium required")
    return commands.check(predicate)


class Tags(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._chan_cache = TTLCache(ttl=60)

    async def cog_after_invoke(self, ctx):
        self._chan_cache.clear()  # a tag command may have changed channel setup

    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("""CREATE TABLE IF NOT EXISTS tag_channels (
                channel_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL,
                mode TEXT NOT NULL, min_mentions INTEGER NOT NULL DEFAULT 2,
                role_id INTEGER)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS easytag_used (
                channel_id INTEGER, user_id INTEGER, PRIMARY KEY (channel_id, user_id))""")
            await db.commit()

    # ---------- shared setup helpers ----------

    async def _setup(self, ctx, channel, mode: str, mentions: int):
        mentions = max(1, min(mentions, 10))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT OR REPLACE INTO tag_channels (channel_id, guild_id, mode, min_mentions, role_id)"
                " VALUES (?,?,?,?,(SELECT role_id FROM tag_channels WHERE channel_id=?))",
                (channel.id, ctx.guild.id, mode, mentions, channel.id))
            await db.commit()
        await ctx.send(view=_view(
            f"**{mode}** is active in {channel.mention}. Members must tag at least "
            f"**{mentions}** teammate(s)."))

    async def _remove(self, ctx, channel, mode: str):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute(
                "DELETE FROM tag_channels WHERE channel_id=? AND mode=?", (channel.id, mode))
            await db.execute("DELETE FROM easytag_used WHERE channel_id=?", (channel.id,))
            await db.commit()
        await ctx.send(view=_view(
            f"{mode} removed from {channel.mention}." if cur.rowcount
            else f"{mode} is not set in {channel.mention}."))

    async def _mentions(self, ctx, channel, mode: str, amount: int):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute(
                "UPDATE tag_channels SET min_mentions=? WHERE channel_id=? AND mode=?",
                (max(1, min(amount, 10)), channel.id, mode))
            await db.commit()
        await ctx.send(view=_view(
            f"Minimum mentions in {channel.mention} is now **{max(1, min(amount, 10))}**."
            if cur.rowcount else f"{mode} is not set in {channel.mention}."))

    async def _role(self, ctx, channel, mode: str, role: discord.Role | None):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute(
                "UPDATE tag_channels SET role_id=? WHERE channel_id=? AND mode=?",
                (role.id if role else None, channel.id, mode))
            await db.commit()
        if not cur.rowcount:
            return await ctx.send(view=_view(f"{mode} is not set in {channel.mention}."))
        await ctx.send(view=_view(
            f"Valid registrations in {channel.mention} will get {role.mention}." if role
            else f"Role reward removed for {channel.mention}."))

    async def _list(self, ctx, mode: str):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                    "SELECT channel_id, min_mentions, role_id FROM tag_channels "
                    "WHERE guild_id=? AND mode=?", (ctx.guild.id, mode)) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view(f"No {mode} channels set."))
        lines = [f"<#{c}> · min `{m}`" + (f" · role <@&{r}>" if r else "") for c, m, r in rows]
        await ctx.send(view=_view(f"### {mode} channels\n" + "\n".join(lines)))

    # ---------- tag ----------

    @commands.group(name="tag", invoke_without_command=True)
    @commands.guild_only()
    async def tag(self, ctx: commands.Context, *, name: str = None):
        # `tag <name>` shows a text tag (cogs/gx_tags.py). Plain `tag` shows the premium
        # registration-channel setup (only for premium servers) or the tag help.
        if name:
            cog = self.bot.get_cog("TextTags")
            if cog is not None:
                return await cog.send_tag(ctx, name)
        if not await _is_premium(ctx.bot, ctx.guild.id):
            cog = self.bot.get_cog("TextTags")
            if cog is not None:
                return await cog.show_help(ctx)
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                    "SELECT channel_id, mode, min_mentions FROM tag_channels WHERE guild_id=?",
                    (ctx.guild.id,)) as cur:
                rows = await cur.fetchall()
        body = "\n".join(f"<#{c}> · {m} · min `{n}`" for c, m, n in rows) or "Nothing set up yet."
        await ctx.send(view=_view(
            f"### Tags\n{body}\n-# `{ctx.clean_prefix}tagcheck` · `{ctx.clean_prefix}easytag`"))

    # ---------- tagcheck ----------

    @commands.group(name="tagcheck", aliases=["tc"], invoke_without_command=True)
    @commands.guild_only()
    @premium_only()
    async def tagcheck(self, ctx: commands.Context):
        p = ctx.clean_prefix
        await ctx.send(view=_view(
            "### Tag check\n"
            f"`{p}tagcheck setup #channel [mentions]`\n`{p}tagcheck remove #channel`\n"
            f"`{p}tagcheck mentions #channel <n>`\n`{p}tagcheck role #channel [@role]`\n"
            f"`{p}tagcheck list`"))

    @tagcheck.command(name="setup", aliases=["set", "add"])
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def tagcheck_setup(self, ctx, channel: discord.TextChannel, mentions: int = 2):
        await self._setup(ctx, channel, "tagcheck", mentions)

    @tagcheck.command(name="remove", aliases=["delete", "off"])
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def tagcheck_remove(self, ctx, channel: discord.TextChannel):
        await self._remove(ctx, channel, "tagcheck")

    @tagcheck.command(name="mentions")
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def tagcheck_mentions(self, ctx, channel: discord.TextChannel, amount: int):
        await self._mentions(ctx, channel, "tagcheck", amount)

    @tagcheck.command(name="role")
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def tagcheck_role(self, ctx, channel: discord.TextChannel, role: discord.Role = None):
        await self._role(ctx, channel, "tagcheck", role)

    @tagcheck.command(name="list")
    @premium_only()
    async def tagcheck_list(self, ctx):
        await self._list(ctx, "tagcheck")

    # ---------- easytag ----------

    @commands.group(name="easytag", aliases=["et"], invoke_without_command=True)
    @commands.guild_only()
    @premium_only()
    async def easytag(self, ctx: commands.Context):
        p = ctx.clean_prefix
        await ctx.send(view=_view(
            "### Easy tag\n"
            f"`{p}easytag setup #channel [mentions]`\n`{p}easytag remove #channel`\n"
            f"`{p}easytag mentions #channel <n>`\n`{p}easytag role #channel [@role]`\n"
            f"`{p}easytag reset #channel`\n`{p}easytag list`"))

    @easytag.command(name="setup", aliases=["set", "add"])
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def easytag_setup(self, ctx, channel: discord.TextChannel, mentions: int = 2):
        await self._setup(ctx, channel, "easytag", mentions)

    @easytag.command(name="remove", aliases=["delete", "off"])
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def easytag_remove(self, ctx, channel: discord.TextChannel):
        await self._remove(ctx, channel, "easytag")

    @easytag.command(name="mentions")
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def easytag_mentions(self, ctx, channel: discord.TextChannel, amount: int):
        await self._mentions(ctx, channel, "easytag", amount)

    @easytag.command(name="role")
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def easytag_role(self, ctx, channel: discord.TextChannel, role: discord.Role = None):
        await self._role(ctx, channel, "easytag", role)

    @easytag.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    @premium_only()
    async def easytag_reset(self, ctx, channel: discord.TextChannel):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM easytag_used WHERE channel_id=?", (channel.id,))
            await db.commit()
        await ctx.send(view=_view(f"Used-member list cleared for {channel.mention}."))

    @easytag.command(name="list")
    @premium_only()
    async def easytag_list(self, ctx):
        await self._list(ctx, "easytag")

    # ---------- enforcement ----------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        cfg = self._chan_cache.get(message.channel.id)
        if TTLCache.missed(cfg):
            async with aiosqlite.connect(str(DB_PATH)) as db:
                async with db.execute(
                        "SELECT mode, min_mentions, role_id FROM tag_channels WHERE channel_id=?",
                        (message.channel.id,)) as cur:
                    cfg = await cur.fetchone()
            self._chan_cache.set(message.channel.id, cfg)
        if not cfg:
            return
        async with aiosqlite.connect(str(DB_PATH)) as db:
            if not await _is_premium(self.bot, message.guild.id):
                return
            mode, need, role_id = cfg
            tagged = {m.id for m in message.mentions if not m.bot and m.id != message.author.id}
            valid = len(tagged) >= need
            reason = f"tag at least **{need}** teammate(s)"
            if valid and mode == "easytag":
                members = tagged | {message.author.id}
                async with db.execute(
                        "SELECT user_id FROM easytag_used WHERE channel_id=? AND user_id IN (%s)"
                        % ",".join("?" * len(members)),
                        (message.channel.id, *members)) as cur:
                    dupes = [r[0] async for r in cur]
                if dupes:
                    valid = False
                    reason = "these members are already registered: " + ", ".join(f"<@{d}>" for d in dupes)
                else:
                    await db.executemany(
                        "INSERT OR IGNORE INTO easytag_used VALUES (?,?)",
                        [(message.channel.id, u) for u in members])
                    await db.commit()
        if valid:
            try:
                await message.add_reaction(OK)
                if role_id and (role := message.guild.get_role(role_id)):
                    await message.author.add_roles(role, reason="Tag check passed")
            except discord.HTTPException:
                pass
        else:
            try:
                await message.add_reaction(BAD)
                await message.reply(view=_view(f"Invalid: {reason}."), delete_after=8)
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Tags(bot))
