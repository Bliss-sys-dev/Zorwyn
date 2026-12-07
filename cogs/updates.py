"""
Bot update announcements  (cogs/updates.py)

Whenever you update the bot or add something, post it to your #updates channel in one step.
Owner only (OWNER_IDS).

  &botupdate                   opens a small panel -> "Write Update" -> fill the form -> posted
  &botupdate post <text>       quick post (first line = title, rest = details)
  &botupdate channel #chan     set the updates channel (saved in db/updates.db)
  &botupdate channel           show the current updates channel

Optional: put UPDATES_CHANNEL_ID = 123... in utils/config.py to use it as the default channel.
A channel set with `&botupdate channel` always wins over the config value.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from utils import config as _cfg
from utils.config import OWNER_IDS

DB_DIR = Path("db")
DB_PATH = DB_DIR / "updates.db"
ACCENT = discord.Colour(0x000000)
DEFAULT_CHANNEL_ID = getattr(_cfg, "UPDATES_CHANNEL_ID", None)


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


def _update_view(title: str, version: str, body: str, author: discord.abc.User) -> ui.LayoutView:
    head = f"## {title}" + (f"  \u2022  `{version}`" if version else "")
    ts = int(datetime.now(timezone.utc).timestamp())
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(
        ui.TextDisplay(head[:300]),
        ui.Separator(),
        ui.TextDisplay(body[:3000]),
        ui.Separator(visible=False),
        ui.TextDisplay(f"-# Posted by {author.display_name} \u2022 <t:{ts}:F>"),
        accent_color=ACCENT,
    ))
    return v


class _UpdateModal(ui.Modal, title="Post a bot update"):
    title_input = ui.TextInput(label="Title", max_length=100, placeholder="e.g. New: Custom Roles")
    version_input = ui.TextInput(label="Version (optional)", max_length=20, required=False, placeholder="v1.4")
    body_input = ui.TextInput(label="What changed?", style=discord.TextStyle.paragraph, max_length=3000,
                              placeholder="+ Added ...\n~ Changed ...\n- Fixed ...")

    def __init__(self, cog: "Updates"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        err = await self.cog.publish(
            str(self.title_input.value).strip(), str(self.version_input.value or "").strip(),
            str(self.body_input.value).strip(), interaction.user)
        if err:
            return await interaction.response.send_message(f"\u274c {err}", ephemeral=True)
        await interaction.response.edit_message(view=_view("\u2705 Update posted."))


class _WritePanel(ui.LayoutView):
    def __init__(self, cog: "Updates", author_id: int, channel_text: str):
        super().__init__(timeout=300)
        self.cog, self.author_id = cog, author_id
        btn = ui.Button(label="Write Update", style=discord.ButtonStyle.primary)
        btn.callback = self._open
        self.add_item(ui.Container(
            ui.TextDisplay(f"### Bot Updates\n-# Posts to {channel_text}"),
            ui.Separator(),
            ui.ActionRow(btn),
            accent_color=ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("\u274c This isn't for you.", ephemeral=True)
            return False
        return True

    async def _open(self, interaction: discord.Interaction):
        await interaction.response.send_modal(_UpdateModal(self.cog))


def _owner_only():
    async def pred(ctx: commands.Context) -> bool:
        if ctx.author.id in OWNER_IDS:
            return True
        await ctx.send(view=_view("\u274c Only the bot developer can use this command."))
        from utils.errors import HandledCheckFailure
        raise HandledCheckFailure("owner only")
    return commands.check(pred)


class Updates(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
            await db.commit()

    # ---- storage ----
    async def _channel_id(self) -> Optional[int]:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT value FROM settings WHERE key='channel'") as cur:
                row = await cur.fetchone()
        if row and str(row[0]).isdigit():
            return int(row[0])
        return int(DEFAULT_CHANNEL_ID) if DEFAULT_CHANNEL_ID else None

    async def _channel(self) -> Optional[discord.abc.Messageable]:
        cid = await self._channel_id()
        if not cid:
            return None
        ch = self.bot.get_channel(cid)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(cid)
            except discord.HTTPException:
                return None
        return ch

    async def publish(self, title: str, version: str, body: str, author: discord.abc.User) -> Optional[str]:
        """Post the update. Returns an error text, or None when it worked."""
        if not title or not body:
            return "A title and the update text are required."
        ch = await self._channel()
        if ch is None:
            return "No updates channel is set (or I can't see it). Use `botupdate channel #channel`."
        try:
            await ch.send(view=_update_view(title, version, body, author),
                          allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            return "I can't send messages in the updates channel (check my permissions there)."
        except discord.HTTPException as e:
            return f"Discord rejected the update ({e.status})."
        return None

    # ---- commands ----
    @commands.group(name="botupdate", aliases=["bupdate"], invoke_without_command=True)
    @_owner_only()
    async def botupdate(self, ctx: commands.Context):
        ch = await self._channel()
        text = ch.mention if isinstance(ch, discord.abc.GuildChannel) else "**no channel set** (use `botupdate channel #channel`)"
        await ctx.send(view=_WritePanel(self, ctx.author.id, text))

    @botupdate.command(name="post")
    @_owner_only()
    async def botupdate_post(self, ctx: commands.Context, *, text: str):
        first, _, rest = text.partition("\n")
        title, body = (first.strip(), rest.strip()) if rest.strip() else ("Update", first.strip())
        err = await self.publish(title[:100], "", body, ctx.author)
        await ctx.send(view=_view(f"\u274c {err}" if err else "\u2705 Update posted."))

    @botupdate.command(name="channel", aliases=["setchannel"])
    @_owner_only()
    async def botupdate_channel(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        if channel is None:
            cur = await self._channel()
            return await ctx.send(view=_view(
                f"Updates channel: {cur.mention}" if isinstance(cur, discord.abc.GuildChannel)
                else "No updates channel set. Use `botupdate channel #channel`."))
        me = channel.guild.me
        if not channel.permissions_for(me).send_messages:
            return await ctx.send(view=_view(f"\u274c I can't send messages in {channel.mention}."))
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('channel', ?)", (str(channel.id),))
            await db.commit()
        await ctx.send(view=_view(f"\u2705 Updates will be posted in {channel.mention}."))


async def setup(bot: commands.Bot):
    await bot.add_cog(Updates(bot))
