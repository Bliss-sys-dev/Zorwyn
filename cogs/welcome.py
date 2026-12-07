import logging as _logging
import asyncio
import io
import json
import re
import re as _re
from pathlib import Path

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from vision.emojis import E as _EMGR, partial as _EMOJI_PARTIAL
from utils.welcome_card import render_welcome_card


# --------------------------------------------------------------------------- #
# emoji helpers
# --------------------------------------------------------------------------- #
_LOCAL_KEY_MAP = {
    "success": "SUCCESS",
    "error": "ERROR",
    "info": "INFO",
    "wave": "WAVE",
    "user": "USER",
    "channel": "CHANNEL",
    "settings": "SETTINGS",
    "dot": "DOT",
    "timer": "CLOCK",
    "edit": "EDIT_ICO",
    "trash": "TRASH",
    "color": "COLOR",
    "image": "IMAGE",
    "test": "TEST",
}


def E(key: str) -> discord.PartialEmoji:
    return _EMOJI_PARTIAL(_LOCAL_KEY_MAP.get(key, key.upper()))


def ES(key: str) -> str:
    return _EMGR[_LOCAL_KEY_MAP.get(key, key.upper())]


# --------------------------------------------------------------------------- #
# constants
# --------------------------------------------------------------------------- #
DB_DIR = Path("db")
DB_PATH = DB_DIR / "welcome.db"

DEFAULT_ACCENT = discord.Colour(0x000000)
DEFAULT_ACCENT_INT = 0x000000
CARD_FILENAME = "welcome.png"

DEFAULT_SIMPLE = "Welcome {user} to **{server}**! You are our {member_number} member."
DEFAULT_TITLE = "Welcome"
DEFAULT_DESC = "Hey {user}, welcome to **{server}**!\nYou're our **{member_number}** member. Make yourself at home."
THUMB_OFF = "off"  # stored in thumbnail_url to hide the thumbnail (empty = member avatar)

# ready-made looks, applied from the setup panel or `greet preset <name>`
PRESETS: dict[str, dict] = {
    "classic": {
        "name": "Classic", "hint": "Clean black container with the member card",
        "fields": dict(greet_type="container", title="Welcome", color=0x000000, card=1, content_text=None,
                       description="Hey {user}, welcome to **{server}**!\nYou're our **{member_number}** member. Make yourself at home."),
    },
    "cozy": {
        "name": "Cozy", "hint": "Friendly and warm",
        "fields": dict(greet_type="container", title="Pull up a chair", color=0xF2A65A, card=1,
                       content_text="A new face just walked in, say hi {user}",
                       description="Glad you're here, {user_display}!\nYou're member **{member_count}** of **{server}**. Grab a seat, meet the crew and enjoy your stay."),
    },
    "royal": {
        "name": "Royal", "hint": "Gold accent, grand entrance",
        "fields": dict(greet_type="container", title="A new member has arrived", color=0xD4AF37, card=1,
                       content_text=None,
                       description="{user} has entered **{server}**.\nYou are our **{member_number}** member. Welcome to the family."),
    },
    "neon": {
        "name": "Neon", "hint": "Bright cyan, gaming vibe",
        "fields": dict(greet_type="container", title="Player joined the lobby", color=0x00E5FF, card=1,
                       content_text=None,
                       description="{user} just spawned in **{server}**!\nPlayer **{member_count}** has entered. Check the rules and jump in."),
    },
    "minimal": {
        "name": "Minimal", "hint": "Short text, no card",
        "fields": dict(greet_type="container", title="Welcome", color=0x2B2D31, card=0, content_text=None,
                       description="Welcome {user} to **{server}**."),
    },
    "plain": {
        "name": "Plain text", "hint": "One simple line, no container",
        "fields": dict(greet_type="simple", message="Welcome {user} to **{server}**! You are our {member_number} member."),
    },
}

# only these columns may be written through set_config()
_COLUMNS = {
    "channel_id", "greet_type", "message", "content_text", "title", "description",
    "color", "thumbnail_url", "image_url", "delete_after", "enabled", "card",
    "buttons", "card_bg", "rejoin", "rejoin_message",
}
# card_bg (a BLOB) is left out of normal reads so it is not cached or copied around
_READ_COLS = (
    "guild_id, channel_id, greet_type, message, content_text, title, description, color, "
    "thumbnail_url, image_url, delete_after, enabled, card, buttons, rejoin, rejoin_message, "
    "(card_bg IS NOT NULL) AS has_bg"
)
MAX_BUTTONS = 5
DEFAULT_REJOIN = "Welcome back {user}! This is your **{join_count}** time joining **{server}**."

_cache: dict[int, dict | None] = {}


# --------------------------------------------------------------------------- #
# database
# --------------------------------------------------------------------------- #
async def init_db():
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS welcome (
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
                enabled        INTEGER DEFAULT 1
            )
        """)
        for ddl in (
            "ALTER TABLE welcome ADD COLUMN card INTEGER DEFAULT 1",   # generated welcome card
            "ALTER TABLE welcome ADD COLUMN buttons TEXT",             # JSON list of link buttons
            "ALTER TABLE welcome ADD COLUMN card_bg BLOB",             # custom card background (PNG)
            "ALTER TABLE welcome ADD COLUMN rejoin INTEGER DEFAULT 1", # "welcome back" for returning members
            "ALTER TABLE welcome ADD COLUMN rejoin_message TEXT",
        ):
            try:
                await db.execute(ddl)
            except aiosqlite.OperationalError:
                pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS seen (
                guild_id   INTEGER,
                user_id    INTEGER,
                join_count INTEGER DEFAULT 1,
                PRIMARY KEY (guild_id, user_id)
            )
        """)
        await db.commit()


async def get_config(guild_id: int) -> dict | None:
    if guild_id in _cache:
        return dict(_cache[guild_id]) if _cache[guild_id] else None
    async with aiosqlite.connect(str(DB_PATH)) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"SELECT {_READ_COLS} FROM welcome WHERE guild_id = ?", (guild_id,)) as cur:
            row = await cur.fetchone()
    cfg = dict(row) if row else None
    _cache[guild_id] = cfg
    return dict(cfg) if cfg else None


async def set_config(guild_id: int, **fields):
    bad = set(fields) - _COLUMNS
    if bad:
        raise ValueError(f"Unknown welcome column(s): {', '.join(sorted(bad))}")
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("INSERT OR IGNORE INTO welcome (guild_id) VALUES (?)", (guild_id,))
        for col, val in fields.items():
            await db.execute(f"UPDATE welcome SET {col} = ? WHERE guild_id = ?", (val, guild_id))
        await db.commit()
    _cache.pop(guild_id, None)


