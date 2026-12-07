"""
Join-to-Create (J2C)  (cogs/j2c.py)  - replaces the old j2c.py, same database, nothing is lost.

Joining the hub voice channel creates a private voice channel for the member, and it is deleted
when empty. NEW: a button control panel is posted inside every new channel (and can be posted
anywhere with `j2c panel`), plus a naming template.

Admin  (Manage Server):
  j2c setup [#voice]      j2c config      j2c reset
  j2c panel               j2c template <text>     (variables: {user} {count})
  j2c buttons             choose which buttons the panel shows
In your own channel (commands or panel buttons):
  j2c name <name>   j2c limit <0-99>   j2c lock   j2c unlock   j2c hide   j2c unhide
  j2c claim         j2c transfer @user   j2c kick @user   j2c ban @user
  j2c mute @user    j2c unmute @user     j2c deafen @user  j2c undeafen @user
  j2c permit @user
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

from utils.custom_emoji import emojify

DB_DIR = Path("db")
DB_PATH = DB_DIR / "j2c.db"
ACCENT = discord.Colour(0x000000)
DEFAULT_TEMPLATE = "{user}'s VC"

_BS = discord.ButtonStyle
# key -> (label, style). Order = order on the panel (5 per row). Empty config = all buttons.
BUTTONS = {
    "lock": ("Lock", _BS.secondary), "unlock": ("Unlock", _BS.secondary),
    "hide": ("Hide", _BS.secondary), "unhide": ("Unhide", _BS.secondary),
    "claim": ("Claim", _BS.primary),
    "rename": ("Rename", _BS.secondary), "limit": ("Limit", _BS.secondary),
    "kick": ("Kick", _BS.danger), "ban": ("Ban", _BS.danger),
    "transfer": ("Transfer", _BS.secondary),
    "mute": ("Mute", _BS.secondary), "unmute": ("Unmute", _BS.secondary),
    "deafen": ("Deafen", _BS.secondary), "undeafen": ("Undeafen", _BS.secondary),
    "permit": ("Permit", _BS.success),
}
VOICE_ACTIONS = {  # key -> (member.edit kwargs, done text)
    "mute": ({"mute": True}, "muted"), "unmute": ({"mute": False}, "unmuted"),
    "deafen": ({"deafen": True}, "deafened"), "undeafen": ({"deafen": False}, "undeafened"),
}


def _parse_buttons(raw: Optional[str]) -> Optional[list]:
    """Stored 'lock,unlock,...' -> list of valid keys in panel order; None means 'show all'."""
    chosen = {k for k in (raw or "").split(",") if k in BUTTONS}
    return [k for k in BUTTONS if k in chosen] or None


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(emojify(text)), accent_color=ACCENT))
    return v


async def _init():
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS hubs (guild_id INTEGER PRIMARY KEY, hub_id INTEGER, category_id INTEGER)")
        await db.execute("CREATE TABLE IF NOT EXISTS temps (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, owner_id INTEGER)")
        try:
            await db.execute("ALTER TABLE hubs ADD COLUMN template TEXT DEFAULT ''")
        except aiosqlite.OperationalError:
            pass  # column already there
        try:
            await db.execute("ALTER TABLE hubs ADD COLUMN buttons TEXT DEFAULT ''")
        except aiosqlite.OperationalError:
            pass  # column already there
        await db.commit()


# ---------------------------------------------------------------- modals / selects
class _NameModal(ui.Modal, title="Rename your channel"):
    name_input = ui.TextInput(label="New name", max_length=100, placeholder="e.g. Chill Zone")

    def __init__(self, cog: "J2C"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        ch = await self.cog.panel_channel(interaction)
        if ch:
            await ch.edit(name=str(self.name_input.value)[:100])
            await interaction.response.send_message("\u2705 Channel renamed.", ephemeral=True)


class _LimitModal(ui.Modal, title="Set user limit"):
    limit_input = ui.TextInput(label="Limit (0 = no limit, max 99)", max_length=2, placeholder="0")

    def __init__(self, cog: "J2C"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        ch = await self.cog.panel_channel(interaction)
        if not ch:
            return
        raw = str(self.limit_input.value).strip()
        if not raw.isdigit():
            return await interaction.response.send_message("\u274c Enter a number from 0 to 99.", ephemeral=True)
        n = max(0, min(99, int(raw)))
        await ch.edit(user_limit=n)
        await interaction.response.send_message(f"\u2705 Limit set to **{n or 'none'}**.", ephemeral=True)


class _PickUser(ui.View):
    """Ephemeral user picker for kick / ban / transfer."""

    def __init__(self, cog: "J2C", action: str):
        super().__init__(timeout=60)
        self.cog = cog
        self.action = action
        sel = ui.UserSelect(placeholder=f"Choose a member to {action}", min_values=1, max_values=1)
        sel.callback = self.picked
        self.sel = sel
        self.add_item(sel)

    async def picked(self, interaction: discord.Interaction):
        ch = await self.cog.panel_channel(interaction)
        if not ch:
            return
        target = self.sel.values[0]
        if target.id == interaction.user.id:
            return await interaction.response.edit_message(content="\u274c Pick someone else.", view=None)
        member = interaction.guild.get_member(target.id)
        if member is None:
            return await interaction.response.edit_message(content="\u274c Member not found.", view=None)
        try:
            if self.action == "kick":
                if member.voice and member.voice.channel == ch:
                    await member.move_to(None, reason="J2C kick")
                msg = f"\u2705 Removed {member.mention} from the channel."
            elif self.action == "ban":
                await ch.set_permissions(member, connect=False, view_channel=False)
                if member.voice and member.voice.channel == ch:
                    await member.move_to(None, reason="J2C ban")
                msg = f"\u2705 {member.mention} can no longer join this channel."
            elif self.action in VOICE_ACTIONS:
                if not (member.voice and member.voice.channel == ch):
                    return await interaction.response.edit_message(
                        content="\u274c That member isn't in your channel.", view=None)
                kwargs, done = VOICE_ACTIONS[self.action]
                await member.edit(reason=f"J2C {self.action}", **kwargs)
                msg = f"\u2705 {member.mention} was {done}."
            elif self.action == "permit":
                await ch.set_permissions(member, connect=True, view_channel=True)
                msg = f"\u2705 {member.mention} can join this channel."
            else:  # transfer
                if member.bot or not (member.voice and member.voice.channel == ch):
                    return await interaction.response.edit_message(
                        content="\u274c The new owner must be a member inside this channel.", view=None)
                await self.cog.set_owner(ch, member)
                msg = f"\u2705 {member.mention} is now the owner."
        except discord.HTTPException:
            msg = "\u274c I could not do that (missing permission?)."
        await interaction.response.edit_message(content=msg, view=None)


# ---------------------------------------------------------------- control panel
class PanelView(ui.LayoutView):
    """Persistent button panel. Works on whichever temp channel the clicker is currently in.

    `enabled` = list of button keys to show (None = every button in BUTTONS).
    """

    def __init__(self, cog: "J2C", enabled: Optional[list] = None):
        super().__init__(timeout=None)
        self.cog = cog
        keys = [k for k in BUTTONS if enabled is None or k in enabled] or list(BUTTONS)
        btns = [self._b(BUTTONS[k][0], f"j2c:{k}", getattr(self, f"_{k}"), BUTTONS[k][1]) for k in keys]
        box = ui.Container(accent_color=ACCENT)
        box.add_item(ui.TextDisplay(emojify(
            "### J2C Control Panel\n-# Controls the voice channel you are currently in. Only the owner can use it.")))
        box.add_item(ui.Separator())
        for n in range(0, len(btns), 5):
            box.add_item(ui.ActionRow(*btns[n:n + 5]))
        self.add_item(box)

    @staticmethod
    def _b(label: str, cid: str, handler, style=discord.ButtonStyle.secondary) -> ui.Button:
        btn = ui.Button(label=label, custom_id=cid, style=style)
        btn.callback = handler
        return btn

    async def _lock(self, i: discord.Interaction):
        ch = await self.cog.panel_channel(i)
        if ch:
            await ch.set_permissions(i.guild.default_role, connect=False)
            await i.response.send_message("\u2705 Channel locked.", ephemeral=True)

    async def _unlock(self, i: discord.Interaction):
        ch = await self.cog.panel_channel(i)
        if ch:
            await ch.set_permissions(i.guild.default_role, connect=None)
            await i.response.send_message("\u2705 Channel unlocked.", ephemeral=True)

    async def _hide(self, i: discord.Interaction):
        ch = await self.cog.panel_channel(i)
        if ch:
            await ch.set_permissions(i.guild.default_role, view_channel=False)
            await i.response.send_message("\u2705 Channel hidden.", ephemeral=True)

    async def _unhide(self, i: discord.Interaction):
        ch = await self.cog.panel_channel(i)
        if ch:
            await ch.set_permissions(i.guild.default_role, view_channel=None)
            await i.response.send_message("\u2705 Channel visible again.", ephemeral=True)

    async def _claim(self, i: discord.Interaction):
        ch, owner = await self.cog.current_temp(i.user)
        if ch is None:
            return await i.response.send_message("\u274c Be inside a join-to-create channel first.", ephemeral=True)
        if any(m.id == owner for m in ch.members):
            return await i.response.send_message("\u274c The owner is still here.", ephemeral=True)
        await self.cog.set_owner(ch, i.user)
        await i.response.send_message("\u2705 You now own this channel.", ephemeral=True)

    async def _rename(self, i: discord.Interaction):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_modal(_NameModal(self.cog))

    async def _limit(self, i: discord.Interaction):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_modal(_LimitModal(self.cog))

    async def _kick(self, i: discord.Interaction):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_message("Who should be removed?", view=_PickUser(self.cog, "kick"), ephemeral=True)

    async def _ban(self, i: discord.Interaction):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_message("Who should be blocked from this channel?",
                                          view=_PickUser(self.cog, "ban"), ephemeral=True)

    async def _transfer(self, i: discord.Interaction):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_message("Who should become the owner?",
                                          view=_PickUser(self.cog, "transfer"), ephemeral=True)

    async def _pick(self, i: discord.Interaction, action: str, question: str):
        if await self.cog.panel_channel(i, respond=True):
            await i.response.send_message(question, view=_PickUser(self.cog, action), ephemeral=True)

    async def _mute(self, i: discord.Interaction):
        await self._pick(i, "mute", "Who should be muted?")

    async def _unmute(self, i: discord.Interaction):
        await self._pick(i, "unmute", "Who should be unmuted?")

    async def _deafen(self, i: discord.Interaction):
        await self._pick(i, "deafen", "Who should be deafened?")

    async def _undeafen(self, i: discord.Interaction):
        await self._pick(i, "undeafen", "Who should be undeafened?")

    async def _permit(self, i: discord.Interaction):
        await self._pick(i, "permit", "Who should be allowed into this channel?")


class _ButtonPicker(ui.LayoutView):
    """Admin picks which buttons the panel shows (j2c buttons)."""

    def __init__(self, cog: "J2C", author_id: int, current: Optional[list]):
        super().__init__(timeout=120)
        self.cog, self.author_id = cog, author_id
        cur = current or list(BUTTONS)
        sel = ui.Select(placeholder="Select the buttons to show", min_values=1, max_values=len(BUTTONS), options=[
            discord.SelectOption(label=v[0], value=k, default=k in cur) for k, v in BUTTONS.items()])
        sel.callback = self._picked
        self.sel = sel
        self.add_item(ui.Container(
            ui.TextDisplay(emojify("### J2C Panel Buttons\n-# Choose which buttons the control panel shows.")),
            ui.ActionRow(sel), accent_color=ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("\u274c This isn't for you.", ephemeral=True)
            return False
        return True

    async def _picked(self, interaction: discord.Interaction):
        keys = [k for k in BUTTONS if k in self.sel.values]
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE hubs SET buttons=? WHERE guild_id=?", (",".join(keys), interaction.guild.id))
            await db.commit()
        await interaction.response.edit_message(view=_view(
            f"\u2705 **{len(keys)}** button(s) set. New channels use them; run `j2c panel` to post the updated panel."))


# ---------------------------------------------------------------- cog
class J2C(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        await _init()
        self.bot.add_view(PanelView(self))  # keeps the panel buttons working after restarts

    # ---- db ----
    async def _hub(self, guild_id: int):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT hub_id, category_id, template, buttons FROM hubs WHERE guild_id=?", (guild_id,)) as cur:
                return await cur.fetchone()

    async def _temp_owner(self, channel_id: int) -> Optional[int]:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT owner_id FROM temps WHERE channel_id=?", (channel_id,)) as cur:
                row = await cur.fetchone()
        return row[0] if row else None

    async def set_owner(self, channel: discord.VoiceChannel, member: discord.Member):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE temps SET owner_id=? WHERE channel_id=?", (member.id, channel.id))
            await db.commit()
        await channel.set_permissions(member, manage_channels=True, move_members=True, connect=True, view_channel=True)

    # ---- helpers shared by commands and buttons ----
    async def current_temp(self, member: discord.abc.User):
        ch = member.voice.channel if getattr(member, "voice", None) else None
        owner = await self._temp_owner(ch.id) if ch else None
        if owner is None:
            return None, None
        return ch, owner

    async def panel_channel(self, interaction: discord.Interaction, respond: bool = True) -> Optional[discord.VoiceChannel]:
        """Return the clicker's temp channel if they may control it, else answer with an error."""
        ch, owner = await self.current_temp(interaction.user)
        msg = None
        if ch is None:
            msg = "\u274c Be inside a join-to-create channel first."
        elif owner != interaction.user.id and not interaction.user.guild_permissions.manage_channels:
            msg = "\u274c Only the channel owner can do that."
        if msg:
            if respond and not interaction.response.is_done():
                await interaction.response.send_message(msg, ephemeral=True)
            return None
        return ch

    # ---- listeners ----
    @commands.Cog.listener()
    async def on_ready(self):
        # remove temp channels that are empty or gone (e.g. after a restart)
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT channel_id, guild_id FROM temps") as cur:
                rows = await cur.fetchall()
            for cid, gid in rows:
                guild = self.bot.get_guild(gid)
                ch = guild.get_channel(cid) if guild else None
                if ch is None:
                    await db.execute("DELETE FROM temps WHERE channel_id=?", (cid,))
                elif isinstance(ch, discord.VoiceChannel) and not ch.members:
                    try:
                        await ch.delete(reason="J2C cleanup")
                    except discord.HTTPException:
                        pass
                    await db.execute("DELETE FROM temps WHERE channel_id=?", (cid,))
            await db.commit()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        guild = member.guild
        # joined the hub -> make a channel
        if after.channel and after.channel != before.channel:
            hub = await self._hub(guild.id)
            if hub and after.channel.id == hub[0]:
                await self._create_for(member, after.channel, hub[1], hub[2] or DEFAULT_TEMPLATE,
                                       _parse_buttons(hub[3]))
        # left a temp channel -> delete if empty
        if before.channel and before.channel != after.channel and not before.channel.members:
            if await self._temp_owner(before.channel.id) is not None:
                try:
                    await before.channel.delete(reason="J2C channel empty")
                except discord.HTTPException:
                    pass
                async with aiosqlite.connect(DB_PATH) as db:
                    await db.execute("DELETE FROM temps WHERE channel_id=?", (before.channel.id,))
                    await db.commit()

    async def _create_for(self, member: discord.Member, hub: discord.VoiceChannel,
                          category_id: Optional[int], template: str, buttons: Optional[list] = None):
        guild = member.guild
        category = guild.get_channel(category_id) if category_id else hub.category
        overwrites = {member: discord.PermissionOverwrite(
            manage_channels=True, move_members=True, connect=True, view_channel=True)}
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT COUNT(*) FROM temps WHERE guild_id=?", (guild.id,)) as cur:
                count = (await cur.fetchone())[0] + 1
        name = template.replace("{user}", member.display_name).replace("{count}", str(count))[:100] or DEFAULT_TEMPLATE
        try:
            channel = await guild.create_voice_channel(
                name=name, category=category, overwrites=overwrites,
                bitrate=min(guild.bitrate_limit, 96000), reason=f"J2C for {member}")
        except (discord.Forbidden, discord.HTTPException):
            return
        # register first so the channel is always cleaned up later, even if the move fails
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("INSERT OR REPLACE INTO temps (channel_id, guild_id, owner_id) VALUES (?,?,?)",
                             (channel.id, guild.id, member.id))
            await db.commit()
        try:
            await member.move_to(channel, reason="J2C")
        except (discord.Forbidden, discord.HTTPException):
            # the member left the hub (or the move is not allowed): don't leave an empty orphan channel
            try:
                await channel.delete(reason="J2C: member could not be moved")
            except discord.HTTPException:
                pass
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("DELETE FROM temps WHERE channel_id=?", (channel.id,))
                await db.commit()
            return
        try:  # voice channels have their own text chat, so the panel lands right next to the owner
            await channel.send(view=PanelView(self, buttons))
        except discord.HTTPException:
            pass

    # ---- admin commands ----
    @commands.group(name="j2c", aliases=["jointocreate"], invoke_without_command=True)
    @commands.guild_only()
    async def j2c(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(
            "# Join To Create\n"
            f"`{p}j2c setup` \u2022 creates a hub channel (needs Manage Server)\n"
            f"`{p}j2c config` \u2022 `{p}j2c reset` \u2022 `{p}j2c panel` \u2022 `{p}j2c template <text>` \u2022 `{p}j2c buttons`\n\n"
            f"**In your own channel:** `{p}j2c name <name>` \u2022 `{p}j2c limit <0-99>` \u2022 "
            f"`{p}j2c lock` \u2022 `{p}j2c unlock` \u2022 `{p}j2c hide` \u2022 `{p}j2c unhide`\n"
            f"`{p}j2c claim` \u2022 `{p}j2c transfer @user` \u2022 `{p}j2c kick @user` \u2022 `{p}j2c ban @user`\n"
            f"`{p}j2c mute @user` \u2022 `{p}j2c unmute @user` \u2022 `{p}j2c deafen @user` \u2022 "
            f"`{p}j2c undeafen @user` \u2022 `{p}j2c permit @user`"))

    @j2c.command(name="setup")
    async def j2c_setup(self, ctx, hub: Optional[discord.VoiceChannel] = None):
        # Permission check done here (instead of decorators) so the reply says exactly what is missing.
        problems = []
        if not ctx.author.guild_permissions.manage_guild:
            problems.append("**You** need the **Manage Server** permission.")
        me_perms = ctx.guild.me.guild_permissions
        if not me_perms.manage_channels:
            problems.append("**I** am missing **Manage Channels** (give it to my role in Server Settings \u2192 Roles).")
        if not me_perms.move_members:
            problems.append("**I** am missing **Move Members** (give it to my role in Server Settings \u2192 Roles).")
        if problems:
            return await ctx.send(view=_view("\u274c Cannot set up join-to-create:\n" + "\n".join(f"\u2022 {x}" for x in problems)))
        try:
            if hub is None:
                category = await ctx.guild.create_category("Join To Create", reason="J2C setup")
                hub = await ctx.guild.create_voice_channel("\u2795 Join to Create", category=category, reason="J2C setup")
            else:
                category = hub.category
        except discord.Forbidden:
            return await ctx.send(view=_view("\u274c Discord refused to create the channels. Check that my role has "
                                             "**Manage Channels** and is not blocked by a category/channel override."))
        except discord.HTTPException as e:
            return await ctx.send(view=_view(f"\u274c Could not create the channels: `{e.status}`"))
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT template, buttons FROM hubs WHERE guild_id=?", (ctx.guild.id,)) as cur:
                old = await cur.fetchone()
            await db.execute("INSERT OR REPLACE INTO hubs (guild_id, hub_id, category_id, template, buttons) VALUES (?,?,?,?,?)",
                             (ctx.guild.id, hub.id, category.id if category else None,
                              (old[0] if old else "") or "", (old[1] if old else "") or ""))
            await db.commit()
        await ctx.send(view=_view(f"\u2705 Join-to-create is ready. Joining {hub.mention} makes a personal channel."))

    @j2c.command(name="config")
    @commands.has_permissions(manage_guild=True)
    async def j2c_config(self, ctx):
        hub = await self._hub(ctx.guild.id)
        if not hub:
            return await ctx.send(view=_view("Join-to-create is not set up."))
        ch = ctx.guild.get_channel(hub[0])
        cat = ctx.guild.get_channel(hub[1]) if hub[1] else None
        await ctx.send(view=_view(
            f"### J2C config\nHub: {ch.mention if ch else '`deleted`'}\n"
            f"Category: {cat.name if cat else '`none`'}\nName template: `{hub[2] or DEFAULT_TEMPLATE}`\n"
            f"Buttons: {', '.join(f'`{k}`' for k in (_parse_buttons(hub[3]) or BUTTONS))}"))

    @j2c.command(name="template")
    @commands.has_permissions(manage_guild=True)
    async def j2c_template(self, ctx, *, text: str):
        if not await self._hub(ctx.guild.id):
            return await ctx.send(view=_view(f"\u274c Run `{ctx.prefix}j2c setup` first."))
        if len(text) > 90:
            return await ctx.send(view=_view("\u274c Keep it under 90 characters."))
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE hubs SET template=? WHERE guild_id=?", (text, ctx.guild.id))
            await db.commit()
        await ctx.send(view=_view(f"\u2705 New channels will be named `{text}`.\n-# Variables: {{user}} {{count}}"))

    @j2c.command(name="panel")
    @commands.has_permissions(manage_guild=True)
    async def j2c_panel(self, ctx):
        hub = await self._hub(ctx.guild.id)
        await ctx.send(view=PanelView(self, _parse_buttons(hub[3]) if hub else None))

    @j2c.command(name="buttons")
    @commands.has_permissions(manage_guild=True)
    async def j2c_buttons(self, ctx):
        hub = await self._hub(ctx.guild.id)
        if not hub:
            return await ctx.send(view=_view(f"\u274c Run `{ctx.prefix}j2c setup` first."))
        await ctx.send(view=_ButtonPicker(self, ctx.author.id, _parse_buttons(hub[3])))

    @j2c.command(name="reset")
    @commands.has_permissions(manage_guild=True)
    async def j2c_reset(self, ctx):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM hubs WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        await ctx.send(view=_view("\u2705 Join-to-create disabled. Existing temporary channels delete themselves when empty."))

    # ---- owner commands (inside your own temp channel) ----
    async def _own(self, ctx) -> Optional[discord.VoiceChannel]:
        ch, owner = await self.current_temp(ctx.author)
        if ch is None:
            await ctx.send(view=_view("\u274c Be inside a join-to-create channel first."))
            return None
        if owner != ctx.author.id and not ctx.author.guild_permissions.manage_channels:
            await ctx.send(view=_view("\u274c Only the channel owner can do that."))
            return None
        return ch

    @j2c.command(name="name", aliases=["rename"])
    async def j2c_name(self, ctx, *, name: str):
        ch = await self._own(ctx)
        if ch:
            await ch.edit(name=name[:100])
            await ctx.send(view=_view(f"\u2705 Renamed to **{discord.utils.escape_markdown(name[:100])}**."))

    @j2c.command(name="limit")
    async def j2c_limit(self, ctx, limit: int):
        ch = await self._own(ctx)
        if ch:
            n = max(0, min(99, limit))
            await ch.edit(user_limit=n)
            await ctx.send(view=_view(f"\u2705 User limit set to **{n or 'none'}**."))

    @j2c.command(name="lock")
    async def j2c_lock(self, ctx):
        ch = await self._own(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, connect=False)
            await ctx.send(view=_view("\U0001f512 Locked."))

    @j2c.command(name="unlock")
    async def j2c_unlock(self, ctx):
        ch = await self._own(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, connect=None)
            await ctx.send(view=_view("\U0001f513 Unlocked."))

    @j2c.command(name="hide")
    async def j2c_hide(self, ctx):
        ch = await self._own(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, view_channel=False)
            await ctx.send(view=_view("\u2705 Channel hidden."))

    @j2c.command(name="unhide")
    async def j2c_unhide(self, ctx):
        ch = await self._own(ctx)
        if ch:
            await ch.set_permissions(ctx.guild.default_role, view_channel=None)
            await ctx.send(view=_view("\u2705 Channel visible again."))

    @j2c.command(name="claim")
    async def j2c_claim(self, ctx):
        ch, owner = await self.current_temp(ctx.author)
        if ch is None:
            return await ctx.send(view=_view("\u274c Be inside a join-to-create channel first."))
        if any(m.id == owner for m in ch.members):
            return await ctx.send(view=_view("\u274c The owner is still here."))
        await self.set_owner(ch, ctx.author)
        await ctx.send(view=_view("\u2705 You now own this channel."))

    @j2c.command(name="transfer")
    async def j2c_transfer(self, ctx, member: discord.Member):
        ch = await self._own(ctx)
        if not ch:
            return
        if member.bot or member.voice is None or member.voice.channel != ch:
            return await ctx.send(view=_view("\u274c The new owner must be inside your channel."))
        await self.set_owner(ch, member)
        await ctx.send(view=_view(f"\u2705 {member.mention} is now the owner."))

    @j2c.command(name="kick")
    async def j2c_kick(self, ctx, member: discord.Member):
        ch = await self._own(ctx)
        if not ch:
            return
        if member.id == ctx.author.id or member.voice is None or member.voice.channel != ch:
            return await ctx.send(view=_view("\u274c That member is not in your channel."))
        await member.move_to(None, reason="J2C kick")
        await ctx.send(view=_view(f"\u2705 Removed {member.mention}."))

    @j2c.command(name="ban")
    async def j2c_ban(self, ctx, member: discord.Member):
        ch = await self._own(ctx)
        if not ch:
            return
        if member.id == ctx.author.id:
            return await ctx.send(view=_view("\u274c You cannot ban yourself."))
        await ch.set_permissions(member, connect=False, view_channel=False)
        if member.voice and member.voice.channel == ch:
            await member.move_to(None, reason="J2C ban")
        await ctx.send(view=_view(f"\u2705 {member.mention} is blocked from this channel."))

    async def _voice_toggle(self, ctx, member: discord.Member, action: str):
        ch = await self._own(ctx)
        if not ch:
            return
        if member.voice is None or member.voice.channel != ch:
            return await ctx.send(view=_view("\u274c That member is not in your channel."))
        kwargs, done = VOICE_ACTIONS[action]
        try:
            await member.edit(reason=f"J2C {action}", **kwargs)
        except discord.HTTPException:
            return await ctx.send(view=_view("\u274c I could not do that (missing permission?)."))
        await ctx.send(view=_view(f"\u2705 {member.mention} was {done}."))

    @j2c.command(name="mute")
    async def j2c_mute(self, ctx, member: discord.Member):
        await self._voice_toggle(ctx, member, "mute")

    @j2c.command(name="unmute")
    async def j2c_unmute(self, ctx, member: discord.Member):
        await self._voice_toggle(ctx, member, "unmute")

    @j2c.command(name="deafen")
    async def j2c_deafen(self, ctx, member: discord.Member):
        await self._voice_toggle(ctx, member, "deafen")

    @j2c.command(name="undeafen")
    async def j2c_undeafen(self, ctx, member: discord.Member):
        await self._voice_toggle(ctx, member, "undeafen")

    @j2c.command(name="permit")
    async def j2c_permit(self, ctx, member: discord.Member):
        ch = await self._own(ctx)
        if not ch:
            return
        await ch.set_permissions(member, connect=True, view_channel=True)
        await ctx.send(view=_view(f"\u2705 {member.mention} can join this channel."))


async def setup(bot: commands.Bot):
    await bot.add_cog(J2C(bot))
