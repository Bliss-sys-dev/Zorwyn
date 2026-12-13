import discord
from discord import app_commands
from discord.ext import commands
import asyncio
import datetime
import re
from utils.ui import (
    confirmation_prompt,
)
from utils.modcard import (
    action_card,
    attachment_proofs,
    card,
    emoji,
    mod_notice,
    mod_result_container,
    notice,
    proof_urls,
    protected_target,
)
from utils.cmd_help import cmd_usage_view
from utils.category_help import CategoryHelpView, get_category

_DURATION_RE = re.compile(r"(\d+)\s*([smhdw])", re.IGNORECASE)
_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(text: str | None) -> int | None:
    """``1h30m`` -> 5400. Returns None when nothing parseable was supplied."""
    if not text:
        return None
    matches = _DURATION_RE.findall(str(text))
    if not matches:
        return None
    total = sum(int(amount) * _DURATION_UNITS[unit.lower()] for amount, unit in matches)
    return total or None


def human_duration(seconds: int) -> str:
    parts: list[str] = []
    for suffix, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount}{suffix}")
    return " ".join(parts) or "0s"


def _prefix(ctx) -> str:
    """Hybrid commands have no prefix when used as a slash command."""
    return getattr(ctx, "prefix", None) or "Z"


def hierarchy_check(ctx, target: discord.Member) -> tuple[bool, str]:
    if target == ctx.guild.owner:
        return False, "I cannot act on the server owner!"
    if target.top_role >= ctx.guild.me.top_role:
        return False, "I cannot act on someone with a higher or equal role to me!"
    if ctx.author != ctx.guild.owner and target.top_role >= ctx.author.top_role:
        return False, "You cannot act on someone with a higher or equal role to you!"
    return True, ""


class _DMResult:
    """Truthy when the DM was delivered. Keeps the message so it can be removed again if the
    moderation action that it announced then fails (nobody should be told they were banned
    when they were not)."""
    __slots__ = ("message",)

    def __init__(self, message=None):
        self.message = message

    def __bool__(self):
        return self.message is not None


async def try_dm(member: discord.Member, content: str) -> _DMResult:
    try:
        return _DMResult(await member.send(content))
    except Exception:
        return _DMResult()


async def undo_dm(result: _DMResult) -> None:
    if result:
        try:
            await result.message.delete()
        except discord.HTTPException:
            pass


