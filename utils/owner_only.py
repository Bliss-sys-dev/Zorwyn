"""Which commands are owner-only.

Owner-only commands are kept OUT of the public help menu / search / `help <command>` so normal
users never see them and never try them. The one place that lists them is the owner panel
(`ownerpanel`, see cogs/devjsk.py).
"""
from __future__ import annotations

from discord.ext import commands

from utils.config import OWNER_IDS

# Cogs where EVERY command is owner-only.
OWNER_COGS = {"DevJsk", "GlobalControl", "StatsPanel", "Updates", "SrcPost"}

# Commands (qualified names, lower case) whose owner check lives inside the function body,
# so it cannot be detected from the command's checks.
OWNER_COMMANDS = {
    "np add", "np remove", "np list", "np check", "np setup", "addprem", "addpremium", "removeprem", "removepremium",
    "gencode", "gcode", "generatecode", "makecode", "listcodes", "codes", "codelist", "lcodes",
    "codeinfo", "codedetails", "checkcode", "delcode", "deletecode", "removecode", "revokecode",
    "premlist", "premiumlist", "premservers",
    "botstyle", "nameplate", "globalnameplate", "gnp", "gnameplate",
    "ownerprem", "ownerpremium", "oprem", "ogrant", "namestyle syncall", "ticketsync", "tsync",
    "team", "partner", "partnerbot", "pbot", "partnerbots",
    "ownerpanel", "opanel", "ownerhelp", "devjsk", "dev",
    "gc", "globalcontrol", "globalcmd",
    "statspanel", "botupdate", "bupdate", "srcpost",
    "backup", "health", "botstatus",
}

# Check-function names (from the decorators) that mean "owner only".
_OWNER_CHECK_MARKERS = ("dev_only", "_owner_only", "is_owner")


def is_owner_only(cmd: commands.Command | None) -> bool:
    """True if `cmd` (or any parent group of it) can only be used by the bot owner."""
    node = cmd
    while node is not None:
        if (node.cog_name or "") in OWNER_COGS:
            return True
        if node.qualified_name.lower() in OWNER_COMMANDS or node.name.lower() in OWNER_COMMANDS \
                or any(a.lower() in OWNER_COMMANDS for a in node.aliases):
            # `team` etc. are only owner-only as top-level commands (a public `list team` must stay public)
            if node.parent is None or node.qualified_name.lower() in OWNER_COMMANDS:
                return True
        for chk in getattr(node, "checks", []):
            name = getattr(chk, "__qualname__", "") or ""
            if any(m in name for m in _OWNER_CHECK_MARKERS):
                return True
        node = node.parent
    return False


def is_owner_user(user_id: int) -> bool:
    return user_id in OWNER_IDS


def visible_to(cmd: commands.Command | None, user_id: int) -> bool:
    """Can this user be shown / told about this command?"""
    return is_owner_user(user_id) or not is_owner_only(cmd)