async def delete_config(guild_id: int):
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("DELETE FROM welcome WHERE guild_id = ?", (guild_id,))
        await db.commit()
    _cache.pop(guild_id, None)


async def get_card_bg(guild_id: int) -> bytes | None:
    async with aiosqlite.connect(str(DB_PATH)) as db:
        async with db.execute("SELECT card_bg FROM welcome WHERE guild_id = ?", (guild_id,)) as cur:
            row = await cur.fetchone()
    return row[0] if row and row[0] else None


async def record_join(guild_id: int, user_id: int) -> int:
    """Remember this join. Returns how many times the member had joined before (0 = first time)."""
    async with aiosqlite.connect(str(DB_PATH)) as db:
        async with db.execute(
            "SELECT join_count FROM seen WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        previous = row[0] if row else 0
        await db.execute(
            "INSERT INTO seen (guild_id, user_id, join_count) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET join_count = ?",
            (guild_id, user_id, previous + 1, previous + 1),
        )
        await db.commit()
    return previous


async def record_leave(guild_id: int, user_id: int):
    """Members who were here before this feature existed get counted once, when they leave."""
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute(
            "INSERT OR IGNORE INTO seen (guild_id, user_id, join_count) VALUES (?, ?, 1)", (guild_id, user_id)
        )
        await db.commit()


async def forget_guild(guild_id: int):
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("DELETE FROM seen WHERE guild_id = ?", (guild_id,))
        await db.commit()


def get_buttons(cfg: dict) -> list[dict]:
    try:
        data = json.loads(cfg.get("buttons") or "[]")
        return [b for b in data if isinstance(b, dict) and b.get("label") and b.get("url")][:MAX_BUTTONS]
    except (ValueError, TypeError):
        return []


# --------------------------------------------------------------------------- #
# template variables
# --------------------------------------------------------------------------- #
def _ordinal(n: int) -> str:
    s = ["th", "st", "nd", "rd"]
    v = n % 100
    return str(n) + (s[(v - 20) % 10] if 20 < v and (v - 20) % 10 < len(s) else s[v] if v < len(s) else s[0])


def _resolve_vars(template: str, member: discord.Member, extras: dict | None = None) -> str:
    if not template:
        return ""
    guild = member.guild
    member_count = guild.member_count or 1
    join_ts = int(member.joined_at.timestamp()) if member.joined_at else 0
    created_ts = int(member.created_at.timestamp())

    vars_map = {
        "{user}":          member.mention,
        "{user_name}":     member.name,
        "{user_display}":  member.display_name,
        "{user_tag}":      str(member),
        "{user_id}":       str(member.id),
        "{user_avatar}":   str(member.display_avatar.url),
        "{member_count}":  str(member_count),
        "{member_number}": _ordinal(member_count),
        "{server}":        guild.name,
        "{server_id}":     str(guild.id),
        "{server_icon}":   str(guild.icon.url) if guild.icon else "",
        "{join_time}":     f"<t:{join_ts}:F>" if join_ts else "Unknown",
        "{join_ago}":      f"<t:{join_ts}:R>" if join_ts else "Unknown",
        "{account_age}":   f"<t:{created_ts}:R>",
        "{created_date}":  f"<t:{created_ts}:D>",
        "{join_count}":    "1",
    }
    if extras:
        vars_map.update(extras)
    # longest keys first so {user_name} is never clipped by {user}
    for key, value in sorted(vars_map.items(), key=lambda kv: -len(kv[0])):
        template = template.replace(key, value)
    return template


# --------------------------------------------------------------------------- #
# small views
# --------------------------------------------------------------------------- #
def _msg_view(icon: str, text: str) -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES(icon)} {text}"))
    view.add_item(c)
    return view


def _error_view(text: str) -> ui.LayoutView:
    return _msg_view("error", text)


def _success_view(text: str) -> ui.LayoutView:
    return _msg_view("success", text)


def _info_view(title: str, body: str) -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('info')} **{title}**"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(body))
    view.add_item(c)
    return view


def _on_off(value) -> str:
    return f"{ES('success')} On" if value else f"{ES('error')} Off"


def _status_text(cfg: dict | None, guild: discord.Guild) -> str:
    """Shared summary used by both `greet config` and the setup panel."""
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
        f"{ES('dot')} **Card:** {_on_off(cfg.get('card', 1) != 0)}"
        f"{' (custom background)' if cfg.get('has_bg') else ''}\n"
        f"{ES('dot')} **Welcome back:** {_on_off(cfg.get('rejoin', 1))}\n"
        f"{ES('dot')} **Buttons:** `{len(get_buttons(cfg))}/{MAX_BUTTONS}`\n"
        f"{ES('dot')} **Color:** `{f'#{color:06X}' if color else '#000000 (default)'}`\n"
        f"{ES('dot')} **Auto-delete:** `{f'{delete_after}s' if delete_after else 'Never'}`\n"
        f"-# Card background: `greet cardbg` + image  •  all commands: `greet`"
    )