class Moderation(commands.Cog):

    def __init__(self, bot):
        self.bot   = bot
        self._snipe: dict[int, dict] = {}
        self._bg: set[asyncio.Task] = set()

    def _schedule(self, coro) -> None:
        """Run a delayed expiry task (tempban/temprole) without leaking the task."""
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _expire_tempban(self, guild_id: int, user_id: int, seconds: int) -> None:
        await asyncio.sleep(seconds)
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return
        try:
            await guild.unban(discord.Object(id=user_id), reason="Tempban expired")
        except discord.HTTPException:
            pass

    async def _expire_temprole(self, guild_id: int, user_id: int, role_id: int, seconds: int) -> None:
        await asyncio.sleep(seconds)
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return
        member = guild.get_member(user_id)
        role = guild.get_role(role_id)
        if member is None or role is None or role not in member.roles:
            return
        try:
            await member.remove_roles(role, reason="Temporary role expired")
        except discord.HTTPException:
            pass

    @commands.command(name="kick", aliases=["kickmember"])
    @commands.has_permissions(kick_members=True)
    @commands.bot_has_permissions(kick_members=True)
    @commands.guild_only()
    async def kick(
        self,
        ctx,
        member: discord.Member = None,
        *,
        reason: str = None,
    ):

        if member is None:
            return await ctx.send(**mod_notice("User Not Found", "Please mention a user to kick."))

        if member == ctx.author:
            return await ctx.send(**mod_notice("Cannot Kick User", "You cannot kick yourself."))

        if member == ctx.guild.me:
            return await ctx.send(**mod_notice("Cannot Kick User", "I cannot kick myself."))

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="kick",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Kick User", err))

        proofs = proof_urls(ctx)
        dm_done = await try_dm(
            member,
            f"You have been **kicked** from **{ctx.guild.name}**.\n"
            f"**Reason:** {reason or 'No reason provided'}",
        )
        try:
            await member.kick(reason=f"[{ctx.author}] {reason or 'No reason'}")
        except discord.HTTPException:
            await undo_dm(dm_done)
            raise

        await ctx.send(
            **mod_result_container(
                verb       = "kicked",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                proofs     = proofs,
                note       = None if dm_done else "Couldn't DM the user.",
            )
        )

    @commands.command(name="ban", aliases=["banmember"])
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.guild_only()
    async def ban(
        self,
        ctx,
        member: discord.Member = None,
        *,
        reason: str = None,
    ):

        if member is None:
            return await ctx.send(**mod_notice("User Not Found", "Please mention a user to ban."))

        if member == ctx.author:
            return await ctx.send(**mod_notice("Cannot Ban User", "You cannot ban yourself."))

        if member == ctx.guild.me:
            return await ctx.send(**mod_notice("Cannot Ban User", "I cannot ban myself."))

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="ban",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Ban User", err))

        proofs = proof_urls(ctx)
        dm_done = await try_dm(
            member,
            f"You have been **banned** from **{ctx.guild.name}**.\n"
            f"**Reason:** {reason or 'No reason provided'}",
        )
        try:
            await member.ban(
                reason=f"[{ctx.author}] {reason or 'No reason'}",
                delete_message_days=0,
            )
        except discord.HTTPException:
            await undo_dm(dm_done)
            raise

        await ctx.send(
            **mod_result_container(
                verb       = "banned",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                duration   = "Permanent",
                proofs     = proofs,
                note       = None if dm_done else "Couldn't DM the user.",
            )
        )

    @commands.command(name="unban")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.guild_only()
    async def unban(
        self,
        ctx,
        user_id: int = None,
        *,
        reason: str = None,
    ):

        if user_id is None:
            return await ctx.send(**mod_notice("User Not Found", "Please provide the ID of a banned user."))

        try:
            entry = await ctx.guild.fetch_ban(discord.Object(id=user_id))
        except discord.NotFound:
            return await ctx.send(**mod_notice("User Not Banned", "That user is not banned."))
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Invalid user ID provided."))

        await ctx.guild.unban(
            entry.user,
            reason=f"[{ctx.author}] {reason or 'No reason'}",
        )

        await ctx.send(
            **mod_result_container(
                verb       = "unbanned",
                target     = entry.user,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                proofs     = proof_urls(ctx),
            )
        )

    @commands.command(name="softban")
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.guild_only()
    async def softban(
        self,
        ctx,
        member: discord.Member = None,
        *,
        reason: str = None,
    ):

        if member is None:
            return await ctx.send(**mod_notice("User Not Found", "Please mention a user to softban."))

        if member == ctx.author:
            return await ctx.send(**mod_notice("Cannot Softban User", "You cannot softban yourself."))

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="softban",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Softban User", err))

        confirmed = await confirmation_prompt(ctx, self.bot.user)
        if not confirmed:
            return

        proofs = proof_urls(ctx)
        dm_done = await try_dm(
            member,
            f"You have been **softbanned** from **{ctx.guild.name}**.\n"
            f"(Messages deleted. You may rejoin.)\n"
            f"**Reason:** {reason or 'No reason provided'}",
        )
        try:
            await member.ban(
                reason=f"[Softban][{ctx.author}] {reason or 'No reason'}",
                delete_message_days=7,
            )
        except discord.HTTPException:
            await undo_dm(dm_done)
            raise
        try:
            await ctx.guild.unban(member, reason="Softban - auto unban")
        except discord.HTTPException:
            await asyncio.sleep(1.5)  # one retry: a left-over ban would be a real surprise
            try:
                await ctx.guild.unban(member, reason="Softban - auto unban (retry)")
            except discord.HTTPException:
                return await ctx.send(**mod_notice(
                    "Error",
                    f"{member} was banned but the automatic unban failed. "
                    "Please unban them manually.",
                ))

        await ctx.send(
            **mod_result_container(
                verb       = "softbanned",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                proofs     = proofs,
                note       = (
                    "Messages from the last 7 days were deleted. "
                    if dm_done else
                    "Messages from the last 7 days were deleted · Couldn't DM the user."
                ),
            )
        )

    @commands.command(name="fakeban")
    @commands.has_permissions(ban_members=True)
    @commands.guild_only()
    async def fakeban(
        self,
        ctx,
        member: discord.Member = None,
        *,
        reason: str = None,
    ):

        if member is None:
            return await ctx.send(**mod_notice("User Not Found", "Please mention a user to fakeban."))

        await ctx.send(
            **mod_result_container(
                verb       = "banned (fake)",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                duration   = "Permanent (fake)",
                proofs     = proof_urls(ctx),
            )
        )

    @commands.hybrid_command(name="mute", aliases=["timeout"], description="Mute a member for a duration")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(
        member="Member to mute",
        duration="Duration, e.g. 10m, 2h, 1d (max 28 days)",
        reason="Reason for the mute",
        proof="Proof image (optional)",
        proof2="Second proof image (optional)",
        proof3="Third proof image (optional)",
    )
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @commands.guild_only()
    async def mute(
        self,
        ctx,
        member: discord.Member = None,
        duration: str = None,
        *,
        reason: str = None,
        proof: discord.Attachment = None,
        proof2: discord.Attachment = None,
        proof3: discord.Attachment = None,
    ):

        if member is None:
            return await ctx.send(
                **mod_notice("User Not Found", "Please mention a user to mute.")
            )

        if duration is None:
            return await ctx.send(
                **mod_notice("Missing Duration", "Please provide a duration (e.g., 1h, 30m, 1d).")
            )

        if not ctx.author.guild_permissions.moderate_members:
            return await ctx.send(
                **mod_notice("Permission Denied", "you need the **Moderate Members** permission~")
            )
        if not ctx.guild.me.guild_permissions.moderate_members:
            return await ctx.send(
                **mod_notice("Missing Permissions", "i'm missing the **Moderate Members** permission~")
            )

        if member == ctx.author:
            return await ctx.send(
                **mod_notice("Cannot Mute User", "You cannot mute yourself.")
            )

        if member == ctx.guild.me:
            return await ctx.send(
                **mod_notice("Cannot Mute User", "I cannot mute myself.")
            )

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="mute",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Mute User", err))

        seconds = parse_duration(duration)
        if seconds is None or seconds < 1 or seconds > 2_419_200:
            return await ctx.send(
                **mod_notice(
                    "Invalid Duration",
                    "Provide a valid duration (e.g., 1h, 30m, 1d). Maximum is 28 days.",
                )
            )

        until = discord.utils.utcnow() + datetime.timedelta(seconds=seconds)

        proofs = proof_urls(ctx) or attachment_proofs(proof, proof2, proof3)
        dm_done = await try_dm(
            member,
            f"You have been **muted** in **{ctx.guild.name}** for `{duration}`.\n"
            f"**Reason:** {reason or 'No reason provided'}",
        )
        try:
            await member.timeout(
                until,
                reason=f"[{ctx.author}] {reason or 'No reason'}",
            )
        except discord.Forbidden:
            await undo_dm(dm_done)
            return await ctx.send(
                **mod_notice("Error", "I lack the permissions to mute this user.")
            )
        except discord.HTTPException:
            await undo_dm(dm_done)
            return await ctx.send(**mod_notice("Error", "Failed to mute user."))

        await ctx.send(
            **mod_result_container(
                verb       = "muted",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                duration   = human_duration(seconds),
                proofs     = proofs,
                note       = None if dm_done else "Couldn't DM the user.",
            )
        )

    @commands.hybrid_command(name="unmute", aliases=["untimeout"], description="Remove a member's timeout")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Member to unmute", reason="Reason for removing the timeout")
    @commands.has_permissions(moderate_members=True)
    @commands.bot_has_permissions(moderate_members=True)
    @commands.guild_only()
    async def unmute(
        self,
        ctx,
        member: discord.Member = None,
        *,
        reason: str = None,
    ):

        if member is None:
            return await ctx.send(
                **mod_notice("User Not Found", "Please mention a user to unmute.")
            )

        if not ctx.author.guild_permissions.moderate_members:
            return await ctx.send(
                **mod_notice("Permission Denied", "you need the **Moderate Members** permission~")
            )
        if not ctx.guild.me.guild_permissions.moderate_members:
            return await ctx.send(
                **mod_notice("Missing Permissions", "i'm missing the **Moderate Members** permission~")
            )

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="unmute",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Unmute User", err))

        if member.timed_out_until is None or member.timed_out_until <= discord.utils.utcnow():
            return await ctx.send(
                **mod_notice("User Not Muted", "This user is not currently timed out.")
            )

        try:
            await member.timeout(
                None,
                reason=f"[{ctx.author}] {reason or 'No reason'}",
            )
        except discord.Forbidden:
            return await ctx.send(
                **mod_notice("Error", "I lack the permissions to unmute this user.")
            )
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Failed to unmute user."))

        await ctx.send(
            **mod_result_container(
                verb       = "unmuted",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                proofs     = proof_urls(ctx),
            )
        )

    # ─────────────────────────────────────────────────── temporary ban
    @commands.hybrid_command(name="tempban", description="Temporarily ban a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(
        member="Member to temporarily ban",
        duration="Duration, e.g. 1h, 12h, 7d",
        reason="Reason for the ban",
        proof="Proof image (optional)",
        proof2="Second proof image (optional)",
        proof3="Third proof image (optional)",
    )
    @commands.has_permissions(ban_members=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.guild_only()
    async def tempban(
        self,
        ctx,
        member: discord.Member = None,
        duration: str = None,
        *,
        reason: str = None,
        proof: discord.Attachment = None,
        proof2: discord.Attachment = None,
        proof3: discord.Attachment = None,
    ):

        if member is None or duration is None:
            return await ctx.send(**mod_notice("User Not Found", "Usage: `tempban @user <duration> [reason]`."))

        if not ctx.author.guild_permissions.ban_members:
            return await ctx.send(**mod_notice("Permission Denied", "You need the **Ban Members** permission."))
        if not ctx.guild.me.guild_permissions.ban_members:
            return await ctx.send(**mod_notice("Missing Permissions", "I'm missing the **Ban Members** permission."))

        seconds = parse_duration(duration)
        if seconds is None:
            return await ctx.send(
                **mod_notice("Invalid Duration", "Provide a valid duration such as `1h`, `30m` or `7d`.")
            )

        if member == ctx.author:
            return await ctx.send(**mod_notice("Cannot Ban User", "You cannot tempban yourself."))

        if member == ctx.guild.me:
            return await ctx.send(**mod_notice("Cannot Ban User", "I cannot tempban myself."))

        blocked = protected_target(
            guild=ctx.guild, bot_user=self.bot.user,
            invoker=ctx.author, target_id=member.id, verb="tempban",
        )
        if blocked:
            return await ctx.send(**blocked)

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Ban User", err))

        proofs = proof_urls(ctx) or attachment_proofs(proof, proof2, proof3)
        try:
            await ctx.guild.ban(
                member,
                reason=f"[TEMPBAN {human_duration(seconds)}] {reason or 'No reason'}",
                delete_message_days=1,
            )
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Failed to temporarily ban that member."))

        self._schedule(self._expire_tempban(ctx.guild.id, member.id, seconds))
        await ctx.send(
            **mod_result_container(
                verb       = "temporarily banned",
                target     = member,
                moderator  = ctx.author,
                reason     = reason or "No reason provided",
                duration   = human_duration(seconds),
                proofs     = proofs,
                note       = "They will be unbanned automatically when the duration ends.",
            )
        )

    # ────────────────────────────────────────────────── temporary role
    @commands.hybrid_command(name="temprole", description="Temporarily give a role to a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.describe(
        member="Member who gets the role",
        role="Role to add temporarily",
        duration="Duration, e.g. 1h, 12h, 7d",
        reason="Reason for the temporary role",
    )
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @commands.guild_only()
    async def temprole(
        self,
        ctx,
        member: discord.Member = None,
        role: discord.Role = None,
        duration: str = None,
        *,
        reason: str = None,
    ):

        if member is None or role is None or duration is None:
            return await ctx.send(**mod_notice("User Not Found", "Usage: `temprole @user @role <duration> [reason]`."))

        if not ctx.author.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Permission Denied", "you need the **Manage Roles** permission~"))
        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Missing Permissions", "i'm missing the **Manage Roles** permission~"))

        seconds = parse_duration(duration)
        if seconds is None:
            return await ctx.send(
                **mod_notice("Invalid Duration", "Provide a valid duration (e.g., 1h, 30m, 1d, 7d).")
            )

        if role.is_default():
            return await ctx.send(**mod_notice("Cannot Manage Role", "The `@everyone` role cannot be managed."))

        if role >= ctx.guild.me.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "I cannot manage this role as it is higher than or equal to my highest role.")
            )

        if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "You cannot manage a role higher than or equal to your highest role.")
            )

        if role in member.roles:
            return await ctx.send(
                **mod_notice("Role Already Assigned", "User already has this role.")
            )

        try:
            await member.add_roles(
                role,
                reason=f"[TEMPROLE {human_duration(seconds)}] {reason or 'No reason'}",
            )
        except discord.Forbidden:
            return await ctx.send(**mod_notice("Error", "I lack the permissions to manage this role."))
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Failed to add temporary role."))

        self._schedule(self._expire_temprole(ctx.guild.id, member.id, role.id, seconds))
        await ctx.send(
            **card(
                title="Temporary Role Added",
                lines=[
                    f"{emoji('success')} **Added** {role.mention} to {member.mention}",
                    f"**Duration:** {human_duration(seconds)}",
                    f"**Reason:** {reason or 'No reason provided'}",
                ],
                footer=f"Moderator: {ctx.author}",
            )
        )

    # ─────────────────────────────────────────────────── role give/remove
    @commands.hybrid_command(name="rolegive", aliases=["giverole"], description="Give a role to a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.describe(member="Member who gets the role", role="Role to give")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @commands.guild_only()
    async def rolegive(
        self,
        ctx,
        member: discord.Member = None,
        role: discord.Role = None,
    ):

        if member is None or role is None:
            return await ctx.send(**mod_notice("User Not Found", "Usage: `rolegive @user @role`."))

        if not ctx.author.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Permission Denied", "you need the **Manage Roles** permission~"))
        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Missing Permissions", "i'm missing the **Manage Roles** permission~"))

        if role.is_default():
            return await ctx.send(**mod_notice("Cannot Manage Role", "The `@everyone` role cannot be managed."))

        if role >= ctx.guild.me.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "I cannot manage this role as it is higher than or equal to my highest role.")
            )

        if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "You cannot manage a role higher than or equal to your highest role.")
            )

        if role in member.roles:
            return await ctx.send(
                **mod_notice("Role Already Assigned", "User already has this role.")
            )

        try:
            await member.add_roles(role, reason=f"[ROLEGIVE] By {ctx.author}")
        except discord.Forbidden:
            return await ctx.send(**mod_notice("Error", "I lack the permissions to manage this role."))
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Failed to give role."))

        await ctx.send(
            **card(
                title="Role Given",
                lines=[f"{emoji('success')} **Gave** {role.mention} to {member.mention}"],
                footer=f"Moderator: {ctx.author}",
            )
        )

    @commands.hybrid_command(name="roleremove", aliases=["removerole", "takerole"],
                             description="Remove a role from a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.describe(member="Member to take the role from", role="Role to remove")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    @commands.guild_only()
    async def roleremove(
        self,
        ctx,
        member: discord.Member = None,
        role: discord.Role = None,
    ):

        if member is None or role is None:
            return await ctx.send(**mod_notice("User Not Found", "Usage: `roleremove @user @role`."))

        if not ctx.author.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Permission Denied", "you need the **Manage Roles** permission~"))
        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send(**mod_notice("Missing Permissions", "i'm missing the **Manage Roles** permission~"))

        if role.is_default():
            return await ctx.send(**mod_notice("Cannot Manage Role", "The `@everyone` role cannot be managed."))

        if role >= ctx.guild.me.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "I cannot manage this role as it is higher than or equal to my highest role.")
            )

        if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
            return await ctx.send(
                **mod_notice("Role Too High", "You cannot manage a role higher than or equal to your highest role.")
            )

        if role not in member.roles:
            return await ctx.send(
                **mod_notice("Role Not Found", "User does not have this role.")
            )

        try:
            await member.remove_roles(role, reason=f"[ROLEREMOVE] By {ctx.author}")
        except discord.Forbidden:
            return await ctx.send(**mod_notice("Error", "I lack the permissions to manage this role."))
        except discord.HTTPException:
            return await ctx.send(**mod_notice("Error", "Failed to remove role."))

        await ctx.send(
            **card(
                title="Role Removed",
                lines=[f"{emoji('success')} **Removed** {role.mention} from {member.mention}"],
                footer=f"Moderator: {ctx.author}",
            )
        )

    @commands.command(name="nick", aliases=["setnickname"])
    @commands.has_permissions(manage_nicknames=True)
    @commands.bot_has_permissions(manage_nicknames=True)
    @commands.guild_only()
    async def nick(
        self,
        ctx,
        member: discord.Member = None,
        *,
        nickname: str = None,
    ):

        if member is None:
            return await ctx.send(**mod_notice("User Not Found", "Usage: `nick @user [name|reset]`."))

        ok, err = hierarchy_check(ctx, member)
        if not ok:
            return await ctx.send(**mod_notice("Cannot Change Nickname", err))

        if nickname is not None:
            nickname = nickname.strip()
            if nickname.lower() in ("reset", "clear", "none"):
                nickname = None
            elif not nickname:
                nickname = None
        if nickname is not None and len(nickname) > 32:
            return await ctx.send(**mod_notice(
                "Nickname Too Long", "Nicknames must be 32 characters or fewer."))

        old = member.display_name
        default_name = member.global_name or member.name
        new = nickname if nickname is not None else default_name
        if old == new:
            return await ctx.send(**mod_notice(
                "Nickname Not Changed", "That is already their nickname."))

        try:
            await member.edit(nick=nickname)
        except discord.Forbidden:
            return await ctx.send(**mod_notice(
                "Nickname Not Changed", "I don't have permission to change that nickname."))
        except discord.HTTPException:
            return await ctx.send(**mod_notice(
                "Nickname Not Changed", "Discord rejected that nickname. Try a different one."))

        if nickname is not None:
            await ctx.send(**card(
                title="Nickname Changed",
                lines=[
                    f"{emoji('success')} **Changed** {member.mention}'s nickname",
                    f"**Old:** `{old}`\n**New:** `{nickname}`",
                ],
            ))
        else:
            await ctx.send(**card(
                title="Nickname Reset",
                lines=[
                    f"{emoji('success')} **Reset** {member.mention}'s nickname",
                    f"**Old:** `{old}`\n**New:** `{default_name}`",
                ],
            ))

    @commands.hybrid_command(name="lock", description="Stop everyone from talking in a channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.describe(channel="Channel to lock (default: current)", reason="Reason for the lock")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def lock(
        self,
        ctx,
        channel: discord.TextChannel = None,
        *,
        reason: str = None,
    ):

        if not ctx.author.guild_permissions.manage_channels:
            return await ctx.send(**notice("error", "You need **Manage Channels** for that"))
        if not ctx.guild.me.guild_permissions.manage_channels:
            return await ctx.send(**notice("error", "I need **Manage Channels**"))

        ch = channel or ctx.channel
        overwrite = ch.overwrites_for(ctx.guild.default_role)
        if overwrite.send_messages is False:
            return await ctx.send(**notice("warning", f"{ch.mention} is already locked"))

        try:
            await ch.set_permissions(
                ctx.guild.default_role,
                send_messages=False,
                send_messages_in_threads=False,
                create_public_threads=False,
                create_private_threads=False,
                reason=f"[{ctx.author}] {reason or 'No reason'}",
            )
        except discord.HTTPException:
            return await ctx.send(**notice("error", "I'm missing permissions for that. I need Manage Channels and the permission I'm changing."))

        await ctx.send(
            **action_card(
                line = f"{ch.mention} locked",
                note = reason or None,
                kind = "warning",
            )
        )

    @commands.hybrid_command(name="unlock", description="Let everyone talk in a channel again")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.describe(channel="Channel to unlock (default: current)", reason="Reason for the unlock")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def unlock(
        self,
        ctx,
        channel: discord.TextChannel = None,
        *,
        reason: str = None,
    ):

        if not ctx.author.guild_permissions.manage_channels:
            return await ctx.send(**notice("error", "You need **Manage Channels** for that"))
        if not ctx.guild.me.guild_permissions.manage_channels:
            return await ctx.send(**notice("error", "I need **Manage Channels**"))

        ch = channel or ctx.channel
        overwrite = ch.overwrites_for(ctx.guild.default_role)
        if overwrite.send_messages is not False:
            return await ctx.send(**notice("warning", f"{ch.mention} isn't locked"))

        # Reset to neutral instead of "allow": allowing punches through category/role rules.
        try:
            await ch.set_permissions(
                ctx.guild.default_role,
                send_messages=None,
                send_messages_in_threads=None,
                create_public_threads=None,
                create_private_threads=None,
                reason=f"[{ctx.author}] {reason or 'No reason'}",
            )
        except discord.HTTPException:
            return await ctx.send(**notice("error", "I'm missing permissions for that. I need Manage Channels and the permission I'm changing."))

        await ctx.send(
            **action_card(
                line = f"{ch.mention} unlocked",
                note = reason or None,
                kind = "success",
            )
        )

    @commands.command(name="lockall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def lockall(self, ctx, *, reason: str = None):

        confirmed = await confirmation_prompt(ctx, self.bot.user)
        if not confirmed:
            return

        locked = failed = 0
        for ch in ctx.guild.text_channels:
            try:
                await ch.set_permissions(
                    ctx.guild.default_role,
                    send_messages=False,
                    send_messages_in_threads=False,
                    create_public_threads=False,
                    create_private_threads=False,
                )
                locked += 1
            except Exception:
                failed += 1

        await ctx.send(
            **card(
                title="All Channels Locked",
                lines=[
                    f"{emoji('lock')} **Locked:** `{locked}` channels",
                    f"{emoji('error')} **Failed:** `{failed}` channels",
                ],
                footer=f"Moderator: {ctx.author.name}"
                       + (f" · Reason: {reason}" if reason else ""),
            )
        )

    @commands.command(name="unlockall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def unlockall(self, ctx, *, reason: str = None):

        unlocked = failed = 0
        for ch in ctx.guild.text_channels:
            try:
                await ch.set_permissions(
                    ctx.guild.default_role,
                    send_messages=True,
                    send_messages_in_threads=None,
                    create_public_threads=None,
                    create_private_threads=None,
                )
                unlocked += 1
            except Exception:
                failed += 1

        await ctx.send(
            **card(
                title="All Channels Unlocked",
                lines=[
                    f"{emoji('unlock')} **Unlocked:** `{unlocked}` channels",
                    f"{emoji('error')} **Failed:** `{failed}` channels",
                ],
                footer=f"Moderator: {ctx.author.name}"
                       + (f" · Reason: {reason}" if reason else ""),
            )
        )

    @commands.command(name="hide")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def hide(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch = channel or ctx.channel
        await ch.set_permissions(
            ctx.guild.default_role,
            view_channel=False,
        )

        await ctx.send(
            **action_card(
                line=f"{ch.mention} hidden",
                note=f"Moderator: {ctx.author.name}",
                kind="success",
                icon=emoji("hide"),
            )
        )

    @commands.command(name="unhide")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def unhide(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch = channel or ctx.channel
        await ch.set_permissions(
            ctx.guild.default_role,
            view_channel=True,
        )

        await ctx.send(
            **action_card(
                line=f"{ch.mention} unhidden",
                note=f"Moderator: {ctx.author.name}",
                kind="success",
                icon=emoji("unhide"),
            )
        )

    @commands.command(name="hideall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def hideall(self, ctx):

        hidden = failed = 0
        for ch in ctx.guild.text_channels:
            try:
                await ch.set_permissions(
                    ctx.guild.default_role,
                    view_channel=False,
                )
                hidden += 1
            except Exception:
                failed += 1

        await ctx.send(
            **card(
                title="All Channels Hidden",
                lines=[
                    f"{emoji('hide')} **Hidden:** `{hidden}` channels",
                    f"{emoji('error')} **Failed:** `{failed}` channels",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @commands.command(name="unhideall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def unhideall(self, ctx):

        unhidden = failed = 0
        for ch in ctx.guild.text_channels:
            try:
                await ch.set_permissions(
                    ctx.guild.default_role,
                    view_channel=True,
                )
                unhidden += 1
            except Exception:
                failed += 1

        await ctx.send(
            **card(
                title="All Channels Unhidden",
                lines=[
                    f"{emoji('unhide')} **Unhidden:** `{unhidden}` channels",
                    f"{emoji('error')} **Failed:** `{failed}` channels",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @commands.command(name="slowmode", aliases=["slow"])
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def slowmode(
        self,
        ctx,
        seconds: int = None,
        channel: discord.TextChannel = None,
    ):

        ch = channel or ctx.channel

        if seconds is None:
            if ch.slowmode_delay > 0:
                await ch.edit(slowmode_delay=0)
                return await ctx.send(**action_card(
                    line=f"Slowmode removed in {ch.mention}",
                    note=f"Moderator: {ctx.author.name}",
                    kind="success",
                    icon=emoji("timer"),
                ))
            return await ctx.send(**mod_notice(
                "No Slowmode Active",
                "This channel does not have slowmode enabled. Provide a duration in seconds to enable it.",
            ))

        if not 0 <= seconds <= 21600:
            return await ctx.send(**mod_notice(
                "Invalid Duration",
                "Provide a valid duration in seconds (0-21600).",
            ))

        await ch.edit(slowmode_delay=seconds)

        if seconds == 0:
            await ctx.send(**action_card(
                line=f"Slowmode removed in {ch.mention}",
                note=f"Moderator: {ctx.author.name}",
                kind="success",
                icon=emoji("timer"),
            ))
        else:
            await ctx.send(**card(
                title="Slowmode Enabled",
                lines=[
                    f"{emoji('timer')} **Channel:** {ch.mention}",
                    f"**Delay:** {seconds} second(s)",
                ],
                footer=f"Moderator: {ctx.author.name}",
            ))

    @commands.command(name="unslowmode", aliases=["unslow"])
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def unslowmode(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch = channel or ctx.channel
        await ch.edit(slowmode_delay=0)

        await ctx.send(
            **action_card(
                line=f"Slowmode removed in {ch.mention}",
                note=f"Moderator: {ctx.author.name}",
                kind="success",
                icon=emoji("timer"),
            )
        )

    @commands.command(name="nuke")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    @commands.guild_only()
    async def nuke(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch        = channel or ctx.channel
        confirmed = await confirmation_prompt(ctx, self.bot.user)
        if not confirmed:
            return

        pos    = ch.position
        new_ch = await ch.clone(reason=f"[Nuke] {ctx.author}")
        await ch.delete(reason=f"[Nuke] {ctx.author}")
        await new_ch.edit(position=pos)

        await new_ch.send(
            **card(
                title="Channel Nuked",
                lines=[f"{emoji('delete')} **Channel:** {new_ch.mention}"],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @commands.command(name="snipe")
    @commands.has_permissions(manage_messages=True)
    @commands.guild_only()
    async def snipe(self, ctx):

        data = self._snipe.get(ctx.channel.id)
        if not data:
            return await ctx.send(
                **notice("error", "There is nothing to snipe in this channel!")
            )

        await ctx.send(**card(
            title="Sniped Message",
            lines=[
                f"**Author:** {data['author']}",
                f"**Content:**\n{data['content'] or '*[No text content]*'}",
            ],
            footer=f"Sniped by: {ctx.author.name}",
        ))

    @commands.Cog.listener()
    async def on_message_delete(self, message):
        if message.author.bot:
            return
        self._snipe[message.channel.id] = {
            "content": message.content,
            "author" : str(message.author),
        }

    @commands.command(name="unbanall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(ban_members=True)
    @commands.guild_only()
    async def unbanall(self, ctx):

        confirmed = await confirmation_prompt(ctx, self.bot.user)
        if not confirmed:
            return

        msg = await ctx.send(
            **action_card(
                line="Unbanning all users, please wait…",
                kind="warning",
                icon=emoji("timer"),
            )
        )

        count = failed = 0
        async for entry in ctx.guild.bans():
            try:
                await ctx.guild.unban(
                    entry.user,
                    reason=f"[Unbanall] {ctx.author}",
                )
                count += 1
            except Exception:
                failed += 1

        await msg.edit(
            **card(
                title="All Users Unbanned",
                lines=[
                    f"{emoji('success')} **Unbanned:** `{count}` users",
                    f"{emoji('error')} **Failed:** `{failed}` users",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @commands.group(
        name="channel",
        aliases=["ch"],
        invoke_without_command=True,
    )
    @commands.guild_only()
    async def channel_group(self, ctx):

        cat_key, cat_data = get_category("channel")
        view = CategoryHelpView(
            ctx           = ctx,
            category_key  = cat_key,
            category_data = cat_data,
            bot_name      = self.bot.BOT_NAME,
            prefix        = ctx.prefix,
        )
        await ctx.send(view=view)

    @channel_group.command(name="create")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def ch_create(self, ctx, *, name: str = None):

        if not name:
            return await ctx.send(
                view=cmd_usage_view(ctx.prefix, "channel")
            )

        ch = await ctx.guild.create_text_channel(
            name=name,
            reason=f"[{ctx.author}] Created via command",
        )

        await ctx.send(
            **action_card(
                line=f"{ch.mention} created",
                note=f"Moderator: {ctx.author.name}",
                kind="success",
            )
        )

    @channel_group.command(name="delete")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def ch_delete(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch        = channel or ctx.channel
        confirmed = await confirmation_prompt(ctx, self.bot.user)
        if not confirmed:
            return

        name = ch.name
        await ch.delete(reason=f"[{ctx.author}] Deleted via command")

        if ch != ctx.channel:
            await ctx.send(
                **action_card(
                    line=f"`#{name}` deleted",
                    note=f"Moderator: {ctx.author.name}",
                    kind="success",
                    icon=emoji("delete"),
                )
            )

    @channel_group.command(name="rename")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def ch_rename(self, ctx, *, name: str = None):

        if not name:
            return await ctx.send(
                view=cmd_usage_view(ctx.prefix, "channel")
            )

        old = ctx.channel.name
        await ctx.channel.edit(
            name=name,
            reason=f"[{ctx.author}] Renamed via command",
        )

        await ctx.send(
            **card(
                title="Channel Renamed",
                lines=[
                    f"**Old:** `#{old}`",
                    f"**New:** `#{name}`",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @channel_group.command(name="clone")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def ch_clone(
        self,
        ctx,
        channel: discord.TextChannel = None,
    ):

        ch  = channel or ctx.channel
        new = await ch.clone(
            reason=f"[{ctx.author}] Cloned via command"
        )

        await ctx.send(
            **card(
                title="Channel Cloned",
                lines=[
                    f"**Original:** {ch.mention}",
                    f"**Clone:** {new.mention}",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )

    @channel_group.command(name="transfer")
    @commands.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def ch_transfer(
        self,
        ctx,
        channel: discord.TextChannel = None,
        category: discord.CategoryChannel = None,
    ):

        if not channel or not category:
            return await ctx.send(
                view=cmd_usage_view(ctx.prefix, "channel")
            )

        old_cat = channel.category
        await channel.edit(
            category=category,
            reason=f"[{ctx.author}] Transferred via command",
        )

        await ctx.send(
            **card(
                title="Channel Transferred",
                lines=[
                    f"**Channel:** {channel.mention}",
                    f"**From:** `{old_cat.name if old_cat else 'No Category'}`",
                    f"**To:** `{category.name}`",
                ],
                footer=f"Moderator: {ctx.author.name}",
            )
        )


async def setup(bot):
    await bot.add_cog(Moderation(bot))
