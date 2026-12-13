import logging as _logging
import discord
from discord.ext import commands
from utils.config import (
    BOT_NAME,
    DEFAULT_PREFIX,
    STATUS_PAGE,
    SUPPORT_SERVER as SUPPORT_LINK,
    WEBSITE,
)
from discord import ui


DEFAULT_ACCENT = discord.Colour(0x000000)


def _avatar(bot: commands.Bot) -> ui.Thumbnail | None:
    if bot.user and bot.user.avatar:
        return ui.Thumbnail(
            media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url)
        )
    return None


def _support_url() -> str | None:
    """Support invite, or None while the placeholder value is still configured."""
    url = (SUPPORT_LINK or "").strip()
    if not url or "YOUR_INVITE" in url:
        return None
    return url


def _welcome_text(guild: discord.Guild) -> ui.TextDisplay:
    support = _support_url()
    lines = [
        f"# {BOT_NAME}",
        "",
        f"**Thanks** for adding **{BOT_NAME}** to **{guild.name}**.",
        f"Use `{DEFAULT_PREFIX}help` or `/help` to explore my commands.",
    ]
    if support:
        lines += ["", f"-# Need help? Join the [support server]({support})."]
    return ui.TextDisplay("\n".join(lines))


def _link_row() -> ui.ActionRow:
    buttons = []
    support = _support_url()
    if support:
        buttons.append(ui.Button(label="Support", style=discord.ButtonStyle.link, url=support))
    buttons.append(ui.Button(label="Website", style=discord.ButtonStyle.link, url=WEBSITE))
    buttons.append(ui.Button(label="Status", style=discord.ButtonStyle.link, url=STATUS_PAGE))
    return ui.ActionRow(*buttons)


class WelcomeDMView(ui.LayoutView):
    """Minimal DM sent to the server owner when the bot joins."""

    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__(timeout=None)

        c = ui.Container(accent_color=DEFAULT_ACCENT)
        text = _welcome_text(guild)
        avatar = _avatar(bot)
        c.add_item(ui.Section(text, accessory=avatar) if avatar else text)

        c.add_item(ui.Separator())
        c.add_item(_link_row())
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
    """Same minimal welcome, posted in the server when the bot joins."""

    def __init__(self, bot: commands.Bot, guild: discord.Guild):
        super().__init__(timeout=None)

        c = ui.Container(accent_color=DEFAULT_ACCENT)
        text = _welcome_text(guild)
        avatar = _avatar(bot)
        c.add_item(ui.Section(text, accessory=avatar) if avatar else text)

        c.add_item(ui.Separator())
        c.add_item(_link_row())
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
