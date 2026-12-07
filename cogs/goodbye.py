"""
Goodbye messages  (cogs/goodbye.py)

Same idea as `greet`, but for members who leave. It has its own category, its own
database (db/goodbye.db) and its own commands: `goodbye` (alias `bye`).

  goodbye setup              interactive panel (presets with undo, editors, preview, test)
  goodbye channel #ch        where the goodbye message is posted
  goodbye enable / disable   turn it on or off (settings are kept)
  goodbye type <simple/container>
  goodbye content / title / description / message / color / thumbnail / image
  goodbye button add/remove/list/clear
  goodbye deleteafter <sec>
  goodbye presets / preset <name>
  goodbye preview / test / config / variables / reset

Nobody is pinged: the member already left, so the message never mentions anyone.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from cogs.welcome import (
    ES,
    DEFAULT_ACCENT,
    DEFAULT_ACCENT_INT,
    MAX_BUTTONS,
    THUMB_OFF,
    _OwnedView,
    _clean_media,
    _error_view,
    _info_view,
    _link_buttons,
    _msg_view,
    _resolve_vars,
    _success_view,
    get_buttons,
)

log = logging.getLogger(__name__)

DB_DIR = Path("db")
DB_PATH = DB_DIR / "goodbye.db"

DEFAULT_SIMPLE = "**{user_name}** has left **{server}**. We are now **{member_count}** members."
DEFAULT_TITLE = "Goodbye"
DEFAULT_DESC = "**{user_display}** has left **{server}**.\nWe are now **{member_count}** members. Hope to see you again."

# ready-made looks, applied from the setup panel or `goodbye preset <name>`
PRESETS: dict[str, dict] = {
    "classic": {
        "name": "Classic", "hint": "Clean black container",
        "fields": dict(greet_type="container", title="Goodbye", color=0x000000, content_text=None,
                       description="**{user_display}** has left **{server}**.\nWe are now **{member_count}** members. Hope to see you again."),
    },
    "soft": {
        "name": "Soft", "hint": "Calm and friendly",
        "fields": dict(greet_type="container", title="Take care", color=0x8E9AAF, content_text=None,
                       description="**{user_display}** is no longer with us in **{server}**.\nThanks for being part of it. The door is always open."),
    },
    "sunset": {
        "name": "Sunset", "hint": "Warm orange accent",
        "fields": dict(greet_type="container", title="Until next time", color=0xE76F51, content_text=None,
                       description="**{user_tag}** left **{server}**.\nThey were here since {join_time}. We are now **{member_count}**."),
    },
    "minimal": {
        "name": "Minimal", "hint": "One short line in a container",
        "fields": dict(greet_type="container", title="Goodbye", color=0x2B2D31, content_text=None,
                       description="**{user_name}** left **{server}**."),
    },
    "plain": {
        "name": "Plain text", "hint": "One simple line, no container",
        "fields": dict(greet_type="simple", message="**{user_name}** has left **{server}**. We are now **{member_count}** members."),
    },
}

_COLUMNS = {
    "channel_id", "greet_type", "message", "content_text", "title", "description",
    "color", "thumbnail_url", "image_url", "delete_after", "enabled", "buttons",
}
_READ_COLS = ", ".join(["guild_id"] + sorted(_COLUMNS))

_cache: dict[int, dict | None] = {}


# --------------------------------------------------------------------------- #
# database
# --------------------------------------------------------------------------- #
async def init_db():
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS goodbye (
                guild_id       INTEGER PRIMARY KEY,
                channel_id     INTEGER,
                greet_type     TEXT    DEFAULT 'container',
                message        TEXT,
                content_text   TEXT,
                title          TEXT,
                description    TEXT,
                color          INTEGER,
                thumbnail_url  TEXT,
                image_url      TEXT,
                delete_after   INTEGER,
                enabled        INTEGER DEFAULT 1,
                buttons        TEXT
            )
        """)
        await db.commit()


async def get_config(guild_id: int) -> dict | None:
    if guild_id in _cache:
        return dict(_cache[guild_id]) if _cache[guild_id] else None
    async with aiosqlite.connect(str(DB_PATH)) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"SELECT {_READ_COLS} FROM goodbye WHERE guild_id = ?", (guild_id,)) as cur:
            row = await cur.fetchone()
    cfg = dict(row) if row else None
    _cache[guild_id] = cfg
    return dict(cfg) if cfg else None


async def set_config(guild_id: int, **fields):
    bad = set(fields) - _COLUMNS
    if bad:
        raise ValueError(f"Unknown goodbye column(s): {', '.join(sorted(bad))}")
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("INSERT OR IGNORE INTO goodbye (guild_id) VALUES (?)", (guild_id,))
        for col, val in fields.items():
            await db.execute(f"UPDATE goodbye SET {col} = ? WHERE guild_id = ?", (val, guild_id))
        await db.commit()
    _cache.pop(guild_id, None)


async def delete_config(guild_id: int):
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("DELETE FROM goodbye WHERE guild_id = ?", (guild_id,))
        await db.commit()
    _cache.pop(guild_id, None)


def _snapshot(cfg: dict | None, fields: dict) -> dict:
    """Current values of the columns a preset is about to overwrite (used by Undo)."""
    cfg = cfg or {}
    return {k: cfg.get(k) for k in fields}


# --------------------------------------------------------------------------- #
# views
# --------------------------------------------------------------------------- #
def _on_off(value) -> str:
    return f"{ES('success')} On" if value else f"{ES('error')} Off"


