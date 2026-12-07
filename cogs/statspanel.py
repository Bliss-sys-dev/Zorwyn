"""
Support-server stats panel  (cogs/statspanel.py)

Run `statspanel setup` in a channel of your support server and the bot posts ONE message there:
a banner image + live bot stats + buttons. The message edits itself every 5 minutes, so the
numbers stay fresh. Works in one server only and every command is owner only (OWNER_IDS).

  &statspanel                 status
  &statspanel setup [#chan]   post the panel (default: this channel); re-running moves/replaces it
  &statspanel banner [url]    set the banner image (attach an image or give a link); `none` removes it
  &statspanel refresh         update the panel now
  &statspanel remove          delete the panel and stop updating

Buttons on the panel: Refresh (anyone, 20s cooldown per person) | Invite | Support
  - Invite uses INVITE_URL from utils/config.py if present, otherwise an invite link is built.
  - Support button only shows if SUPPORT_SERVER_URL (or SUPPORT_URL / SUPPORT_INVITE) is in utils/config.py.
  - If SUPPORT_SERVER_ID (or SUPPORT_GUILD_ID) is in utils/config.py, `setup` only works in that server.
"""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import aiohttp
import aiosqlite
import discord
from discord import ui
from discord.ext import commands, tasks

from utils import config as _cfg
from utils.config import OWNER_IDS

DB_DIR = Path("db")
DB_PATH = DB_DIR / "statspanel.db"
ACCENT = discord.Colour(0x000000)
CONFIG_SUPPORT_ID = getattr(_cfg, "SUPPORT_SERVER_ID", None) or getattr(_cfg, "SUPPORT_GUILD_ID", None)
SUPPORT_URL = (getattr(_cfg, "SUPPORT_SERVER_URL", None) or getattr(_cfg, "SUPPORT_URL", None)
               or getattr(_cfg, "SUPPORT_INVITE", None))
INVITE_URL = getattr(_cfg, "INVITE_URL", None)
ALLOWED = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
MAX_BANNER = 8 * 1024 * 1024
REFRESH_CD = 20  # seconds, per user


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


def _owner_only():
    async def pred(ctx: commands.Context) -> bool:
        if ctx.author.id in OWNER_IDS:
            return True
        await ctx.send(view=_view("\u274c Only the bot developer can use this command."))
        from utils.errors import HandledCheckFailure
        raise HandledCheckFailure("owner only")
    return commands.check(pred)


def _gallery(url: str):
    try:
        return ui.MediaGallery(discord.MediaGalleryItem(url))
    except Exception:
        return ui.MediaGallery(ui.MediaGalleryItem(media=url))


