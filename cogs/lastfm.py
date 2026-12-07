"""LastFm - connect a Last.fm account and view listening charts.
Needs the LASTFM_API_KEY environment variable (free key from last.fm/api)."""
from __future__ import annotations

import os

import aiohttp
import discord
from discord.ext import commands

from utils import hx_store as store

API = "https://ws.audioscrobbler.com/2.0/"
PERIODS = {"week": "7day", "month": "1month", "3months": "3month", "6months": "6month", "year": "12month", "all": "overall"}
COLOUR = discord.Colour(0xD51007)


class LastFm(commands.Cog, name="LastFm"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _call(self, method: str, **params):
        key = os.getenv("LASTFM_API_KEY")
        if not key:
            raise commands.CommandError("The bot owner has not set `LASTFM_API_KEY` yet, so LastFm is off.")
        params.update(method=method, api_key=key, format="json")
        async with aiohttp.ClientSession() as s:
            async with s.get(API, params=params, timeout=aiohttp.ClientTimeout(total=15)) as r:
                data = await r.json(content_type=None)
        if isinstance(data, dict) and data.get("error"):
            raise commands.CommandError(f"Last.fm: {data.get('message', 'request failed')}")
        return data

    async def _user(self, ctx, member: discord.Member | None) -> str:
        target = member or ctx.author
        name = await store.get("lastfm", target.id)
        if not name:
            who = "You have" if target == ctx.author else f"{target.display_name} has"
            raise commands.CommandError(f"{who} not linked a Last.fm account. Use `{ctx.clean_prefix}lastfm set <username>`.")
        return name

    @commands.group(name="lastfm", aliases=["lfm"], invoke_without_command=True)
    async def lastfm(self, ctx: commands.Context):
        await ctx.send(embed=discord.Embed(colour=COLOUR, title="LastFm", description=(
            f"`{ctx.clean_prefix}lastfm set <username>` link your account\n"
            f"`{ctx.clean_prefix}lastfm profile` / `nowplaying` / `recent`\n"
            f"`{ctx.clean_prefix}lastfm topartists|toptracks|topalbums [week|month|3months|6months|year|all]`\n"
            f"`{ctx.clean_prefix}lastfm remove` unlink")))

    @lastfm.command(name="set")
    async def lf_set(self, ctx, username: str):
        await self._call("user.getinfo", user=username)  # validates the account
        await store.put("lastfm", ctx.author.id, username)
        await ctx.send(f"Linked your Last.fm account: **{username}**")

    @lastfm.command(name="remove", aliases=["unlink"])
    async def lf_remove(self, ctx):
        await store.delete("lastfm", ctx.author.id)
        await ctx.send("Your Last.fm account has been unlinked.")

    @lastfm.command(name="profile")
    async def lf_profile(self, ctx, member: discord.Member = None):
        user = await self._user(ctx, member)
        u = (await self._call("user.getinfo", user=user))["user"]
        e = discord.Embed(title=u.get("realname") or u["name"], url=u["url"], colour=COLOUR)
        e.add_field(name="Scrobbles", value=f"{int(u['playcount']):,}")
        e.add_field(name="Artists", value=f"{int(u.get('artist_count', 0)):,}")
        e.add_field(name="Tracks", value=f"{int(u.get('track_count', 0)):,}")
        if u.get("image") and u["image"][-1].get("#text"):
            e.set_thumbnail(url=u["image"][-1]["#text"])
        await ctx.send(embed=e)

    @lastfm.command(name="nowplaying", aliases=["np"])
    async def lf_np(self, ctx, member: discord.Member = None):
        user = await self._user(ctx, member)
        t = (await self._call("user.getrecenttracks", user=user, limit=1))["recenttracks"]["track"]
        t = t[0] if isinstance(t, list) and t else None
        if not t:
            return await ctx.send("No scrobbles yet.")
        live = t.get("@attr", {}).get("nowplaying") == "true"
        e = discord.Embed(colour=COLOUR, title=t["name"], url=t["url"],
                          description=f"**{t['artist']['#text']}** \u2022 {t['album']['#text'] or 'Single'}")
        e.set_author(name=f"{user} \u2022 {'Now playing' if live else 'Last played'}")
        if t.get("image") and t["image"][-1].get("#text"):
            e.set_thumbnail(url=t["image"][-1]["#text"])
        await ctx.send(embed=e)

    @lastfm.command(name="recent")
    async def lf_recent(self, ctx, member: discord.Member = None):
        user = await self._user(ctx, member)
        tr = (await self._call("user.getrecenttracks", user=user, limit=10))["recenttracks"]["track"]
        lines = [f"**{i}.** {t['artist']['#text']} \u2013 [{t['name']}]({t['url']})" for i, t in enumerate(tr, 1)]
        await ctx.send(embed=discord.Embed(title=f"Recent tracks \u2022 {user}", description="\n".join(lines) or "Nothing yet.", colour=COLOUR))

    async def _top(self, ctx, kind: str, period: str):
        period = period.lower()
        if period not in PERIODS:
            raise commands.CommandError("Period must be one of: " + ", ".join(PERIODS))
        user = await self._user(ctx, None)
        method = {"artists": "user.gettopartists", "tracks": "user.gettoptracks", "albums": "user.gettopalbums"}[kind]
        data = await self._call(method, user=user, period=PERIODS[period], limit=10)
        root = data[f"top{kind}"][kind[:-1]]
        lines = []
        for i, x in enumerate(root, 1):
            extra = f" \u2013 {x['artist']['name']}" if kind != "artists" else ""
            lines.append(f"**{i}.** [{x['name']}]({x['url']}){extra} \u2022 {x['playcount']} plays")
        await ctx.send(embed=discord.Embed(title=f"Top {kind} \u2022 {user} \u2022 {period}", description="\n".join(lines) or "No data.", colour=COLOUR))

    @lastfm.command(name="topartists")
    async def lf_ta(self, ctx, period: str = "month"):
        await self._top(ctx, "artists", period)

    @lastfm.command(name="toptracks")
    async def lf_tt(self, ctx, period: str = "month"):
        await self._top(ctx, "tracks", period)

    @lastfm.command(name="topalbums")
    async def lf_tal(self, ctx, period: str = "month"):
        await self._top(ctx, "albums", period)

    async def cog_command_error(self, ctx, error):
        if isinstance(error, commands.CommandError) and not isinstance(
                error, (commands.MissingPermissions, commands.CommandNotFound, commands.MemberNotFound,
                        commands.MissingRequiredArgument, commands.BadArgument)):
            msg = str(getattr(error, "original", error))
            await ctx.send(msg[:1900])
            ctx.command_failed = True


async def setup(bot):
    await bot.add_cog(LastFm(bot))
