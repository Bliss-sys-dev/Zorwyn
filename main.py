import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
_os.chdir(_os.path.dirname(_os.path.abspath(__file__)))

import logging as _logging
import asyncio
import json
import logging
import os
import platform
import sys
import time
from pathlib import Path

# Load .env early so DATABASE_URL (and other config) is available for restore.
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv()
except Exception:
    pass

# Restore persisted db/data files from Postgres (Supabase) before anything reads them.
try:
    import asyncio as _asyncio
    from utils import pg_persist as _pg_persist
    _asyncio.run(_pg_persist.restore())
except Exception as _pg_err:
    logging.getLogger("zorwyn").warning("pg_persist restore skipped: %s", _pg_err)

# Allow pointing the local `db/` (and `data/`) folders at a persistent volume via env vars.
# This keeps settings across deploys on hosts with ephemeral filesystems (e.g. Render).
for _folder, _env in (("db", "DB_DIR"), ("data", "DATA_DIR")):
    _target = os.getenv(_env, "").strip()
    if _target and _target != _folder:
        _target_path = Path(_target)
        try:
            _target_path.mkdir(parents=True, exist_ok=True)
            _link = Path(_folder)
            if _link.is_symlink():
                if _link.resolve() != _target_path.resolve():
                    _link.unlink()
                    _link.symlink_to(_target_path)
            elif _link.exists():
                # Move the existing local folder out of the way so the volume is used.
                _backup = Path(f"{_folder}.local_backup")
                if _backup.exists():
                    import shutil as _shutil
                    _shutil.rmtree(_backup)
                _link.rename(_backup)
                _link.symlink_to(_target_path)
            else:
                _link.symlink_to(_target_path)
        except OSError as _err:
            logging.getLogger("zorwyn").warning(
                "Could not link %s -> %s (%s); using local folder", _folder, _target, _err
            )

import discord
from discord.ext import commands, tasks

from utils import log_setup, db_tuning, loop_guard
log_setup.setup()
db_tuning.apply()
loop_guard.apply()
log = logging.getLogger("zorwyn")

from utils.config import (
    BOT_NAME, DEFAULT_PREFIX, INVITE_URL, OWNER_IDS,
    STATUS_PAGE, STREAM_URL, SUPPORT_SERVER, WEBSITE, BOT_STATUS_TYPE,
)

COGS = [
    # ── Core ──────────────────────────────────────────────────────────────────
    "cogs.prefix",
    "cogs.globalcontrol",
    "cogs.ping",
    "cogs.stats",

    # ── Moderation ────────────────────────────────────────────────────────────
    "cogs.moderation",
    "cogs.purge",
    "cogs.role",
    "cogs.channelinfo",
    "cogs.list_cmds",
    "cogs.roleinfo",
    "cogs.warnings",
    "cogs.bans",

    # ── Info ──────────────────────────────────────────────────────────────────
    "cogs.general",
    "cogs.serverinfo",
    "cogs.userinfo",

    # ── Security ──────────────────────────────────────────────────────────────
    "cogs.antinuke_core",
    "cogs.antinuke_modules",
    "cogs.honeypot",

    # ── AutoMod ───────────────────────────────────────────────────────────────
    "cogs.automod",
    "cogs.safety_tools",

    # ── Greet & Farewell ──────────────────────────────────────────────────────
    "cogs.welcome",
    "cogs.goodbye",
    "cogs.joindm",
    "cogs.guild_join",

    # ── Leveling ──────────────────────────────────────────────────────────────
    "cogs.leveling",
    "cogs.activity",

    # ── Music ─────────────────────────────────────────────────────────────────
    "cogs.music",
    "cogs.musicpanel",
    "cogs.music_activity",
    "cogs.musicfx",

    # ── Voice ─────────────────────────────────────────────────────────────────
    "cogs.voicemod",
    "cogs.j2c",

    # ── Tickets ───────────────────────────────────────────────────────────────
    "cogs.ticket",
    "cogs.gx_ticketcmds",

    # ── Automation ────────────────────────────────────────────────────────────
    "cogs.autoresponder",
    "cogs.autoreact",
    "cogs.autorole",
    "cogs.reactionrole",

    # ── Logging ───────────────────────────────────────────────────────────────
    "cogs.logging",
    "cogs.webhook_logger",

    # ── Community ─────────────────────────────────────────────────────────────
    "cogs.suggestions",
    "cogs.polls",
    "cogs.giveaway",
    "cogs.feedback",
    "cogs.staffapps",

    # ── Tracking ──────────────────────────────────────────────────────────────
    "cogs.tracker",
    "cogs.invitetracker",

    # ── Selfrole ──────────────────────────────────────────────────────────────
    "cogs.bulkrole",

    # ── Utility ───────────────────────────────────────────────────────────────
    "cogs.extras",
    "cogs.embeds",
    "cogs.containerbuilder",
    "cogs.timer",
    "cogs.statspanel",
    "cogs.updates",
    "cogs.tags",
    "cogs.quality",

    # ── Settings ──────────────────────────────────────────────────────────────
    "cogs.botsettings",
    "cogs.serversetup",

    # ── Misc / Features ───────────────────────────────────────────────────────
    "cogs.lastfm",
    "cogs.autopost",
    "cogs.roleplay",
    "cogs.liveleaderboard",
    "cogs.imagefun",
    "cogs.ai",

    # ── NoPrefix / Dev ────────────────────────────────────────────────────────
    "cogs.mention_reply",

    # ── Help (loads last so all command groups are registered) ────────────────
    "cogs.help",
]


