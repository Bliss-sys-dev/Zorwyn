"""Autopost - post images to channels on a set interval (pool of image URLs / uploads)."""
from __future__ import annotations

import time
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands, tasks

from utils import hx_store as store

NS = "autopost"
FILES = Path("db") / "autopost_files"
MIN_INTERVAL = 5  # minutes


class Autopost(commands.Cog, name="Autopost"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.loop.start()

    def cog_unload(self):
        self.loop.cancel()

    @commands.group(name="autopost", invoke_without_command=True)
    @commands.guild_only()
    async def autopost(self, ctx):
        p = ctx.clean_prefix
        await ctx.send(embed=discord.Embed(title="Autopost", colour=discord.Colour(0xFFFFFF), description=(
            f"`{p}autopost add #channel <image url>` (or attach an image)\n"
            f"`{p}autopost interval #channel <minutes>` (min {MIN_INTERVAL})\n"
            f"`{p}autopost list` \u2022 `remove #channel [number]` \u2022 `pause|resume #channel` \u2022 `test #channel`")))

    async def _get(self, ch):
        return await store.get(NS, ch.id)

    @autopost.command(name="add")
    @commands.has_permissions(manage_guild=True)
    async def ap_add(self, ctx, channel: discord.TextChannel, url: str = None):
        cfg = await self._get(channel) or {"guild": ctx.guild.id, "images": [], "interval": 60, "paused": False, "last": 0, "idx": 0}
        added = 0
        if url:
            cfg["images"].append(url)
            added += 1
        for att in ctx.message.attachments:
            if not (att.content_type or "").startswith("image"):
                continue
            FILES.mkdir(parents=True, exist_ok=True)
            path = FILES / f"{channel.id}_{att.id}_{att.filename}"
            await att.save(path)
            cfg["images"].append(f"file:{path}")
            added += 1
        if not added:
            return await ctx.send("Give an image URL or attach an image.")
        await store.put(NS, channel.id, cfg)
        await ctx.send(f"Added {added} image(s) to {channel.mention}. Pool size: **{len(cfg['images'])}**, every **{cfg['interval']}** min.")

    @autopost.command(name="interval")
    @commands.has_permissions(manage_guild=True)
    async def ap_interval(self, ctx, channel: discord.TextChannel, minutes: int):
        cfg = await self._get(channel)
        if not cfg:
            return await ctx.send("Add an image first with `autopost add`.")
        cfg["interval"] = max(MIN_INTERVAL, minutes)
        await store.put(NS, channel.id, cfg)
        await ctx.send(f"{channel.mention} will get an image every **{cfg['interval']}** minutes.")

    @autopost.command(name="list")
    @commands.has_permissions(manage_guild=True)
    async def ap_list(self, ctx):
        rows = [(k, v) for k, v in await store.items(NS) if v.get("guild") == ctx.guild.id]
        if not rows:
            return await ctx.send("No autoposts configured.")
        lines = [f"<#{k}> \u2022 {len(v['images'])} images \u2022 every {v['interval']} min \u2022 {'paused' if v['paused'] else 'active'}" for k, v in rows]
        await ctx.send("\n".join(lines))

    @autopost.command(name="remove")
    @commands.has_permissions(manage_guild=True)
    async def ap_remove(self, ctx, channel: discord.TextChannel, number: int = None):
        cfg = await self._get(channel)
        if not cfg:
            return await ctx.send("Nothing configured for that channel.")
        if number is None:
            await store.delete(NS, channel.id)
            return await ctx.send("Autopost removed for that channel.")
        if not 1 <= number <= len(cfg["images"]):
            return await ctx.send("Invalid image number.")
        cfg["images"].pop(number - 1)
        await store.put(NS, channel.id, cfg)
        await ctx.send("Image removed.")

    async def _toggle(self, ctx, channel, paused: bool):
        cfg = await self._get(channel)
        if not cfg:
            return await ctx.send("Nothing configured for that channel.")
        cfg["paused"] = paused
        await store.put(NS, channel.id, cfg)
        await ctx.send(f"Autopost {'paused' if paused else 'resumed'} for {channel.mention}.")

    @autopost.command(name="pause")
    @commands.has_permissions(manage_guild=True)
    async def ap_pause(self, ctx, channel: discord.TextChannel):
        await self._toggle(ctx, channel, True)

    @autopost.command(name="resume")
    @commands.has_permissions(manage_guild=True)
    async def ap_resume(self, ctx, channel: discord.TextChannel):
        await self._toggle(ctx, channel, False)

    @autopost.command(name="test")
    @commands.has_permissions(manage_guild=True)
    async def ap_test(self, ctx, channel: discord.TextChannel):
        cfg = await self._get(channel)
        if not cfg or not cfg["images"]:
            return await ctx.send("No images in that channel's pool.")
        await self._post(channel, cfg)
        await store.put(NS, channel.id, cfg)
        await ctx.send("Test image posted.")

    async def _post(self, channel, cfg):
        if not cfg["images"]:
            return
        cfg["idx"] = cfg.get("idx", 0) % len(cfg["images"])
        item = cfg["images"][cfg["idx"]]
        cfg["idx"] += 1
        cfg["last"] = time.time()
        if item.startswith("file:") and Path(item[5:]).exists():
            await channel.send(file=discord.File(item[5:]))
        else:
            e = discord.Embed(colour=discord.Colour(0xFFFFFF))
            e.set_image(url=item)
            await channel.send(embed=e)

    @tasks.loop(seconds=60)
    async def loop(self):
        for key, cfg in await store.items(NS):
            if cfg.get("paused") or not cfg.get("images"):
                continue
            if time.time() - cfg.get("last", 0) < cfg["interval"] * 60:
                continue
            ch = self.bot.get_channel(int(key))
            if ch is None:
                continue
            try:
                await self._post(ch, cfg)
            except discord.HTTPException:
                cfg["last"] = time.time()
            await store.put(NS, key, cfg)

    @loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Autopost(bot))