def _status_text(cfg: dict | None, guild: discord.Guild) -> str:
    if not cfg or not cfg.get("channel_id"):
        return f"{ES('error')} **Status:** Not set up yet. Pick a channel to begin."
    ch = guild.get_channel(cfg["channel_id"])
    ch_mention = ch.mention if ch else f"`{cfg['channel_id']}` (deleted)"
    color = cfg.get("color")
    delete_after = cfg.get("delete_after")
    return (
        f"{ES('dot')} **Status:** {_on_off(cfg.get('enabled', 1))}\n"
        f"{ES('dot')} **Channel:** {ch_mention}\n"
        f"{ES('dot')} **Type:** `{cfg.get('greet_type') or 'container'}`\n"
        f"{ES('dot')} **Buttons:** `{len(get_buttons(cfg))}/{MAX_BUTTONS}`\n"
        f"{ES('dot')} **Color:** `{f'#{color:06X}' if color else '#000000 (default)'}`\n"
        f"{ES('dot')} **Auto-delete:** `{f'{delete_after}s' if delete_after else 'Never'}`\n"
        f"-# All commands: `goodbye`"
    )


def _config_view(cfg: dict | None, guild: discord.Guild, prefix: str) -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('settings')} **Goodbye Configuration**"))
    c.add_item(ui.Separator())

    if not cfg or not cfg.get("channel_id"):
        c.add_item(ui.TextDisplay(
            f"{ES('error')} **Status:** Not set up\n\nUse `{prefix}goodbye setup` to get started."
        ))
        view.add_item(c)
        return view

    c.add_item(ui.TextDisplay(_status_text(cfg, guild)))
    c.add_item(ui.Separator())
    if (cfg.get("greet_type") or "container") == "simple":
        msg = cfg.get("message") or "*(not set, default will be used)*"
        c.add_item(ui.TextDisplay(f"{ES('edit')} **Message:**\n```\n{msg[:500]}\n```"))
    else:
        title = cfg.get("title") or "*(not set)*"
        desc = cfg.get("description") or "*(not set)*"
        content = cfg.get("content_text") or "*(not set, nothing above the container)*"
        thumb = cfg.get("thumbnail_url") or "*(member avatar)*"
        image = cfg.get("image_url") or "*(not set)*"
        c.add_item(ui.TextDisplay(
            f"{ES('edit')} **Title:** {title[:100]}\n"
            f"{ES('edit')} **Description:**\n```\n{desc[:300]}\n```\n"
            f"{ES('edit')} **Content (above):** {content[:100]}\n"
            f"{ES('image')} **Thumbnail:** {thumb[:80]}\n"
            f"{ES('image')} **Image:** {image[:80]}"
        ))
    buttons = get_buttons(cfg)
    if buttons:
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **Buttons:**\n" + "\n".join(f"`{i}.` {b['label']}" for i, b in enumerate(buttons, 1))
        ))
    c.add_item(ui.Separator(visible=False))
    c.add_item(ui.TextDisplay(f"-# `{prefix}goodbye setup` opens the editor • `{prefix}goodbye variables` lists variables"))
    view.add_item(c)
    return view


def _variables_view() -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('info')} **Available Variables**"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(
        "Use these in any text field (message, title, description, content, thumbnail, image):\n\n"
        f"{ES('dot')} `{{user}}` Member mention (not pinged)\n"
        f"{ES('dot')} `{{user_name}}` Username\n"
        f"{ES('dot')} `{{user_display}}` Display name\n"
        f"{ES('dot')} `{{user_tag}}` Full tag\n"
        f"{ES('dot')} `{{user_id}}` Member ID\n"
        f"{ES('dot')} `{{user_avatar}}` Avatar URL (for thumbnail/image)\n"
        f"{ES('dot')} `{{member_count}}` Members left in the server\n"
        f"{ES('dot')} `{{member_number}}` Same, as an ordinal (e.g. 99th)\n"
        f"{ES('dot')} `{{server}}` Server name\n"
        f"{ES('dot')} `{{server_id}}` Server ID\n"
        f"{ES('dot')} `{{server_icon}}` Server icon URL (for thumbnail/image)\n"
        f"{ES('dot')} `{{join_time}}` When they joined (date and time)\n"
        f"{ES('dot')} `{{join_ago}}` When they joined (relative)\n"
        f"{ES('dot')} `{{account_age}}` Account age (relative)\n"
        f"{ES('dot')} `{{created_date}}` Account creation date"
    ))
    view.add_item(c)
    return view


def _build_goodbye_view(cfg: dict, member: discord.Member) -> tuple[ui.LayoutView | None, str | None]:
    if (cfg.get("greet_type") or "container") == "simple":
        template = cfg.get("message") or DEFAULT_SIMPLE
        return None, _resolve_vars(template, member)[:2000]

    title = _resolve_vars(cfg.get("title") or DEFAULT_TITLE, member)[:100]
    desc = _resolve_vars(cfg.get("description") or DEFAULT_DESC, member)[:1800]
    accent = discord.Colour(cfg.get("color") or DEFAULT_ACCENT_INT)

    view = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=accent)

    content_text = cfg.get("content_text")
    if content_text:
        c.add_item(ui.TextDisplay(_resolve_vars(content_text, member)[:1000]))
        c.add_item(ui.Separator(visible=False))

    raw_thumb = (cfg.get("thumbnail_url") or "").strip()
    if raw_thumb.lower() == THUMB_OFF:
        thumbnail_url = None
    elif raw_thumb:
        t = _resolve_vars(raw_thumb, member).strip()
        thumbnail_url = t if t.startswith(("http://", "https://")) else str(member.display_avatar.url)
    else:
        thumbnail_url = str(member.display_avatar.url)

    header = ui.TextDisplay(f"{ES('wave')} **{title}**\n-# {member.guild.name}")
    if thumbnail_url:
        try:
            c.add_item(ui.Section(
                header, accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=thumbnail_url))))
        except Exception:
            c.add_item(header)
    else:
        c.add_item(header)

    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(desc))

    if cfg.get("image_url"):
        i = _resolve_vars(cfg["image_url"], member).strip()
        if i.startswith(("http://", "https://")):
            try:
                c.add_item(ui.Separator(visible=False))
                gallery = ui.MediaGallery()
                gallery.add_item(media=discord.UnfurledMediaItem(url=i))
                c.add_item(gallery)
            except Exception:
                log.debug("Ignored goodbye image error", exc_info=True)

    link_buttons = _link_buttons(cfg)
    if link_buttons:
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.ActionRow(*link_buttons))

    created_ts = int(member.created_at.timestamp())
    join_ts = int(member.joined_at.timestamp()) if member.joined_at else 0
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(
        f"-# {ES('user')} **{member.guild.member_count or 0}** members left"
        f"  •  Account created <t:{created_ts}:R>"
        + (f"  •  Joined <t:{join_ts}:R>" if join_ts else "")
    ))
    view.add_item(c)
    return view, None