def _guild_prefix(message: discord.Message) -> str:
    if not message.guild:
        return DEFAULT_PREFIX
    try:
        from cogs.prefix import get_prefix
        return get_prefix(message.guild.id)
    except Exception:
        return DEFAULT_PREFIX


def _get_prefix(bot, message: discord.Message):
    # The server's prefix always works; "Z"/"z" are global aliases so the bot also
    # answers to Zhelp, Zplay, etc. regardless of a custom prefix.
    prefixes = []
    for p in (_guild_prefix(message), "Z", "z"):
        if p and p not in prefixes:
            prefixes.append(p)
    return commands.when_mentioned_or(*prefixes)(bot, message)


def _display_prefix(ctx) -> str:
    p = (ctx.prefix or "").strip()
    return _guild_prefix(ctx.message) if (not p or p.startswith("<@")) else ctx.prefix


class ZorwynBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix=_get_prefix,
            intents=discord.Intents.all(),
            help_command=None,
            case_insensitive=True,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=False, roles=False, replied_user=False,
            ),
        )
        self.start_time = time.time()
        self.BOT_NAME = BOT_NAME
        self.DEFAULT_PREFIX = DEFAULT_PREFIX
        self.WEBSITE = WEBSITE
        self.SUPPORT_SERVER = SUPPORT_SERVER
        self.STATUS_PAGE = STATUS_PAGE
        self.INVITE_URL = INVITE_URL
        self.OWNER_IDS = OWNER_IDS
        self.status_list = [
            f"{BOT_NAME} • Your Server's Sidekick",
            f"{DEFAULT_PREFIX}help • Explore all commands",
            "Keeping your server safe 24/7",
            "Music • Moderation • Fun • AI",
            "Level up your community",
            "Made with love for your server",
        ]
        self.status_index = 0
        self._ready_once  = False
        self._emoji_sync_started = False
        self._persist_task = None

    async def setup_hook(self):
        for d in ("data", "db"):
            Path(d).mkdir(exist_ok=True)

        _commit = (os.getenv("RENDER_GIT_COMMIT") or "").strip()[:7] or "local"
        _branch = (os.getenv("RENDER_GIT_BRANCH") or "").strip() or "local"
        log.info("Zorwyn build %s on %s (python %s, discord.py %s)",
                 _commit, _branch, platform.python_version(), discord.__version__)

        self.tree.on_error = self.on_app_command_error

        failed = []
        for cog in COGS:
            try:
                await self.load_extension(cog)
            except Exception as e:
                failed.append((cog, e))
                log.warning("Failed to load %s: %s", cog, e)

        log.info(
            "Loaded %d/%d cogs%s",
            len(COGS) - len(failed),
            len(COGS),
            f" ({len(failed)} failed)" if failed else "",
        )

        # Register the application commands with Discord. Without this the tree is
        # built locally but never published, so no slash commands appear in clients.
        try:
            synced = await self.tree.sync()
            log.info("Synced %d slash commands globally", len(synced))
        except Exception as e:
            log.warning("Global slash command sync failed: %s", e)

    async def on_guild_join(self, guild: discord.Guild):
        # Make slash commands available in the new server right away.
        try:
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Synced slash commands to new guild %s", guild.id)
        except Exception as e:
            log.debug("Slash sync failed for new guild %s: %s", guild.id, e)
        # Apply configured display-name (nameplate) style to the new server.
        try:
            from utils import nameplate as _nameplate
            await _nameplate.apply_nameplate(self, guild)
        except Exception as e:
            log.debug("Nameplate apply failed for new guild %s: %s", guild.id, e)

    async def on_ready(self):
        if self._ready_once:
            return
        self._ready_once = True

        # Periodically persist db/data to Postgres (Supabase) so settings survive redeploys.
        try:
            from utils import pg_persist as _pg_persist
            if _pg_persist.enabled() and self._persist_task is None:
                self._persist_task = asyncio.ensure_future(_pg_persist.autosave_loop())
        except Exception as _e:
            log.debug("pg_persist autosave not started: %s", _e)
        log.info("Zorwyn ready — %s (%d guilds)", self.user, len(self.guilds))

        # Publish slash commands to every guild so they show up immediately instead of
        # waiting for global propagation (which can take up to an hour). Sync in small
        # batches to stay within Discord's application-command rate limits.
        synced_guilds = 0
        for i, guild in enumerate(self.guilds):
            try:
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                synced_guilds += 1
            except Exception as e:
                log.debug("Slash sync failed for guild %s: %s", guild.id, e)
            if (i + 1) % 10 == 0:
                await asyncio.sleep(1)
        if self.guilds:
            log.info("Refreshed slash commands in %d/%d guilds", synced_guilds, len(self.guilds))

        if not self._emoji_sync_started:
            self._emoji_sync_started = True
            asyncio.create_task(_auto_upload_emojis())
        # Apply the configured nameplate style to every guild (background, rate-limit aware).
        try:
            from utils import nameplate as _nameplate
            asyncio.create_task(_nameplate.apply_all(self))
        except Exception as _e:
            log.debug("Nameplate apply_all not started: %s", _e)
        if not self.rotate_status.is_running():
            self.rotate_status.start()

    async def close(self):
        try:
            from utils import pg_persist as _pg_persist
            await _pg_persist.save()
        except Exception as _e:
            log.debug("pg_persist final save failed: %s", _e)
        if self._persist_task is not None and not self._persist_task.done():
            self._persist_task.cancel()
        if self.rotate_status.is_running():
            self.rotate_status.cancel()
        # discord.py never calls cog_unload() on shutdown, so aiohttp sessions
        # owned by cogs are garbage-collected unclosed ("Unclosed client
        # session"). Close them explicitly, then let the gateway shut down.
        if not getattr(self, "_cogs_unloaded", False):
            self._cogs_unloaded = True
            for name, cog in list(self.cogs.items()):
                hook = getattr(cog, "cog_unload", None)
                if hook is None:
                    continue
                try:
                    result = hook()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception as _e:
                    log.debug("cog_unload failed for %s: %s", name, _e)
        await super().close()

    def _status_texts(self) -> list[str]:
        users = sum(g.member_count or 0 for g in self.guilds)
        return [
            *self.status_list,
            f"{len(self.guilds):,} servers",
            f"{users:,} users",
        ]

    @tasks.loop(seconds=30)
    async def rotate_status(self):
        try:
            texts = self._status_texts()
            name  = texts[self.status_index % len(texts)]
            activity = (
                discord.Streaming(name=name, url=STREAM_URL)
                if BOT_STATUS_TYPE == "streaming"
                else discord.Activity(type=discord.ActivityType.listening, name=name)
            )
            await self.change_presence(status=discord.Status.dnd, activity=activity)
            self.status_index = (self.status_index + 1) % len(texts)
        except Exception as e:
            print(f"Status error: {e}")

    @rotate_status.before_loop
    async def before_rotate_status(self):
        await self.wait_until_ready()

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        ctx = await self.get_context(message)

        if message.guild:
            from cogs.prefix import is_ignored
            if is_ignored(message.guild.id, message.channel.id):
                if ctx.command and ctx.command.qualified_name.split()[0] in ("ignore", "unignore", "ignorelist"):
                    await self.invoke(ctx)
                return

        if ctx.prefix and not ctx.command:
            try:
                from utils.category_help import get_category, CategoryHelpView
                raw   = message.content[len(ctx.prefix):].strip()
                query = raw.lower().split()[0] if raw else ""
                if query:
                    cat_key, cat_data = get_category(query)
                    if cat_key and cat_data:
                        view = CategoryHelpView(
                            ctx=ctx,
                            category_key=cat_key,
                            category_data=cat_data,
                            bot_name=self.BOT_NAME,
                            prefix=_display_prefix(ctx),
                        )
                        return await message.channel.send(view=view)
            except Exception:
                log.exception("category help failed")

        await self.process_commands(message)

    async def on_app_command_error(self, interaction: discord.Interaction, error):
        from discord import app_commands
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            text = "You don't have permission to use this command."
        elif isinstance(error, app_commands.BotMissingPermissions):
            text = "I'm missing the permissions I need for that."
        elif isinstance(error, app_commands.CommandOnCooldown):
            text = f"Slow down! Try again in `{error.retry_after:.1f}s`."
        elif isinstance(error, app_commands.NoPrivateMessage):
            text = "This command only works in a server."
        elif isinstance(error, app_commands.CheckFailure):
            text = "You can't use this command here."
        else:
            cmd  = getattr(interaction.command, "qualified_name", "?")
            log.error("Slash command %s failed: %r", cmd, original, exc_info=original)
            text = f"Something went wrong running `/{cmd}`. The error was logged."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            pass

    async def on_error(self, event_method, *args, **kwargs):
        log.exception("Unhandled error in event %s", event_method)

    async def on_command_error(self, ctx, error):
        from utils.ui import denied_container
        from utils.cmd_help import cmd_usage_view

        if isinstance(error, commands.CommandNotFound):
            return

        from utils.errors import HandledCheckFailure
        if isinstance(error, (HandledCheckFailure, commands.DisabledCommand)):
            return

        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)) \
                and not isinstance(error, (commands.MemberNotFound, commands.RoleNotFound)):
            view = cmd_usage_view(_display_prefix(ctx), ctx.command.name)
            if view:
                return await ctx.send(view=view)
            if isinstance(error, commands.MissingRequiredArgument):
                return await ctx.send(**denied_container(f"Missing argument: `{error.param.name}`"))
            return await ctx.send(**denied_container(f"Invalid argument: `{error}`"))

        messages = (
            (commands.NotOwner,              "This command is only for the bot owner."),
            (commands.NoPrivateMessage,      "This command only works in a server, not in DMs."),
            (commands.PrivateMessageOnly,    "This command only works in DMs."),
            (commands.NSFWChannelRequired,   "This command can only be used in an NSFW channel."),
            (commands.MissingPermissions,    "You don't have permission to use this command!"),
            (commands.BotMissingPermissions, "I don't have the required permissions!"),
            (commands.MissingRole,           "You don't have the role required for this command."),
            (commands.MissingAnyRole,        "You don't have any of the roles required for this command."),
            (commands.BotMissingRole,        "I don't have the role required for this command."),
            (commands.BotMissingAnyRole,     "I don't have any of the roles required for this command."),
            (commands.MemberNotFound,        "Member not found! Please mention a valid member."),
            (commands.RoleNotFound,          "Role not found! Please mention a valid role."),
            (commands.MaxConcurrencyReached, "Too many people are using this command right now. Try again in a moment."),
            (commands.CheckFailure,          "You can't use this command here."),
        )
        for exc_type, text in messages:
            if isinstance(error, exc_type):
                return await ctx.send(**denied_container(text))

        if isinstance(error, commands.CommandOnCooldown):
            return await ctx.send(**denied_container(
                f"Command on cooldown! Try again in `{error.retry_after:.1f}s`"
            ))

        if isinstance(error, commands.UserInputError):
            return await ctx.send(**denied_container(f"Invalid input: `{str(error)[:150]}`"))

        original = getattr(error, "original", error)
        if isinstance(original, discord.Forbidden):
            return await ctx.send(**denied_container(
                "Discord refused that action. Check that my role is **above** the target's role "
                "and that I have the permission I need in this channel."))
        if isinstance(original, discord.NotFound):
            return await ctx.send(**denied_container("That target no longer exists (deleted or already removed)."))
        if isinstance(original, discord.HTTPException) and original.status == 429:
            return await ctx.send(**denied_container("Discord is rate-limiting me right now, try again in a few seconds."))

        import traceback
        logging.getLogger("zorwyn.commands").error(
            "Command %s failed: %s\n%s",
            getattr(ctx.command, "qualified_name", "?"), original,
            "".join(traceback.format_exception(type(original), original, original.__traceback__)),
        )
        try:
            await ctx.send(**denied_container(
                f"Something went wrong while running `{getattr(ctx.command, 'qualified_name', 'command')}`: "
                f"`{type(original).__name__}`. The error was logged."
            ))
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)


async def _auto_upload_emojis():
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from scripts.upload_application_emojis import run as upload_run
        from vision.emojis import E as emoji_map
        result = await upload_run()
        if result.get("verified"):
            emoji_map.reload()
            if result.get("ok"):
                print("Zorwyn application emoji registry is synchronized.")
            else:
                print("Zorwyn emoji sync partially completed; verified IDs are active.")
        else:
            emoji_map.reload(use_uploaded=False)
            print("Zorwyn emoji IDs could not be verified; safe fallbacks are active.")
    except (Exception, SystemExit) as exc:
        print(f"Zorwyn emoji sync unavailable ({exc}); using safe fallbacks.")


async def _start():
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        print("DISCORD_TOKEN is missing in .env")
        return

    import signal
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.ensure_future(bot.close()))
        except (NotImplementedError, RuntimeError):
            pass

    async with bot:
        await bot.start(token)


bot = ZorwynBot()

if __name__ == "__main__":
    try:
        asyncio.run(_start())
    except KeyboardInterrupt:
        print("Bot stopped.")
