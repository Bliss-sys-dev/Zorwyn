import os
import platform
import time

import discord
from discord.ext import commands

from utils.ui import ping_container, info_container
from utils import emojis as E


def build_info() -> tuple[str, str]:
    """Commit Render built this process from, and the branch (best effort)."""
    commit = (os.getenv("RENDER_GIT_COMMIT") or "").strip()
    branch = (os.getenv("RENDER_GIT_BRANCH") or "").strip()
    return (commit[:7] or "local", branch or "local")


class Ping(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="ping", aliases=["latency", "ms"])
    async def ping(self, ctx):

        ws_ms = round(self.bot.latency * 1000)

        t   = time.perf_counter()
        tmp = await ctx.send(f"{E.LOADING} Pinging…")
        msg_ms = round((time.perf_counter() - t) * 1000)
        api_ms = round(self.bot.latency * 1000)

        kwargs = ping_container(
            ws_ms      = ws_ms,
            msg_ms     = msg_ms,
            api_ms     = api_ms,
            bot_avatar = self.bot.user.display_avatar.url,
        )
        await tmp.edit(content=None, **kwargs)

    @commands.command(name="pong")
    async def pong(self, ctx):
        ws_ms  = round(self.bot.latency * 1000)
        kwargs = info_container(
            f"Pong! {E.PONG}",
            f"Latency: `{ws_ms}ms`",
        )
        await ctx.send(**kwargs)

    @commands.command(name="build", aliases=["version", "ver"])
    async def build(self, ctx):
        """Shows which commit this bot process is actually running."""
        commit, branch = build_info()
        started = int(getattr(self.bot, "start_time", time.time()))
        uptime = max(0, int(time.time() - started))
        hours, rest = divmod(uptime, 3600)
        minutes = rest // 60
        body = (
            f"__**Commit**__   : `{commit}`\n"
            f"__**Branch**__   : `{branch}`\n"
            f"__**Uptime**__   : `{hours}h {minutes}m`\n"
            f"__**Python**__   : `{platform.python_version()}`\n"
            f"__**discord.py**__ : `{discord.__version__}`"
        )
        await ctx.send(**info_container("Build", body))


async def setup(bot):
    await bot.add_cog(Ping(bot))
