"""Roleplay - anime roleplay actions with GIFs (nekos.best API, no key needed)."""
from __future__ import annotations

import aiohttp
import discord
from discord.ext import commands

API = "https://nekos.best/api/v2/"

# action -> (sentence with target, sentence without target)
ACTIONS: dict[str, tuple[str, str]] = {
    "hug": ("{a} hugs {t}", "{a} wants a hug"),
    "kiss": ("{a} kisses {t}", "{a} blows a kiss"),
    "pat": ("{a} pats {t}", "{a} wants headpats"),
    "slap": ("{a} slaps {t}", "{a} slaps the air"),
    "cuddle": ("{a} cuddles {t}", "{a} wants to cuddle"),
    "poke": ("{a} pokes {t}", "{a} pokes around"),
    "bite": ("{a} bites {t}", "{a} bites the air"),
    "highfive": ("{a} high-fives {t}", "{a} needs a high five"),
    "wave": ("{a} waves at {t}", "{a} waves"),
    "cry": ("{a} cries because of {t}", "{a} is crying"),
    "dance": ("{a} dances with {t}", "{a} is dancing"),
    "laugh": ("{a} laughs at {t}", "{a} is laughing"),
    "blush": ("{a} blushes at {t}", "{a} is blushing"),
    "smile": ("{a} smiles at {t}", "{a} is smiling"),
    "wink": ("{a} winks at {t}", "{a} winks"),
    "stare": ("{a} stares at {t}", "{a} is staring"),
    "tickle": ("{a} tickles {t}", "{a} is giggling"),
    "punch": ("{a} punches {t}", "{a} punches the air"),
    "kick": ("{a} kicks {t}", "{a} kicks the air"),
    "yeet": ("{a} yeets {t}", "{a} yeets into space"),
}
REPLACED = ("hug", "kiss", "pat", "slap")  # fun.py has text-only versions; these GIF versions replace them


def _make(action: str):
    with_t, without_t = ACTIONS[action]

    async def callback(ctx: commands.Context, member: discord.Member = None):
        text = with_t.format(a=f"**{ctx.author.display_name}**", t=f"**{member.display_name}**") if member and member != ctx.author \
            else without_t.format(a=f"**{ctx.author.display_name}**")
        e = discord.Embed(description=text, colour=discord.Colour(0xFFFFFF))
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(API + action, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    data = await r.json(content_type=None)
            e.set_image(url=data["results"][0]["url"])
        except Exception:
            pass  # GIF service down: the text still goes out
        await ctx.send(embed=e, allowed_mentions=discord.AllowedMentions.none())

    callback.__name__ = action
    return commands.Command(callback, name=action, brief=f"Roleplay: {action}", cooldown_after_parsing=True)


class Roleplay(commands.Cog, name="Roleplay"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="roleplay", aliases=["rp"])
    async def roleplay(self, ctx: commands.Context):
        await ctx.send(embed=discord.Embed(title="Roleplay actions", colour=discord.Colour(0xFFFFFF), description=(
            ", ".join(f"`{a}`" for a in ACTIONS) + f"\n\nUsage: `{ctx.clean_prefix}hug @member`")))


async def setup(bot):
    for name in REPLACED:
        bot.remove_command(name)
    for action in ACTIONS:
        if bot.get_command(action) is None:
            bot.add_command(_make(action))
    await bot.add_cog(Roleplay(bot))


async def teardown(bot):
    for action in ACTIONS:
        bot.remove_command(action)
