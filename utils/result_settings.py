"""Per-server "where should results be posted?" setting, shared by Giveaway and Polls.

Modes
-----
same     post where the giveaway / poll lives (default, old behaviour)
channel  post in one fixed channel chosen by the admins
dm       DM only the host / poll creator

Whatever the mode, if the target is unusable (channel deleted, no permission, DMs closed)
the result falls back to the original channel, so a result is never lost.
"""
from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite
import discord
from discord import ui

log = logging.getLogger("zorwyn.result_settings")

DB_PATH = Path("db") / "result_settings.db"
ACCENT = discord.Colour(0x000000)

MODES = ("same", "channel", "dm")

_LABELS = {
    "giveaway": {
        "title": "Giveaway Results",
        "noun": "winner announcements",
        "dm": "DM to host (winners are NOT pinged)",
    },
    "poll": {
        "title": "Poll Results",
        "noun": "poll results",
        "dm": "DM to poll creator",
    },
}


async def _ensure():
    DB_PATH.parent.mkdir(exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS result_settings ("
            "guild_id INTEGER, kind TEXT, mode TEXT NOT NULL DEFAULT 'same', channel_id INTEGER, "
            "PRIMARY KEY (guild_id, kind))"
        )
        await db.commit()


async def get_setting(guild_id: int, kind: str) -> tuple[str, int | None]:
    try:
        await _ensure()
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT mode, channel_id FROM result_settings WHERE guild_id=? AND kind=?",
                (guild_id, kind),
            ) as cur:
                row = await cur.fetchone()
        if row and row[0] in MODES:
            return row[0], row[1]
    except Exception:
        log.warning("could not read result settings", exc_info=True)
    return "same", None


async def set_setting(guild_id: int, kind: str, mode: str, channel_id: int | None):
    await _ensure()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO result_settings (guild_id, kind, mode, channel_id) VALUES (?,?,?,?)",
            (guild_id, kind, mode, channel_id),
        )
        await db.commit()


async def _resolve(bot, guild: discord.Guild, kind: str, default, owner_id: int | None):
    mode, ch_id = await get_setting(guild.id, kind)
    if mode == "channel" and ch_id:
        ch = guild.get_channel(ch_id)
        if ch is not None and ch.permissions_for(guild.me).send_messages:
            return ch
    elif mode == "dm" and owner_id:
        user = guild.get_member(owner_id) or bot.get_user(owner_id)
        if user is None:
            try:
                user = await bot.fetch_user(owner_id)
            except discord.HTTPException:
                user = None
        if user is not None:
            return user
    return default


async def deliver(bot, guild: discord.Guild, kind: str, default, owner_id: int | None, send):
    """Run ``await send(destination)`` for the configured destination, falling back to ``default``.

    ``default`` is the original channel. ``send`` receives either that channel, another channel or
    a user (DM) and must send the result there.
    """
    dest = await _resolve(bot, guild, kind, default, owner_id)
    try:
        await send(dest)
    except discord.HTTPException:
        if dest is default:
            raise
        log.info("result target unusable for %s, falling back to the original channel", kind)
        await send(default)


# --------------------------------------------------------------------------- #
#  Settings panel (Container + dropdown, same look as the ticket panels)
# --------------------------------------------------------------------------- #

class ResultSettingsView(ui.LayoutView):
    def __init__(self, author_id: int, guild: discord.Guild, kind: str, mode: str, channel_id: int | None):
        super().__init__(timeout=300)
        self.author_id, self.guild, self.kind = author_id, guild, kind
        self.mode, self.channel_id = mode, channel_id
        self.message = None
        self._build()

    @classmethod
    async def open(cls, ctx, kind: str):
        mode, ch = await get_setting(ctx.guild.id, kind)
        view = cls(ctx.author.id, ctx.guild, kind, mode, ch)
        view.message = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        return view

    def _status(self) -> str:
        info = _LABELS[self.kind]
        if self.mode == "channel":
            if self.channel_id:
                return f"📢  Fixed channel : <#{self.channel_id}>"
            return "📢  Fixed channel : **not chosen yet** (using the original channel until you pick one)"
        if self.mode == "dm":
            return f"✉️  {info['dm']}"
        return "📍  Same channel as the " + ("giveaway" if self.kind == "giveaway" else "poll")

    def _build(self):
        self.clear_items()
        info = _LABELS[self.kind]
        c = ui.Container(accent_color=ACCENT)
        c.add_item(ui.TextDisplay(content=f"## {info['title']}"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content=(
            f"Choose where **{info['noun']}** are posted.\n\n"
            f"**Current :** {self._status()}"
        )))
        c.add_item(ui.Separator(visible=False))

        mode_select = ui.Select(
            placeholder="Where should results go?",
            min_values=1, max_values=1,
            options=[
                discord.SelectOption(label="Same channel", value="same", emoji="📍",
                                     description="Where it was started (default)", default=self.mode == "same"),
                discord.SelectOption(label="Fixed channel", value="channel", emoji="📢",
                                     description="Always one channel you choose", default=self.mode == "channel"),
                discord.SelectOption(label="DM the host" if self.kind == "giveaway" else "DM the creator",
                                     value="dm", emoji="✉️",
                                     description="Private message only", default=self.mode == "dm"),
            ],
        )
        mode_select.callback = self._on_mode
        c.add_item(ui.ActionRow(mode_select))

        if self.mode == "channel":
            channel = self.guild.get_channel(self.channel_id) if self.channel_id else None
            ch_select = ui.ChannelSelect(
                placeholder="Pick the result channel...",
                channel_types=[discord.ChannelType.text, discord.ChannelType.news],
                min_values=1, max_values=1,
                default_values=[channel] if channel else [],
            )
            ch_select.callback = self._on_channel
            c.add_item(ui.ActionRow(ch_select))

        close = ui.Button(label="Close", style=discord.ButtonStyle.secondary)
        close.callback = self._on_close
        c.add_item(ui.ActionRow(close))
        self.add_item(c)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            v = ui.LayoutView(timeout=None)
            v.add_item(ui.Container(ui.TextDisplay("Only the person who opened this can change it!"),
                                    accent_color=ACCENT))
            await interaction.response.send_message(view=v, ephemeral=True)
            return False
        return True

    async def _on_mode(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        value = (interaction.data.get("values") or ["same"])[0]
        self.mode = value if value in MODES else "same"
        await set_setting(self.guild.id, self.kind, self.mode, self.channel_id)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_channel(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        values = interaction.data.get("values") or []
        self.channel_id = int(values[0]) if values else None
        await set_setting(self.guild.id, self.kind, self.mode, self.channel_id)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_close(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        self.stop()
        v = ui.LayoutView(timeout=None)
        v.add_item(ui.Container(ui.TextDisplay(f"**{_LABELS[self.kind]['title']}** saved.\n{self._status()}"),
                                accent_color=ACCENT))
        await interaction.response.edit_message(view=v)

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
