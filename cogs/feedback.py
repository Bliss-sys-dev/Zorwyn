"""Feedback - members send feedback that is posted in a dedicated channel."""
from __future__ import annotations

import discord
from discord.ext import commands

from utils import hx_store as store

NS = "feedback"


class Feedback(commands.Cog, name="Feedback"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.group(name="feedback", invoke_without_command=True)
    @commands.guild_only()
    async def feedback(self, ctx: commands.Context):
        await ctx.send(f"Send feedback with `{ctx.clean_prefix}feedback send <message>`.")

    @feedback.command(name="channel")
    @commands.has_permissions(manage_guild=True)
    async def fb_channel(self, ctx, channel: discord.TextChannel):
        await store.put(NS, ctx.guild.id, {"channel": channel.id})
        await ctx.send(f"Feedback will be posted in {channel.mention}.")

    @feedback.command(name="send")
    @commands.cooldown(1, 30, commands.BucketType.user)
    async def fb_send(self, ctx, *, text: str):
        cfg = await store.get(NS, ctx.guild.id)
        ch = ctx.guild.get_channel(cfg["channel"]) if cfg else None
        if ch is None:
            return await ctx.send("Feedback is not set up here. An admin must run `feedback channel #channel`.")
        e = discord.Embed(description=text[:3500], colour=discord.Colour(0xFFFFFF), timestamp=discord.utils.utcnow())
        e.set_author(name=str(ctx.author), icon_url=ctx.author.display_avatar.url)
        e.set_footer(text=f"User ID: {ctx.author.id}")
        msg = await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
        for em in ("\U0001F44D", "\U0001F44E"):
            try:
                await msg.add_reaction(em)
            except discord.HTTPException:
                break
        await ctx.send("Thanks, your feedback was sent.")

    @feedback.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    async def fb_disable(self, ctx):
        await store.delete(NS, ctx.guild.id)
        await ctx.send("Feedback disabled.")

    @feedback.command(name="config")
    @commands.has_permissions(manage_guild=True)
    async def fb_config(self, ctx):
        cfg = await store.get(NS, ctx.guild.id)
        await ctx.send(f"Feedback channel: <#{cfg['channel']}>" if cfg else "Feedback is not set up.")


async def setup(bot):
    await bot.add_cog(Feedback(bot))
