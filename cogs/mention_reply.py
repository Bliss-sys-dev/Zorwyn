import os
from pathlib import Path

import discord
from discord.ext import commands
from utils.config import BOT_NAME, DEFAULT_PREFIX, INVITE_URL as INVITE_LINK, SUPPORT_SERVER as SUPPORT_LINK
from discord import ui


DEFAULT_ACCENT = discord.Colour(0x000000)

FOOTER_TEXT = f"Powered by Nex CodeX Development"

# ─── Mention reply config (set in .env) ───────────────────────────────────────
#
#   HELP_BANNER_URL  — Direct image/gif URL for the banner.
#                      Leave blank → auto-detect local file (see below).
#                      Set to "none" or "off" → no banner shown at all.
#
# ──────────────────────────────────────────────────────────────────────────────

_ROOT = Path(__file__).resolve().parent.parent

# Banner config
_banner_env = os.getenv("HELP_BANNER_URL", "").strip().lower()
SHOW_BANNER = _banner_env not in ("none", "off", "false", "0", "no")
BANNER_URL = os.getenv("HELP_BANNER_URL", "").strip() if SHOW_BANNER else ""

_BANNER_CANDIDATES = (
    _ROOT / "assets" / "banner.gif",
    _ROOT / "assets" / "banner.png",
    _ROOT / "assets" / "banner.jpg",
    _ROOT / "web" / "static" / "img" / "banner.jpg",
)
BANNER_PATH = next((p for p in _BANNER_CANDIDATES if p.exists()), None) if SHOW_BANNER else None


class MentionReply(commands.Cog):

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        stripped = message.content.strip()
        if stripped not in (f"<@{self.bot.user.id}>", f"<@!{self.bot.user.id}>"):
            return

        try:
            prefix = await self.bot.get_prefix(message)
            if isinstance(prefix, (list, tuple)):
                prefix = [p for p in prefix if not p.startswith("<@")]
                prefix = prefix[0] if prefix else DEFAULT_PREFIX
        except Exception:
            prefix = DEFAULT_PREFIX

        me     = self.bot.user
        avatar = me.display_avatar.url
        embed  = discord.Embed(
            description = (
                f"> This server uses `{prefix}` as its prefix.\n"
                f"> You can also mention me: {me.mention}"
            ),
            color = DEFAULT_ACCENT,
        )
        embed.set_author(name=f"{me.display_name} here!", icon_url=avatar)
        embed.set_footer(text="Use setprefix to change the server prefix.", icon_url=avatar)

        try:
            await message.reply(embed=embed, mention_author=False)
        except discord.Forbidden:
            pass
        except discord.HTTPException:
            try:
                await message.channel.send(embed=embed)
            except Exception:
                pass
        except Exception as e:
            print(f"[MentionReply] Error: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(MentionReply(bot))