def _config_view(cfg: dict | None, guild: discord.Guild, prefix: str) -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('settings')} **Welcome Configuration**"))
    c.add_item(ui.Separator())

    if not cfg or not cfg.get("channel_id"):
        c.add_item(ui.TextDisplay(
            f"{ES('error')} **Status:** Not set up\n\nUse `{prefix}greet setup` to get started."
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
        content = cfg.get("content_text") or "*(not set, member will be pinged)*"
        thumb = cfg.get("thumbnail_url") or "*(member avatar)*"
        image = cfg.get("image_url") or "*(not set)*"
        c.add_item(ui.TextDisplay(
            f"{ES('edit')} **Title:** {title[:100]}\n"
            f"{ES('edit')} **Description:**\n```\n{desc[:300]}\n```\n"
            f"{ES('edit')} **Content (above):** {content[:100]}\n"
            f"{ES('image')} **Thumbnail:** {thumb[:80]}\n"
            f"{ES('image')} **Image:** {image[:80]}"
        ))

    c.add_item(ui.Separator())
    rejoin_msg = cfg.get("rejoin_message") or DEFAULT_REJOIN
    c.add_item(ui.TextDisplay(f"{ES('edit')} **Welcome back text:**\n```\n{rejoin_msg[:300]}\n```"))
    buttons = get_buttons(cfg)
    if buttons:
        c.add_item(ui.TextDisplay(
            f"{ES('dot')} **Buttons:**\n" + "\n".join(f"`{i}.` {b['label']}" for i, b in enumerate(buttons, 1))
        ))

    c.add_item(ui.Separator(visible=False))
    c.add_item(ui.TextDisplay(f"-# `{prefix}greet setup` opens the editor • `{prefix}greet variables` lists variables"))
    view.add_item(c)
    return view


def _variables_view() -> ui.LayoutView:
    view = ui.LayoutView()
    c = ui.Container(accent_color=DEFAULT_ACCENT)
    c.add_item(ui.TextDisplay(f"{ES('info')} **Available Variables**"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(
        "Use these in any text field (message, title, description, content, thumbnail, image):\n\n"
        f"{ES('dot')} `{{user}}` Member mention (@User)\n"
        f"{ES('dot')} `{{user_name}}` Username\n"
        f"{ES('dot')} `{{user_display}}` Display name\n"
        f"{ES('dot')} `{{user_tag}}` Full tag\n"
        f"{ES('dot')} `{{user_id}}` Member ID\n"
        f"{ES('dot')} `{{user_avatar}}` Avatar URL (for thumbnail/image)\n"
        f"{ES('dot')} `{{member_count}}` Total members (e.g. 100)\n"
        f"{ES('dot')} `{{member_number}}` Ordinal (e.g. 100th)\n"
        f"{ES('dot')} `{{server}}` Server name\n"
        f"{ES('dot')} `{{server_id}}` Server ID\n"
        f"{ES('dot')} `{{server_icon}}` Server icon URL (for thumbnail/image)\n"
        f"{ES('dot')} `{{join_time}}` Join date and time\n"
        f"{ES('dot')} `{{join_ago}}` Joined (relative, e.g. 2 minutes ago)\n"
        f"{ES('dot')} `{{account_age}}` Account age (relative)\n"
        f"{ES('dot')} `{{created_date}}` Account creation date\n"
        f"{ES('dot')} `{{join_count}}` How many times the member joined (useful for welcome back)"
    ))
    view.add_item(c)
    return view


# --------------------------------------------------------------------------- #
# the welcome message itself
# --------------------------------------------------------------------------- #
def _link_buttons(cfg: dict) -> list[ui.Button]:
    out = []
    for b in get_buttons(cfg):
        try:
            out.append(ui.Button(style=discord.ButtonStyle.link, label=b["label"][:80], url=b["url"]))
        except Exception:
            continue
    return out


def _build_welcome_view(
    cfg: dict, member: discord.Member, card: bool = False, extras: dict | None = None
) -> tuple[ui.LayoutView | None, str | None]:
    greet_type = cfg.get("greet_type") or "container"

    if greet_type == "simple":
        template = cfg.get("message") or DEFAULT_SIMPLE
        return None, _resolve_vars(template, member, extras)[:2000]

    content_text = cfg.get("content_text")
    resolved_content = _resolve_vars(content_text, member, extras) if content_text else None

    title = _resolve_vars(cfg.get("title") or DEFAULT_TITLE, member, extras)[:100]
    desc = _resolve_vars(cfg.get("description") or DEFAULT_DESC, member, extras)[:1800]

    accent = discord.Colour(cfg.get("color") or DEFAULT_ACCENT_INT)
    view = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=accent)

    # ping line (outside the title block so the member gets a real notification)
    c.add_item(ui.TextDisplay((resolved_content or member.mention)[:1000]))
    c.add_item(ui.Separator(visible=False))

    # thumbnail: the member's own avatar by default, "off" hides it, any URL overrides it
    raw_thumb = (cfg.get("thumbnail_url") or "").strip()
    if raw_thumb.lower() == THUMB_OFF:
        thumbnail_url = None
    elif raw_thumb:
        t = _resolve_vars(raw_thumb, member, extras).strip()
        thumbnail_url = t if t.startswith(("http://", "https://")) else str(member.display_avatar.url)
    else:
        thumbnail_url = str(member.display_avatar.url)

    header_text = ui.TextDisplay(f"{ES('wave')} **{title}**\n-# {member.guild.name}")
    if thumbnail_url:
        try:
            c.add_item(ui.Section(
                header_text,
                accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=thumbnail_url)),
            ))
        except Exception:
            c.add_item(header_text)
    else:
        c.add_item(header_text)

    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(desc))

    image_url = None
    if cfg.get("image_url"):
        i = _resolve_vars(cfg["image_url"], member, extras).strip()
        if i.startswith(("http://", "https://")):
            image_url = i

    if image_url:
        try:
            c.add_item(ui.Separator(visible=False))
            gallery = ui.MediaGallery()
            gallery.add_item(media=discord.UnfurledMediaItem(url=image_url))
            c.add_item(gallery)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
    elif card:  # default: generated "you're the 193rd member" banner
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{CARD_FILENAME}")))

    link_buttons = _link_buttons(cfg)
    if link_buttons:
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.ActionRow(*link_buttons))

    join_ts = int(member.joined_at.timestamp()) if member.joined_at else 0
    created_ts = int(member.created_at.timestamp())
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(
        f"-# {ES('user')} Member **#{member.guild.member_count or 1}**"
        f"  •  Account created <t:{created_ts}:R>"
        + (f"  •  Joined <t:{join_ts}:R>" if join_ts else "")
    ))

    view.add_item(c)
    return view, None


# --------------------------------------------------------------------------- #
# interactive setup panel
# --------------------------------------------------------------------------- #
def _clean_media(value: str) -> str | None:
    """Normalise a thumbnail / image input. Returns None to clear. Raises ValueError when invalid."""
    value = (value or "").strip()
    if not value or value.lower() in ("none", "reset", "default"):
        return None
    if value.lower() == THUMB_OFF:
        return THUMB_OFF
    if value.startswith(("http://", "https://")) or ("{" in value and "}" in value):
        return value[:500]
    raise ValueError("Use a link starting with https:// or a variable like {user_avatar}.")


class _TextModal(ui.Modal):
    """Edits the text fields that belong to the current greet type."""

    def __init__(self, panel: "WelcomePanel", cfg: dict):
        super().__init__(title="Edit welcome text", timeout=300)
        self.panel = panel
        self.simple = (cfg.get("greet_type") or "container") == "simple"

        if self.simple:
            self.message = ui.TextInput(
                label="Message", style=discord.TextStyle.paragraph, required=False,
                max_length=1500, default=cfg.get("message") or DEFAULT_SIMPLE,
                placeholder="Welcome {user} to {server}!",
            )
            self.add_item(self.message)
        else:
            self.t_title = ui.TextInput(
                label="Title", required=False, max_length=100,
                default=cfg.get("title") or DEFAULT_TITLE,
            )
            self.t_desc = ui.TextInput(
                label="Description", style=discord.TextStyle.paragraph, required=False,
                max_length=1500, default=cfg.get("description") or DEFAULT_DESC,
            )
            self.t_content = ui.TextInput(
                label="Text above the container (optional)", required=False, max_length=300,
                default=cfg.get("content_text") or "", placeholder="Leave empty to just ping the member",
            )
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
    def __init__(self, panel: "WelcomePanel", cfg: dict):
        super().__init__(title="Welcome images", timeout=300)
        self.panel = panel
        self.thumb = ui.TextInput(
            label="Thumbnail (empty = member avatar, off = hide)", required=False, max_length=500,
            default=cfg.get("thumbnail_url") or "", placeholder="https://...  or  {server_icon}  or  off",
        )
        self.image = ui.TextInput(
            label="Big image (empty = generated member card)", required=False, max_length=500,
            default=cfg.get("image_url") or "", placeholder="https://...",
        )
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
    def __init__(self, panel: "WelcomePanel", cfg: dict):
        super().__init__(title="Welcome look", timeout=300)
        self.panel = panel
        color = cfg.get("color")
        self.color = ui.TextInput(
            label="Accent color (hex)", required=False, max_length=7,
            default=f"#{color:06X}" if color else "", placeholder="#5865F2",
        )
        self.delete = ui.TextInput(
            label="Auto-delete after seconds (0 = never)", required=False, max_length=5,
            default=str(cfg.get("delete_after") or 0),
        )
        self.add_item(self.color)
        self.add_item(self.delete)

    async def on_submit(self, interaction: discord.Interaction):
        raw_color = self.color.value.strip()
        color = None
        if raw_color:
            m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", raw_color)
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


