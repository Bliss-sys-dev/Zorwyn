"""Shared exception types for command checks."""
from discord.ext import commands


class HandledCheckFailure(commands.CheckFailure):
    """A check failed AND already told the user why (premium required, channel ignored,
    command disabled, ...). The global error handler stays silent for it, so the user does
    not get a second, misleading "You don't have permission" message on top."""
