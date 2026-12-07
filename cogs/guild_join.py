import logging as _logging
import discord
from discord.ext import commands
from utils.config import BOT_NAME, DEFAULT_PREFIX, INVITE_URL as INVITE_LINK, SUPPORT_SERVER as SUPPORT_LINK
from discord import ui


from vision.emojis import E as _EMGR, partial as _EMOJI_PARTIAL
import re as _re

_LOCAL_KEY_MAP = {
    "success": "SUCCESS",
    "error": "ERROR",
    "info": "INFO",
    "wave": "WAVE",
    "link": "LINK_ICO",
}

def E(key: str) -> discord.PartialEmoji:
    return _EMOJI_PARTIAL(_LOCAL_KEY_MAP.get(key, key.upper()))

def ES(key: str) -> str:
    return _EMGR[_LOCAL_KEY_MAP.get(key, key.upper())]


DEFAULT_ACCENT = discord.Colour(0x000000)

# Spaced-out bot name for the zorwyn-style header  e.g. "Z O R W Y N"
BOT_SPACED = "  ".join(BOT_NAME.upper())


class WelcomeDMView(ui.LayoutView):
    """
    DM sent to the server owner when the bot joins.
    Matches the Zorwyn bot screenshot style:
      - Bold spaced name header
      - Bot avatar thumbnail
      - Support + Documentation link buttons
      - 'Go to <Server>' button
    """

    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__(timeout=None)

        c = ui.Container(accent_color=DEFAULT_ACCENT)

        # ── Spaced header title  ─────────────────────────────────────────────
        header = ui.TextDisplay(
            f"# {BOT_SPACED}\n\n"
            f"**Thanks** for adding **{BOT_NAME}** to **{guild.name}**\n"
            f"You can use `/{DEFAULT_PREFIX}help` or `,{DEFAULT_PREFIX}help` to explore everything I can do!!\n\n"
            f"You can report any issues at my **[Support Server]({SUPPORT_LINK})**."
        )

        if bot.user and bot.user.avatar:
            section = ui.Section(
                header,
                accessory=ui.Thumbnail(
                    media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url)
                ),
            )
            c.add_item(section)
        else:
            c.add_item(header)

        c.add_item(ui.Separator())

        # ── Support + Documentation buttons (matches screenshot) ─────────────
        c.add_item(ui.ActionRow(
            ui.Button(
                label="Support",
                style=discord.ButtonStyle.link,
                url=SUPPORT_LINK,
                emoji="🔗",
            ),
            ui.Button(
                label="Documentation",
                style=discord.ButtonStyle.link,
                url=INVITE_LINK,
                emoji="📄",
            ),
        ))

        # ── Go to server button ──────────────────────────────────────────────
        c.add_item(ui.ActionRow(
            ui.Button(
                label=f"Go to {guild.name}"[:80],
                style=discord.ButtonStyle.link,
                url=f"https://discord.com/channels/{guild.id}",
            ),
        ))

        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(f"-# {BOT_NAME} • Thanks for choosing us"))

        self.add_item(c)


class WelcomeServerView(ui.LayoutView):
    """
    Message posted in the server channel when the bot joins.
    Same Zorwyn style but server-facing (no 'Go to server' btn needed).
    """

    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__(timeout=None)

        c = ui.Container(accent_color=DEFAULT_ACCENT)

        header = ui.TextDisplay(
            f"# {BOT_SPACED}\n\n"
            f"**Thanks** for adding **{BOT_NAME}** to **{guild.name}**\n"
            f"You can use `/{DEFAULT_PREFIX}help` or `,{DEFAULT_PREFIX}help` to explore everything I can do!!\n\n"
            f"You can report any issues at my **[Support Server]({SUPPORT_LINK})**."
        )

        if bot.user and bot.user.avatar:
            section = ui.Section(
                header,
                accessory=ui.Thumbnail(
                    media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url)
                ),
            )
            c.add_item(section)
        else:
            c.add_item(header)

        c.add_item(ui.Separator())

        c.add_item(ui.ActionRow(
            ui.Button(
                label="Support",
                style=discord.ButtonStyle.link,
                url=SUPPORT_LINK,
                emoji="🔗",
            ),
            ui.Button(
                label="Documentation",
                style=discord.ButtonStyle.link,
                url=INVITE_LINK,
                emoji="📄",
            ),
        ))

        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(f"-# Use `{DEFAULT_PREFIX}help` to get started"))

        self.add_item(c)


class GuildJoin(commands.Cog):

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        owner = guild.owner
        if owner:
            try:
                dm_view = WelcomeDMView(self.bot, guild)
                await owner.send(view=dm_view)
            except discord.Forbidden:
                pass
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        target_channel = self._find_channel(guild)
        if not target_channel:
            return

        try:
            server_view = WelcomeServerView(self.bot, guild)
            await target_channel.send(view=server_view)
        except discord.Forbidden:
            pass
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    def _find_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        me = guild.me
        if not me:
            return None

        priority_names = ("general", "welcome", "bot-commands", "commands", "bot", "chat")
        for name in priority_names:
            ch = discord.utils.find(
                lambda c: (
                    isinstance(c, discord.TextChannel)
                    and name in c.name.lower()
                    and c.permissions_for(me).send_messages
                ),
                guild.channels,
            )
            if ch:
                return ch

        if guild.system_channel and guild.system_channel.permissions_for(me).send_messages:
            return guild.system_channel

        for ch in guild.text_channels:
            if ch.permissions_for(me).send_messages:
                return ch

        return None


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildJoin(bot))
