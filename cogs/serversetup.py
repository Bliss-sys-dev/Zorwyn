"""
One-command server setup:  `setup`  (aliases: autosetup, quicksetup)

Creates a private "SERVER LOGS" category with one channel per log type, connects every log type of the
Logging cog to its channel, turns Antinuke on (balanced preset) with its own log channel, and turns
AutoMod on (all 10 native rules) with its own alert channel.

Safe to run again: channels are matched by name inside the category, so nothing is duplicated.
Only the server owner, extra owners (antinuke) and bot developers can run it.
"""
from __future__ import annotations

import asyncio

import aiosqlite
import discord
from utils.modcard import panel as _clone_panel
from discord import ui
from discord.ext import commands

from utils.config import BOT_NAME, OWNER_IDS

ACCENT = discord.Colour(0x000000)
PAUSE = 0.5  # keeps us under Discord's channel-creation rate limit

# channel name -> (description, [log types it receives])
LOG_CHANNELS: dict[str, tuple[str, list[str]]] = {
    "server-logs": ("Everything else + fallback for any log type without its own channel", []),
    "member-logs": ("Nickname, role and profile changes of members", ["member_update"]),
    "join-leave": ("Members joining and leaving", ["member_join", "member_leave"]),
    "voice-logs": ("Voice channel joins, leaves and moves", ["voice"]),
    "channel-logs": ("Channels created, deleted or edited", ["channel_create", "channel_delete", "channel_update"]),
    "message-logs": ("Deleted and edited messages", ["message_delete", "message_edit", "bulk_delete"]),
    "mod-logs": ("Bans, kicks, mutes, warns and other moderator actions", ["member_ban", "member_unban", "mod"]),
    "invite-logs": ("Who invited whom", ["invite"]),
    "command-logs": ("Every command used in this server", ["command"]),
    "role-logs": ("Roles created, deleted or edited", ["role_create", "role_delete", "role_update"]),
    "antinuke-logs": ("Antinuke alerts and punishments", []),
    "automod-logs": ("AutoMod blocked messages", []),
}


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(_clone_panel(text))
    return v


