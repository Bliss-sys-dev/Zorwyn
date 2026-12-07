"""
Join DM cog  (cogs/joindm.py)

Sends a private message to every new member when they join the server.

Commands (need Manage Server):
  joindm                    help
  joindm on | off           turn it on/off
  joindm message <text>     the DM text
  joindm title <text>       the heading of the DM
  joindm test               send the DM to yourself
  joindm view               current settings
  joindm reset              back to defaults

Variables in title/message:
  {user} {user.name} {user.id}   {server} {server.id}   {membercount}   {date}

Add "cogs.joindm" to the COGS list in main.py.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from utils.custom_emoji import emojify

DB_DIR = Path("db")
DB_PATH = DB_DIR / "joindm.db"
ACCENT = discord.Colour(0x000000)

DEFAULT_TITLE = "Welcome to {server}!"
DEFAULT_MESSAGE = (
    "Hey {user}, glad to have you here.\n"
    "Please read the rules and say hi to everyone. You are member **#{membercount}**."
)
MAX_TITLE = 100
MAX_MESSAGE = 1500

_TOKEN_RE = re.compile(r"\{(user\.name|user\.id|user|server\.id|server|membercount|date)\}")


def _render(text: str, member: discord.Member) -> str:
    g = member.guild
    values = {
        "user": member.mention,
        "user.name": member.display_name,
        "user.id": str(member.id),
        "server": g.name,
        "server.id": str(g.id),
        "membercount": str(g.member_count),
        "date": discord.utils.utcnow().strftime("%d %b %Y"),
    }
    return _TOKEN_RE.sub(lambda m: values[m.group(1)], text)


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(emojify(text)), accent_color=ACCENT))
    return v


def _dm_view(cfg: dict, member: discord.Member) -> ui.LayoutView:
    """The DM the new member receives."""
    g = member.guild
    title = _render(cfg["title"] or DEFAULT_TITLE, member)
    body = _render(cfg["message"] or DEFAULT_MESSAGE, member)
    head = ui.TextDisplay(f"### {title}")
    box = ui.Container(accent_color=ACCENT)
    if g.icon:
        box.add_item(ui.Section(head, accessory=ui.Thumbnail(g.icon.url)))
    else:
        box.add_item(head)
    box.add_item(ui.Separator())
    box.add_item(ui.TextDisplay(body[:MAX_MESSAGE]))
    box.add_item(ui.Separator())
    box.add_item(ui.TextDisplay(f"-# Sent automatically from {g.name}. This is not a mass DM."))
    v = ui.LayoutView(timeout=None)
    v.add_item(box)
    return v


class JoinDM(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cfg: dict[int, dict] = {}
        # one DM at a time with a small gap, so a raid or a big wave of joins never trips Discord rate limits
        self._lock = asyncio.Lock()

    # ---- database --------------------------------------------------------
    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "CREATE TABLE IF NOT EXISTS joindm ("
                "guild_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, "
                "title TEXT DEFAULT '', message TEXT DEFAULT '')"
            )
            await db.commit()
            async with db.execute("SELECT guild_id, enabled, title, message FROM joindm") as cur:
                for gid, en, title, msg in await cur.fetchall():
                    self.cfg[gid] = {"enabled": bool(en), "title": title or "", "message": msg or ""}

    def _get(self, gid: int) -> dict:
        return self.cfg.setdefault(gid, {"enabled": False, "title": "", "message": ""})

    async def _save(self, gid: int):
        c = self._get(gid)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT OR REPLACE INTO joindm (guild_id, enabled, title, message) VALUES (?,?,?,?)",
                (gid, int(c["enabled"]), c["title"], c["message"]),
            )
            await db.commit()

    # ---- listener --------------------------------------------------------
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        c = self.cfg.get(member.guild.id)
        if not c or not c["enabled"]:
            return
        async with self._lock:
            try:
                await member.send(view=_dm_view(c, member), allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException):
                pass  # DMs closed or blocked, nothing to do
            await asyncio.sleep(1.5)

    # ---- commands --------------------------------------------------------
    @commands.group(name="joindm", aliases=["jdm", "welcomedm"], invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def joindm(self, ctx: commands.Context):
        p = ctx.prefix
        await ctx.send(view=_view(
            "# Join DM\n"
            f"`{p}joindm on` \u2022 `{p}joindm off`\n"
            f"`{p}joindm message <text>` \u2022 `{p}joindm title <text>`\n"
            f"`{p}joindm test` \u2022 `{p}joindm view` \u2022 `{p}joindm reset`\n\n"
            "-# Variables: {user} {user.name} {server} {membercount} {date}"))

    @joindm.command(name="on", aliases=["enable"])
    async def jd_on(self, ctx: commands.Context):
        self._get(ctx.guild.id)["enabled"] = True
        await self._save(ctx.guild.id)
        await ctx.send(view=_view("\u2705 New members will now get a DM when they join."))

    @joindm.command(name="off", aliases=["disable"])
    async def jd_off(self, ctx: commands.Context):
        self._get(ctx.guild.id)["enabled"] = False
        await self._save(ctx.guild.id)
        await ctx.send(view=_view("\u2705 Join DM turned off."))

    @joindm.command(name="message", aliases=["msg", "text"])
    async def jd_message(self, ctx: commands.Context, *, text: str):
        if len(text) > MAX_MESSAGE:
            return await ctx.send(view=_view(f"\u274c Too long ({len(text)}/{MAX_MESSAGE})."))
        self._get(ctx.guild.id)["message"] = text
        await self._save(ctx.guild.id)
        await ctx.send(view=_view(f"\u2705 DM message updated. Check it with `{ctx.prefix}joindm test`."))

    @joindm.command(name="title", aliases=["heading"])
    async def jd_title(self, ctx: commands.Context, *, text: str):
        if len(text) > MAX_TITLE:
            return await ctx.send(view=_view(f"\u274c Too long ({len(text)}/{MAX_TITLE})."))
        self._get(ctx.guild.id)["title"] = text
        await self._save(ctx.guild.id)
        await ctx.send(view=_view("\u2705 DM title updated."))

    @joindm.command(name="test", aliases=["preview"])
    async def jd_test(self, ctx: commands.Context):
        c = self._get(ctx.guild.id)
        try:
            await ctx.author.send(view=_dm_view(c, ctx.author), allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException):
            return await ctx.send(view=_view("\u274c I could not DM you. Open your DMs for this server and try again."))
        await ctx.send(view=_view("\u2705 Sent you a preview in DMs."))

    @joindm.command(name="view", aliases=["status", "config"])
    async def jd_view(self, ctx: commands.Context):
        c = self._get(ctx.guild.id)
        title = c["title"] or DEFAULT_TITLE
        msg = c["message"] or DEFAULT_MESSAGE
        v = ui.LayoutView(timeout=None)
        box = ui.Container(accent_color=ACCENT)
        box.add_item(ui.TextDisplay("### Join DM"))
        box.add_item(ui.Separator())
        box.add_item(ui.TextDisplay(
            f"**Status:** {'Enabled' if c['enabled'] else 'Disabled'}\n"
            f"**Title:** {discord.utils.escape_markdown(title)}\n"
            f"**Message:** {discord.utils.escape_markdown(msg[:400])}"
        ))
        v.add_item(box)
        await ctx.send(view=v, allowed_mentions=discord.AllowedMentions.none())

    @joindm.command(name="reset")
    async def jd_reset(self, ctx: commands.Context):
        c = self._get(ctx.guild.id)
        c["title"] = ""
        c["message"] = ""
        await self._save(ctx.guild.id)
        await ctx.send(view=_view("\u2705 Title and message reset to default."))


async def setup(bot: commands.Bot):
    await bot.add_cog(JoinDM(bot))
