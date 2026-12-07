"""Permission checks that work for VOICE permissions.

Why this exists: discord.py strips voice-only permissions (mute_members, deafen_members,
move_members, ...) from every TEXT channel's permission calculation - even for the server
owner. `@commands.has_permissions(move_members=True)` therefore ALWAYS fails when the command is
typed in a text channel. These checks look at the member's server-wide (role) permissions instead,
so they work anywhere, for the server owner, administrators and anyone whose role has the permission.
"""
from __future__ import annotations

from discord.ext import commands


def guild_perms(**perms: bool):
    """Like commands.has_permissions, but based on server-wide permissions."""

    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        member = ctx.author
        if member.id == ctx.guild.owner_id or member.guild_permissions.administrator:
            return True
        have = member.guild_permissions
        missing = [name for name, value in perms.items() if getattr(have, name) != value]
        if missing:
            raise commands.MissingPermissions(missing)
        return True

    return commands.check(predicate)


def bot_guild_perms(**perms: bool):
    """Like commands.bot_has_permissions, but based on the bot's server-wide permissions."""

    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        have = ctx.guild.me.guild_permissions
        if have.administrator:
            return True
        missing = [name for name, value in perms.items() if getattr(have, name) != value]
        if missing:
            raise commands.BotMissingPermissions(missing)
        return True

    return commands.check(predicate)
