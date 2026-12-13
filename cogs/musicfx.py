"""
Music filters + autoplay (wavelink / Lavalink filters).

Commands:  filter <name>   filter reset   filters   autoplay
Each filter is also a direct command: bassboost, nightcore, vaporwave, slowed,
8d, tremolo, vibrato, distortion.
"""
from __future__ import annotations

import discord
from utils.modcard import panel as _clone_panel
import wavelink
from discord import ui
from discord.ext import commands

ACCENT = discord.Colour(0x000000)


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView()
    v.add_item(_clone_panel(text))
    return v


def _build(name: str) -> wavelink.Filters:
    f = wavelink.Filters()
    if name == "bassboost":
        f.equalizer.set(bands=[
            {"band": 0, "gain": 0.30}, {"band": 1, "gain": 0.25},
            {"band": 2, "gain": 0.20}, {"band": 3, "gain": 0.10},
            {"band": 4, "gain": 0.05},
        ])
    elif name == "nightcore":
        f.timescale.set(speed=1.25, pitch=1.25, rate=1.0)
    elif name == "vaporwave":
        f.timescale.set(speed=0.85, pitch=0.8, rate=1.0)
    elif name == "slowed":
        f.timescale.set(speed=0.85, pitch=0.9, rate=1.0)
    elif name == "8d":
        f.rotation.set(rotation_hertz=0.2)
    elif name == "karaoke":
        f.karaoke.set(level=1.0, mono_level=1.0, filter_band=220.0, filter_width=100.0)
    elif name == "tremolo":
        f.tremolo.set(frequency=4.0, depth=0.5)
    elif name == "vibrato":
        f.vibrato.set(frequency=4.0, depth=0.5)
    elif name == "distortion":
        f.distortion.set(sin_offset=0.0, sin_scale=1.0, cos_offset=0.0, cos_scale=1.0,
                         tan_offset=0.0, tan_scale=1.0, offset=0.0, scale=1.0)
    return f


FILTERS = ["bassboost", "nightcore", "vaporwave", "slowed", "8d",
           "karaoke", "tremolo", "vibrato", "distortion"]


class MusicFX(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active: dict[int, str] = {}

    async def _player(self, ctx: commands.Context):
        vc = ctx.guild.voice_client
        if not vc or not isinstance(vc, wavelink.Player):
            await ctx.send(view=_view("Nothing is playing. Start a song with `play` first."))
            return None
        if not ctx.author.voice or ctx.author.voice.channel != vc.channel:
            await ctx.send(view=_view("Join my voice channel first."))
            return None
        return vc

    async def _apply(self, ctx: commands.Context, name: str):
        player = await self._player(ctx)
        if not player:
            return
        try:
            await player.set_filter(_build(name), seek=True)
        except Exception as exc:
            return await ctx.send(view=_view(f"Could not apply the filter: `{exc}`"))
        self.active[ctx.guild.id] = name
        await ctx.send(view=_view(f"Filter **{name}** is on. Use `filter reset` to turn it off."))

    @commands.group(name="filter", aliases=["fx"], invoke_without_command=True)
    @commands.guild_only()
    async def filter_group(self, ctx: commands.Context, name: str = None):
        if name and name.lower() in FILTERS:
            return await self._apply(ctx, name.lower())
        cur = self.active.get(ctx.guild.id)
        await ctx.send(view=_view(
            "## Filters\n" + ", ".join(f"`{f}`" for f in FILTERS)
            + f"\nUsage: `{ctx.clean_prefix}filter <name>` · `{ctx.clean_prefix}filter reset`"
            + (f"\nActive: **{cur}**" if cur else "")))

    @filter_group.command(name="reset", aliases=["off", "clear"])
    @commands.guild_only()
    async def filter_reset(self, ctx: commands.Context):
        player = await self._player(ctx)
        if not player:
            return
        await player.set_filter(None, seek=True)
        self.active.pop(ctx.guild.id, None)
        await ctx.send(view=_view("All filters are off."))

    @commands.command(name="filters")
    @commands.guild_only()
    async def filters_list(self, ctx: commands.Context):
        await self.filter_group.callback(self, ctx)

    @commands.command(name="bassboost", aliases=["bass"])
    @commands.guild_only()
    async def bassboost(self, ctx): await self._apply(ctx, "bassboost")

    @commands.command(name="nightcore")
    @commands.guild_only()
    async def nightcore(self, ctx): await self._apply(ctx, "nightcore")

    @commands.command(name="vaporwave")
    @commands.guild_only()
    async def vaporwave(self, ctx): await self._apply(ctx, "vaporwave")

    @commands.command(name="slowed")
    @commands.guild_only()
    async def slowed(self, ctx): await self._apply(ctx, "slowed")

    @commands.command(name="8d")
    @commands.guild_only()
    async def eight_d(self, ctx): await self._apply(ctx, "8d")

    @commands.command(name="tremolo")
    @commands.guild_only()
    async def tremolo(self, ctx): await self._apply(ctx, "tremolo")

    @commands.command(name="vibrato")
    @commands.guild_only()
    async def vibrato(self, ctx): await self._apply(ctx, "vibrato")

    @commands.command(name="distortion")
    @commands.guild_only()
    async def distortion(self, ctx): await self._apply(ctx, "distortion")

    @commands.command(name="autoplay", aliases=["ap"])
    @commands.guild_only()
    async def autoplay(self, ctx: commands.Context, mode: str = None):
        """autoplay [on|off] - keep playing recommended songs when the queue ends."""
        player = await self._player(ctx)
        if not player:
            return
        on = player.autoplay == wavelink.AutoPlayMode.enabled
        if mode:
            m = mode.lower()
            if m not in ("on", "off"):
                return await ctx.send(view=_view("Use `autoplay on` or `autoplay off`."))
            on = m == "on"
        else:
            on = not on
        player.autoplay = wavelink.AutoPlayMode.enabled if on else wavelink.AutoPlayMode.partial
        await ctx.send(view=_view(f"Autoplay is **{'on' if on else 'off'}**."))


async def setup(bot: commands.Bot):
    await bot.add_cog(MusicFX(bot))