class _RejoinModal(ui.Modal):
    def __init__(self, panel: "WelcomePanel", cfg: dict):
        super().__init__(title="Welcome back text", timeout=300)
        self.panel = panel
        self.text = ui.TextInput(
            label="Shown to members who join again", style=discord.TextStyle.paragraph,
            required=False, max_length=1500, default=cfg.get("rejoin_message") or DEFAULT_REJOIN,
            placeholder="Welcome back {user}! This is your {join_count} time joining {server}.",
        )
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        value = self.text.value.strip()
        await set_config(interaction.guild_id, rejoin_message=None if not value or value == DEFAULT_REJOIN else value)
        await self.panel.refresh(interaction)


class _ButtonAddModal(ui.Modal):
    def __init__(self, panel: "ButtonsPanel"):
        super().__init__(title="Add a link button", timeout=300)
        self.panel = panel
        self.label = ui.TextInput(label="Button label", max_length=80, placeholder="Read the rules")
        self.target = ui.TextInput(
            label="Link or channel ID", max_length=512,
            placeholder="https://...  or the ID of a channel in this server",
        )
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


class _OwnedView(ui.LayoutView):
    """Only the admin who opened the panel can press its buttons."""

    def __init__(self, ctx: commands.Context, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.ctx = ctx
        self.guild = ctx.guild

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(f"{ES('error')} This panel isn't yours.", ephemeral=True)
            return False
        return True


class ButtonsPanel(_OwnedView):
    """Add / remove the link buttons shown under the welcome message."""

    def __init__(self, cog: "Welcomer", ctx: commands.Context, parent: "WelcomePanel"):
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
        c.add_item(ui.TextDisplay(f"{ES('settings')} **Welcome Buttons**  `{len(buttons)}/{MAX_BUTTONS}`"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "\n".join(f"`{i}.` [{b['label']}]({b['url']})" for i, b in enumerate(buttons, 1))
            if buttons else "*No buttons yet. Add a Rules, Roles or Support shortcut for new members.*"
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


class WelcomePanel(_OwnedView):
    def __init__(self, cog: "Welcomer", ctx: commands.Context):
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

    async def build(self) -> "WelcomePanel":
        cfg = await get_config(self.guild.id) or {}
        ready = bool(cfg.get("channel_id"))
        enabled = bool(cfg.get("enabled", 1))
        simple = (cfg.get("greet_type") or "container") == "simple"
        card_on = cfg.get("card", 1) != 0
        rejoin_on = bool(cfg.get("rejoin", 1))
        n_buttons = len(get_buttons(cfg))

        self.clear_items()
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('settings')} **Welcome Setup**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(_status_text(cfg, self.guild)))
        c.add_item(ui.Separator())

        # ---- channel + quick style --------------------------------------------------
        ch_select = ui.ChannelSelect(
            placeholder="Choose the welcome channel...",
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
                    ephemeral=True,
                )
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
            fresh = await get_config(self.guild.id) or {}
            self._undo = {k: fresh.get(k) for k in PRESETS[key]["fields"]}
            self._undo_name = PRESETS[key]["name"]
            await set_config(self.guild.id, **PRESETS[key]["fields"])
            await self.refresh(interaction)

        preset_select.callback = on_preset
        c.add_item(ui.ActionRow(preset_select))
        c.add_item(ui.Separator())

        # ---- editors ---------------------------------------------------------------
        async def on_text(interaction: discord.Interaction):
            await interaction.response.send_modal(_TextModal(self, await get_config(self.guild.id) or {}))

        async def on_media(interaction: discord.Interaction):
            await interaction.response.send_modal(_MediaModal(self, await get_config(self.guild.id) or {}))

        async def on_look(interaction: discord.Interaction):
            await interaction.response.send_modal(_LookModal(self, await get_config(self.guild.id) or {}))

        async def on_rejoin_text(interaction: discord.Interaction):
            await interaction.response.send_modal(_RejoinModal(self, await get_config(self.guild.id) or {}))

        c.add_item(self._row(
            "Message text", "Title, description and the line above it" if not simple else "The welcome message",
            "Edit", on_text, not ready, discord.ButtonStyle.primary))
        c.add_item(self._row(
            "Images", "Thumbnail (avatar by default) and big image", "Edit", on_media, not ready or simple))
        c.add_item(self._row(
            "Look", "Accent color and auto-delete timer", "Edit", on_look, not ready))
        c.add_item(self._row(
            "Welcome back", "Text for members who join again", "Edit", on_rejoin_text, not ready))
        c.add_item(ui.Separator())

        # ---- row A: on/off, preview, test, close -------------------------------------
        toggle = ui.Button(
            label="Disable" if enabled else "Enable",
            style=discord.ButtonStyle.secondary if enabled else discord.ButtonStyle.success,
            disabled=not ready,
        )
        preview = ui.Button(label="Preview", style=discord.ButtonStyle.primary, disabled=not ready)
        test = ui.Button(label="Send test", style=discord.ButtonStyle.secondary, disabled=not ready)
        close = ui.Button(label="Close", style=discord.ButtonStyle.danger)

        async def on_toggle(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            await set_config(self.guild.id, enabled=0 if fresh.get("enabled", 1) else 1)
            await self.refresh(interaction)

        async def on_preview(interaction: discord.Interaction):
            """Shows the welcome only to the admin (ephemeral), nothing is posted in the channel."""
            fresh = await get_config(self.guild.id) or {}
            await interaction.response.defer(ephemeral=True)
            try:
                await self.cog._preview(interaction, interaction.user, fresh)
            except Exception as e:
                await interaction.followup.send(f"{ES('error')} Preview failed: `{e}`", ephemeral=True)

        async def on_test(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            channel = self.guild.get_channel(fresh.get("channel_id") or 0)
            if channel is None:
                return await interaction.response.send_message(f"{ES('error')} Welcome channel is missing.", ephemeral=True)
            await interaction.response.defer(ephemeral=True)
            try:
                await self.cog._send_welcome(channel, interaction.user, fresh, wait_delete=False)
                await interaction.followup.send(f"{ES('success')} Test sent to {channel.mention}.", ephemeral=True)
            except Exception as e:
                await interaction.followup.send(f"{ES('error')} Failed: `{e}`", ephemeral=True)

        async def on_close(interaction: discord.Interaction):
            self.stop()
            await interaction.response.edit_message(view=_success_view("Setup saved. Use `greet config` to review it."))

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

        # ---- row B: style toggles ----------------------------------------------------
        type_btn = ui.Button(label=f"Type: {'simple' if simple else 'container'}",
                             style=discord.ButtonStyle.secondary, disabled=not ready)
        card_btn = ui.Button(label=f"Card: {'on' if card_on else 'off'}",
                             style=discord.ButtonStyle.secondary, disabled=not ready or simple)
        rejoin_btn = ui.Button(label=f"Welcome back: {'on' if rejoin_on else 'off'}",
                               style=discord.ButtonStyle.secondary, disabled=not ready)
        links_btn = ui.Button(label=f"Buttons ({n_buttons}/{MAX_BUTTONS})",
                              style=discord.ButtonStyle.secondary, disabled=not ready)

        async def on_type(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            now_simple = (fresh.get("greet_type") or "container") == "simple"
            await set_config(self.guild.id, greet_type="container" if now_simple else "simple")
            await self.refresh(interaction)

        async def on_card(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            await set_config(self.guild.id, card=0 if fresh.get("card", 1) != 0 else 1)
            await self.refresh(interaction)

        async def on_rejoin(interaction: discord.Interaction):
            fresh = await get_config(self.guild.id) or {}
            await set_config(self.guild.id, rejoin=0 if fresh.get("rejoin", 1) else 1)
            await self.refresh(interaction)

        async def on_links(interaction: discord.Interaction):
            sub = ButtonsPanel(self.cog, self.ctx, self)
            await sub.build()
            await interaction.response.edit_message(view=sub)

        type_btn.callback, card_btn.callback, rejoin_btn.callback, links_btn.callback = on_type, on_card, on_rejoin, on_links
        c.add_item(ui.ActionRow(type_btn, card_btn, rejoin_btn, links_btn))

        self.add_item(c)
        return self


# --------------------------------------------------------------------------- #
# custom card background
# --------------------------------------------------------------------------- #
def _prepare_bg(raw: bytes) -> bytes:
    """Validate an uploaded image and store it as a PNG no bigger than 1024x1024."""
    from PIL import Image
    img = Image.open(io.BytesIO(raw))
    if img.width * img.height > 40_000_000:
        raise ValueError("image too large")
    img = img.convert("RGB")
    img.thumbnail((1024, 1024))
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


# --------------------------------------------------------------------------- #
# cog
# --------------------------------------------------------------------------- #
class Welcomer(commands.Cog):
    """Automatic welcome messages for new members."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        await init_db()

    # ---------------- commands ---------------- #
    @commands.group(name="greet", aliases=["welcome"], invoke_without_command=True)
    @commands.guild_only()
    async def greet(self, ctx: commands.Context):
        try:
            from utils.category_help import send_category_help
            if await send_category_help(ctx, "greet", self.bot):
                return
            if await send_category_help(ctx, "welcome", self.bot):
                return
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        p = ctx.prefix
        await ctx.send(view=_info_view(
            "Greet Commands",
            f"`{p}greet setup` Interactive setup panel (presets, editors, preview)\n"
            f"`{p}greet presets` / `{p}greet preset <name>` Ready-made looks\n"
            f"`{p}greet preview [@member]` See the welcome yourself, nothing is posted\n"
            f"`{p}greet channel #ch` Set welcome channel\n"
            f"`{p}greet enable` / `{p}greet disable` Turn welcome on or off (settings are kept)\n"
            f"`{p}greet type <simple/container>` Greet style\n"
            f"`{p}greet content <text>` Plain message above the container\n"
            f"`{p}greet title <text>` Container title\n"
            f"`{p}greet description <text>` Container description\n"
            f"`{p}greet message <text>` Simple mode message\n"
            f"`{p}greet color <#hex>` Accent color\n"
            f"`{p}greet thumbnail <url/off/none>` Thumbnail (member avatar by default)\n"
            f"`{p}greet image <url>` Main image\n"
            f"`{p}greet card <on/off>` Generated member card\n"
            f"`{p}greet cardbg` Attach an image to use as the card background (`none` resets)\n"
            f"`{p}greet button add <url or #channel> <label>` Link button under the welcome\n"
            f"`{p}greet button remove/list/clear` Manage buttons\n"
            f"`{p}greet rejoin <on/off>` / `{p}greet rejoinmsg <text>` Welcome back for returning members\n"
            f"`{p}greet deleteafter <sec>` Auto-delete (0 = off)\n"
            f"`{p}greet test [@member]` / `{p}greet testback [@member]` Preview welcome / welcome back\n"
            f"`{p}greet config` Current settings\n"
            f"`{p}greet variables` Template variables\n"
            f"`{p}greet reset` Delete every welcome setting"
        ))

    @greet.command(name="setup", aliases=["panel"])
    @commands.has_permissions(administrator=True)
    async def greet_setup(self, ctx: commands.Context):
        panel = WelcomePanel(self, ctx)
        await panel.build()
        await ctx.send(view=panel)

    @greet.command(name="channel")
    @commands.has_permissions(administrator=True)
    async def greet_channel(self, ctx: commands.Context, channel: discord.TextChannel = None):
        channel = channel or ctx.channel
        perms = channel.permissions_for(ctx.guild.me)
        if not (perms.view_channel and perms.send_messages):
            return await ctx.send(view=_error_view(f"I can't send messages in {channel.mention}."))
        await set_config(ctx.guild.id, channel_id=channel.id, enabled=1)
        await ctx.send(view=_success_view(f"Welcome channel set to {channel.mention}"))

    @greet.command(name="enable", aliases=["on"])
    @commands.has_permissions(administrator=True)
    async def greet_enable(self, ctx: commands.Context):
        cfg = await get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            return await ctx.send(view=_error_view(f"Set a channel first: `{ctx.prefix}greet setup`"))
        await set_config(ctx.guild.id, enabled=1)
        await ctx.send(view=_success_view("Welcome messages are **on**."))

    @greet.command(name="disable", aliases=["off"])
    @commands.has_permissions(administrator=True)
    async def greet_disable(self, ctx: commands.Context):
        cfg = await get_config(ctx.guild.id)
        if not cfg:
            return await ctx.send(view=_error_view("Welcome is not configured."))
        await set_config(ctx.guild.id, enabled=0)
        await ctx.send(view=_success_view(
            f"Welcome messages are **off**. Settings are kept, `{ctx.prefix}greet enable` turns them back on."
        ))

    @greet.command(name="type")
    @commands.has_permissions(administrator=True)
    async def greet_type(self, ctx: commands.Context, mode: str):
        mode = mode.lower()
        if mode not in ("simple", "container"):
            return await ctx.send(view=_error_view("Type must be `simple` or `container`."))
        await set_config(ctx.guild.id, greet_type=mode)
        await ctx.send(view=_success_view(f"Greet type set to `{mode}`"))

    @greet.command(name="content")
    @commands.has_permissions(administrator=True)
    async def greet_content(self, ctx: commands.Context, *, text: str = None):
        val = None if (text is None or text.lower() == "none") else text[:300]
        await set_config(ctx.guild.id, content_text=val)
        await ctx.send(view=_success_view(
            f"Content set:\n> {val[:200]}" if val else "Content cleared. The member will be pinged by default."
        ))

    @greet.command(name="title")
    @commands.has_permissions(administrator=True)
    async def greet_title(self, ctx: commands.Context, *, title: str):
        if len(title) > 100:
            return await ctx.send(view=_error_view("Title can be at most 100 characters."))
        await set_config(ctx.guild.id, title=title)
        await ctx.send(view=_success_view(f"Title set: **{title}**"))

    @greet.command(name="description", aliases=["desc"])
    @commands.has_permissions(administrator=True)
    async def greet_description(self, ctx: commands.Context, *, description: str):
        if len(description) > 1800:
            return await ctx.send(view=_error_view("Description can be at most 1800 characters."))
        await set_config(ctx.guild.id, description=description)
        await ctx.send(view=_success_view(f"Description updated ({len(description)} chars)."))

    @greet.command(name="message", aliases=["msg"])
    @commands.has_permissions(administrator=True)
    async def greet_message(self, ctx: commands.Context, *, message: str):
        if len(message) > 1900:
            return await ctx.send(view=_error_view("Message can be at most 1900 characters."))
        await set_config(ctx.guild.id, message=message)
        await ctx.send(view=_success_view(f"Simple message updated ({len(message)} chars)."))

    @greet.command(name="color", aliases=["colour"])
    @commands.has_permissions(administrator=True)
    async def greet_color(self, ctx: commands.Context, color: str):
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
            return await ctx.send(view=_success_view(
                f"{label} cleared." + (" The member's avatar is shown again." if column == "thumbnail_url" else "")
            ))
        if not (url.startswith(("http://", "https://")) or ("{" in url and "}" in url)):
            return await ctx.send(view=_error_view(
                "Provide a valid URL (`http://` / `https://`) or a variable like `{user_avatar}`."
            ))
        await set_config(ctx.guild.id, **{column: url})
        await ctx.send(view=_success_view(f"{label} updated to: `{url[:100]}`"))

    @greet.command(name="thumbnail", aliases=["thumb"])
    @commands.has_permissions(administrator=True)
    async def greet_thumbnail(self, ctx: commands.Context, *, url: str):
        await self._set_media(ctx, "thumbnail_url", "Thumbnail", url)

    @greet.command(name="image", aliases=["img"])
    @commands.has_permissions(administrator=True)
    async def greet_image(self, ctx: commands.Context, *, url: str):
        await self._set_media(ctx, "image_url", "Image", url)

    @greet.command(name="card")
    @commands.has_permissions(administrator=True)
    async def greet_card(self, ctx: commands.Context, mode: str):
        """Turn the generated "you're the 193rd member" banner on or off."""
        mode = mode.lower()
        if mode not in ("on", "off"):
            return await ctx.send(view=_error_view(f"Use `{ctx.prefix}greet card on` or `{ctx.prefix}greet card off`."))
        await set_config(ctx.guild.id, card=1 if mode == "on" else 0)
        await ctx.send(view=_success_view(
            "Welcome card enabled. It uses the member's banner, or their avatar if they have none."
            if mode == "on" else "Welcome card disabled."
        ))

    @greet.command(name="cardbg", aliases=["cardbackground"])
    @commands.has_permissions(administrator=True)
    async def greet_cardbg(self, ctx: commands.Context, option: str = None):
        """Use your own image as the welcome card background. Attach an image to the command."""
        if option and option.lower() in ("none", "reset", "off", "default"):
            await set_config(ctx.guild.id, card_bg=None)
            return await ctx.send(view=_success_view("Card background reset. The member's banner or avatar is used again."))

        att = next((a for a in ctx.message.attachments if (a.content_type or "").startswith("image/")), None)
        if att is None:
            return await ctx.send(view=_error_view(
                f"Attach an image to the command: `{ctx.prefix}greet cardbg` + image. Use `{ctx.prefix}greet cardbg none` to reset."
            ))
        if att.size > 8 * 1024 * 1024:
            return await ctx.send(view=_error_view("Image is too big (max 8 MB)."))
        try:
            png = await asyncio.to_thread(_prepare_bg, await att.read())
        except Exception:
            return await ctx.send(view=_error_view("I couldn't read that image. Use a PNG, JPG or WEBP."))
        await set_config(ctx.guild.id, card_bg=png)
        await ctx.send(view=_success_view(
            f"Card background saved. Check it with `{ctx.prefix}greet test`."
        ))

    @greet.command(name="rejoin")
    @commands.has_permissions(administrator=True)
    async def greet_rejoin(self, ctx: commands.Context, mode: str):
        """Send a "welcome back" message when a member who left joins again."""
        mode = mode.lower()
        if mode not in ("on", "off"):
            return await ctx.send(view=_error_view(f"Use `{ctx.prefix}greet rejoin on` or `off`."))
        await set_config(ctx.guild.id, rejoin=1 if mode == "on" else 0)
        await ctx.send(view=_success_view(f"Welcome back messages are **{mode}**."))

    @greet.command(name="rejoinmsg", aliases=["rejoinmessage"])
    @commands.has_permissions(administrator=True)
    async def greet_rejoinmsg(self, ctx: commands.Context, *, message: str):
        """Text for returning members. `none` restores the default."""
        if message.lower() == "none":
            await set_config(ctx.guild.id, rejoin_message=None)
            return await ctx.send(view=_success_view("Welcome back text reset to the default."))
        if len(message) > 1500:
            return await ctx.send(view=_error_view("Message can be at most 1500 characters."))
        await set_config(ctx.guild.id, rejoin_message=message)
        await ctx.send(view=_success_view(f"Welcome back text updated. Variable `{{join_count}}` is available."))

    @greet.group(name="button", aliases=["buttons", "btn"], invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    async def greet_button(self, ctx: commands.Context):
        cfg = await get_config(ctx.guild.id) or {}
        buttons = get_buttons(cfg)
        listing = (
            "\n".join(f"`{i}.` [{b['label']}]({b['url']})" for i, b in enumerate(buttons, 1))
            if buttons else "*No buttons yet.*"
        )
        p = ctx.prefix
        await ctx.send(view=_info_view(
            f"Welcome Buttons ({len(buttons)}/{MAX_BUTTONS})",
            f"{listing}\n\n"
            f"`{p}greet button add <url or #channel> <label>`\n"
            f"`{p}greet button remove <number>`\n"
            f"`{p}greet button clear`"
        ))

    @greet_button.command(name="add")
    @commands.has_permissions(administrator=True)
    async def greet_button_add(self, ctx: commands.Context, target: str, *, label: str):
        """Example: greet button add #rules Read the rules"""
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

        cfg = await get_config(ctx.guild.id) or {}
        buttons = get_buttons(cfg)
        if len(buttons) >= MAX_BUTTONS:
            return await ctx.send(view=_error_view(f"You can have at most {MAX_BUTTONS} buttons."))
        buttons.append({"label": label, "url": url})
        await set_config(ctx.guild.id, buttons=json.dumps(buttons))
        await ctx.send(view=_success_view(f"Button **{label}** added ({len(buttons)}/{MAX_BUTTONS})."))

    @greet_button.command(name="remove", aliases=["delete"])
    @commands.has_permissions(administrator=True)
    async def greet_button_remove(self, ctx: commands.Context, number: int):
        buttons = get_buttons(await get_config(ctx.guild.id) or {})
        if not 1 <= number <= len(buttons):
            return await ctx.send(view=_error_view("No button with that number. See `greet button`."))
        gone = buttons.pop(number - 1)
        await set_config(ctx.guild.id, buttons=json.dumps(buttons) if buttons else None)
        await ctx.send(view=_success_view(f"Removed **{gone['label']}**."))

    @greet_button.command(name="list")
    @commands.has_permissions(administrator=True)
    async def greet_button_list(self, ctx: commands.Context):
        await self.greet_button.callback(self, ctx)

    @greet_button.command(name="clear")
    @commands.has_permissions(administrator=True)
    async def greet_button_clear(self, ctx: commands.Context):
        await set_config(ctx.guild.id, buttons=None)
        await ctx.send(view=_success_view("All welcome buttons removed."))

    @greet.command(name="deleteafter", aliases=["da"])
    @commands.has_permissions(administrator=True)
    async def greet_deleteafter(self, ctx: commands.Context, seconds: int):
        if not 0 <= seconds <= 86400:
            return await ctx.send(view=_error_view("Seconds must be between 0 and 86400 (0 = never)."))
        await set_config(ctx.guild.id, delete_after=seconds or None)
        await ctx.send(view=_success_view(f"Auto-delete set to **{seconds}s**" if seconds else "Auto-delete disabled."))

    @greet.command(name="presets")
    @commands.has_permissions(administrator=True)
    async def greet_presets(self, ctx: commands.Context):
        """List the ready-made looks."""
        lines = "\n".join(f"{ES('dot')} `{k}` **{v['name']}**: {v['hint']}" for k, v in PRESETS.items())
        await ctx.send(view=_info_view(
            "Welcome Presets",
            f"{lines}\n\nApply one with `{ctx.prefix}greet preset <name>` or from `{ctx.prefix}greet setup`."
        ))

    @greet.command(name="preset")
    @commands.has_permissions(administrator=True)
    async def greet_preset(self, ctx: commands.Context, name: str):
        """Apply a ready-made look. Overwrites title, description, color and card."""
        key = name.lower()
        if key not in PRESETS:
            return await ctx.send(view=_error_view(
                f"Unknown preset. Pick one of: {', '.join(f'`{k}`' for k in PRESETS)}"))
        fresh = await get_config(ctx.guild.id) or {}
        before = {k: fresh.get(k) for k in PRESETS[key]["fields"]}
        await set_config(ctx.guild.id, **PRESETS[key]["fields"])

        view = ui.LayoutView(timeout=120)
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(
            f"{ES('success')} Preset **{PRESETS[key]['name']}** applied. See it with `{ctx.prefix}greet preview`."))
        undo = ui.Button(label="Undo", style=discord.ButtonStyle.secondary)

        async def on_undo(interaction: discord.Interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(f"{ES('error')} Not yours.", ephemeral=True)
            await set_config(ctx.guild.id, **before)
            view.stop()
            await interaction.response.edit_message(view=_success_view("Preset undone, your old welcome is back."))

        undo.callback = on_undo
        c.add_item(ui.ActionRow(undo))
        view.add_item(c)
        await ctx.send(view=view)

    @greet.command(name="preview")
    @commands.has_permissions(administrator=True)
    async def greet_preview(self, ctx: commands.Context, member: discord.Member = None):
        """Show the welcome to you only, nothing is posted in the welcome channel."""
        cfg = await get_config(ctx.guild.id) or {}
        target = member or ctx.author
        try:
            view, content, _file, kwargs = await self._compose(target, cfg)
            kwargs.pop("allowed_mentions", None)
            if view is not None:
                await ctx.send(view=view, **kwargs)
            else:
                await ctx.send(content=content or f"Welcome {target.mention}!", **kwargs)
        except Exception as e:
            await ctx.send(view=_error_view(f"Failed: `{e}`"))

    @greet.command(name="test")
    @commands.has_permissions(administrator=True)
    async def greet_test(self, ctx: commands.Context, member: discord.Member = None):
        cfg = await get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            return await ctx.send(view=_error_view(f"Welcome not configured. Use `{ctx.prefix}greet setup` first."))
        channel = ctx.guild.get_channel(cfg["channel_id"])
        if not channel:
            return await ctx.send(view=_error_view("Welcome channel no longer exists."))
        try:
            await self._send_welcome(channel, member or ctx.author, cfg, wait_delete=False)
            await ctx.send(view=_success_view(f"Test welcome sent to {channel.mention}"))
        except discord.Forbidden:
            await ctx.send(view=_error_view(f"I'm missing permissions in {channel.mention} (Send Messages / Attach Files)."))
        except Exception as e:
            await ctx.send(view=_error_view(f"Failed: `{e}`"))

    @greet.command(name="testback")
    @commands.has_permissions(administrator=True)
    async def greet_testback(self, ctx: commands.Context, member: discord.Member = None):
        """Preview the welcome back message."""
        cfg = await get_config(ctx.guild.id)
        if not cfg or not cfg.get("channel_id"):
            return await ctx.send(view=_error_view(f"Welcome not configured. Use `{ctx.prefix}greet setup` first."))
        channel = ctx.guild.get_channel(cfg["channel_id"])
        if not channel:
            return await ctx.send(view=_error_view("Welcome channel no longer exists."))
        try:
            await self._send_welcome(channel, member or ctx.author, cfg, wait_delete=False, previous_joins=1, force_rejoin=True)
            await ctx.send(view=_success_view(f"Test welcome back sent to {channel.mention}"))
        except discord.Forbidden:
            await ctx.send(view=_error_view(f"I'm missing permissions in {channel.mention}."))
        except Exception as e:
            await ctx.send(view=_error_view(f"Failed: `{e}`"))

    @greet.command(name="config", aliases=["settings", "show"])
    @commands.has_permissions(administrator=True)
    async def greet_config(self, ctx: commands.Context):
        await ctx.send(view=_config_view(await get_config(ctx.guild.id), ctx.guild, ctx.prefix))

    @greet.command(name="variables", aliases=["vars"])
    async def greet_variables(self, ctx: commands.Context):
        await ctx.send(view=_variables_view())

    @greet.command(name="reset")
    @commands.has_permissions(administrator=True)
    async def greet_reset(self, ctx: commands.Context):
        if not await get_config(ctx.guild.id):
            return await ctx.send(view=_error_view("Welcome is not configured."))

        view = ui.LayoutView(timeout=60)
        c = ui.Container(accent_color=DEFAULT_ACCENT)
        c.add_item(ui.TextDisplay(f"{ES('error')} **Reset welcome?**"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            "This deletes **all** welcome settings.\n"
            f"To only stop the messages, use `{ctx.prefix}greet disable` instead."
        ))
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
                await interaction.response.edit_message(view=_success_view("Welcome settings deleted."))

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
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        # always remember the join, even when welcome is off, so "welcome back" works once it is enabled
        try:
            previous = await record_join(member.guild.id, member.id)
        except Exception as e:
            print(f"[Welcomer] Could not record join: {e}")
            previous = 0

        cfg = await get_config(member.guild.id)
        if not cfg or not cfg.get("enabled", 1) or not cfg.get("channel_id"):
            return
        channel = member.guild.get_channel(cfg["channel_id"])
        if channel is None:
            return
        try:
            await self._send_welcome(channel, member, cfg, previous_joins=previous)
        except discord.Forbidden:
            print(f"[Welcomer] Missing permissions in #{channel} ({member.guild.id})")
        except Exception as e:
            print(f"[Welcomer] Failed to send welcome: {e}")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        cfg = await get_config(channel.guild.id)
        if cfg and cfg.get("channel_id") == channel.id:
            await set_config(channel.guild.id, channel_id=None)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        try:
            await record_leave(member.guild.id, member.id)
        except Exception as e:
            print(f"[Welcomer] Could not record leave: {e}")

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        await delete_config(guild.id)
        await forget_guild(guild.id)

    # ---------------- sending ---------------- #
    async def _make_card(self, member: discord.Member) -> discord.File:
        """Server's custom background if set, else the member's banner, else their avatar."""
        avatar = None
        try:
            avatar = await member.display_avatar.replace(size=256, format="png").read()
        except discord.HTTPException:
            pass
        source = await get_card_bg(member.guild.id)
        if source is None:
            try:
                user = await self.bot.fetch_user(member.id)
                if user.banner:
                    source = await user.banner.replace(size=1024, format="png").read()
            except discord.HTTPException:
                pass
        if source is None:
            source = avatar
        number = member.guild.member_count or 1
        data = await asyncio.to_thread(render_welcome_card, number, source, avatar, member.display_name)
        return discord.File(io.BytesIO(data), filename=CARD_FILENAME)

    async def _compose(
        self,
        member: discord.Member,
        cfg: dict,
        previous_joins: int = 0,
        force_rejoin: bool = False,
    ) -> tuple[ui.LayoutView | None, str | None, discord.File | None, dict]:
        """Builds everything a welcome needs. Returns (view, content, file, extra send kwargs)."""
        extras = {"{join_count}": str(previous_joins + 1)}
        if previous_joins >= 1 and (force_rejoin or cfg.get("rejoin", 1)):
            text = cfg.get("rejoin_message") or DEFAULT_REJOIN
            cfg = {**cfg, "title": "Welcome back", "description": text, "message": text}

        simple = (cfg.get("greet_type") or "container") == "simple"
        has_custom_image = bool(cfg.get("image_url"))

        file = None
        if not simple and not has_custom_image and cfg.get("card", 1) != 0:
            try:
                file = await self._make_card(member)
            except Exception as e:
                print(f"[Welcomer] Card render failed: {e}")

        view, content = _build_welcome_view(cfg, member, card=file is not None, extras=extras)
        kwargs: dict = {"allowed_mentions": discord.AllowedMentions(users=[member], roles=False, everyone=False)}
        if file:
            kwargs["file"] = file
        if view is None:
            link_buttons = _link_buttons(cfg)
            if link_buttons:
                plain = ui.View(timeout=None)
                for b in link_buttons:
                    plain.add_item(b)
                kwargs["view"] = plain
        return view, content, file, kwargs

    async def _preview(self, interaction: discord.Interaction, member: discord.Member, cfg: dict,
                       previous_joins: int = 0, force_rejoin: bool = False):
        """Show the welcome only to the admin who asked (ephemeral). Nothing is posted in the channel."""
        view, content, _file, kwargs = await self._compose(member, cfg, previous_joins, force_rejoin)
        kwargs.pop("allowed_mentions", None)
        if view is not None:
            await interaction.followup.send(view=view, ephemeral=True, **kwargs)
        else:
            await interaction.followup.send(content=content or f"Welcome {member.mention}!", ephemeral=True, **kwargs)

    async def _send_welcome(
        self,
        channel: discord.abc.Messageable,
        member: discord.Member,
        cfg: dict,
        wait_delete: bool = True,
        previous_joins: int = 0,
        force_rejoin: bool = False,
    ):
        view, content, _file, kwargs = await self._compose(member, cfg, previous_joins, force_rejoin)
        # Discord deletes the message itself, no sleeping task needed. Tests are never auto-deleted.
        delete_after = cfg.get("delete_after")
        if wait_delete and delete_after and delete_after > 0:
            kwargs["delete_after"] = delete_after

        if view is not None:
            await channel.send(view=view, **kwargs)
        else:
            await channel.send(content=content or f"Welcome {member.mention}!", **kwargs)


async def setup(bot: commands.Bot):
    await bot.add_cog(Welcomer(bot))