# --------------------------------------------------------------------------- #
# modals
# --------------------------------------------------------------------------- #
class _TextModal(ui.Modal):
    def __init__(self, panel: "GoodbyePanel", cfg: dict):
        super().__init__(title="Edit goodbye text", timeout=300)
        self.panel = panel
        self.simple = (cfg.get("greet_type") or "container") == "simple"
        if self.simple:
            self.message = ui.TextInput(
                label="Message", style=discord.TextStyle.paragraph, required=False,
                max_length=1500, default=cfg.get("message") or DEFAULT_SIMPLE,
                placeholder="{user_name} has left {server}.",
            )
            self.add_item(self.message)
        else:
            self.t_title = ui.TextInput(
                label="Title", required=False, max_length=100, default=cfg.get("title") or DEFAULT_TITLE)
            self.t_desc = ui.TextInput(
                label="Description", style=discord.TextStyle.paragraph, required=False,
                max_length=1500, default=cfg.get("description") or DEFAULT_DESC)
            self.t_content = ui.TextInput(
                label="Text above the container (optional)", required=False, max_length=300,
                default=cfg.get("content_text") or "", placeholder="Leave empty for nothing above the container")
            for item in (self.t_title, self.t_desc, self.t_content):
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        gid = interaction.guild_id
        if self.simple:
            await set_config(gid, message=self.message.value.strip() or None)
        else:
            await set_config(
                gid,
                title=self.t_title.value.strip() or None,
                description=self.t_desc.value.strip() or None,
                content_text=self.t_content.value.strip() or None,
            )
        await self.panel.refresh(interaction)


class _MediaModal(ui.Modal):
    def __init__(self, panel: "GoodbyePanel", cfg: dict):
        super().__init__(title="Goodbye images", timeout=300)
        self.panel = panel
        self.thumb = ui.TextInput(
            label="Thumbnail (empty = member avatar, off = hide)", required=False, max_length=500,
            default=cfg.get("thumbnail_url") or "", placeholder="https://...  or  {server_icon}  or  off")
        self.image = ui.TextInput(
            label="Big image (optional)", required=False, max_length=500,
            default=cfg.get("image_url") or "", placeholder="https://...")
        self.add_item(self.thumb)
        self.add_item(self.image)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            thumb, image = _clean_media(self.thumb.value), _clean_media(self.image.value)
            if image == THUMB_OFF:
                image = None
        except ValueError as e:
            return await interaction.response.send_message(f"{ES('error')} {e}", ephemeral=True)
        await set_config(interaction.guild_id, thumbnail_url=thumb, image_url=image)
        await self.panel.refresh(interaction)


class _LookModal(ui.Modal):
    def __init__(self, panel: "GoodbyePanel", cfg: dict):
        super().__init__(title="Goodbye look", timeout=300)
        self.panel = panel
        color = cfg.get("color")
        self.color = ui.TextInput(
            label="Accent color (hex)", required=False, max_length=7,
            default=f"#{color:06X}" if color else "", placeholder="#5865F2")
        self.delete = ui.TextInput(
            label="Auto-delete after seconds (0 = never)", required=False, max_length=5,
            default=str(cfg.get("delete_after") or 0))
        self.add_item(self.color)
        self.add_item(self.delete)

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.color.value.strip()
        color = None
        if raw:
            m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", raw)
            if not m:
                return await interaction.response.send_message(
                    f"{ES('error')} Invalid color. Example: `#5865F2`", ephemeral=True)
            color = int(m.group(1), 16)
        try:
            seconds = int(self.delete.value.strip() or 0)
            if not 0 <= seconds <= 86400:
                raise ValueError
        except ValueError:
            return await interaction.response.send_message(
                f"{ES('error')} Auto-delete must be a number between 0 and 86400.", ephemeral=True)
        await set_config(interaction.guild_id, color=color, delete_after=seconds or None)
        await self.panel.refresh(interaction)


class _ButtonAddModal(ui.Modal):
    def __init__(self, panel: "ButtonsPanel"):
        super().__init__(title="Add a link button", timeout=300)
        self.panel = panel
        self.label = ui.TextInput(label="Button label", max_length=80, placeholder="Rejoin the server")
        self.target = ui.TextInput(
            label="Link or channel ID", max_length=512,
            placeholder="https://...  or the ID of a channel in this server")
        self.add_item(self.label)
        self.add_item(self.target)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        target = self.target.value.strip()
        label = self.label.value.strip()
        if target.isdigit() and guild.get_channel(int(target)):
            url = f"https://discord.com/channels/{guild.id}/{int(target)}"
        elif (m := re.fullmatch(r"<#(\d+)>", target)) and guild.get_channel(int(m.group(1))):
            url = f"https://discord.com/channels/{guild.id}/{int(m.group(1))}"
        elif target.startswith(("http://", "https://")):
            url = target
        else:
            return await interaction.response.send_message(
                f"{ES('error')} Give me a `https://` link or the ID of a channel in this server.", ephemeral=True)
        buttons = get_buttons(await get_config(guild.id) or {})
        if len(buttons) >= MAX_BUTTONS:
            return await interaction.response.send_message(
                f"{ES('error')} You can have at most {MAX_BUTTONS} buttons.", ephemeral=True)
        buttons.append({"label": label, "url": url})
        await set_config(guild.id, buttons=json.dumps(buttons))
        await self.panel.refresh(interaction)