class _Confirm(ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.author_id = author_id
        self.value: bool | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("This isn't your setup.", ephemeral=True)
            return False
        return True

    @ui.button(label="Start setup", style=discord.ButtonStyle.success, emoji="✅")
    async def yes(self, interaction: discord.Interaction, button: ui.Button):
        self.value = True
        await interaction.response.defer()
        self.stop()

    @ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def no(self, interaction: discord.Interaction, button: ui.Button):
        self.value = False
        await interaction.response.defer()
        self.stop()


class ServerSetup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._running: set[int] = set()

    async def _authorized(self, ctx) -> bool:
        if ctx.author.id in OWNER_IDS or ctx.author.id == ctx.guild.owner_id:
            return True
        core = self.bot.get_cog("AntiNukeCore")
        if core and core.db is not None:
            try:
                from cogs.antinuke_core import is_authorized
                return await is_authorized(core.db, ctx.guild, ctx.author.id)
            except Exception:
                return False
        return False

    # ---- steps ----

    async def _make_channels(self, guild: discord.Guild, reason: str) -> dict[str, discord.TextChannel]:
        me = guild.me
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True,
                attach_files=True, read_message_history=True, manage_channels=True,
            ),
        }
        cat_name = f"{BOT_NAME.upper()} SERVER LOGS"
        category = discord.utils.find(lambda c: c.name.lower() == cat_name.lower(), guild.categories)
        if category is None:
            category = await guild.create_category(cat_name, overwrites=overwrites, reason=reason)
            await asyncio.sleep(PAUSE)

        out: dict[str, discord.TextChannel] = {}
        for name, (topic, _) in LOG_CHANNELS.items():
            ch = discord.utils.get(category.text_channels, name=name)
            if ch is None:
                ch = await guild.create_text_channel(
                    name, category=category, topic=topic, overwrites=overwrites, reason=reason)
                await asyncio.sleep(PAUSE)
            out[name] = ch
        return out

    async def _connect_logging(self, guild: discord.Guild, chans: dict[str, discord.TextChannel]):
        from cogs.logging import DB_PATH, LOG_TYPES, init_db
        await init_db()
        rows = []
        for name, (_, types) in LOG_CHANNELS.items():
            for t in types:
                if t in LOG_TYPES:
                    rows.append((guild.id, t, chans[name].id, 1))
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT OR REPLACE INTO log_default (guild_id, channel_id) VALUES (?,?)",
                (guild.id, chans["server-logs"].id))
            await db.executemany(
                "INSERT OR REPLACE INTO log_config (guild_id, log_type, channel_id, enabled) VALUES (?,?,?,?)", rows)
            await db.commit()

    async def _enable_antinuke(self, guild: discord.Guild, chans) -> str:
        core = self.bot.get_cog("AntiNukeCore")
        if core is None or core.db is None:
            return "Antinuke module is not loaded."
        if not guild.me.guild_permissions.administrator:
            return "I need the **Administrator** permission for Antinuke."
        from cogs.antinuke_core import FILTER_META, build_preset, set_limit, set_punishments
        built = build_preset("balanced")
        if not built:
            return "Could not build the Antinuke preset."
        filters, punish, limits = built
        cols = list(FILTER_META)
        db = core.db
        await db.execute(
            f"INSERT OR REPLACE INTO antinuke_filters (guild_id, {', '.join(cols)}) "
            f"VALUES ({', '.join(['?'] * (len(cols) + 1))})",
            [guild.id] + [filters[k] for k in cols])
        await db.execute("INSERT OR REPLACE INTO antinuke (guild_id, status) VALUES (?, ?)", (guild.id, True))
        await db.execute(
            "INSERT OR REPLACE INTO antinuke_logs (guild_id, channel_id) VALUES (?, ?)",
            (guild.id, chans["antinuke-logs"].id))
        await db.commit()
        await set_punishments(db, guild.id, punish)
        for k, (cnt, win) in limits.items():
            await set_limit(db, guild.id, k, cnt, win)
        return ""

    async def _enable_automod(self, guild: discord.Guild, chans) -> str:
        am = self.bot.get_cog("AutoMod")
        if am is None:
            return "AutoMod module is not loaded."
        if not guild.me.guild_permissions.manage_guild:
            return "I need the **Manage Server** permission for AutoMod."
        await am.store.seed_defaults(guild.id)
        await am.store.set_enabled(guild.id, True)
        await am.store.set_log_channel(guild.id, chans["automod-logs"].id)
        results = await am.sync_guild(guild, reason=f"{BOT_NAME} auto setup")
        try:
            problems = am._failures(results)
        except Exception:
            problems = []
        return ("Some AutoMod rules could not be created:\n" + "\n".join(problems)) if problems else ""

    # ---- command ----

    @commands.command(name="setup", aliases=["autosetup", "quicksetup"])
    @commands.guild_only()
    @commands.cooldown(1, 30, commands.BucketType.guild)
    async def setup_cmd(self, ctx: commands.Context):
        """Create all log channels and turn on Antinuke + AutoMod in one go."""
        if not await self._authorized(ctx):
            return await ctx.send(view=_view("🔒 Only the **Server Owner** or **Extra Owners** can run the setup."))
        guild = ctx.guild
        me = guild.me
        if not me.guild_permissions.administrator:
            return await ctx.send(view=_view(
                "❌ I need the **Administrator** permission to run the setup. Give it to my role, then try again."))
        if guild.id in self._running:
            return await ctx.send(view=_view("⏳ Setup is already running in this server."))

        listing = "\n".join(f"`#{n}`" for n in LOG_CHANNELS)
        confirm = _Confirm(ctx.author.id)
        prompt = await ctx.send(
            content=(
                f"### ⚙️ {BOT_NAME} Quick Setup\nThis will:\n"
                f"• Create a private category **{BOT_NAME.upper()} SERVER LOGS** with {len(LOG_CHANNELS)} channels\n"
                f"• Connect every log type to its channel\n"
                f"• Turn **Antinuke** on (balanced preset)\n"
                f"• Turn **AutoMod** on (all 10 rules)\n\n{listing}\n\n"
                f"Existing channels with the same names are reused. Nothing is deleted."),
            view=confirm)
        await confirm.wait()
        if not confirm.value:
            return await prompt.edit(content="❎ Setup cancelled." if confirm.value is False else "⌛ Setup timed out.",
                                     view=None)
        await prompt.edit(view=None)

        self._running.add(guild.id)
        steps: list[str] = []
        warnings: list[str] = []
        status = await ctx.send(view=_view("⚙️ **Setting up…** creating channels"))

        async def show(extra: str = ""):
            try:
                await status.edit(view=_view("⚙️ **Setting up…**\n" + "\n".join(steps) + (f"\n{extra}" if extra else "")))
            except discord.HTTPException:
                pass

        try:
            try:
                chans = await self._make_channels(guild, f"{BOT_NAME} setup by {ctx.author}")
            except discord.Forbidden:
                return await status.edit(view=_view("❌ I don't have permission to create channels here."))
            steps.append(f"✅ Created/located {len(chans)} log channels")
            await show()

            await self._connect_logging(guild, chans)
            steps.append("✅ Connected all log types to their channels")
            await show()

            for label, fn in (("Antinuke", self._enable_antinuke), ("AutoMod", self._enable_automod)):
                try:
                    err = await fn(guild, chans)
                except Exception as exc:  # one failing module must not stop the rest
                    err = f"{type(exc).__name__}: {exc}"
                if err:
                    warnings.append(f"**{label}:** {err}")
                    steps.append(f"⚠️ {label} needs attention")
                else:
                    steps.append(f"✅ {label} enabled")
                await show()
        finally:
            self._running.discard(guild.id)

        mapping = "\n".join(f"{c.mention}  -  {LOG_CHANNELS[n][0]}" for n, c in chans.items())
        text = (
            f"### ✅ Setup complete\n{mapping}\n\n" + "\n".join(steps)
            + (("\n\n" + "\n".join(warnings)) if warnings else "")
            + f"\n\n-# Tip: move my role to the **top** of the role list so Antinuke and AutoMod can act on everyone. "
              f"Run `{ctx.clean_prefix}antinuke` / `{ctx.clean_prefix}automod` to fine-tune."
        )
        await status.edit(view=_view(text))


async def setup(bot):
    await bot.add_cog(ServerSetup(bot))
