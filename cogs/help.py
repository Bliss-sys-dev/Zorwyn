"""
Zorwyn Help Cog — EXACT 1:1 match with Zorwyn bot screenshots.
help_2.py style: one embed per category + one dropdown.
Commands taken DIRECTLY from screenshots, nothing added or removed.
"""

import logging as _logging
import logging
import asyncio

import discord
from discord.ext import commands
from discord import SelectOption
from discord.ui import Select, Button

from utils.config import BOT_NAME, DEFAULT_PREFIX, INVITE_URL, SUPPORT_SERVER as SUPPORT_URL
from vision.emojis import E as _EMGR

# ──────────────────────────────────────────────────────────────────────────────
#  CONSTANTS
# ──────────────────────────────────────────────────────────────────────────────

HELP_TIMEOUT = 120
CID          = "zorwynhelp:"
_LIVE: set[int] = set()
EMBED_COLOR  = discord.Color(0x000000)

# ──────────────────────────────────────────────────────────────────────────────
#  CATEGORIES — exact commands from screenshots
# ──────────────────────────────────────────────────────────────────────────────

CATEGORIES: dict[str, dict] = {

    # ── Image 1 ──────────────────────────────────────────────────────────────
    "Security": {
        "emoji_key": "HX_SECURITY",
        "description": "Protect your server from nukers, malicious bots and mass pings",
        "sections": [
            ("Antinuke", [
                "antinuke enable", "antinuke disable",
                "antinuke config", "antinuke status", "antinuke reset",
            ]),
            ("Whitelist", [
                "whitelist add", "whitelist remove", "whitelist",
            ]),
            ("Extraowner", [
                "extraowner add", "extraowner remove",
                "extraowner manage", "extraowner reset",
            ]),
        ],
    },

    # ── Image 2 ──────────────────────────────────────────────────────────────
    "Moderation": {
        "emoji_key": "HX_MODERATION",
        "description": "Moderation tools for managing your server",
        "sections": [
            ("Moderation", [
                "kick", "purge", "ban", "unban", "tempban", "softban",
                "warn", "warnings", "clearwarn", "mute", "unmute",
                "lock", "unlock", "hide", "unhide", "slowmode", "nick",
                "ar", "rr", "roleicon", "cleanup", "editsnipe",
                "snipe", "ghostping",
            ]),
            ("Role", [
                "role add", "role remove",
            ]),
            ("List", [
                "list boosters", "list bots", "list bans",
                "list roles", "list inrole",
            ]),
            ("Autorole", [
                "autorole add", "autorole remove", "autorole show",
            ]),
            ("Channel", [
                "channel create", "channel rename",
                "channel move", "channel topic",
            ]),
            ("Delete", [
                "delete channel", "delete role", "delete emoji",
            ]),
        ],
    },

    # ── Image 3 ──────────────────────────────────────────────────────────────
    "Logging": {
        "emoji_key": "HX_LOGGING",
        "description": "Log server events to dedicated channels",
        "sections": [
            ("Logging", [
                "logging setup", "logging enable",
                "logging disable", "logging reset",
            ]),
        ],
    },

    # ── Image 4 ──────────────────────────────────────────────────────────────
    "Automod": {
        "emoji_key": "HX_AUTOMOD",
        "description": "Automatically moderate spam, links, bad words and more",
        "sections": [
            ("Automod", [
                "automod setup", "automod enable",
                "automod disable", "automod reset", "automod whitelist",
            ]),
        ],
    },

    # ── Image 5 ──────────────────────────────────────────────────────────────
    "Greet & Farewell": {
        "emoji_key": "HX_GREET",
        "description": "Welcome new members on join and send farewell messages on leave",
        "sections": [
            ("Greet", [
                "greet setup", "greet test", "greet reset",
            ]),
            ("Farewell", [
                "farewell setup", "farewell test", "farewell reset",
            ]),
        ],
    },

    # ── Image 6 ──────────────────────────────────────────────────────────────
    "Leveling": {
        "emoji_key": "HX_LEVELING",
        "description": "XP-based leveling with rank cards and leaderboards",
        "sections": [
            ("Leveling", [
                "leveling", "leveling enable", "leveling disable", "leveling toggle",
                "leveling range", "leveling cooldown", "leveling announce",
                "leveling reward add", "rank",
            ]),
            ("Leaderboard", [
                "leaderboard lvl",
            ]),
        ],
    },

    # ── Image 7 ──────────────────────────────────────────────────────────────
    "Music": {
        "emoji_key": "HX_MUSIC",
        "description": "Full-featured music player — Spotify, YouTube, SoundCloud and more",
        "sections": [
            ("Music", [
                "play", "search", "spotify", "similar", "nowplaying",
                "queue", "skip", "skipto", "previous", "pause",
                "resume", "stop", "volume", "seek", "loop", "shuffle",
                "move", "remove", "clear", "grab", "join", "rejoin",
                "leave", "forcefix", "247", "autoplay", "fairplay",
                "lyrics", "like", "dislike", "showliked",
                "playliked", "clearliked", "npstyle",
            ]),
        ],
    },

    # ── Image 8 ──────────────────────────────────────────────────────────────
    "LastFm": {
        "emoji_key": "HX_LASTFM",
        "description": "Connect a Last.fm account, check recent listening, and view top album charts",
        "sections": [
            ("Last.fm", [
                "lastfm login", "lastfm logout", "lastfm now",
                "lastfm recent", "lastfm chart", "lastfm profile",
            ]),
        ],
    },

    # ── Image 9 ──────────────────────────────────────────────────────────────
    "Giveaway": {
        "emoji_key": "HX_GIVEAWAYS",
        "description": "Create and manage Discord giveaways",
        "sections": [
            ("Giveaway", [
                "giveaway start", "giveaway edit",
                "giveaway reroll", "giveaway end",
            ]),
        ],
    },

    # ── Image 10 ─────────────────────────────────────────────────────────────
    "Voicemaster": {
        "emoji_key": "HX_VOICEMASTER",
        "description": "Join2Create — members get their own private voice channel",
        "sections": [
            ("Voicemaster", [
                "voicemaster setup", "voicemaster reset", "voicemaster config",
            ]),
        ],
    },

    # ── Image 11 ─────────────────────────────────────────────────────────────
    "Suggestions": {
        "emoji_key": "HX_SUGGESTIONS",
        "description": "Let members submit and vote on ideas",
        "sections": [
            ("Suggestions", [
                "suggestions setup", "suggestions reset",
            ]),
        ],
    },

    # ── Image 12 ─────────────────────────────────────────────────────────────
    "Feedback": {
        "emoji_key": "HX_FEEDBACK",
        "description": "Let members leave reviews via a dedicated channel",
        "sections": [
            ("Feedback", [
                "feedback setup", "feedback reset",
            ]),
        ],
    },

    # ── Image 13 ─────────────────────────────────────────────────────────────
    "Staff": {
        "emoji_key": "HX_STAFF",
        "description": "Customizable staff application forms for members",
        "sections": [
            ("Staff", [
                "staff setup", "staff enable", "staff disable",
                "staff reset", "staff apply",
            ]),
        ],
    },

    # ── Image 14 ─────────────────────────────────────────────────────────────
    "Tickets": {
        "emoji_key": "HX_TICKETS",
        "description": "Full-featured support ticket system with categories, panels and ticket management",
        "sections": [
            ("Ticket", [
                "ticket setup", "ticket reset", "ticket panelsend",
                "ticket claim", "ticket close", "ticket rename",
                "ticket transfer", "ticket adduser", "ticket removeuser",
                "ticket transcript",
            ]),
            ("Category", [
                "category add", "category remove", "category list",
            ]),
            ("Support Role", [
                "supportrole add", "supportrole remove", "supportrole list",
            ]),
        ],
    },

    # ── Image 15 ─────────────────────────────────────────────────────────────
    "Automation": {
        "emoji_key": "HX_AUTOMATION",
        "description": "Auto-respond or react to messages based on keywords",
        "sections": [
            ("Autoresponder", [
                "autoresponder create", "autoresponder remove", "autoresponder list",
            ]),
            ("Autoreact", [
                "autoreact create", "autoreact remove", "autoreact list",
            ]),
        ],
    },

    # ── Image 16 ─────────────────────────────────────────────────────────────
    "Utility": {
        "emoji_key": "HX_UTILITY",
        "description": "Server info, profiles, bot tools and general utilities",
        "sections": [
            ("Server & Member Info", [
                "serverinfo", "userinfo", "roleinfo", "channelinfo",
                "vcinfo", "accountage", "lastseen",
                "membercount", "boostcount", "permissions", "audit",
            ]),
            ("Profiles & Avatars", [
                "avatar", "banner", "guildbanner", "profile",
                "profileedit", "get pfp", "get banner",
            ]),
            ("Bot Info & Support", [
                "help", "support", "report", "invite", "vote",
                "premium", "stats", "users", "about", "uptime", "ping", "src",
            ]),
            ("Server Settings", [
                "customize", "prefix", "prefix set", "prefix remove",
                "prefix self", "rolecreate", "roledelete",
            ]),
            ("General Tools", [
                "embed", "container", "math",
            ]),
            ("IP & Domain", [
                "ip lookup", "ip whois", "ip abuse", "ip asn", "ip ptr",
                "ip subnet", "ip ping", "domain lookup", "domain dns",
                "domain ssl", "domain ip", "domain availability", "domain sub",
            ]),
        ],
    },

    # ── Image 17 ─────────────────────────────────────────────────────────────
    "Autopost": {
        "emoji_key": "HX_AUTOPOST",
        "description": "Automatically post images to channels every 45 seconds",
        "sections": [
            ("Autopost", [
                "autopost setup", "autopost config", "autopost reset",
            ]),
        ],
    },

    # ── Image 18 ─────────────────────────────────────────────────────────────
    "Selfrole": {
        "emoji_key": "HX_SELFROLE",
        "description": "Self-role panel so members can pick their own roles",
        "sections": [
            ("Selfrole", [
                "selfrole setup", "selfrole config", "selfrole reset",
            ]),
        ],
    },

    # ── Image 19 ─────────────────────────────────────────────────────────────
    "Tracking": {
        "emoji_key": "HX_TRACKING",
        "description": "Track invites, messages and voice time across your server",
        "sections": [
            ("Tracking", [
                "invites", "inviter", "invited", "inviteinfo",
                "addinvites", "removeinvites", "clearinvites",
                "resetmyinvites", "invitesleaderboard",
                "messages", "addmessages", "removemessages",
                "clearmessages", "resetmymessages", "vc",
                "addvctime", "reducevctime", "clearvoice", "resetmyvoice",
            ]),
            ("Leaderboard", [
                "leaderboard invites", "leaderboard votes",
                "leaderboard messages", "leaderboard dailymessages",
                "leaderboard voice", "leaderboard dailyvoice",
                "leaderboard weeklyvoice",
            ]),
            ("Reset Time", [
                "setresettime weeklyvoice", "setresettime dailyvoice",
            ]),
        ],
    },

    # ── Image 20 (prev batch) ─────────────────────────────────────────────────
    "Roleplay": {
        "emoji_key": "HX_ROLEPLAY",
        "description": "Anime-style roleplay actions with GIFs",
        "sections": [
            ("Roleplay", [
                "airkiss", "angrystare", "bite", "bleh", "brofist",
                "celebrate", "cheers", "clap", "confused", "cool",
                "cry", "cuddle", "dance", "drool", "evillaugh",
                "facepalm", "handhold", "happy", "headbang", "hug",
                "kiss", "laugh", "lick", "love", "mad", "nervous", "nom",
                "nuzzle", "nyah", "pat", "peek", "pinch", "poke", "pout",
                "punch", "sad", "scared", "shout", "shrug", "shy", "sigh",
                "sip", "slap", "sleep", "slowclap", "smack", "smile",
                "sneeze", "sorry", "stare", "surprised", "sweat",
                "thumbsup", "tickle", "tired", "wave", "wink", "woah",
                "yawn", "yay",
            ]),
        ],
    },

    # ── Image 1 (this batch) — LiveLeaderboard ────────────────────────────────
    "LiveLeaderboard": {
        "emoji_key": "HX_LIVELEADERBOARD",
        "description": "Live updating chat leaderboards for daily, weekly, and monthly",
        "sections": [
            ("Liveleaderboard", [
                "liveleaderboard setup", "liveleaderboard reset",
            ]),
        ],
    },

    # ── Image 2 (this batch) — Misc ───────────────────────────────────────────
    "Misc": {
        "emoji_key": "HX_MISC",
        "description": "AI, search, media, and personal productivity commands",
        "sections": [
            ("AI Tools", [
                "ai ask", "ai qwen", "ai reason", "ai tts", "ai ocr", "recap",
            ]),
            ("Personal & Productivity", [
                "afk", "todo", "timezone",
                "timer start", "timer pause", "timer resume", "timer end",
                "reminder add", "reminder list", "reminder remove",
            ]),
            ("Polls", [
                "poll create", "poll end",
            ]),
            ("Search & Discovery", [
                "github", "imdb", "screenshot", "youtube", "pinterest",
                "define", "sherlock", "get wallpaper", "lens",
                "search web", "search images", "search news",
            ]),
            ("Media", [
                "fix",
            ]),
            ("Misc", [
                "8ball",
            ]),
        ],
    },

    # ── Image 3 (this batch) — Image & Meme Tools ─────────────────────────────
    "Image & Meme Tools": {
        "emoji_key": "HX_IMAGE_MEME",
        "description": "Create memes, apply image effects, remove backgrounds, and work with emoji images",
        "sections": [
            ("Image & Meme Tools", [
                "enlarge", "steal", "rbg", "drake", "poo",
                "didyoumean", "wanted", "sadcat", "alert", "facts",
                "quote", "randomquote", "caption", "rip",
                "distracted", "twobuttons", "changemymind",
                "blur", "canny", "glitch", "invert", "reflection",
            ]),
        ],
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ──────────────────────────────────────────────────────────────────────────────

_UNICODE_FALLBACKS = {
    "HX_SECURITY": "🛡️", "HX_MODERATION": "🔨", "HX_LOGGING": "📜",
    "HX_AUTOMOD": "🤖", "HX_GREET": "👋", "HX_LEVELING": "⭐",
    "HX_MUSIC": "🎵", "HX_LASTFM": "🎧", "HX_GIVEAWAYS": "🎁",
    "HX_VOICEMASTER": "🎙️", "HX_SUGGESTIONS": "💡", "HX_FEEDBACK": "💬",
    "HX_STAFF": "📝", "HX_TICKETS": "🎫", "HX_AUTOMATION": "⚙️",
    "HX_UTILITY": "🛠️", "HX_AUTOPOST": "🖼️", "HX_SELFROLE": "👥",
    "HX_TRACKING": "🔍", "HX_ROLEPLAY": "🎭", "HX_LIVELEADERBOARD": "🏆",
    "HX_MISC": "❓", "HX_IMAGE_MEME": "🖼️",
}


def _cat_emoji(cat_key: str) -> str:
    key = CATEGORIES[cat_key]["emoji_key"]
    emoji = _EMGR.get(key)
    if emoji:
        return emoji
    return _UNICODE_FALLBACKS.get(key, "▫️")


def _safe_partial_emoji(emoji_str: str):
    if not emoji_str:
        return None
    try:
        inner = emoji_str.strip("<>")
        parts = inner.split(":")
        if len(parts) == 3:
            animated = parts[0] == "a"
            name, eid = parts[1], int(parts[2])
            return discord.PartialEmoji(name=name, id=eid, animated=animated)
    except Exception:
        pass
    return emoji_str


def _chunk_commands(cmds: list[str], limit: int = 1024) -> list[str]:
    chunks, cur = [], ""
    for c in cmds:
        piece = f"`{c}`"
        sep   = ", " if cur else ""
        if cur and len(cur) + len(sep) + len(piece) > limit:
            chunks.append(cur)
            cur = piece
        else:
            cur = cur + sep + piece
    if cur:
        chunks.append(cur)
    return chunks


# ──────────────────────────────────────────────────────────────────────────────
#  EMBED BUILDERS
# ──────────────────────────────────────────────────────────────────────────────

def _build_main_embed(bot: commands.Bot) -> discord.Embed:
    # Try to get the uploaded zorwyn emoji; fall back to plain title
    zorwyn_emoji = _EMGR.get("HX_ZORWYN") or ""
    title_str = f"{zorwyn_emoji} Help Panel" if zorwyn_emoji else "Help Panel"

    embed = discord.Embed(
        title       = title_str,
        description = "Select a category from the dropdown menu below to explore my commands.",
        color       = EMBED_COLOR,
    )
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    embed.set_footer(
        text     = f"Use help (command) for details about a specific command.",
        icon_url = bot.user.display_avatar.url,
    )
    return embed


def _build_category_embed(bot: commands.Bot, cat_key: str) -> discord.Embed:
    cat      = CATEGORIES[cat_key]
    emoji    = _cat_emoji(cat_key)
    sections = cat["sections"]

    embed = discord.Embed(
        title       = f"{emoji} {cat_key}",
        description = cat["description"],
        color       = EMBED_COLOR,
    )

    fields = 0
    for header, cmds in sections:
        for i, chunk in enumerate(_chunk_commands(cmds)):
            if fields >= 24:
                break
            embed.add_field(
                name   = f"**{header}**" if i == 0 else f"**{header} (cont.)**",
                value  = chunk,
                inline = False,
            )
            fields += 1

    embed.set_footer(
        text     = f"Use help (command) for details about a specific command.",
        icon_url = bot.user.display_avatar.url,
    )
    return embed


# ──────────────────────────────────────────────────────────────────────────────
#  VIEW
# ──────────────────────────────────────────────────────────────────────────────

class HelpView(discord.ui.LayoutView):
    """Help Panel as ONE container: title+thumbnail, dropdown, footer text + Invite button."""

    def __init__(self, bot: commands.Bot, author: discord.abc.User,
                 prefix: str = DEFAULT_PREFIX, initial_category: str = None):
        super().__init__(timeout=HELP_TIMEOUT)
        self.bot      = bot
        self.author   = author
        self.prefix   = prefix
        self.message: discord.Message | None = None
        self.category = initial_category if initial_category in CATEGORIES else None

        options = []
        for cat_key, cat_data in CATEGORIES.items():
            options.append(
                SelectOption(
                    label       = cat_key,
                    value       = cat_key,
                    description = cat_data["description"][:100],
                    emoji       = _safe_partial_emoji(_cat_emoji(cat_key)),
                )
            )

        self.select = Select(
            placeholder = "Select a category...",
            min_values  = 1,
            max_values  = 1,
            options     = options[:25],
            custom_id   = f"{CID}sel",
        )
        self.select.callback = self._on_select

        zorwyn_emoji = _EMGR.get("HX_ZORWYN") or ""
        title = f"## {zorwyn_emoji} Help Panel" if zorwyn_emoji else "## Help Panel"
        intro = f"{title}\n> Select a category from the dropdown menu below to explore my commands."
        foot  = "Use `help (command)` for details about a specific command."

        container = discord.ui.Container(accent_color=EMBED_COLOR)
        container.add_item(discord.ui.Section(
            discord.ui.TextDisplay(intro),
            accessory=discord.ui.Thumbnail(bot.user.display_avatar.url),
        ))
        container.add_item(discord.ui.Separator())
        container.add_item(discord.ui.ActionRow(self.select))
        container.add_item(discord.ui.Separator())
        if INVITE_URL:
            container.add_item(discord.ui.Section(
                discord.ui.TextDisplay(foot),
                accessory=Button(label="Invite", url=INVITE_URL, style=discord.ButtonStyle.link),
            ))
        else:
            container.add_item(discord.ui.TextDisplay(foot))
        self.add_item(container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await interaction.response.send_message(
                f"This help menu isn't yours.",
                ephemeral=True,
            )
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction):
        value = interaction.data.get("values", [None])[0]
        if value not in CATEGORIES:
            return await interaction.response.defer()
        # Category opens as a NEW ephemeral message, main panel stays untouched.
        await interaction.response.send_message(
            embed     = _build_category_embed(self.bot, value),
            ephemeral = True,
        )

    async def on_error(self, interaction, error, item):
        _logging.getLogger(__name__).error("HelpView error: %s", error, exc_info=True)
        try:
            if interaction.response.is_done():
                await interaction.followup.send("Something went wrong.", ephemeral=True)
            else:
                await interaction.response.send_message("Something went wrong.", ephemeral=True)
        except Exception:
            pass

    async def on_timeout(self):
        try:
            self.select.disabled = True
            if self.message:
                _LIVE.discard(self.message.id)
                await self.message.edit(view=self)
        except Exception:
            pass


# ──────────────────────────────────────────────────────────────────────────────
#  COG
# ──────────────────────────────────────────────────────────────────────────────

def _match_category(query: str) -> str | None:
    norm = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())
    q = norm(query)
    if not q:
        return None
    for cat in CATEGORIES:
        if norm(cat) == q:
            return cat
    for cat in CATEGORIES:
        if q in norm(cat) or norm(cat) in q:
            return cat
    return None


class HelpCog(commands.Cog, name="Help"):

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.log = logging.getLogger(__name__)
        bot.remove_command("help")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        try:
            if interaction.type != discord.InteractionType.component:
                return
            cid = (interaction.data or {}).get("custom_id", "")
            if not str(cid).startswith(CID):
                return
            if interaction.message and interaction.message.id in _LIVE:
                return
            if interaction.response.is_done():
                return
            await interaction.response.send_message(
                "This help menu has closed. Use the help command again to open a new one.",
                ephemeral=True,
            )
        except Exception:
            self.log.debug("stale help handler failed", exc_info=True)

    async def _send_menu(self, ctx: commands.Context, category: str = None):
        if category in CATEGORIES:
            return await ctx.send(embed=_build_category_embed(self.bot, category))

        prefix = getattr(ctx, "clean_prefix", DEFAULT_PREFIX) or DEFAULT_PREFIX
        view   = HelpView(self.bot, ctx.author, prefix)
        msg    = await ctx.send(view=view)
        view.message = msg
        _LIVE.add(msg.id)

        async def _disable():
            await asyncio.sleep(HELP_TIMEOUT)
            try:
                _LIVE.discard(msg.id)
                view.select.disabled = True
                await msg.edit(view=view)
            except Exception:
                pass

        self.bot.loop.create_task(_disable())

    async def _send_command_help(self, ctx: commands.Context, query: str) -> bool:
        cmd = self.bot.get_command(query)
        if cmd is None:
            return False

        prefix = getattr(ctx, "clean_prefix", DEFAULT_PREFIX) or DEFAULT_PREFIX
        lines  = [f"`{prefix}{cmd.qualified_name} {cmd.signature}`".replace(" `", "`")]

        if cmd.aliases:
            lines.append("> **Aliases:** " + ", ".join(f"`{a}`" for a in cmd.aliases))

        desc = cmd.brief or cmd.help
        if desc:
            lines.append(f"> {desc}")

        if isinstance(cmd, commands.Group) and cmd.commands:
            subs = ", ".join(f"`{s.name}`" for s in sorted(cmd.commands, key=lambda s: s.name))
            lines.append(f"> **Subcommands:** {subs}")

        embed = discord.Embed(description="\n".join(lines), color=EMBED_COLOR)
        embed.set_footer(
            text     = "Use help (command) for details about a specific command.",
            icon_url = self.bot.user.display_avatar.url,
        )
        await ctx.send(embed=embed)
        return True

    @commands.command(name="help", aliases=["h", "menu"])
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def help_command(self, ctx: commands.Context, *, query: str = None):
        """Shows the help menu."""
        try:
            if query:
                cat = _match_category(query)
                if cat:
                    return await self._send_menu(ctx, cat)
                if await self._send_command_help(ctx, query):
                    return
                embed = discord.Embed(
                    description = f"❌ No command or category found for `{query}`.",
                    color       = 0xED4245,
                )
                return await ctx.send(embed=embed, delete_after=8)

            await self._send_menu(ctx)
        except Exception as error:
            self.log.error("Help command error: %s", error, exc_info=True)
            try:
                await ctx.send("An error occurred while loading the help menu.")
            except Exception:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpCog(bot))