# --------------------------------------------------------------------------- #
# panels
# --------------------------------------------------------------------------- #
class ButtonsPanel(_OwnedView):
    """Add / remove the link buttons shown under the goodbye message."""

    def __init__(self, cog: "Goodbye", ctx: commands.Context, parent: "GoodbyePanel"):
        super().__init__(ctx)
        self.cog = cog
        self.back_to = parent

    async def refresh(self, interaction: discord.Interaction):
        await self.build()
        await interaction.response.edit_message(view=self)

    async def build(self) -> "ButtonsPanel":
        cfg = await get_config(self.guild.id) or {}
        buttons = get_buttons(cfg)
        self.clear_items()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('settings')} **Goodbye Buttons**  `{len(buttons)}/{MAX_BUTTONS}`"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "\n".join(f"`{i}.` [{b['label']}]({b['url']})" for i, b in enumerate(buttons, 1))
            if buttons else "*No buttons yet.*"
        ))
        c.add_item(ui.Separator())

        add = ui.Button(label="Add button", style=discord.ButtonStyle.success, disabled=len(buttons) >= MAX_BUTTONS)
        clear = ui.Button(label="Clear all", style=discord.ButtonStyle.danger, disabled=not buttons)
        back = ui.Button(label="Back", style=discord.ButtonStyle.secondary)

        async def on_add(interaction: discord.Interaction):
            await interaction.response.send_modal(_ButtonAddModal(self))

        async def on_clear(interaction: discord.Interaction):
            await set_config(self.guild.id, buttons=None)
            await self.refresh(interaction)

        async def on_back(interaction: discord.Interaction):
            self.stop()
            await self.back_to.build()
            await interaction.response.edit_message(view=self.back_to)

        add.callback, clear.callback, back.callback = on_add, on_clear, on_back
        c.add_item(ui.ActionRow(add, clear, back))

        if buttons:
            select = ui.Select(
                placeholder="Pick a button to remove...",
                options=[discord.SelectOption(label=f"{i}. {b['label'][:90]}", value=str(i - 1))
                         for i, b in enumerate(buttons, 1)],
            )

            async def on_remove(interaction: discord.Interaction):
                idx = int(interaction.data["values"][0])
                current = get_buttons(await get_config(self.guild.id) or {})
                if 0 <= idx < len(current):
                    current.pop(idx)
                    await set_config(self.guild.id, buttons=json.dumps(current) if current else None)
                await self.refresh(interaction)

            select.callback = on_remove
            c.add_item(ui.ActionRow(select))
        self.add_item(c)
        return self


