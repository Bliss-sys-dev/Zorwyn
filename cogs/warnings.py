"""
Warnings - warn members, keep a history, and automatically punish at set warning counts.

  warn <member> [reason]      warnings [member]      delwarn <id>      clearwarns <member>
  warnpunish set <count> <timeout|kick|ban> [minutes]   warnpunish remove <count>   warnpunish list
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

import aiosqlite
import discord
from discord import app_commands, ui
from discord.ext import commands

from utils import emojis as E
from utils.modcard import (
    attachment_proofs,
    mod_notice,
    mod_result_container,
    proof_urls,
    protected_target,
)

DB_PATH = Path("db") / "warnings.db"
ACCENT = discord.Colour(0x000000)
NO_PINGS = discord.AllowedMentions.none()


def _msg(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=ACCENT))
    return v


class Warnings(commands.Cog):
    """Warning system."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None

    async def cog_load(self):
        DB_PATH.parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS warns (
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                mod_id INTEGER NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_warns_user ON warns (guild_id, user_id);
            CREATE TABLE IF NOT EXISTS punish (
                guild_id INTEGER NOT NULL, count INTEGER NOT NULL, action TEXT NOT NULL, minutes INTEGER,
                PRIMARY KEY (guild_id, count)
            );
        """)
        await self.db.commit()

    async def cog_unload(self):
        if self.db:
            await self.db.close()

    async def _count(self, guild_id: int, user_id: int) -> int:
        cur = await self.db.execute("SELECT COUNT(*) FROM warns WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        return (await cur.fetchone())[0]

    # ---------------------------------------------------------------- warn
    @commands.hybrid_command(name="warn", description="Warn a member")
    @app_commands.guild_only()
    @app_commands.describe(member="Member to warn", reason="Why they are being warned",
                           proof="Proof image (optional)")
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def warn(self, ctx: commands.Context, member: discord.Member, proof: discord.Attachment = None,
                   *, reason: str = "No reason provided"):
        if not ctx.author.guild_permissions.moderate_members:
            return await ctx.send(**mod_notice("Permission Denied", "You need the **Moderate Members** permission."),
                                  ephemeral=True)
        if member.bot or member == ctx.author:
            return await ctx.send(view=_msg(f"{E.DENIED} You can't warn that user."), ephemeral=True)
        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="warn",
        )
        if blocked:
            return await ctx.send(**blocked)
        if ctx.author != ctx.guild.owner and member.top_role >= ctx.author.top_role:
            return await ctx.send(view=_msg(f"{E.DENIED} That member's role is equal to or higher than yours."),
                                  ephemeral=True)
        reason = reason[:500]
        await self.db.execute(
            "INSERT INTO warns (guild_id, user_id, mod_id, reason, created_at) VALUES (?,?,?,?,?)",
            (ctx.guild.id, member.id, ctx.author.id, reason, datetime.now(timezone.utc).isoformat()))
        await self.db.commit()
        total = await self._count(ctx.guild.id, member.id)

        try:
            await member.send(view=_msg(f"{E.WARNING} You were warned in **{ctx.guild.name}**\n"
                                        f"**Reason:** {reason}\n-# Total warnings: {total}"))
            dm = ""
        except discord.HTTPException:
            dm = "Couldn't DM the user."

        punished = await self._auto_punish(ctx.guild, member, total)
        notes = [f"Total warnings: {total}"]
        if punished:
            notes.append(f"Automatic action: {punished}")
        if dm:
            notes.append(dm)
        await ctx.send(
            **mod_result_container(
                verb      = "warned",
                target    = member,
                moderator = ctx.author,
                reason    = reason,
                proofs    = proof_urls(ctx) or attachment_proofs(proof),
                note      = " · ".join(notes),
                kind      = "warning",
            )
        )

    async def _auto_punish(self, guild: discord.Guild, member: discord.Member, total: int) -> Optional[str]:
        cur = await self.db.execute("SELECT action, minutes FROM punish WHERE guild_id=? AND count=?",
                                    (guild.id, total))
        rule = await cur.fetchone()
        if not rule:
            return None
        reason = f"Reached {total} warnings"
        try:
            if rule["action"] == "timeout":
                mins = rule["minutes"] or 60
                await member.timeout(timedelta(minutes=mins), reason=reason)
                return f"timed out for {mins} min"
            if rule["action"] == "kick":
                await member.kick(reason=reason)
                return "kicked"
            if rule["action"] == "ban":
                await member.ban(reason=reason)
                return "banned"
        except discord.HTTPException:
            return f"{rule['action']} failed (check my permissions and role position)"
        return None

    # ---------------------------------------------------------------- history
    @commands.hybrid_command(name="warnings", aliases=["warns"], description="Show a member's warnings")
    @app_commands.describe(member="Member to check (default: you)")
    @commands.guild_only()
    async def warnings(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        if member != ctx.author and not ctx.author.guild_permissions.moderate_members:
            return await ctx.send(view=_msg(f"{E.DENIED} You can only view your own warnings."), ephemeral=True)
        cur = await self.db.execute(
            "SELECT * FROM warns WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10", (ctx.guild.id, member.id))
        rows = await cur.fetchall()
        total = await self._count(ctx.guild.id, member.id)
        if not rows:
            return await ctx.send(view=_msg(f"{E.SUCCESS} {member.mention} has no warnings."),
                                  allowed_mentions=NO_PINGS)
        lines = [
            f"**#{r['id']}** \u2022 <t:{int(datetime.fromisoformat(r['created_at']).timestamp())}:R> "
            f"\u2022 by <@{r['mod_id']}>\n{E.GREY_ARROW} {r['reason']}" for r in rows
        ]
        more = f"\n-# Showing the latest {len(rows)} of {total}" if total > len(rows) else ""
        await ctx.send(view=_msg(f"## Warnings for {member.display_name} ({total})\n" + "\n".join(lines) + more),
                       allowed_mentions=NO_PINGS)

    @commands.hybrid_command(name="delwarn", description="Delete one warning by its ID")
    @app_commands.describe(warn_id="Warning ID (shown in /warnings)")
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def delwarn(self, ctx: commands.Context, warn_id: int):
        cur = await self.db.execute("DELETE FROM warns WHERE id=? AND guild_id=?", (warn_id, ctx.guild.id))
        await self.db.commit()
        ok = cur.rowcount > 0
        await ctx.send(view=_msg(f"{E.SUCCESS} Warning **#{warn_id}** deleted." if ok
                                 else f"{E.DENIED} No warning with ID **{warn_id}** in this server."))

    @commands.hybrid_command(name="clearwarns", description="Delete all warnings of a member")
    @app_commands.describe(member="Member whose warnings to clear")
    @app_commands.default_permissions(moderate_members=True)
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def clearwarns(self, ctx: commands.Context, member: discord.Member):
        cur = await self.db.execute("DELETE FROM warns WHERE guild_id=? AND user_id=?", (ctx.guild.id, member.id))
        await self.db.commit()
        await ctx.send(view=_msg(f"{E.SUCCESS} Cleared **{cur.rowcount}** warning(s) for {member.mention}."),
                       allowed_mentions=NO_PINGS)

    # ---------------------------------------------------------------- auto-punish rules
    @commands.hybrid_group(name="warnpunish", description="Automatic actions at warning counts",
                           invoke_without_command=True)
    @app_commands.default_permissions(manage_guild=True)
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def warnpunish(self, ctx: commands.Context):
        await self.warnpunish_list(ctx)

    @warnpunish.command(name="set", description="Do an action when a member reaches a warning count")
    @app_commands.describe(count="Warning count that triggers it", action="What to do",
                           minutes="Timeout length in minutes (timeout only, default 60)")
    async def warnpunish_set(self, ctx: commands.Context, count: commands.Range[int, 1, 50],
                             action: Literal["timeout", "kick", "ban"],
                             minutes: Optional[commands.Range[int, 1, 40320]] = None):
        await self.db.execute(
            "INSERT OR REPLACE INTO punish (guild_id, count, action, minutes) VALUES (?,?,?,?)",
            (ctx.guild.id, count, action, minutes if action == "timeout" else None))
        await self.db.commit()
        extra = f" for {minutes or 60} min" if action == "timeout" else ""
        await ctx.send(view=_msg(f"{E.SUCCESS} At **{count}** warnings: **{action}**{extra}."))

    @warnpunish.command(name="remove", description="Remove an automatic action")
    @app_commands.describe(count="Warning count of the rule to remove")
    async def warnpunish_remove(self, ctx: commands.Context, count: int):
        cur = await self.db.execute("DELETE FROM punish WHERE guild_id=? AND count=?", (ctx.guild.id, count))
        await self.db.commit()
        await ctx.send(view=_msg(f"{E.SUCCESS} Rule removed." if cur.rowcount
                                 else f"{E.DENIED} No rule set for **{count}** warnings."))

    @warnpunish.command(name="list", description="Show automatic actions")
    async def warnpunish_list(self, ctx: commands.Context):
        cur = await self.db.execute("SELECT * FROM punish WHERE guild_id=? ORDER BY count", (ctx.guild.id,))
        rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_msg(f"{E.INFO} No automatic actions set. Use `warnpunish set`."))
        lines = [f"{E.GREY_ARROW} **{r['count']}** warnings \u2192 {r['action']}"
                 + (f" ({r['minutes'] or 60} min)" if r["action"] == "timeout" else "") for r in rows]
        await ctx.send(view=_msg("## Automatic warning actions\n" + "\n".join(lines)))


async def setup(bot: commands.Bot):
    await bot.add_cog(Warnings(bot))