class StatsPanel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._loaded_at = int(time.time())
        self._cool: dict = {}

    async def cog_load(self):
        DB_DIR.mkdir(exist_ok=True)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("CREATE TABLE IF NOT EXISTS panel "
                             "(id INTEGER PRIMARY KEY CHECK (id = 1), guild_id INTEGER, channel_id INTEGER, message_id INTEGER)")
            await db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
            await db.commit()
        self.bot.add_view(self._build(None))  # keeps the Refresh button working after restarts
        if not self.updater.is_running():
            self.updater.start()

    def cog_unload(self):
        self.updater.cancel()

    # ---- storage ----
    async def _panel(self):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT guild_id, channel_id, message_id FROM panel WHERE id=1") as cur:
                return await cur.fetchone()

    async def _save_panel(self, gid: int, cid: int, mid: int):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT OR REPLACE INTO panel (id, guild_id, channel_id, message_id) VALUES (1,?,?,?)",
                             (gid, cid, mid))
            await db.commit()

    async def _clear_panel(self):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM panel")
            await db.commit()

    async def _setting(self, key: str) -> Optional[str]:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT value FROM settings WHERE key=?", (key,)) as cur:
                row = await cur.fetchone()
        return row[0] if row else None

    async def _set_setting(self, key: str, value: Optional[str]):
        async with aiosqlite.connect(DB_PATH) as db:
            if value is None:
                await db.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))
            await db.commit()

    # ---- banner ----
    def _banner_path(self, ext: Optional[str]) -> Optional[Path]:
        return DB_DIR / f"statspanel_banner.{ext}" if ext else None

    async def _banner_file(self) -> Optional[discord.File]:
        ext = await self._setting("banner_ext")
        path = self._banner_path(ext)
        if path and path.exists():
            return discord.File(path, filename=f"banner.{ext}")
        return None

    # ---- view ----
    def _stats_text(self, guild: Optional[discord.Guild]) -> str:
        bot = self.bot
        lat = bot.latency
        ping = f"{round(lat * 1000)}ms" if lat == lat and lat != float("inf") else "N/A"
        users = sum(g.member_count or 0 for g in bot.guilds)
        started = getattr(bot, "launch_time", None) or getattr(bot, "start_time", None)
        ts = int(started.timestamp()) if isinstance(started, datetime) else self._loaded_at
        lines = [
            f"**Servers:** `{len(bot.guilds)}`",
            f"**Users:** `{users}`",
            f"**Channels:** `{sum(len(g.channels) for g in bot.guilds)}`",
            f"**Commands:** `{len(set(bot.walk_commands()))}`",
            f"**Ping:** `{ping}`",
            f"**Online since:** <t:{ts}:R>",
        ]
        if guild is not None:
            lines.insert(2, f"**Support members:** `{guild.member_count or 0}`")
        return "\n".join(lines)

    def _build(self, guild: Optional[discord.Guild], banner_name: Optional[str] = None) -> ui.LayoutView:
        bot_name = self.bot.user.name if self.bot.user else "Bot"
        refresh = ui.Button(label="Refresh", style=discord.ButtonStyle.secondary, custom_id="statspanel:refresh")
        refresh.callback = self._on_refresh
        buttons = [refresh]
        invite = INVITE_URL or (discord.utils.oauth_url(self.bot.user.id, permissions=discord.Permissions(administrator=True))
                                if self.bot.user else None)
        if invite:
            buttons.append(ui.Button(label="Invite", url=invite))
        if SUPPORT_URL:
            buttons.append(ui.Button(label="Support", url=SUPPORT_URL))

        items = [ui.TextDisplay(f"## {bot_name} \u2022 Live Stats")]
        if banner_name:
            items.append(_gallery(f"attachment://{banner_name}"))
        items += [
            ui.Separator(),
            ui.TextDisplay(self._stats_text(guild)),
            ui.Separator(visible=False),
            ui.TextDisplay(f"-# Updates every 5 minutes \u2022 refreshed <t:{int(time.time())}:R>"),
            ui.ActionRow(*buttons),
        ]
        v = ui.LayoutView(timeout=None)
        v.add_item(ui.Container(*items, accent_color=ACCENT))
        return v

    async def _compose(self, guild: Optional[discord.Guild]):
        """(view, files) for sending or editing the panel."""
        f = await self._banner_file()
        return self._build(guild, f.filename if f else None), ([f] if f else [])

    # ---- update ----
    async def _channel(self, cid: int):
        ch = self.bot.get_channel(cid)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(cid)
            except discord.HTTPException:
                return None
        return ch

    async def update_panel(self) -> Optional[str]:
        """Edit the panel message. Returns an error text or None."""
        row = await self._panel()
        if not row:
            return "The panel is not set up."
        gid, cid, mid = row
        ch = await self._channel(cid)
        if ch is None:
            return "I can't see the panel channel anymore."
        try:
            msg = await ch.fetch_message(mid)
        except discord.NotFound:
            return "The panel message was deleted. Run `statspanel setup` again."
        except discord.HTTPException:
            return "I couldn't read the panel message."
        view, files = await self._compose(self.bot.get_guild(gid))
        try:
            await msg.edit(view=view, attachments=files)
        except discord.HTTPException as e:
            return f"Discord rejected the update ({e.status})."
        return None

    @tasks.loop(minutes=5)
    async def updater(self):
        try:
            await self.update_panel()
        except Exception as e:  # never let the loop die
            print(f"[statspanel] update failed: {e}")

    @updater.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()

    async def _on_refresh(self, interaction: discord.Interaction):
        now = time.time()
        if now - self._cool.get(interaction.user.id, 0) < REFRESH_CD:
            wait = int(REFRESH_CD - (now - self._cool[interaction.user.id])) + 1
            return await interaction.response.send_message(f"\u23f3 Try again in {wait}s.", ephemeral=True)
        self._cool[interaction.user.id] = now
        await interaction.response.defer()
        await self.update_panel()

    # ---- commands ----
    @commands.group(name="statspanel", invoke_without_command=True)
    @_owner_only()
    async def statspanel(self, ctx: commands.Context):
        p = ctx.prefix
        row = await self._panel()
        if not row:
            return await ctx.send(view=_view(f"### Stats Panel\nNot set up. Run `{p}statspanel setup` in a support-server channel."))
        gid, cid, mid = row
        guild = self.bot.get_guild(gid)
        banner = "set" if await self._setting("banner_ext") else "none"
        await ctx.send(view=_view(
            "### Stats Panel\n"
            f"Server: **{guild.name if guild else gid}**\nChannel: <#{cid}>\nBanner: **{banner}**\n"
            f"-# `{p}statspanel setup` \u2022 `{p}statspanel banner` \u2022 `{p}statspanel refresh` \u2022 `{p}statspanel remove`"))

    @statspanel.command(name="setup")
    @commands.guild_only()
    @_owner_only()
    async def statspanel_setup(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        guild = ctx.guild
        channel = channel or ctx.channel
        if CONFIG_SUPPORT_ID and guild.id != int(CONFIG_SUPPORT_ID):
            return await ctx.send(view=_view("\u274c The stats panel can only be set up in the support server."))
        row = await self._panel()
        if row and row[0] != guild.id:
            return await ctx.send(view=_view(
                f"\u274c The panel already exists in another server. Run `{ctx.prefix}statspanel remove` first."))
        perms = channel.permissions_for(guild.me)
        if not (perms.send_messages and perms.view_channel and perms.attach_files):
            return await ctx.send(view=_view(
                f"\u274c I need **View Channel**, **Send Messages** and **Attach Files** in {channel.mention}."))
        if row:  # replace the old panel
            old = await self._channel(row[1])
            if old is not None:
                try:
                    await (await old.fetch_message(row[2])).delete()
                except discord.HTTPException:
                    pass
        view, files = await self._compose(guild)
        try:
            msg = await channel.send(view=view, files=files)
        except discord.HTTPException as e:
            return await ctx.send(view=_view(f"\u274c Could not post the panel (`{e.status}`)."))
        await self._save_panel(guild.id, channel.id, msg.id)
        if channel.id != ctx.channel.id:
            await ctx.send(view=_view(f"\u2705 Panel posted in {channel.mention}."))

    @statspanel.command(name="banner", aliases=["image"])
    @_owner_only()
    async def statspanel_banner(self, ctx: commands.Context, url: Optional[str] = None):
        if url and url.lower() in ("none", "remove", "reset"):
            old = self._banner_path(await self._setting("banner_ext"))
            if old and old.exists():
                old.unlink()
            await self._set_setting("banner_ext", None)
            err = await self.update_panel()
            return await ctx.send(view=_view(f"\u274c {err}" if err else "\u2705 Banner removed."))
        try:
            if ctx.message.attachments:
                a = ctx.message.attachments[0]
                data, ctype = await a.read(), (a.content_type or "").split(";")[0]
            elif url:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s, s.get(url) as r:
                    data, ctype = await r.read(), r.headers.get("Content-Type", "").split(";")[0]
            else:
                return await ctx.send(view=_view("Attach an image or give a link: `statspanel banner <url>`."))
        except Exception:
            return await ctx.send(view=_view("\u274c Couldn't download that image."))
        ext = ALLOWED.get(ctype)
        if ext is None or len(data) > MAX_BANNER:
            return await ctx.send(view=_view("\u274c Only png / jpg / gif / webp up to 8 MB."))
        DB_DIR.mkdir(exist_ok=True)
        old = self._banner_path(await self._setting("banner_ext"))
        if old and old.exists():
            old.unlink()
        self._banner_path(ext).write_bytes(data)
        await self._set_setting("banner_ext", ext)
        if not await self._panel():
            return await ctx.send(view=_view(f"\u2705 Banner saved. Run `{ctx.prefix}statspanel setup` to post the panel."))
        err = await self.update_panel()
        await ctx.send(view=_view(f"\u274c {err}" if err else "\u2705 Banner updated."))

    @statspanel.command(name="refresh", aliases=["update"])
    @_owner_only()
    async def statspanel_refresh(self, ctx: commands.Context):
        err = await self.update_panel()
        await ctx.send(view=_view(f"\u274c {err}" if err else "\u2705 Panel refreshed."))

    @statspanel.command(name="remove", aliases=["delete", "reset"])
    @_owner_only()
    async def statspanel_remove(self, ctx: commands.Context):
        row = await self._panel()
        if not row:
            return await ctx.send(view=_view("\u274c Nothing to remove."))
        ch = await self._channel(row[1])
        if ch is not None:
            try:
                await (await ch.fetch_message(row[2])).delete()
            except discord.HTTPException:
                pass
        await self._clear_panel()
        await ctx.send(view=_view("\u2705 Stats panel removed and updates stopped."))


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsPanel(bot))