class GoodbyePanel(_OwnedView):
    def __init__(self, cog: "Goodbye", ctx: commands.Context):
        super().__init__(ctx)
        self.cog = cog
        self._undo: dict | None = None   # values before the last preset, so it can be undone
        self._undo_name: str = ""

    async def refresh(self, interaction: discord.Interaction):
        await self.build()
        await interaction.response.edit_message(view=self)

    def _row(self, title: str, hint: str, label: str, handler, disabled: bool,
             style: discord.ButtonStyle = discord.ButtonStyle.secondary) -> ui.Section:
        btn = ui.Button(label=label, style=style, disabled=disabled)
        btn.callback = handler
        return ui.Section(ui.TextDisplay(f"**{title}**\n-# {hint}"), accessory=btn)

    async def build(self) -> "GoodbyePanel":
        cfg = await get_config(self.guild.id) or {}
        ready = bool(cfg.get("channel_id"))
        enabled = bool(cfg.get("enabled", 1))
        simple = (cfg.get("greet_type") or "container") == "simple"
        n_buttons = len(get_buttons(cfg))

        self.clear_items()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('settings')} **Goodbye Setup**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(_status_text(cfg, self.guild)))
        c.add_item(ui.Separator())

        # ---- channel + quick style ----------------------------------------------
        ch_select = ui.ChannelSelect(
            placeholder="Choose the goodbye channel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        )

        async def on_channel(interaction: discord.Interaction):
            ch_id = int(interaction.data["values"][0])
            channel = self.guild.get_channel(ch_id)
            if channel is None:
                return await interaction.response.send_message(f"{ES('error')} Channel not found.", ephemeral=True)
            me = channel.permissions_for(self.guild.me)
            if not (me.view_channel and me.send_messages):
                return await interaction.response.send_message(
                    f"{ES('error')} I can't send messages in {channel.mention}. Fix my permissions there first.",
                    ephemeral=True)
            await set_config(self.guild.id, channel_id=ch_id, enabled=1)
            await self.refresh(interaction)

        ch_select.callback = on_channel
        c.add_item(ui.ActionRow(ch_select))

        preset_select = ui.Select(
            placeholder="Quick style: pick a ready-made look...",
            options=[discord.SelectOption(label=p["name"], value=key, description=p["hint"][:100])
                     for key, p in PRESETS.items()],
            disabled=not ready,
        )

        async def on_preset(interaction: discord.Interaction):
            key = interaction.data["values"][0]
            fresh = await get_config(self.guild.id)
            self._undo = _snapshot(fresh, PRESETS[key]["fields"])
            self._undo_name = PRESETS[key]["name"]
            await set_config(self.guild.id, **PRESETS[key]["fields"])
            await self.refresh(interaction)

        preset_select.callback = on_preset
        c.add_item(ui.ActionRow(preset_select))

        # ---- editors ---------------------------------------------------------------
        async def on_text(interaction: discord.Interaction):
            await interaction.response.send_modal(_TextModal(self, await get_config(self.guild.id) or {}))

        async def on_media(interaction: discord.Interaction):
            await interaction.response.send_modal(_MediaModal(self, await get_config(self.guild.id) or {}))

        async def on_look(interaction: discord.Interaction):
            await interaction.response.send_modal(_LookModal(self, await get_config(self.guild.id) or {}))

        c.add_item(self._row(
            "Message text", "Title, description and the line above it" if not simple else "The goodbye message",
            "Edit", on_text, not ready, discord.ButtonStyle.primary))
        c.add_item(self._row(
            "Images", "Thumbnail (avatar by default) and big image", "Edit", on_media, not ready or simple))
        c.add_item(self._row(
            "Look", "Accent color and auto-delete timer", "Edit", on_look, not ready))
        c.add_item(ui.Separator())

        # ---- row A: on/off, preview, test, undo, close ---------------------------------
        toggle = ui.Button(
            label="Disable" if enabled else "Enable",
            style=discord.ButtonStyle.secondary if enabled else discord.ButtonStyle.success,
            disabled=not ready)
        preview = ui.Button(label="Preview", style=discord.ButtonStyle.primary, disabled=not ready)
        test = ui.Button(label="Send test", style=discord.ButtonStyle.secondary, disabled=not ready)
        close = ui.Button(label="Close", style=discord.ButtonStyle.danger)

        async def on_toggle(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            await set_config(self.guild.id, enabled=0 if fresh.get("enabled", 1) else 1)
            await self.refresh(interaction)

        async def on_preview(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            await interaction.response.defer(ephemeral=True)
            try:
                view, content = _build_goodbye_view(fresh, interaction.user)
                if view is not None:
                    await interaction.followup.send(view=view, ephemeral=True)
                else:
                    await interaction.followup.send(content=content, ephemeral=True)
            except Exception as e:
                await interaction.followup.send(f"{ES('error')} Preview failed: `{e}`", ephemeral=True)

        async def on_test(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            channel = self.guild.get_channel(fresh.get("channel_id") or 0)
            if channel is None:
                return await interaction.response.send_message(
                    f"{ES('error')} Goodbye channel is missing.", ephemeral=True)
            await interaction.response.defer(ephemeral=True)
            try:
                await self.cog._send_goodbye(channel, interaction.user, fresh, wait_delete=False)
                await interaction.followup.send(f"{ES('success')} Test sent to {channel.mention}.", ephemeral=True)
            except Exception as e:
                await interaction.followup.send(f"{ES('error')} Failed: `{e}`", ephemeral=True)

        async def on_close(interaction: discord.Interaction):
            self.stop()
            await interaction.response.edit_message(
                view=_success_view("Setup saved. Use `goodbye config` to review it."))

        toggle.callback, preview.callback, test.callback, close.callback = on_toggle, on_preview, on_test, on_close
        row_a = [toggle, preview, test]

        if self._undo is not None:
            undo = ui.Button(label=f"Undo {self._undo_name}", style=discord.ButtonStyle.secondary)

            async def on_undo(interaction: discord.Interaction):
                if self._undo is not None:
                    await set_config(self.guild.id, **self._undo)
                self._undo = None
                await self.refresh(interaction)

            undo.callback = on_undo
            row_a.append(undo)
        row_a.append(close)
        c.add_item(ui.ActionRow(*row_a))

        # ---- row B: style toggles ---------------------------------------------------
        type_btn = ui.Button(label=f"Type: {'simple' if simple else 'container'}",
                             style=discord.ButtonStyle.secondary, disabled=not ready)
        links_btn = ui.Button(label=f"Buttons ({n_buttons}/{MAX_BUTTONS})",
                              style=discord.ButtonStyle.secondary, disabled=not ready)

        async def on_type(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            now_simple = (fresh.get("greet_type") or "container") == "simple"
            await set_config(self.guild.id, greet_type="container" if now_simple else "simple")
            await self.refresh(interaction)

        async def on_links(interaction: discord.Interaction):
            sub = ButtonsPanel(self.cog, self.ctx, self)
            await sub.build()
            await interaction.response.edit_message(view=sub)

        type_btn.callback, links_btn.callback = on_type, on_links
        c.add_item(ui.ActionRow(type_btn, links_btn))

        self.add_item(c)
        return self


# --------------------------------------------------------------------------- #
# cog
# --------------------------------------------------------------------------- #
class Goodbye(commands.Cog):
    """Goodbye messages for members who leave."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        await init_db()

    # ---------------- commands ---------------- #
    @commands.group(name="goodbye", aliases=["bye"], invoke_without_command=True)
    @commands.guild_only()
    async def goodbye(self, ctx: commands.Context):
        try:
            from utils.category_help import send_category_help
            if await send_category_help(ctx, "goodbye", self.bot):
                return
        except Exception:
            log.debug("Ignored error", exc_info=True)

        p = ctx.prefix
        await ctx.send(view=_info_view(
            "Goodbye Commands",
            f"`{p}goodbye setup` Interactive setup panel (presets with undo, editors, preview)\n"
            f"`{p}goodbye presets` / `{p}goodbye preset <name>` Ready-made looks\n"
            f"`{p}goodbye preview [@member]` See the goodbye yourself, nothing is posted\n"
            f"`{p}goodbye channel #ch` Set goodbye channel\n"
            f"`{p}goodbye enable` / `{p}goodbye disable` Turn goodbye on or off (settings are kept)\n"
            f"`{p}goodbye type <simple/container>` Style\n"
            f"`{p}goodbye content <text>` Plain text above the container\n"
            f"`{p}goodbye title <text>` Container title\n"
            f"`{p}goodbye description <text>` Container description\n"
            f"`{p}goodbye message <text>` Simple mode message\n"
            f"`{p}goodbye color <#hex>` Accent color\n"
            f"`{p}goodbye thumbnail <url/off/none>` Thumbnail (member avatar by default)\n"
            f"`{p}goodbye image <url>` Main image\n"
            f"`{p}goodbye button add <url or #channel> <label>` Link button under the message\n"
            f"`{p}goodbye button remove/list/clear` Manage buttons\n"
            f"`{p}goodbye deleteafter <sec>` Auto-delete (0 = off)\n"
            f"`{p}goodbye test [@member]` Send a test goodbye to the channel\n"
            f"`{p}goodbye config` Current settings\n"
            f"`{p}goodbye variables` Template variables\n"
            f"`{p}goodbye reset` Delete every goodbye setting"
        ))

    @goodbye.command(name="setup", aliases=["panel"])
    @commands.has_permissions(administrator=True)
    async def goodbye_setup(self, ctx: commands.Context):
        panel = GoodbyePanel(self, ctx)
        await panel.build()
        await ctx.send(view=panel)

    @goodbye.command(name="channel")
    @commands.has_permissions(administrator=True)
    async def goodbye_channel(self, ctx: commands.Context, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages):
            return await ctx.send(view=_error_view(f"I can't send messages in {channel.mention}."))
        await set_config(ctx.guild.id, channel_id=channel.id, enabled=1)
        await ctx.send(view=_success_view(f"Goodbye channel set to {channel.mention}"))

    @goodbye.command(name="enable", aliases=["on"])
    @commands.has_permissions(administrator=True)
    async def goodbye_enable(self, ctx: commands.Context):
        cfg = await get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            return await ctx.send(view=_error_view(f"Set a channel first: `{ctx.prefix}goodbye setup`"))
        await set_config(ctx.guild.id, enabled=1)
        await ctx.send(view=_success_view("Goodbye messages are **on**."))

    @goodbye.command(name="disable", aliases=["off"])
    @commands.has_permissions(administrator=True)
    async def goodbye_disable(self, ctx: commands.Context):
        if not await get_config(ctx.guild.id):
            return await ctx.send(view=_error_view("Goodbye is not configured."))
        await set_config(ctx.guild.id, enabled=0)
        await ctx.send(view=_success_view(
            f"Goodbye messages are **off**. Settings are kept, `{ctx.prefix}goodbye enable` turns them back on."))

    @goodbye.command(name="type")
    @commands.has_permissions(administrator=True)
    async def goodbye_type(self, ctx: commands.Context, mode: str):
        mode = mode.lower()
        if mode not in ("simple", "container"):
            return await ctx.send(view=_error_view("Type must be `simple` or `container`."))
        await set_config(ctx.guild.id, greet_type=mode)
        await ctx.send(view=_success_view(f"Goodbye type set to `{mode}`"))

    @goodbye.command(name="content")
    @commands.has_permissions(administrator=True)
    async def goodbye_content(self, ctx: commands.Context, *, text: str = None):
        val = None if (text is None or text.lower() == "none") else text[:300]
        await set_config(ctx.guild.id, content_text=val)
        await ctx.send(view=_success_view(f"Content set:\n> {val[:200]}" if val else "Content cleared."))

    @goodbye.command(name="title")
    @commands.has_permissions(administrator=True)
    async def goodbye_title(self, ctx: commands.Context, *, title: str):
        if len(title) > 100:
            return await ctx.send(view=_error_view("Title can be at most 100 characters."))
        await set_config(ctx.guild.id, title=title)
        await ctx.send(view=_success_view(f"Title set: **{title}**"))

    @goodbye.command(name="description", aliases=["desc"])
    @commands.has_permissions(administrator=True)
    async def goodbye_description(self, ctx: commands.Context, *, description: str):
        if len(description) > 1800:
            return await ctx.send(view=_error_view("Description can be at most 1800 characters."))
        await set_config(ctx.guild.id, description=description)
        await ctx.send(view=_success_view(f"Description updated ({len(description)} chars)."))

    @goodbye.command(name="message", aliases=["msg"])
    @commands.has_permissions(administrator=True)
    async def goodbye_message(self, ctx: commands.Context, *, message: str):
        if len(message) > 1900:
            return await ctx.send(view=_error_view("Message can be at most 1900 characters."))
        await set_config(ctx.guild.id, message=message)
        await ctx.send(view=_success_view(f"Simple message updated ({len(message)} chars)."))

    @goodbye.command(name="color", aliases=["colour"])
    @commands.has_permissions(administrator=True)
    async def goodbye_color(self, ctx: commands.Context, color: str):
        match = re.match(r"^#?([0-9A-Fa-f]{6})$", color.strip())
        if not match:
            return await ctx.send(view=_error_view("Invalid hex color. Example: `#5865F2`"))
        await set_config(ctx.guild.id, color=int(match.group(1), 16))
        await ctx.send(view=_success_view(f"Accent color set to `#{match.group(1).upper()}`"))

    async def _set_media(self, ctx: commands.Context, column: str, label: str, url: str):
        url = url.strip()
        if url.lower() == THUMB_OFF and column == "thumbnail_url":
            await set_config(ctx.guild.id, thumbnail_url=THUMB_OFF)
            return await ctx.send(view=_success_view("Thumbnail hidden. Use `none` to go back to the member's avatar."))
        if url.lower() == "none":
            await set_config(ctx.guild.id, **{column: None})
            return await ctx.send(view=_success_view(f"{label} cleared."))
        if not (url.startswith(("http://", "https://")) or ("{" in url and "}" in url)):
            return await ctx.send(view=_error_view(
                "Provide a valid URL (`http://` / `https://`) or a variable like `{user_avatar}`."))
        await set_config(ctx.guild.id, **{column: url[:500]})
        await ctx.send(view=_success_view(f"{label} updated to: `{url[:100]}`"))

    @goodbye.command(name="thumbnail", aliases=["thumb"])
    @commands.has_permissions(administrator=True)
    async def goodbye_thumbnail(self, ctx: commands.Context, *, url: str):
        await self._set_media(ctx, "thumbnail_url", "Thumbnail", url)

    @goodbye.command(name="image", aliases=["img"])
    @commands.has_permissions(administrator=True)
    async def goodbye_image(self, ctx: commands.Context, *, url: str):
        await self._set_media(ctx, "image_url", "Image", url)

    @goodbye.group(name="button", aliases=["buttons", "btn"], invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    async def goodbye_button(self, ctx: commands.Context):
        buttons = get_buttons(await get_config(ctx.guild.id) or {})
        listing = (
            "\n".join(f"`{i}.` [{b['label']}]({b['url']})" for i, b in enumerate(buttons, 1))
            if buttons else "*No buttons yet.*"
        )
        p = ctx.prefix
        await ctx.send(view=_info_view(
            f"Goodbye Buttons ({len(buttons)}/{MAX_BUTTONS})",
            f"{listing}\n\n"
            f"`{p}goodbye button add <url or #channel> <label>`\n"
            f"`{p}goodbye button remove <number>`\n"
            f"`{p}goodbye button clear`"
        ))

    @goodbye_button.command(name="add")
    @commands.has_permissions(administrator=True)
    async def goodbye_button_add(self, ctx: commands.Context, target: str, *, label: str):
        label = label.strip()
        if not label or len(label) > 80:
            return await ctx.send(view=_error_view("Label must be 1 to 80 characters."))
        m = re.fullmatch(r"<#(\d+)>", target.strip())
        if m:
            channel = ctx.guild.get_channel(int(m.group(1)))
            if channel is None:
                return await ctx.send(view=_error_view("I can't find that channel in this server."))
            url = f"https://discord.com/channels/{ctx.guild.id}/{channel.id}"
        elif target.startswith(("http://", "https://")) and len(target) <= 512:
            url = target
        else:
            return await ctx.send(view=_error_view("Target must be a `https://` link or a #channel."))
        buttons = get_buttons(await get_config(ctx.guild.id) or {})
        if len(buttons) >= MAX_BUTTONS:
            return await ctx.send(view=_error_view(f"You can have at most {MAX_BUTTONS} buttons."))
        buttons.append({"label": label, "url": url})
        await set_config(ctx.guild.id, buttons=json.dumps(buttons))
        await ctx.send(view=_success_view(f"Button **{label}** added ({len(buttons)}/{MAX_BUTTONS})."))

    @goodbye_button.command(name="remove", aliases=["delete"])
    @commands.has_permissions(administrator=True)
    async def goodbye_button_remove(self, ctx: commands.Context, number: int):
        buttons = get_buttons(await get_config(ctx.guild.id) or {})
        if not 1 <= number <= len(buttons):
            return await ctx.send(view=_error_view("No button with that number. See `goodbye button`."))
        gone = buttons.pop(number - 1)
        await set_config(ctx.guild.id, buttons=json.dumps(buttons) if buttons else None)
        await ctx.send(view=_success_view(f"Removed **{gone['label']}**."))

    @goodbye_button.command(name="list")
    @commands.has_permissions(administrator=True)
    async def goodbye_button_list(self, ctx: commands.Context):
        await self.goodbye_button.callback(self, ctx)

    @goodbye_button.command(name="clear")
    @commands.has_permissions(administrator=True)
    async def goodbye_button_clear(self, ctx: commands.Context):
        await set_config(ctx.guild.id, buttons=None)
        await ctx.send(view=_success_view("All goodbye buttons removed."))

    @goodbye.command(name="deleteafter", aliases=["da"])
    @commands.has_permissions(administrator=True)
    async def goodbye_deleteafter(self, ctx: commands.Context, seconds: int):
        if not 0 <= seconds <= 86400:
            return await ctx.send(view=_error_view("Seconds must be between 0 and 86400 (0 = never)."))
        await set_config(ctx.guild.id, delete_after=seconds or None)
        await ctx.send(view=_success_view(f"Auto-delete set to **{seconds}s**" if seconds else "Auto-delete disabled."))

    @goodbye.command(name="presets")
    @commands.has_permissions(administrator=True)
    async def goodbye_presets(self, ctx: commands.Context):
        lines = "\n".join(f"{ES('dot')} `{k}` **{v['name']}**: {v['hint']}" for k, v in PRESETS.items())
        await ctx.send(view=_info_view(
            "Goodbye Presets",
            f"{lines}\n\nApply one with `{ctx.prefix}goodbye preset <name>` or from `{ctx.prefix}goodbye setup`."))

    @goodbye.command(name="preset")
    @commands.has_permissions(administrator=True)
    async def goodbye_preset(self, ctx: commands.Context, name: str):
        """Apply a ready-made look. Shows an Undo button afterwards."""
        key = name.lower()
        if key not in PRESETS:
            return await ctx.send(view=_error_view(
                f"Unknown preset. Pick one of: {', '.join(f'`{k}`' for k in PRESETS)}"))
        before = _snapshot(await get_config(ctx.guild.id), PRESETS[key]["fields"])
        await set_config(ctx.guild.id, **PRESETS[key]["fields"])

        view = ui.LayoutView(timeout=120)
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(
            f"{ES('success')} Preset **{PRESETS[key]['name']}** applied. "
            f"See it with `{ctx.prefix}goodbye preview`."))
        undo = ui.Button(label="Undo", style=discord.ButtonStyle.secondary)

        async def on_undo(interaction: discord.Interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(f"{ES('error')} Not yours.", ephemeral=True)
            await set_config(ctx.guild.id, **before)
            view.stop()
            await interaction.response.edit_message(view=_success_view("Preset undone, your old text is back."))

        undo.callback = on_undo
        c.add_item(ui.ActionRow(undo))
        view.add_item(c)
        await ctx.send(view=view)

    @goodbye.command(name="preview")
    @commands.has_permissions(administrator=True)
    async def goodbye_preview(self, ctx: commands.Context, member: discord.Member = None):
        cfg = await get_config(ctx.guild.id)
        if not cfg:
            return await ctx.send(view=_error_view(f"Goodbye not configured. Use `{ctx.prefix}goodbye setup` first."))
        target = member or ctx.author
        try:
            view, content = _build_goodbye_view(cfg, target)
            if view is not None:
                await ctx.send(view=view)
            else:
                await ctx.send(content=content or f"{target.name} has left.",
                               allowed_mentions=discord.AllowedMentions.none())
        except Exception as e:
            await ctx.send(view=_error_view(f"Failed: `{e}`"))

    @goodbye.command(name="test")
    @commands.has_permissions(administrator=True)
    async def goodbye_test(self, ctx: commands.Context, member: discord.Member = None):
        cfg = await get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            return await ctx.send(view=_error_view(f"Goodbye not configured. Use `{ctx.prefix}goodbye setup` first."))
        channel = ctx.guild.get_channel(cfg["channel_id"])
        if not channel:
            return await ctx.send(view=_error_view("Goodbye channel no longer exists."))
        try:
            await self._send_goodbye(channel, member or ctx.author, cfg, wait_delete=False)
            await ctx.send(view=_success_view(f"Test goodbye sent to {channel.mention}"))
        except discord.Forbidden:
            await ctx.send(view=_error_view(f"I'm missing permissions in {channel.mention}."))
        except Exception as e:
            await ctx.send(view=_error_view(f"Failed: `{e}`"))

    @goodbye.command(name="config", aliases=["settings", "show"])
    @commands.has_permissions(administrator=True)
    async def goodbye_config(self, ctx: commands.Context):
        await ctx.send(view=_config_view(await get_config(ctx.guild.id), ctx.guild, ctx.prefix))

    @goodbye.command(name="variables", aliases=["vars"])
    async def goodbye_variables(self, ctx: commands.Context):
        await ctx.send(view=_variables_view())

    @goodbye.command(name="reset")
    @commands.has_permissions(administrator=True)
    async def goodbye_reset(self, ctx: commands.Context):
        if not await get_config(ctx.guild.id):
            return await ctx.send(view=_error_view("Goodbye is not configured."))

        view = ui.LayoutView(timeout=60)
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('error')} **Reset goodbye?**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "This deletes **all** goodbye settings.\n"
            f"To only stop the messages, use `{ctx.prefix}goodbye disable` instead."))
        confirm = ui.Button(label="Delete everything", style=discord.ButtonStyle.danger)
        cancel = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)

        async def guard(interaction: discord.Interaction) -> bool:
            if interaction.user.id != ctx.author.id:
                await interaction.response.send_message(f"{ES('error')} Not yours.", ephemeral=True)
                return False
            return True

        async def on_confirm(interaction: discord.Interaction):
            if await guard(interaction):
                await delete_config(ctx.guild.id)
                view.stop()
                await interaction.response.edit_message(view=_success_view("Goodbye settings deleted."))

        async def on_cancel(interaction: discord.Interaction):
            if await guard(interaction):
                view.stop()
                await interaction.response.edit_message(view=_msg_view("info", "Cancelled."))

        confirm.callback, cancel.callback = on_confirm, on_cancel
        c.add_item(ui.ActionRow(confirm, cancel))
        view.add_item(c)
        await ctx.send(view=view)

    # ---------------- events ---------------- #
    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        cfg = await get_config(member.guild.id)
        if not cfg or not cfg.get("enabled", 1) or not cfg.get("channel_id"):
            return
        channel = member.guild.get_channel(cfg["channel_id"])
        if channel is None:
            return
        try:
            await self._send_goodbye(channel, member, cfg)
        except discord.Forbidden:
            print(f"[Goodbye] Missing permissions in #{channel} ({member.guild.id})")
        except Exception as e:
            print(f"[Goodbye] Failed to send goodbye: {e}")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        cfg = await get_config(channel.guild.id)
        if cfg and cfg.get("channel_id") == channel.id:
            await set_config(channel.guild.id, channel_id=None)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        await delete_config(guild.id)

    # ---------------- sending ---------------- #
    async def _send_goodbye(self, channel: discord.abc.Messageable, member: discord.Member, cfg: dict,
                            wait_delete: bool = True):
        view, content = _build_goodbye_view(cfg, member)
        kwargs: dict = {"allowed_mentions": discord.AllowedMentions.none()}
        delete_after = cfg.get("delete_after")
        if wait_delete and delete_after and delete_after > 0:
            kwargs["delete_after"] = delete_after

        if view is not None:
            await channel.send(view=view, **kwargs)
        else:
            link_buttons = _link_buttons(cfg)
            if link_buttons:
                plain = ui.View(timeout=None)
                for b in link_buttons:
                    plain.add_item(b)
                kwargs["view"] = plain
            await channel.send(content=content or f"{member.name} has left.", **kwargs)


async def setup(bot: commands.Bot):
    await bot.add_cog(Goodbye(bot))
