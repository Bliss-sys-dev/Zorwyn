"""
Bot Settings  (cogs/botsettings.py)

Server-level configuration for administrators.

  &settings                  — full settings overview panel
  &language <lang>           — set bot language for this server  (en / hi)
  &embedcolor <hex|reset>    — set embed/container accent color
  &botnick <name|reset>      — change the bot's nickname in this server
  &commands enable/disable   — enable or disable a command or category server-wide
  &modlogs [#channel]        — view/set the default log channel (same as &log setup)
  &botreset                  — reset ALL server settings (confirmation required)
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from vision.emojis import E as _E
from utils.config import OWNER_IDS
from utils.errors import HandledCheckFailure
from utils.modcard import card as _card, emoji as _emoji, mod_notice as _mod_notice

log = logging.getLogger(__name__)

DB_DIR   = Path("db")
DB_PATH  = DB_DIR / "botsettings.db"
LOG_DB   = DB_DIR / "logging.db"          # owned by cogs/logging.py
ACCENT   = discord.Colour(0x000001)       # 0x000000 renders as "no colour" on Discord

SUPPORTED_LANGUAGES = {"en": "English", "hi": "Hindi / Hinglish"}

# Core commands that must never be disabled (else admins lock themselves out)
PROTECTED = {
    "setprefix", "resetprefix", "prefix", "settings", "botsettings",
    "serversettings", "commands", "cmd", "botreset", "ignore", "unignore", "help",
}


# ---------------------------------------------------------------------------
# tiny helpers
# ---------------------------------------------------------------------------
def _e(key: str) -> str:
    try:
        return str(_E[key])
    except Exception:
        return "•"

def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v

def _ok(title: str, body: str = "") -> ui.LayoutView:
    return _view(f"### {_e('SUCCESS')} {title}" + (f"\n{body}" if body else ""))

def _err(text: str) -> ui.LayoutView:
    return _view(f"{_e('ERROR')} {text}")

def _hex_to_colour(raw: str) -> Optional[discord.Colour]:
    raw = raw.strip().lstrip("#")
    return discord.Colour(int(raw, 16)) if re.fullmatch(r"[0-9a-fA-F]{6}", raw) else None


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------
_ready = False
_disabled_cache: dict[int, set[str]] = {}     # guild_id -> disabled names (hot path: every command)

async def _init():
    global _ready
    if _ready:
        return
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS settings "
            "(guild_id INTEGER, key TEXT, value TEXT, PRIMARY KEY (guild_id, key))"
        )
        await db.commit()
    _ready = True

async def _get(guild_id: int, key: str) -> Optional[str]:
    await _init()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT value FROM settings WHERE guild_id=? AND key=?", (guild_id, key)
        ) as cur:
            row = await cur.fetchone()
    return row[0] if row else None

async def _set(guild_id: int, key: str, value: str):
    await _init()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
            (guild_id, key, value),
        )
        await db.commit()

async def _delete(guild_id: int, key: str):
    await _init()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM settings WHERE guild_id=? AND key=?", (guild_id, key))
        await db.commit()

async def _reset_guild(guild_id: int):
    await _init()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM settings WHERE guild_id=?", (guild_id,))
        await db.commit()
    _disabled_cache.pop(guild_id, None)

# Logging cog's default channel (table owned by cogs/logging.py) ----------------
async def _get_modlog(guild_id: int) -> Optional[int]:
    try:
        async with aiosqlite.connect(LOG_DB) as db:
            async with db.execute(
                "SELECT channel_id FROM log_default WHERE guild_id=?", (guild_id,)
            ) as cur:
                row = await cur.fetchone()
        return row[0] if row else None
    except Exception:
        return None

async def _set_modlog(guild_id: int, channel_id: int) -> bool:
    try:
        async with aiosqlite.connect(LOG_DB) as db:
            await db.execute(
                "INSERT OR REPLACE INTO log_default VALUES (?, ?)", (guild_id, channel_id)
            )
            await db.commit()
        return True
    except Exception:
        log.exception("could not write log_default")
        return False

# Public accessors used by other cogs ------------------------------------------
async def get_language(guild_id: int) -> str:
    return (await _get(guild_id, "language")) or "en"

async def get_accent_colour(guild_id: int) -> discord.Colour:
    raw = await _get(guild_id, "embed_color")
    return _hex_to_colour(raw) or ACCENT if raw else ACCENT

async def get_disabled_commands(guild_id: int) -> set[str]:
    cached = _disabled_cache.get(guild_id)
    if cached is not None:
        return set(cached)
    raw = await _get(guild_id, "disabled_commands")
    try:
        data = set(json.loads(raw)) if raw else set()
    except Exception:
        data = set()
    _disabled_cache[guild_id] = data
    return set(data)

async def set_disabled_commands(guild_id: int, cmds: set[str]):
    await _set(guild_id, "disabled_commands", json.dumps(sorted(cmds)))
    _disabled_cache[guild_id] = set(cmds)


# ---------------------------------------------------------------------------
# Reset confirmation view
# ---------------------------------------------------------------------------
class _ResetConfirmView(ui.LayoutView):
    def __init__(self, guild_id: int, author_id: int):
        super().__init__(timeout=30)
        self.guild_id  = guild_id
        self.author_id = author_id
        self.message: Optional[discord.Message] = None

        yes = ui.Button(label="Yes, reset everything", style=discord.ButtonStyle.danger)
        no  = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        yes.callback = self._yes
        no.callback  = self._no
        self.add_item(ui.Container(
            ui.TextDisplay(
                f"### {_e('WARNING')} Reset all server settings?\n"
                "This clears the custom prefix, language, embed color, bot nickname "
                "and all disabled commands for this server.\n"
                "**This cannot be undone.**"
            ),
            ui.Separator(),
            ui.ActionRow(yes, no),
            accent_color=ACCENT,
        ))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=_err("That panel isn't for you."), ephemeral=True
            )
            return False
        return True

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=_view("Reset timed out."))
            except discord.HTTPException:
                pass

    async def _yes(self, interaction: discord.Interaction):
        await _reset_guild(self.guild_id)
        try:
            from cogs.prefix import reset_prefix
            reset_prefix(self.guild_id)
        except Exception:
            log.exception("prefix reset failed")
        try:
            if interaction.guild:
                await interaction.guild.me.edit(nick=None)
        except discord.HTTPException:
            pass
        await interaction.response.edit_message(
            view=_ok("Server settings reset", "All settings are back to their defaults.")
        )
        self.stop()

    async def _no(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=_view("Reset cancelled."))
        self.stop()


# ---------------------------------------------------------------------------
# Overview panel
# ---------------------------------------------------------------------------
async def _build_settings_view(ctx: commands.Context) -> ui.LayoutView:
    guild = ctx.guild
    try:
        from cogs.prefix import get_prefix as _get_prefix
        prefix = _get_prefix(guild.id)
    except Exception:
        prefix = ctx.prefix

    lang      = await get_language(guild.id)
    color_raw = await _get(guild.id, "embed_color")
    color_txt = f"`#{color_raw}`" if color_raw else "Default (`#000001`)"
    disabled  = await get_disabled_commands(guild.id)
    dis_txt   = ", ".join(f"`{c}`" for c in sorted(disabled)) if disabled else "*(none)*"

    ch_id = await _get_modlog(guild.id)
    if ch_id:
        ch = guild.get_channel(ch_id)
        modlog_txt = ch.mention if ch else f"*(deleted channel {ch_id})*"
    else:
        modlog_txt = "*(not set)*"

    return _view(
        f"### {_e('SETTINGS')} Server Settings\n\n"
        f"{_e('ARROW')} **Prefix:** `{prefix}`\n"
        f"{_e('ARROW')} **Language:** {SUPPORTED_LANGUAGES.get(lang, lang)}\n"
        f"{_e('ARROW')} **Embed Color:** {color_txt}\n"
        f"{_e('ARROW')} **Bot Nickname:** {guild.me.nick or '*(none)*'}\n"
        f"{_e('ARROW')} **Mod-Log Channel:** {modlog_txt}\n"
        f"{_e('ARROW')} **Disabled Commands:** {dis_txt}\n\n"
        f"-# Use `{prefix}help botsettings` for all setting commands."
    )


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------
class BotSettings(commands.Cog, name="botsettings"):
    """Server-level bot configuration (admin only)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            await ctx.send(view=_err("This command only works in a server."))
            raise HandledCheckFailure("guild only")
        if ctx.author.guild_permissions.administrator or ctx.author.id in OWNER_IDS:
            return True
        await ctx.send(view=_err("You need **Administrator** permission to manage bot settings."))
        raise HandledCheckFailure("no admin")

    # ---- &settings ----------------------------------------------------------
    @commands.command(name="settings", aliases=["botsettings", "serversettings"])
    @commands.guild_only()
    async def settings_cmd(self, ctx: commands.Context):
        """Show all current server settings in one panel."""
        await ctx.send(view=await _build_settings_view(ctx))

    # ---- &language ----------------------------------------------------------
    @commands.command(name="language", aliases=["setlang", "setlanguage"])
    @commands.guild_only()
    async def language_cmd(self, ctx: commands.Context, lang: Optional[str] = None):
        """Set the bot language for this server (en / hi)."""
        if lang is None:
            current = await get_language(ctx.guild.id)
            opts = "  ".join(f"`{k}` — {v}" for k, v in SUPPORTED_LANGUAGES.items())
            await ctx.send(view=_view(
                f"{_e('INFO')} Current language: **{SUPPORTED_LANGUAGES.get(current, current)}**\n"
                f"Available: {opts}\n"
                f"-# Use `{ctx.prefix}language <code>` to change."
            ))
            return
        lang = lang.lower().strip()
        if lang not in SUPPORTED_LANGUAGES:
            opts = ", ".join(f"`{k}`" for k in SUPPORTED_LANGUAGES)
            await ctx.send(view=_err(f"Unknown language `{lang}`. Supported: {opts}"))
            return
        await _set(ctx.guild.id, "language", lang)
        await ctx.send(view=_ok("Language Updated",
                                f"Bot language is now **{SUPPORTED_LANGUAGES[lang]}**."))

    # ---- &embedcolor --------------------------------------------------------
    @commands.command(name="embedcolor", aliases=["accentcolor", "setcolor", "setembedcolor"])
    @commands.guild_only()
    async def embedcolor_cmd(self, ctx: commands.Context, color: Optional[str] = None):
        """Set the accent color for bot containers. Usage: embedcolor #FF5733 | reset"""
        if color is None:
            raw = await _get(ctx.guild.id, "embed_color")
            current = f"`#{raw}`" if raw else "Default (`#000001`)"
            await ctx.send(view=_view(
                f"{_e('INFO')} Current embed color: {current}\n"
                f"-# `{ctx.prefix}embedcolor #RRGGBB` to change, `{ctx.prefix}embedcolor reset` to clear."
            ))
            return
        if color.lower() == "reset":
            await _delete(ctx.guild.id, "embed_color")
            await ctx.send(view=_ok("Embed Color Reset", "Accent color is back to the default."))
            return
        if _hex_to_colour(color) is None:
            await ctx.send(view=_err("Invalid color. Use a 6-digit hex code, e.g. `#FF5733`."))
            return
        clean = color.strip().lstrip("#").upper()
        await _set(ctx.guild.id, "embed_color", clean)
        await ctx.send(view=_ok("Embed Color Updated", f"Accent color set to `#{clean}`."))

    # ---- &botnick -----------------------------------------------------------
    @commands.command(name="botnick", aliases=["setnick", "botnickname"])
    @commands.guild_only()
    async def botnick_cmd(self, ctx: commands.Context, *, name: Optional[str] = None):
        """Change the bot's nickname. Usage: botnick <name> | reset"""
        me = ctx.guild.me
        if name is None:
            await ctx.send(**_card(
                title="Nickname",
                lines=[
                    f"{_emoji('info')} Current nickname: **{me.nick or '*(none set)*'}**",
                    f"-# `{ctx.prefix}botnick <name>` to set, `{ctx.prefix}botnick reset` to clear.",
                ],
            ))
            return
        reset = name.strip().lower() == "reset"
        if not reset and len(name) > 32:
            await ctx.send(**_mod_notice(
                "Nickname Too Long", "Nicknames must be 32 characters or fewer."))
            return
        try:
            await me.edit(nick=None if reset else name.strip())
        except discord.Forbidden:
            await ctx.send(**_mod_notice(
                "Nickname Not Changed", "I don't have permission to change my nickname here."))
            return
        except discord.HTTPException:
            await ctx.send(**_mod_notice(
                "Nickname Not Changed", "Discord rejected that nickname. Try a different one."))
            return
        if reset:
            await ctx.send(**_card(
                title="Nickname Cleared",
                lines=[f"{_emoji('success')} **Cleared** my nickname."],
            ))
        else:
            await ctx.send(**_card(
                title="Nickname Updated",
                lines=[f"{_emoji('success')} **Updated** my nickname to **{name.strip()}**."],
            ))

    # ---- &commands enable / disable ----------------------------------------
    @commands.group(name="commands", aliases=["cmd"], invoke_without_command=True)
    @commands.guild_only()
    async def commands_group(self, ctx: commands.Context):
        """Enable or disable commands server-wide."""
        disabled = await get_disabled_commands(ctx.guild.id)
        dis_txt = ", ".join(f"`{c}`" for c in sorted(disabled)) if disabled else "*(none)*"
        await ctx.send(view=_view(
            f"### {_e('LIST')} Disabled Commands\n{dis_txt}\n\n"
            f"-# `{ctx.prefix}commands disable <name>` — disable a command or category\n"
            f"-# `{ctx.prefix}commands enable <name>` — re-enable it"
        ))

    @commands_group.command(name="disable")
    @commands.guild_only()
    async def cmd_disable(self, ctx: commands.Context, *, name: str):
        """Disable a command or category in this server."""
        name = name.lower().strip()
        cmd = self.bot.get_command(name)
        if cmd is not None:
            # Resolve aliases to the real name, and protect core commands by any alias
            if cmd.qualified_name.lower() in PROTECTED or name in PROTECTED \
                    or cmd.cog_name == "botsettings":
                await ctx.send(view=_err(f"`{name}` is a core settings command and cannot be disabled."))
                return
            name = cmd.qualified_name.lower()
        else:
            cog = next((c for n, c in self.bot.cogs.items() if n.lower() == name), None)
            if cog is None:
                await ctx.send(view=_err(f"No command or category named `{name}` found."))
                return
            if name in {"botsettings", "prefix", "help"}:
                await ctx.send(view=_err(f"`{name}` is a core category and cannot be disabled."))
                return

        disabled = await get_disabled_commands(ctx.guild.id)
        if name in disabled:
            await ctx.send(view=_view(f"`{name}` is already disabled in this server."))
            return
        disabled.add(name)
        await set_disabled_commands(ctx.guild.id, disabled)
        await ctx.send(view=_ok("Command Disabled", f"`{name}` is now disabled in this server."))

    @commands_group.command(name="enable")
    @commands.guild_only()
    async def cmd_enable(self, ctx: commands.Context, *, name: str):
        """Re-enable a previously disabled command or category."""
        name = name.lower().strip()
        cmd = self.bot.get_command(name)
        if cmd is not None:
            name = cmd.qualified_name.lower()
        disabled = await get_disabled_commands(ctx.guild.id)
        if name not in disabled:
            await ctx.send(view=_view(f"`{name}` is not currently disabled."))
            return
        disabled.discard(name)
        await set_disabled_commands(ctx.guild.id, disabled)
        await ctx.send(view=_ok("Command Enabled", f"`{name}` has been re-enabled in this server."))

    # ---- &modlogs -----------------------------------------------------------
    @commands.command(name="modlogs", aliases=["setmodlogs", "modlog"])
    @commands.guild_only()
    async def modlogs_cmd(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        """View or set the default log channel (same as the logging cog's `log setup`)."""
        if channel is None:
            ch_id = await _get_modlog(ctx.guild.id)
            ch = ctx.guild.get_channel(ch_id) if ch_id else None
            txt = ch.mention if ch else ("*(deleted channel)*" if ch_id else "*(not set)*")
            await ctx.send(view=_view(
                f"{_e('INFO')} Mod-log channel: {txt}\n"
                f"-# Use `{ctx.prefix}modlogs #channel` to set it."
            ))
            return
        if await _set_modlog(ctx.guild.id, channel.id):
            await ctx.send(view=_ok("Mod-Log Set", f"Default log channel is now {channel.mention}."))
        else:
            await ctx.send(view=_err("Could not save the log channel. Try `log setup #channel`."))

    # ---- &botreset ----------------------------------------------------------
    @commands.command(name="botreset", aliases=["resetbot", "resetserversettings"])
    @commands.guild_only()
    async def botreset_cmd(self, ctx: commands.Context):
        """Reset ALL server settings for this server to their defaults."""
        view = _ResetConfirmView(ctx.guild.id, ctx.author.id)
        view.message = await ctx.send(view=view)

    # ---- global check: honour disabled commands ----------------------------
    async def bot_check_once(self, ctx: commands.Context) -> bool:
        if ctx.guild is None or ctx.command is None or ctx.author.id in OWNER_IDS:
            return True
        disabled = await get_disabled_commands(ctx.guild.id)
        if not disabled:
            return True
        parts = ctx.command.qualified_name.lower().split()
        names = {" ".join(parts[:i + 1]) for i in range(len(parts))}
        if ctx.command.cog_name:
            names.add(ctx.command.cog_name.lower())      # category-level disable
        if names & disabled:
            try:
                from utils.ui import denied_container
                await ctx.send(**denied_container(
                    f"The command `{ctx.command.qualified_name}` is disabled in this server."
                ))
            except discord.HTTPException:
                pass
            raise HandledCheckFailure("command disabled")
        return True


async def setup(bot: commands.Bot):
    await bot.add_cog(BotSettings(bot))
