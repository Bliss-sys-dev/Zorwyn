"""Ticket sub-commands (Garuda parity): ticket claim/unclaim/close/delete/reopen/transcript/user/escalate/panel list,
and `new` (open a ticket from a command). Reuses the helpers of cogs/ticket.py."""
import io
from typing import Optional

import discord
from discord.ext import commands

from utils import gx
from cogs import ticket as T


def _ticket(ctx):
    data = T.load_data()
    gd = data.get(str(ctx.guild.id), {})
    return data, gd, gd.get("tickets", {}).get(str(ctx.channel.id))


async def _need_staff(ctx):
    data, gd, t = _ticket(ctx)
    if not t:
        await gx.err(ctx, "This is not a ticket channel.")
        return None
    if not T._is_ticket_staff(ctx.author, gd, t):
        await gx.err(ctx, "Only ticket staff can do that.")
        return None
    return data, gd, t


@commands.hybrid_command(name="claim")
@commands.guild_only()
async def t_claim(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    data, gd, t = r
    if t.get("claimedBy") and t["claimedBy"] != ctx.author.id:
        return await gx.err(ctx, f"Already claimed by <@{t['claimedBy']}>.")
    t["claimedBy"] = ctx.author.id
    T.save_data(data)
    await gx.ok(ctx, f"{ctx.author.mention} claimed this ticket.")


@commands.hybrid_command(name="unclaim")
@commands.guild_only()
async def t_unclaim(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    data, gd, t = r
    if not t.get("claimedBy"):
        return await gx.err(ctx, "This ticket isn't claimed.")
    t["claimedBy"] = None
    T.save_data(data)
    await gx.ok(ctx, "Ticket unclaimed.")


@commands.hybrid_command(name="close")
@commands.guild_only()
async def t_close(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    if r[2].get("closed"):
        return await gx.err(ctx, "Already closed.")
    ok, msg = await T._do_close_ticket(ctx.bot.get_cog("Ticket System"), ctx.channel, ctx.author)
    if not ok:
        await gx.err(ctx, msg)


@commands.hybrid_command(name="delete")
@commands.guild_only()
async def t_delete(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    await gx.info(ctx, "Deleting ticket in 5 seconds…")
    import asyncio
    await asyncio.sleep(5)
    await T._do_delete_ticket(ctx.bot.get_cog("Ticket System"), ctx.channel, ctx.author)


@commands.hybrid_command(name="reopen")
@commands.guild_only()
async def t_reopen(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    data, gd, t = r
    if not t.get("closed"):
        return await gx.err(ctx, "This ticket is open.")
    owner = ctx.guild.get_member(t.get("creatorId"))
    if owner:
        await ctx.channel.set_permissions(owner, view_channel=True, send_messages=True, read_message_history=True)
    t["closed"] = False
    T.save_data(data)
    await gx.ok(ctx, "Ticket reopened.")


@commands.hybrid_command(name="transcript")
@commands.guild_only()
async def t_transcript(ctx):
    r = await _need_staff(ctx)
    if not r:
        return
    lines = []
    async for m in ctx.channel.history(limit=1000, oldest_first=True):
        lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author}: {m.clean_content}")
    await ctx.send(file=discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"ticket-{ctx.channel.name}.txt"))


@commands.hybrid_command(name="user")
@commands.guild_only()
async def t_user(ctx):
    _, _, t = _ticket(ctx)
    if not t:
        return await gx.err(ctx, "This is not a ticket channel.")
    await gx.info(ctx, "Ticket", f"{gx.DOT} **Owner:** <@{t.get('creatorId')}>\n{gx.DOT} **Claimed by:** "
                  + (f"<@{t['claimedBy']}>" if t.get("claimedBy") else "nobody") + f"\n{gx.DOT} **Closed:** {t.get('closed', False)}")


@commands.hybrid_command(name="escalate")
@commands.guild_only()
async def t_escalate(ctx, role: discord.Role):
    """Give another (higher) staff role access to this ticket and ping it."""
    r = await _need_staff(ctx)
    if not r:
        return
    await ctx.channel.set_permissions(role, view_channel=True, send_messages=True, read_message_history=True)
    await ctx.send(f"{role.mention} — escalated by {ctx.author.mention}.", allowed_mentions=discord.AllowedMentions(roles=True))


@commands.hybrid_command(name="list")
@commands.has_permissions(manage_guild=True)
async def t_panel_list(ctx):
    gd = T.load_data().get(str(ctx.guild.id), {})
    panels = gd.get("panels", {})
    await gx.paginate(ctx, "Ticket panels", [f"{gx.DOT} `{k}` — {v.get('name', 'Support Tickets')}" for k, v in panels.items()], 10)


@commands.hybrid_command(name="new")
@commands.guild_only()
async def new(ctx):
    await gx.info(ctx, "Open a ticket", "Use the **Create ticket** button on the server's ticket panel. "
                  f"Staff can post it with `{ctx.clean_prefix}ticket`.")


class GxTicketCmds(commands.Cog, name="Garuda Tickets"):
    def __init__(self, bot):
        self.bot, self._added, self._top = bot, [], []

    async def cog_load(self):
        self._added = gx.attach(self.bot, "ticket", t_claim, t_unclaim, t_close, t_delete, t_reopen, t_transcript, t_user, t_escalate)
        if self.bot.get_command("new") is None:
            self.bot.add_command(new)
            self._top.append(new)

    async def cog_unload(self):
        gx.detach(self.bot, "ticket", self._added)
        for c in self._top:
            self.bot.remove_command(c.name)


async def setup(bot):
    await bot.add_cog(GxTicketCmds(bot))
