"""
Extras: todo, remind, steal (emoji), editsnipe, farewell messages, vanity roles, calc.
Ideas taken from the Melon bot's feature list (see LICENSE-MELON), written fresh for this bot.
"""
from __future__ import annotations

import ast
import operator
import re
import time
from pathlib import Path
from typing import Optional

import aiohttp
import aiosqlite
import discord
from utils.modcard import panel as _clone_panel
from discord import ui
from utils.custom_emoji import emojify
from discord.ext import commands, tasks

DB_DIR = Path("db")
DB_PATH = DB_DIR / "extras.db"
ACCENT = discord.Colour(0x000000)


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(_clone_panel(emojify(text)))
    return v


_DUR = re.compile(r"(\d+)\s*([smhdw])", re.I)
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(raw: str) -> int:
    return sum(int(n) * _UNIT[u.lower()] for n, u in _DUR.findall(raw))


# ---- safe calculator ----
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def _calc(node):
    if isinstance(node, ast.Expression):
        return _calc(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _calc(node.left), _calc(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_calc(node.operand))
    raise ValueError("unsupported expression")


class Extras(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.edits: dict[int, dict] = {}
        self.vanity: dict[int, tuple[str, int, Optional[int]]] = {}

    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS todos (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT);
                CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
                    channel_id INTEGER, text TEXT, due REAL);
                CREATE TABLE IF NOT EXISTS farewell (guild_id INTEGER PRIMARY KEY, channel_id INTEGER, message TEXT);
                CREATE TABLE IF NOT EXISTS vanity (guild_id INTEGER PRIMARY KEY, text TEXT, role_id INTEGER, channel_id INTEGER);
            """)
            await db.commit()
            async with db.execute("SELECT guild_id, text, role_id, channel_id FROM vanity") as cur:
                for gid, text, rid, cid in await cur.fetchall():
                    self.vanity[gid] = (text.lower(), rid, cid)
        self.reminder_loop.start()

    async def cog_unload(self):
        self.reminder_loop.cancel()

    # =================== calc ===================
    @commands.command(name="calc", aliases=["calculate", "math"])
    async def calc(self, ctx, *, expression: str):
        """Evaluate a maths expression."""
        try:
            result = _calc(ast.parse(expression.replace("^", "**"), mode="eval"))
        except ZeroDivisionError:
            return await ctx.send(view=_view("\u274c Can't divide by zero."))
        except Exception:
            return await ctx.send(view=_view("\u274c I can only do numbers with `+ - * / // % ** ( )`."))
        await ctx.send(view=_view(f"\U0001f9ee `{expression}` = **{result:,}**" if isinstance(result, int) else f"\U0001f9ee `{expression}` = **{result:,.10g}**"))

    # =================== todo ===================
    @commands.group(name="todo", invoke_without_command=True)
    async def todo(self, ctx):
        await self.todo_list(ctx)

    @todo.command(name="add")
    async def todo_add(self, ctx, *, text: str):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT COUNT(*) FROM todos WHERE user_id=?", (ctx.author.id,)) as cur:
                if (await cur.fetchone())[0] >= 50:
                    return await ctx.send(view=_view("\u274c You can keep up to 50 items."))
            await db.execute("INSERT INTO todos (user_id, text) VALUES (?,?)", (ctx.author.id, text[:200]))
            await db.commit()
        await ctx.send(view=_view("\u2705 Added to your to-do list."))

    @todo.command(name="list")
    async def todo_list(self, ctx):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT text FROM todos WHERE user_id=? ORDER BY id", (ctx.author.id,)) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view(f"Your to-do list is empty. Add with `{ctx.prefix}todo add <text>`."))
        await ctx.send(view=_view("### Your to-do list\n" + "\n".join(f"`{i}.` {t}" for i, (t,) in enumerate(rows, 1))))

    @todo.command(name="remove", aliases=["done", "delete"])
    async def todo_remove(self, ctx, number: int):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT id FROM todos WHERE user_id=? ORDER BY id", (ctx.author.id,)) as cur:
                ids = [r[0] for r in await cur.fetchall()]
            if not 1 <= number <= len(ids):
                return await ctx.send(view=_view(f"\u274c Pick a number from 1 to {len(ids)}."))
            await db.execute("DELETE FROM todos WHERE id=?", (ids[number - 1],))
            await db.commit()
        await ctx.send(view=_view(f"\u2705 Removed item {number}."))

    @todo.command(name="clear")
    async def todo_clear(self, ctx):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM todos WHERE user_id=?", (ctx.author.id,))
            await db.commit()
        await ctx.send(view=_view("\u2705 To-do list cleared."))

    # =================== remind ===================
    @commands.command(name="remind", aliases=["remindme", "reminder"])
    async def remind(self, ctx, duration: str, *, text: str = "Reminder!"):
        """Remind yourself later, e.g. remind 2h30m take a break."""
        secs = parse_duration(duration)
        if secs < 10 or secs > 60 * 86400:
            return await ctx.send(view=_view("\u274c Use a time between 10s and 60d, like `10m`, `2h30m` or `1d`."))
        due = time.time() + secs
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT INTO reminders (user_id, channel_id, text, due) VALUES (?,?,?,?)",
                             (ctx.author.id, ctx.channel.id, text[:300], due))
            await db.commit()
        await ctx.send(view=_view(f"\u23f0 I'll remind you <t:{int(due)}:R>."))

    @tasks.loop(seconds=15)
    async def reminder_loop(self):
        now = time.time()
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT id, user_id, channel_id, text FROM reminders WHERE due<=?", (now,)) as cur:
                due = await cur.fetchall()
            for rid, uid, cid, text in due:
                await db.execute("DELETE FROM reminders WHERE id=?", (rid,))
                content = f"\u23f0 <@{uid}> reminder: {text}"
                channel = self.bot.get_channel(cid)
                try:
                    if channel:
                        await channel.send(content, allowed_mentions=discord.AllowedMentions(users=True))
                    else:
                        user = await self.bot.fetch_user(uid)
                        await user.send(content)
                except discord.HTTPException:
                    pass
            await db.commit()

    @reminder_loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    # =================== steal ===================
    @commands.command(name="steal", aliases=["addemoji"])
    @commands.guild_only()
    @commands.has_permissions(manage_emojis=True)
    @commands.bot_has_permissions(manage_emojis=True)
    async def steal(self, ctx, *emojis: str):
        """Copy custom emojis into this server (give them, or reply to a message that has some)."""
        text = " ".join(emojis)
        if not text and ctx.message.reference and ctx.message.reference.resolved:
            text = getattr(ctx.message.reference.resolved, "content", "") or ""
        found = re.findall(r"<(a?):(\w+):(\d+)>", text)
        if not found:
            return await ctx.send(view=_view(f"Usage: `{ctx.prefix}steal <custom emoji> [more...]` or reply to a message."))
        added, failed = [], 0
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            for animated, name, eid in found[:10]:
                url = f"https://cdn.discordapp.com/emojis/{eid}.{'gif' if animated else 'png'}"
                try:
                    async with session.get(url) as resp:
                        data = await resp.read()
                    emoji = await ctx.guild.create_custom_emoji(name=name, image=data, reason=f"steal by {ctx.author}")
                    added.append(str(emoji))
                except discord.HTTPException:
                    failed += 1
        await ctx.send(view=_view(f"\u2705 Added {' '.join(added) or 'nothing'}" + (f" \u2022 failed: {failed}" if failed else "")))

    # =================== editsnipe ===================
    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if before.author.bot or before.content == after.content or not before.guild:
            return
        self.edits[before.channel.id] = {"author": before.author, "before": before.content,
                                         "after": after.content, "time": time.time()}

    @commands.command(name="editsnipe", aliases=["esnipe"])
    @commands.guild_only()
    async def editsnipe(self, ctx):
        """Show the last edited message in this channel."""
        data = self.edits.get(ctx.channel.id)
        if not data:
            return await ctx.send(view=_view("\u274c Nothing to snipe in this channel."))
        await ctx.send(view=_view(
            f"### Edited by {data['author'].mention} <t:{int(data['time'])}:R>\n"
            f"**Before:** {discord.utils.escape_markdown(data['before'])[:900] or '`empty`'}\n"
            f"**After:** {discord.utils.escape_markdown(data['after'])[:900] or '`empty`'}"),
            allowed_mentions=discord.AllowedMentions.none())

    # =================== farewell ===================
    @commands.group(name="farewell", invoke_without_command=True)
    @commands.guild_only()
    async def farewell(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(
            "# Farewell\n"
            f"`{p}farewell setup <#channel>` \u2022 `{p}farewell message <text>` \u2022 `{p}farewell test`\n"
            f"`{p}farewell config` \u2022 `{p}farewell disable`\n"
            "Variables: `{user}` `{username}` `{server}` `{count}`"))

    async def _farewell_row(self, gid):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT channel_id, message FROM farewell WHERE guild_id=?", (gid,)) as cur:
                return await cur.fetchone()

    @farewell.command(name="setup")
    @commands.has_permissions(manage_guild=True)
    async def fw_setup(self, ctx, channel: discord.TextChannel):
        row = await self._farewell_row(ctx.guild.id)
        msg = row[1] if row else "**{username}** has left **{server}**. We're now {count} members."
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT OR REPLACE INTO farewell VALUES (?,?,?)", (ctx.guild.id, channel.id, msg))
            await db.commit()
        await ctx.send(view=_view(f"\u2705 Farewell messages go to {channel.mention}."))

    @farewell.command(name="message")
    @commands.has_permissions(manage_guild=True)
    async def fw_message(self, ctx, *, text: str):
        row = await self._farewell_row(ctx.guild.id)
        if not row:
            return await ctx.send(view=_view(f"\u274c Run `{ctx.prefix}farewell setup <#channel>` first."))
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE farewell SET message=? WHERE guild_id=?", (text[:1500], ctx.guild.id))
            await db.commit()
        await ctx.send(view=_view("\u2705 Farewell message updated."))

    @farewell.command(name="config")
    @commands.has_permissions(manage_guild=True)
    async def fw_config(self, ctx):
        row = await self._farewell_row(ctx.guild.id)
        if not row:
            return await ctx.send(view=_view("Farewell is not set up."))
        await ctx.send(view=_view(f"### Farewell\nChannel: <#{row[0]}>\nMessage: {row[1]}"))

    @farewell.command(name="disable", aliases=["reset"])
    @commands.has_permissions(manage_guild=True)
    async def fw_disable(self, ctx):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM farewell WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        await ctx.send(view=_view("\u2705 Farewell disabled."))

    def _fw_text(self, template: str, member: discord.abc.User, guild: discord.Guild) -> str:
        return (template.replace("{user}", str(member)).replace("{username}", member.name)
                .replace("{server}", guild.name).replace("{count}", str(guild.member_count)))

    @farewell.command(name="test")
    @commands.has_permissions(manage_guild=True)
    async def fw_test(self, ctx):
        row = await self._farewell_row(ctx.guild.id)
        if not row:
            return await ctx.send(view=_view("Farewell is not set up."))
        await ctx.send(view=_view(self._fw_text(row[1], ctx.author, ctx.guild)))

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        try:  # the full `goodbye` module wins, so nobody gets two leave messages
            from cogs.goodbye import get_config as _bye_cfg
            _bye = await _bye_cfg(member.guild.id)
            if _bye and _bye.get("enabled", 1) and _bye.get("channel_id"):
                return
        except Exception:
            pass
        row = await self._farewell_row(member.guild.id)
        channel = member.guild.get_channel(row[0]) if row else None
        if channel:
            try:
                await channel.send(view=_view(self._fw_text(row[1], member, member.guild)),
                                   allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    # =================== vanity roles ===================
    @commands.group(name="vanityroles", aliases=["vanity"], invoke_without_command=True)
    @commands.guild_only()
    async def vanityroles(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(
            "# Vanity Roles\nMembers get a role while their custom status contains your vanity text.\n"
            f"`{p}vanity setup <text> <@role> [#channel]` \u2022 `{p}vanity config` \u2022 `{p}vanity reset`\n"
            "-# Needs the Presence intent enabled in the Developer Portal."))

    @vanityroles.command(name="setup")
    @commands.has_permissions(manage_guild=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def vr_setup(self, ctx, text: str, role: discord.Role, channel: Optional[discord.TextChannel] = None):
        if role >= ctx.guild.me.top_role or role.is_default():
            return await ctx.send(view=_view("\u274c I can't give that role (it must be below my top role)."))
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT OR REPLACE INTO vanity VALUES (?,?,?,?)",
                             (ctx.guild.id, text, role.id, channel.id if channel else None))
            await db.commit()
        self.vanity[ctx.guild.id] = (text.lower(), role.id, channel.id if channel else None)
        await ctx.send(view=_view(f"\u2705 Anyone with `{text}` in their status gets {role.mention}."),
                       allowed_mentions=discord.AllowedMentions.none())

    @vanityroles.command(name="config")
    @commands.has_permissions(manage_guild=True)
    async def vr_config(self, ctx):
        cfg = self.vanity.get(ctx.guild.id)
        if not cfg:
            return await ctx.send(view=_view("Vanity roles are not set up."))
        await ctx.send(view=_view(f"### Vanity roles\nText: `{cfg[0]}`\nRole: <@&{cfg[1]}>\nChannel: "
                                  + (f"<#{cfg[2]}>" if cfg[2] else "`none`")),
                       allowed_mentions=discord.AllowedMentions.none())

    @vanityroles.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    async def vr_reset(self, ctx):
        self.vanity.pop(ctx.guild.id, None)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM vanity WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        await ctx.send(view=_view("\u2705 Vanity roles disabled."))

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member):
        cfg = self.vanity.get(after.guild.id)
        if not cfg or after.bot:
            return
        text, role_id, channel_id = cfg
        has_text = any(isinstance(a, discord.CustomActivity) and text in (a.name or "").lower()
                       for a in after.activities)
        role = after.guild.get_role(role_id)
        if role is None:
            return
        try:
            if has_text and role not in after.roles:
                await after.add_roles(role, reason="Vanity in status")
                channel = after.guild.get_channel(channel_id) if channel_id else None
                if channel:
                    await channel.send(view=_view(f"\U0001f3f7\ufe0f {after.mention} repped the vanity and got {role.mention}!"),
                                       allowed_mentions=discord.AllowedMentions.none())
            elif not has_text and role in after.roles:
                await after.remove_roles(role, reason="Vanity removed from status")
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Extras(bot))
