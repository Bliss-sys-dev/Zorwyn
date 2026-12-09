"""Apply the bot's display-name (nameplate) style to guilds.

Discord exposes per-guild display-name styling for bots via
``PATCH /guilds/{guild_id}/members/@me`` with ``display_name_font_id``,
``display_name_effect_id`` and ``display_name_colors``. This module turns the
``NAMEPLATE_*`` settings from :mod:`utils.config` into those calls.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord

from utils.config import (
    NAMEPLATE_ENABLED,
    NAMEPLATE_FONT,
    NAMEPLATE_EFFECT,
    NAMEPLATE_COLORS,
)

log = logging.getLogger(__name__)

# Font name/label -> Discord display_name_font_id (see Fonts.md)
_FONT_IDS = {
    "bangers": 1,
    "biorhyme": 2,
    "sakura": 3,
    "cherrybomb": 3,
    "cherry bomb": 3,
    "cherry_bomb": 3,
    "chicle": 4,
    "jellybean": 4,
    "compagnon": 5,
    "display": 5,
    "museomoderno": 6,
    "modern": 6,
    "neocastel": 7,
    "neo-castel": 7,
    "neo castel": 7,
    "medieval": 7,
    "pixelify": 8,
    "pixelifysans": 8,
    "pixelify sans": 8,
    "8bit": 8,
    "ribes": 9,
    "decorative": 9,
    "sinistre": 10,
    "vampyre": 10,
    "default": 11,
    "ggsans": 11,
    "gg sans": 11,
    "zilla": 12,
    "zillaslab": 12,
    "zilla slab": 12,
    "tempo": 12,
}

# Effect name -> Discord display_name_effect_id
_EFFECT_IDS = {
    "solid": 1,
    "gradient": 2,
    "neon": 3,
    "toon": 4,
    "pop": 5,
    "glow": 6,
    "prism": 7,
    "gummy": 8,
}


def _font_id(name: str) -> int:
    return _FONT_IDS.get((name or "").strip().lower(), 3)


def _effect_id(name: str) -> int:
    return _EFFECT_IDS.get((name or "").strip().lower(), 2)


def _colors_to_ints(colors) -> list[int]:
    out: list[int] = []
    for c in colors or []:
        raw = str(c).strip().lstrip("#")
        try:
            out.append(int(raw, 16))
        except ValueError:
            continue
    return out


async def apply_nameplate(bot: discord.Client, guild: discord.Guild) -> bool:
    """Apply the configured nameplate to ``guild``. Returns True on success."""
    if not NAMEPLATE_ENABLED:
        return False
    if guild is None:
        return False
    font_id = _font_id(NAMEPLATE_FONT)
    effect_id = _effect_id(NAMEPLATE_EFFECT)
    colors = _colors_to_ints(NAMEPLATE_COLORS)
    if effect_id == 2 and len(colors) < 2:
        # Gradient needs two colours; fall back to a sensible second colour.
        if len(colors) == 1:
            colors = colors + [colors[0]]
        if not colors:
            colors = [0x8B5CF6, 0xD8B4FE]
    if not colors:
        colors = [0x8B5CF6]
    try:
        route = discord.http.Route(
            "PATCH", "/guilds/{guild_id}/members/@me", guild_id=guild.id
        )
        await bot.http.request(
            route,
            json={
                "display_name_font_id": font_id,
                "display_name_effect_id": effect_id,
                "display_name_colors": colors,
            },
        )
        return True
    except Exception as exc:
        log.debug("Nameplate apply failed for guild %s: %s", getattr(guild, "id", "?"), exc)
        return False


async def apply_all(bot: discord.Client) -> None:
    """Apply the nameplate to every guild the bot is in (rate-limit aware)."""
    if not NAMEPLATE_ENABLED:
        return
    for i, guild in enumerate(list(getattr(bot, "guilds", []) or [])):
        try:
            await apply_nameplate(bot, guild)
        except Exception as exc:
            log.debug("Nameplate apply failed for guild %s: %s", guild.id, exc)
        if (i + 1) % 5 == 0:
            await asyncio.sleep(1)