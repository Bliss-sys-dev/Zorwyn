"""Quality-of-life additions: list / cancel your reminders."""
from __future__ import annotations

import random
import time
import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from cogs.extras import DB_PATH, parse_duration


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(text), accent_color=discord.Colour(0x000000)))
    return v


class Quality(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="reminders", aliases=["remindlist", "myreminders"])
    async def reminders(self, ctx):
        """Show your pending reminders."""
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT id, text, due FROM reminders WHERE user_id=? ORDER BY due LIMIT 15",
                                  (ctx.author.id,)) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(view=_view("\U0001f4ed You have no pending reminders."))
        lines = [f"`#{rid}` <t:{int(due)}:R> \u2014 {text[:80]}" for rid, text, due in rows]
        await ctx.send(view=_view("## Your reminders\n" + "\n".join(lines) +
                                  f"\n\nCancel one with `{ctx.prefix}remindcancel <id>`."))

    @commands.command(name="remindcancel", aliases=["unremind", "delremind"])
    async def remindcancel(self, ctx, reminder_id: int):
        """Cancel one of your reminders by its id."""
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute("DELETE FROM reminders WHERE id=? AND user_id=?", (reminder_id, ctx.author.id))
            await db.commit()
        if cur.rowcount:
            await ctx.send(view=_view(f"\u2705 Reminder `#{reminder_id}` cancelled."))
        else:
            await ctx.send(view=_view("\u274c No reminder with that id on your account."))

    # ------------------------------------------------------------- utilities
    @commands.command(name="timestamp", aliases=["ts", "time"])
    async def timestamp(self, ctx, *, when: str = "0s"):
        """Discord timestamps for a time from now, e.g. timestamp 2h30m (or -1d for the past)."""
        raw = when.strip()
        sign = -1 if raw.startswith("-") else 1
        secs = parse_duration(raw.lstrip("+-"))
        if secs == 0 and raw.lstrip("+-") not in ("0s", "0", "now", ""):
            return await ctx.send(view=_view("\u274c Use a duration like `10m`, `2h30m`, `1d` (add `-` for the past)."))
        if secs > 3650 * 86400:
            return await ctx.send(view=_view("\u274c That's too far away."))
        t = int(time.time()) + sign * secs
        fmts = [("t", "Short time"), ("T", "Long time"), ("d", "Short date"), ("D", "Long date"),
                ("f", "Short date/time"), ("F", "Long date/time"), ("R", "Relative")]
        lines = [f"<t:{t}:{f}> \u2014 `<t:{t}:{f}>` ({name})" for f, name in fmts]
        await ctx.send(view=_view("## Timestamps\n" + "\n".join(lines)))

    @commands.command(name="snowflake", aliases=["idinfo", "created"])
    async def snowflake(self, ctx, snowflake_id: int):
        """When was a Discord ID (user, server, channel, message...) created?"""
        if snowflake_id < 4194304 or snowflake_id.bit_length() > 64:
            return await ctx.send(view=_view("\u274c That doesn't look like a Discord ID."))
        made = discord.utils.snowflake_time(snowflake_id)
        ts = int(made.timestamp())
        await ctx.send(view=_view(f"\U0001f194 `{snowflake_id}` was created <t:{ts}:F> (<t:{ts}:R>)."))

    @commands.command(name="choose", aliases=["pick"])
    async def choose(self, ctx, *, options: str):
        """Pick one option at random: choose pizza | burger | sushi"""
        parts = [o.strip() for o in options.replace(",", "|").split("|") if o.strip()]
        if len(parts) < 2:
            return await ctx.send(view=_view("\u274c Give me at least two options, separated by `|` or `,`."))
        await ctx.send(view=_view(f"\U0001f3af I choose: **{discord.utils.escape_markdown(random.choice(parts))[:200]}**"))

    @commands.command(name="roll", aliases=["dice"])
    async def roll(self, ctx, dice: str = "1d6"):
        """Roll dice, e.g. roll 2d20 (max 20 dice, 1000 sides)."""
        try:
            n, _, sides = dice.lower().partition("d")
            n, sides = int(n or 1), int(sides)
            assert 1 <= n <= 20 and 2 <= sides <= 1000
        except (ValueError, AssertionError):
            return await ctx.send(view=_view("\u274c Use `NdS` like `1d6` or `2d20` (up to 20 dice, 1000 sides)."))
        rolls = [random.randint(1, sides) for _ in range(n)]
        detail = f" ({' + '.join(map(str, rolls))})" if n > 1 else ""
        await ctx.send(view=_view(f"\U0001f3b2 **{sum(rolls)}**{detail}"))

    @commands.command(name="flip", aliases=["coinflip", "coin"])
    async def flip(self, ctx):
        """Flip a coin."""
        await ctx.send(view=_view(f"\U0001fa99 **{random.choice(['Heads', 'Tails'])}**"))


async def setup(bot: commands.Bot):
    await bot.add_cog(Quality(bot))
