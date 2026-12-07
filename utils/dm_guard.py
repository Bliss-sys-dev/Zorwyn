"""Stop server-only commands from crashing with AttributeError when used in DMs.

Scans every loaded prefix command: if its code uses `ctx.guild.<something>` (or `ctx.me`), it has no
checks of its own, its cog has no `cog_check`, and it doesn't test `ctx.guild` itself, a
`guild_only` check is added, so users get "This command only works in a server" instead of a
silent failure. Pure safety net, commands that already handle DMs are left alone.
"""
from __future__ import annotations

import inspect
import logging
import re

from discord.ext import commands

log = logging.getLogger("zorwyn.dmguard")

_USES = re.compile(r"ctx\.guild\.\w|ctx\.me\b|ctx\.author\.guild_permissions")
_SELF = re.compile(r"if (not )?ctx\.guild|ctx\.guild is|ctx\.guild and|ctx\.guild or|ctx\.guild else|guild_only")


def _guild_only(ctx: commands.Context) -> bool:
    if ctx.guild is None:
        raise commands.NoPrivateMessage()
    return True


def apply(bot: commands.Bot) -> int:
    patched = 0
    for cmd in bot.walk_commands():
        try:
            if cmd.checks:
                continue
            cog = cmd.cog
            if cog is not None and type(cog).cog_check is not commands.Cog.cog_check:
                continue
            src = inspect.getsource(cmd.callback)
        except (OSError, TypeError):
            continue
        if _USES.search(src) and not _SELF.search(src):
            cmd.add_check(_guild_only)
            patched += 1
    log.info("DM guard: %d server-only command(s) now refuse DMs cleanly", patched)
    return patched
