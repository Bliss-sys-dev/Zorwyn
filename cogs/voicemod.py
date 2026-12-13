"""
Voice moderation: mute, deafen, kick, move and pull members, plus lock / private for voice channels.
Idea from the Melon bot's voice commands (see LICENSE-MELON), written fresh for this bot.
"""
from __future__ import annotations

from typing import Optional

import discord
from utils.modcard import panel as _clone_panel
from discord import ui
from utils.custom_emoji import emojify
from utils.perms import bot_guild_perms, guild_perms
from discord.ext import commands

ACCENT = discord.Colour(0x000000)


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(_clone_panel(emojify(text)))
    return v


def _can_act(ctx: commands.Context, target: discord.Member) -> Optional[str]:
    if target.id == ctx.author.id:
        return "You can't do that to yourself."
    if target.id == ctx.guild.owner_id:
        return "You can't do that to the server owner."
    if ctx.author.id != ctx.guild.owner_id and target.top_role >= ctx.author.top_role:
        return "That member's top role is equal to or higher than yours."
    if target.top_role >= ctx.guild.me.top_role:
        return "That member's top role is equal to or higher than mine."
    return None


class VoiceMod(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---- helpers ----
    async def _author_channel(self, ctx) -> Optional[discord.VoiceChannel]:
        if ctx.author.voice and ctx.author.voice.channel:
            return ctx.author.voice.channel
        await ctx.send(view=_view("\u274c Join a voice channel first."))
        return None

    async def _single(self, ctx, member: discord.Member, reason, action):
        if not member.voice or not member.voice.channel:
            return await ctx.send(view=_view(f"\u274c {member.mention} is not in a voice channel."))
        problem = _can_act(ctx, member)
        if problem:
            return await ctx.send(view=_view(f"\u274c {problem}"))
        try:
            await action(member, f"{reason or 'No reason'} | by {ctx.author}")
        except discord.Forbidden:
            return await ctx.send(view=_view("\u274c I don't have permission to do that."))
        except discord.HTTPException as exc:
            return await ctx.send(view=_view(f"\u274c Discord refused: {str(exc)[:100]}"))
        await ctx.send(view=_view(f"\u2705 Done for {member.mention}."))

    async def _everyone(self, ctx, label: str, action, channel: Optional[discord.VoiceChannel] = None):
        channel = channel or await self._author_channel(ctx)
        if not channel:
            return
        ok = failed = 0
        for m in list(channel.members):
            if m.id in (ctx.author.id, self.bot.user.id):
                continue
            if _can_act(ctx, m):
                failed += 1
                continue
            try:
                await action(m, f"{label} all | by {ctx.author}")
                ok += 1
            except discord.HTTPException:
                failed += 1
        await ctx.send(view=_view(f"\u2705 {label}: **{ok}** member(s), skipped/failed **{failed}**."))

    # ---- group ----
    @commands.group(name="voice", aliases=["vc"], invoke_without_command=True)
    @commands.guild_only()
    async def voice(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(
            "# Voice Moderation\n"
            f"`{p}voice mute|unmute|deafen|undeafen|kick <member> [reason]`\n"
            f"`{p}voice move <member> <channel>`  \u2022  `{p}voice pull <member>`\n"
            f"`{p}voice muteall|unmuteall|deafenall|undeafenall|kickall`  (your channel)\n"
            f"`{p}voice moveall <channel>`  \u2022  `{p}voice pullall <channel>`\n"
            f"`{p}voice lock|unlock|private|unprivate`  (your channel)"))

    @voice.command(name="mute")
    @guild_perms(mute_members=True)
    @bot_guild_perms(mute_members=True)
    async def v_mute(self, ctx, member: discord.Member, *, reason: str = None):
        await self._single(ctx, member, reason, lambda m, r: m.edit(mute=True, reason=r))

    @voice.command(name="unmute")
    @guild_perms(mute_members=True)
    @bot_guild_perms(mute_members=True)
    async def v_unmute(self, ctx, member: discord.Member, *, reason: str = None):
        await self._single(ctx, member, reason, lambda m, r: m.edit(mute=False, reason=r))

    @voice.command(name="deafen")
    @guild_perms(deafen_members=True)
    @bot_guild_perms(deafen_members=True)
    async def v_deafen(self, ctx, member: discord.Member, *, reason: str = None):
        await self._single(ctx, member, reason, lambda m, r: m.edit(deafen=True, reason=r))

    @voice.command(name="undeafen")
    @guild_perms(deafen_members=True)
    @bot_guild_perms(deafen_members=True)
    async def v_undeafen(self, ctx, member: discord.Member, *, reason: str = None):
        await self._single(ctx, member, reason, lambda m, r: m.edit(deafen=False, reason=r))

    @voice.command(name="kick", aliases=["disconnect"])
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_kick(self, ctx, member: discord.Member, *, reason: str = None):
        await self._single(ctx, member, reason, lambda m, r: m.move_to(None, reason=r))

    @voice.command(name="move")
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_move(self, ctx, member: discord.Member, channel: discord.VoiceChannel):
        await self._single(ctx, member, None, lambda m, r: m.move_to(channel, reason=r))

    @voice.command(name="pull")
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_pull(self, ctx, member: discord.Member):
        mine = await self._author_channel(ctx)
        if mine:
            await self._single(ctx, member, None, lambda m, r: m.move_to(mine, reason=r))

    # ---- everyone in a channel ----
    @voice.command(name="muteall")
    @guild_perms(mute_members=True)
    @bot_guild_perms(mute_members=True)
    async def v_muteall(self, ctx):
        await self._everyone(ctx, "Muted", lambda m, r: m.edit(mute=True, reason=r))

    @voice.command(name="unmuteall")
    @guild_perms(mute_members=True)
    @bot_guild_perms(mute_members=True)
    async def v_unmuteall(self, ctx):
        await self._everyone(ctx, "Unmuted", lambda m, r: m.edit(mute=False, reason=r))

    @voice.command(name="deafenall")
    @guild_perms(deafen_members=True)
    @bot_guild_perms(deafen_members=True)
    async def v_deafenall(self, ctx):
        await self._everyone(ctx, "Deafened", lambda m, r: m.edit(deafen=True, reason=r))

    @voice.command(name="undeafenall")
    @guild_perms(deafen_members=True)
    @bot_guild_perms(deafen_members=True)
    async def v_undeafenall(self, ctx):
        await self._everyone(ctx, "Undeafened", lambda m, r: m.edit(deafen=False, reason=r))

    @voice.command(name="kickall")
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_kickall(self, ctx):
        await self._everyone(ctx, "Disconnected", lambda m, r: m.move_to(None, reason=r))

    @voice.command(name="moveall")
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_moveall(self, ctx, channel: discord.VoiceChannel):
        await self._everyone(ctx, "Moved", lambda m, r: m.move_to(channel, reason=r))

    @voice.command(name="pullall")
    @guild_perms(move_members=True)
    @bot_guild_perms(move_members=True)
    async def v_pullall(self, ctx, source: discord.VoiceChannel):
        mine = await self._author_channel(ctx)
        if mine:
            await self._everyone(ctx, "Pulled", lambda m, r: m.move_to(mine, reason=r), channel=source)

    # ---- lock / private ----
    @voice.command(name="lock")
    @guild_perms(manage_channels=True)
    @bot_guild_perms(manage_channels=True)
    async def v_lock(self, ctx):
        ch = await self._author_channel(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, connect=False, reason=f"Voice lock by {ctx.author}")
            await ctx.send(view=_view(f"\U0001f512 {ch.mention} is locked. Nobody new can join."))

    @voice.command(name="unlock")
    @guild_perms(manage_channels=True)
    @bot_guild_perms(manage_channels=True)
    async def v_unlock(self, ctx):
        ch = await self._author_channel(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, connect=None, reason=f"Voice unlock by {ctx.author}")
            await ctx.send(view=_view(f"\U0001f513 {ch.mention} is unlocked."))

    @voice.command(name="private")
    @guild_perms(manage_channels=True)
    @bot_guild_perms(manage_channels=True)
    async def v_private(self, ctx):
        ch = await self._author_channel(ctx)
        if not ch:
            return
        await ch.set_permissions(ctx.guild.default_role, view_channel=False, reason=f"Voice private by {ctx.author}")
        for m in ch.members:  # people already inside keep access
            await ch.set_permissions(m, view_channel=True, connect=True, reason="Voice private")
        await ctx.send(view=_view(f"\U0001f576\ufe0f {ch.mention} is now hidden. Members inside keep access."))

    @voice.command(name="unprivate")
    @guild_perms(manage_channels=True)
    @bot_guild_perms(manage_channels=True)
    async def v_unprivate(self, ctx):
        ch = await self._author_channel(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, view_channel=None, reason=f"Voice unprivate by {ctx.author}")
            await ctx.send(view=_view(f"\U0001f441\ufe0f {ch.mention} is visible again."))

async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceMod(bot))
