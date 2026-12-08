"""
Honeypot protection module for Zorwyn.

A honeypot channel is a decoy channel monitored for unsolicited messages.
Integrates features from the honeypot-main project (translated from TypeScript):
  - Multiple honeypot channels per server
  - timeout-first experiment (timeout before kick/ban)
  - forward-message experiment (forward triggering message to log channel)
  - DM user upon honeypot trigger (configurable, with rate limiting)
  - Warning message counter in the honeypot channel
  - Soft-ban (kick via ban+unban cycle to delete messages)
  - Channel recreation / protection after deletion
  - Admin/owner skip (never punishes server owner or admins)
  - Per-channel moderation counters
  - Delayed cleanup of leftover honeypot messages
"""
from __future__ import annotations

import logging as _logging
import asyncio
import json
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands, tasks
from vision.emojis import E

# Keep Honeypot visually aligned with Antinuke across every response.
# Cogs load before the startup emoji sync, so resolve the icon lazily at render
# time instead of freezing the Unicode fallback into every embed.
class _DynamicEmoji:
    __slots__ = ("_key", "_retried")

    def __init__(self, key: str) -> None:
        self._key = key
        self._retried = False

    def __str__(self) -> str:
        value = E[self._key]
        if value == "▫️" and not self._retried:
            # Startup sync may have just written the uploaded cache; retry once.
            self._retried = True
            try:
                E.reload()
            except Exception:
                pass
            value = E[self._key]
        return value

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)


HONEYPOT_EMOJI = _DynamicEmoji("HX_ANTINUKE")

DATA_DIR = Path("data")
DATA_FILE = DATA_DIR / "honeypot.json"

# Rate limiter: max actions per time window
_RL_ACTIONS: list[tuple[int, float]] = []  # (timestamp, guild+user hash)
_RL_MAX = 25
_RL_WINDOW = 5.0  # seconds


def _load() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(DATA_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), "utf-8")
    tmp.replace(DATA_FILE)


def _default_guild_cfg() -> dict:
    return {
        "enabled": False,
        "channels": [],          # list of channel IDs (supports multiple)
        "log_channel_id": None,
        "action": "kick",        # kick | ban | softban | disabled
        "whitelist_users": [],
        "whitelist_roles": [],
        "timeout_first": False,  # timeout for 1h before kick/ban
        "forward_message": False,# forward triggering message to log
        "dm_user": True,         # DM user on trigger
        "no_warning_msg": False, # suppress warning counter in honeypot channel
        "warning_msg_ids": {},   # channel_id -> warning message ID
        "moderated_counts": {},  # channel_id -> int
        "total_moderated": 0,
    }


class Honeypot(commands.Cog):
    """Decoy-channel moderation and audit logging."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._active_moderations: set[str] = set()  # "guild_id:user_id"
        self._dm_times: list[float] = []  # timestamps for DM rate limiting
        self._cleanup_task.start()

    def cog_unload(self):
        self._cleanup_task.cancel()

    # ── Data helpers ───────────────────────────────────────────────────────────

    def _guild_cfg(self, guild_id: int) -> dict:
        data = _load()
        gid = str(guild_id)
        if gid not in data:
            data[gid] = _default_guild_cfg()
            _save(data)
        # migrate old single-channel format
        cfg = data[gid]
        if "channel_id" in cfg and "channels" not in cfg:
            cfg["channels"] = [cfg.pop("channel_id")] if cfg.get("channel_id") else []
            data[gid] = cfg
            _save(data)
        # fill missing keys from defaults
        defaults = _default_guild_cfg()
        for k, v in defaults.items():
            if k not in cfg:
                cfg[k] = v
        return cfg

    def _put_cfg(self, guild_id: int, cfg: dict) -> None:
        data = _load()
        data[str(guild_id)] = cfg
        _save(data)

    # ── Permission skip check ──────────────────────────────────────────────────

    def _permission_skip(self, member: discord.Member) -> str | None:
        """Return 'owner' | 'admin' | None."""
        if member.guild.owner_id == member.id:
            return "owner"
        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return "admin"
        return None

    # ── Action execution ───────────────────────────────────────────────────────

    async def _execute_action(
        self,
        guild: discord.Guild,
        member: discord.Member,
        action: str,
    ) -> str:
        """Execute kick/ban/softban. Returns outcome string."""
        reason = "Triggered honeypot channel."
        try:
            if action == "ban":
                await guild.ban(member, reason=reason, delete_message_seconds=3600)
                return "Banned"
            elif action == "softban":
                await guild.ban(member, reason=f"{reason} (softban 1/2)", delete_message_seconds=3600)
                await asyncio.sleep(0.5)
                try:
                    await guild.unban(member, reason=f"{reason} (softban 2/2)")
                except discord.NotFound:
                    pass
                return "Soft-banned"
            else:  # kick default
                await guild.kick(member, reason=reason)
                return "Kicked"
        except discord.Forbidden:
            return "Failed — missing permissions or role hierarchy"
        except discord.HTTPException as e:
            return f"Failed — Discord API error ({e})"

    # ── DM rate limiter ────────────────────────────────────────────────────────

    def _can_send_dm(self) -> bool:
        now = time.monotonic()
        self._dm_times = [t for t in self._dm_times if now - t < 60.0]
        if len(self._dm_times) >= 60:
            return False
        self._dm_times.append(now)
        return True

    # ── Log embed builder ──────────────────────────────────────────────────────

    def _build_log_embed(
        self,
        member: discord.Member,
        channel: discord.TextChannel,
        action: str,
        outcome: str,
        count: int,
        message_content: str = "",
        skip_reason: str | None = None,
    ) -> discord.Embed:
        color = discord.Colour(0x000000)
        embed = discord.Embed(
            title=f"{HONEYPOT_EMOJI} Honeypot Triggered",
            colour=color,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Member", value=f"{member.mention} `{member}` (ID: `{member.id}`)", inline=False)
        embed.add_field(name="Channel", value=channel.mention, inline=True)
        embed.add_field(name="Action", value=f"**{outcome}**", inline=True)
        embed.add_field(name="Total caught (this channel)", value=str(count), inline=True)
        if skip_reason:
            embed.add_field(name=f"{E['WARNING']} Skipped", value=f"User is **{skip_reason}** — not punished.", inline=False)
        if message_content:
            embed.add_field(
                name="Message preview",
                value=f"```{message_content[:900]}```" if message_content else "[no text content]",
                inline=False,
            )
        embed.set_thumbnail(url=member.display_avatar.url)
        return embed

    # ── Warning counter message ────────────────────────────────────────────────

    async def _update_warning_message(
        self,
        channel: discord.TextChannel,
        cfg: dict,
        channel_id_str: str,
        count: int,
    ):
        if cfg.get("no_warning_msg"):
            return
        action = cfg.get("action", "kick")
        content = (
            f"{HONEYPOT_EMOJI} **Honeypot Active** — `{count}` user{'s' if count != 1 else ''} "
            f"caught and **{action}ed** for posting here.\n"
            "-# This channel is a decoy. Posting here will result in automatic moderation."
        )
        msg_id = cfg.get("warning_msg_ids", {}).get(channel_id_str)
        try:
            if msg_id:
                try:
                    msg = await channel.fetch_message(int(msg_id))
                    await msg.edit(content=content)
                    return
                except (discord.NotFound, discord.HTTPException):
                    pass
            msg = await channel.send(content=content)
            if "warning_msg_ids" not in cfg:
                cfg["warning_msg_ids"] = {}
            cfg["warning_msg_ids"][channel_id_str] = str(msg.id)
            self._put_cfg(channel.guild.id, cfg)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── Message listener ───────────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or message.author.system:
            return
        cfg = self._guild_cfg(message.guild.id)
        if not cfg.get("enabled"):
            return

        channel_ids = [int(c) for c in cfg.get("channels", []) if c]
        if message.channel.id not in channel_ids:
            return

        if not isinstance(message.author, discord.Member):
            return

        member = message.author

        # Whitelist checks
        if member.id in [int(x) for x in cfg.get("whitelist_users", [])]:
            return
        if any(role.id in [int(x) for x in cfg.get("whitelist_roles", [])] for role in member.roles):
            return

        # Anti-double-moderate
        key = f"{message.guild.id}:{member.id}"
        if key in self._active_moderations:
            return
        self._active_moderations.add(key)

        try:
            channel_id_str = str(message.channel.id)
            action = cfg.get("action", "kick")
            skip_reason = self._permission_skip(member)

            # Try to delete the triggering message
            try:
                await message.delete()
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

            # Timeout-first experiment
            if not skip_reason and cfg.get("timeout_first") and action != "disabled":
                try:
                    until = discord.utils.utcnow() + timedelta(seconds=3600)
                    await member.edit(
                        timed_out_until=until,
                        reason="Triggered honeypot → timeout before action",
                    )
                    await asyncio.sleep(2)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

            # DM user
            if cfg.get("dm_user", True) and not skip_reason and self._can_send_dm():
                try:
                    action_word = {
                        "kick": "kicked",
                        "ban": "banned",
                        "softban": "removed",
                        "disabled": "noted",
                    }.get(action, action)
                    await member.send(
                        f"{E['USER']} You were **{action_word}** from **{message.guild.name}** for posting "
                        f"in a protected channel (honeypot). "
                        f"If you believe this was a mistake, please contact the server staff."
                    )
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

            # Execute action
            outcome = "Skipped (admin/owner)" if skip_reason else "Disabled"
            if not skip_reason and action != "disabled":
                await asyncio.sleep(0.5)
                outcome = await self._execute_action(message.guild, member, action)

            # Update counters
            if not skip_reason and not outcome.startswith("Failed") and action != "disabled":
                counts = cfg.setdefault("moderated_counts", {})
                counts[channel_id_str] = counts.get(channel_id_str, 0) + 1
                cfg["total_moderated"] = cfg.get("total_moderated", 0) + 1
                self._put_cfg(message.guild.id, cfg)

            count = cfg.get("moderated_counts", {}).get(channel_id_str, 0)

            # Log channel
            log_channel_id = cfg.get("log_channel_id")
            if log_channel_id:
                log_channel = message.guild.get_channel(int(log_channel_id))
                if isinstance(log_channel, discord.TextChannel):
                    embed = self._build_log_embed(
                        member, message.channel, action, outcome, count,
                        message.content, skip_reason,
                    )
                    # Forward message experiment
                    if cfg.get("forward_message") and message.id:
                        try:
                            await log_channel.send(
                                content=f"{E['LOG']} Forwarded message from {message.channel.mention}:",
                                embed=discord.Embed(
                                    description=message.content[:2000] or "[no text]",
                                    colour=discord.Colour.greyple(),
                                ).set_author(
                                    name=str(member),
                                    icon_url=member.display_avatar.url,
                                ),
                            )
                        except Exception:
                            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
                    try:
                        await log_channel.send(embed=embed)
                    except Exception:
                        _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

            # Update warning message in honeypot channel
            if not skip_reason and not outcome.startswith("Failed"):
                asyncio.create_task(
                    self._update_warning_message(
                        message.channel, cfg, channel_id_str, count
                    )
                )
        finally:
            self._active_moderations.discard(key)

    # ── Channel delete protection ──────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        if not isinstance(channel, discord.TextChannel):
            return
        cfg = self._guild_cfg(channel.guild.id)
        if not cfg.get("enabled"):
            return
        channel_ids = [int(c) for c in cfg.get("channels", []) if c]
        if channel.id not in channel_ids:
            return
        # Recreate the honeypot channel
        try:
            overwrites = {
                channel.guild.default_role: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                ),
                channel.guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, manage_channels=True,
                    manage_messages=True, read_message_history=True,
                ),
            }
            new_channel = await channel.guild.create_text_channel(
                channel.name,
                overwrites=overwrites,
                reason="Zorwyn honeypot channel recreated (was deleted).",
            )
            # Update config
            cfg["channels"] = [
                c for c in cfg.get("channels", []) if int(c) != channel.id
            ]
            cfg["channels"].append(new_channel.id)
            # Remove old warning msg id
            cfg.get("warning_msg_ids", {}).pop(str(channel.id), None)
            self._put_cfg(channel.guild.id, cfg)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── Cleanup task ───────────────────────────────────────────────────────────

    @tasks.loop(hours=6)
    async def _cleanup_task(self):
        """Purge stale active_moderation entries."""
        self._active_moderations.clear()

    @_cleanup_task.before_loop
    async def _before_cleanup(self):
        await self.bot.wait_until_ready()

    # ═══════════════════════════════════════════════════════════════════════════
    # Commands
    # ═══════════════════════════════════════════════════════════════════════════

    @commands.hybrid_group(
        name="honeypot",
        invoke_without_command=True,
        description="Manage the honeypot protection system.",
    )
    @commands.guild_only()
    async def honeypot(self, ctx: commands.Context):
        cfg = self._guild_cfg(ctx.guild.id)
        channels = [
            ctx.guild.get_channel(int(c)) for c in cfg.get("channels", []) if c
        ]
        channels = [c for c in channels if c]
        log_channel = ctx.guild.get_channel(cfg.get("log_channel_id") or 0)

        embed = discord.Embed(
            title=f"{HONEYPOT_EMOJI} Honeypot Protection",
            colour=discord.Colour(0x000000),
            description=(
                "Decoy channels that automatically moderate users who post in them. "
                "Bot spammers and raiders will be caught immediately."
            ),
        )
        embed.add_field(name="Status", value=f"{E['ENABLED']} Enabled" if cfg["enabled"] and channels else f"{E['DISABLED']} Disabled", inline=True)
        embed.add_field(name="Action", value=cfg["action"].upper(), inline=True)
        embed.add_field(name="Total caught", value=str(cfg.get("total_moderated", 0)), inline=True)
        embed.add_field(
            name="Honeypot channel(s)",
            value="\n".join(c.mention for c in channels) if channels else "Not configured",
            inline=True,
        )
        embed.add_field(name="Log channel", value=log_channel.mention if log_channel else "Not set", inline=True)
        embed.add_field(
            name="Experiments",
            value=(
                f"Timeout-first: {E['ENABLED'] if cfg.get('timeout_first') else E['DISABLED']} · "
                f"Forward msg: {E['ENABLED'] if cfg.get('forward_message') else E['DISABLED']} · "
                f"DM user: {E['ENABLED'] if cfg.get('dm_user', True) else E['DISABLED']}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Commands",
            value=(
                "`honeypot setup` · `honeypot addchannel` · `honeypot removechannel` · "
                "`honeypot disable` · `honeypot action` · `honeypot setlog` · "
                "`honeypot whitelist` · `honeypot experiments` · `honeypot config`"
            ),
            inline=False,
        )
        await ctx.send(embed=embed)

    @honeypot.command(name="setup", description="Create and enable a honeypot channel.")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True, kick_members=True)
    async def setup_honeypot(
        self,
        ctx: commands.Context,
        action: str = "kick",
        log_channel: Optional[discord.TextChannel] = None,
    ):
        action = action.lower()
        if action not in ("kick", "ban", "softban", "disabled"):
            return await ctx.send(
                "Action must be `kick`, `ban`, `softban`, or `disabled`.",
                ephemeral=True,
            )
        if action == "ban" and not ctx.guild.me.guild_permissions.ban_members:
            return await ctx.send("I need **Ban Members** permission for the ban action.", ephemeral=True)

        cfg = self._guild_cfg(ctx.guild.id)
        overwrites = {
            ctx.guild.default_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
            ctx.guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_channels=True, manage_messages=True,
            ),
        }
        try:
            channel = await ctx.guild.create_text_channel(
                "honeypot",
                topic=f"{E['WARNING']} Decoy channel — posting here will result in automatic moderation.",
                overwrites=overwrites,
                reason=f"Honeypot setup by {ctx.author}",
            )
        except discord.Forbidden:
            return await ctx.send("I couldn't create the channel. Check my **Manage Channels** permission.", ephemeral=True)
        except discord.HTTPException as e:
            return await ctx.send(f"Discord error: `{e}`", ephemeral=True)

        if int(channel.id) not in [int(c) for c in cfg.get("channels", [])]:
            cfg.setdefault("channels", []).append(channel.id)
        cfg.update({
            "enabled": True,
            "action": action,
            "log_channel_id": log_channel.id if log_channel else cfg.get("log_channel_id"),
        })
        self._put_cfg(ctx.guild.id, cfg)

        embed = discord.Embed(
            title=f"{HONEYPOT_EMOJI} Honeypot Enabled",
            colour=discord.Colour(0x000000),
            description=f"Honeypot channel created: {channel.mention}\nAction: **{action.upper()}**",
        )
        embed.add_field(name="Log channel", value=log_channel.mention if log_channel else "Not set", inline=True)
        embed.add_field(
            name="Next steps",
            value=(
                "• Use `honeypot addchannel` to add more decoy channels\n"
                "• Use `honeypot experiments` to enable timeout-first / message forwarding\n"
                "• Use `honeypot setlog` to configure a moderation log"
            ),
            inline=False,
        )
        await ctx.send(embed=embed)

    @honeypot.command(name="addchannel", description="Add an additional honeypot channel.")
    @commands.has_guild_permissions(manage_guild=True)
    @commands.bot_has_guild_permissions(manage_channels=True)
    async def add_channel(self, ctx: commands.Context, channel: Optional[discord.TextChannel] = None):
        cfg = self._guild_cfg(ctx.guild.id)
        if channel is None:
            # Create new
            overwrites = {
                ctx.guild.default_role: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                ),
                ctx.guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True,
                    manage_channels=True, manage_messages=True,
                ),
            }
            try:
                channel = await ctx.guild.create_text_channel(
                    f"honeypot-{len(cfg.get('channels', [])) + 1}",
                    topic=f"{E['WARNING']} Decoy channel — posting here will result in automatic moderation.",
                    overwrites=overwrites,
                    reason=f"Honeypot channel added by {ctx.author}",
                )
            except discord.Forbidden:
                return await ctx.send("Missing **Manage Channels** permission.", ephemeral=True)
        channels = [int(c) for c in cfg.get("channels", [])]
        if channel.id in channels:
            return await ctx.send(f"{channel.mention} is already a honeypot channel.", ephemeral=True)
        channels.append(channel.id)
        cfg["channels"] = channels
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{E['SUCCESS']} Added {channel.mention} as a honeypot channel. ({len(channels)} total)")

    @honeypot.command(name="removechannel", description="Remove a honeypot channel.")
    @commands.has_guild_permissions(manage_guild=True)
    async def remove_channel(self, ctx: commands.Context, channel: discord.TextChannel):
        cfg = self._guild_cfg(ctx.guild.id)
        channels = [int(c) for c in cfg.get("channels", [])]
        if channel.id not in channels:
            return await ctx.send(f"{channel.mention} is not a honeypot channel.", ephemeral=True)
        channels.remove(channel.id)
        cfg["channels"] = channels
        cfg.get("warning_msg_ids", {}).pop(str(channel.id), None)
        cfg.get("moderated_counts", {}).pop(str(channel.id), None)
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{E['SUCCESS']} Removed {channel.mention} from honeypot channels. ({len(channels)} remaining)")

    @honeypot.command(name="disable", description="Disable honeypot monitoring.")
    @commands.has_guild_permissions(manage_guild=True)
    async def disable_honeypot(self, ctx: commands.Context):
        cfg = self._guild_cfg(ctx.guild.id)
        cfg["enabled"] = False
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} Honeypot monitoring has been **disabled**.")

    @honeypot.command(name="action", description="Set the honeypot action.")
    @commands.has_guild_permissions(manage_guild=True)
    async def set_action(self, ctx: commands.Context, action: str):
        action = action.lower()
        if action not in ("kick", "ban", "softban", "disabled"):
            return await ctx.send("Choose: `kick`, `ban`, `softban`, or `disabled`.", ephemeral=True)
        if action == "ban" and not ctx.guild.me.guild_permissions.ban_members:
            return await ctx.send("I need **Ban Members** permission for the ban action.", ephemeral=True)
        cfg = self._guild_cfg(ctx.guild.id)
        cfg["action"] = action
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} Honeypot action set to **{action.upper()}**.")

    @honeypot.command(name="setlog", description="Set the honeypot moderation log channel.")
    @commands.has_guild_permissions(manage_guild=True)
    async def set_log(self, ctx: commands.Context, channel: discord.TextChannel):
        cfg = self._guild_cfg(ctx.guild.id)
        cfg["log_channel_id"] = channel.id
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} Honeypot logs will be sent to {channel.mention}.")

    @honeypot.command(name="whitelist", description="Whitelist a member or role from honeypot actions.")
    @commands.has_guild_permissions(manage_guild=True)
    async def whitelist(self, ctx: commands.Context, target: str):
        raw_id = target.strip().strip("<@&!>")
        if not raw_id.isdigit():
            return await ctx.send("Provide a valid member or role mention/ID.", ephemeral=True)
        target_id = int(raw_id)
        member = ctx.guild.get_member(target_id)
        role = ctx.guild.get_role(target_id)
        if member is None and role is None:
            return await ctx.send("Couldn't find that member or role.", ephemeral=True)
        target_obj = role or member
        cfg = self._guild_cfg(ctx.guild.id)
        key = "whitelist_roles" if role is not None else "whitelist_users"
        values = set(int(x) for x in cfg.get(key, []))
        if target_id in values:
            values.remove(target_id)
            status = "removed from"
        else:
            values.add(target_id)
            status = "added to"
        cfg[key] = sorted(values)
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} {target_obj.mention} {status} the honeypot whitelist.")

    @honeypot.command(
        name="experiments",
        description="Toggle advanced honeypot experiments (timeout-first, forward-message, dm-user).",
    )
    @commands.has_guild_permissions(manage_guild=True)
    async def experiments(
        self,
        ctx: commands.Context,
        timeout_first: Optional[bool] = None,
        forward_message: Optional[bool] = None,
        dm_user: Optional[bool] = None,
        no_warning_msg: Optional[bool] = None,
    ):
        cfg = self._guild_cfg(ctx.guild.id)
        changed = []
        if timeout_first is not None:
            cfg["timeout_first"] = timeout_first
            changed.append(f"Timeout-first: {E['ENABLED'] if timeout_first else E['DISABLED']}")
        if forward_message is not None:
            cfg["forward_message"] = forward_message
            changed.append(f"Forward message: {E['ENABLED'] if forward_message else E['DISABLED']}")
        if dm_user is not None:
            cfg["dm_user"] = dm_user
            changed.append(f"DM user: {E['ENABLED'] if dm_user else E['DISABLED']}")
        if no_warning_msg is not None:
            cfg["no_warning_msg"] = no_warning_msg
            changed.append(f"Warning message: {E['DISABLED'] if no_warning_msg else E['ENABLED']}")
        if not changed:
            embed = discord.Embed(title=f"{HONEYPOT_EMOJI} Honeypot Experiments", colour=discord.Colour(0x000000))
            embed.add_field(name="Timeout-first", value=E["ENABLED"] if cfg.get("timeout_first") else E["DISABLED"], inline=True)
            embed.add_field(name="Forward message", value=E["ENABLED"] if cfg.get("forward_message") else E["DISABLED"], inline=True)
            embed.add_field(name="DM user", value=E["ENABLED"] if cfg.get("dm_user", True) else E["DISABLED"], inline=True)
            embed.add_field(name="Warning msg", value=E["DISABLED"] if cfg.get("no_warning_msg") else E["ENABLED"], inline=True)
            embed.set_footer(text="Use /honeypot experiments timeout_first:true to toggle")
            return await ctx.send(embed=embed)
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} Experiments updated:\n" + "\n".join(changed))

    @honeypot.command(name="config", description="Show the full honeypot configuration.")
    @commands.has_guild_permissions(manage_guild=True)
    async def show_config(self, ctx: commands.Context):
        cfg = self._guild_cfg(ctx.guild.id)
        channels = [
            ctx.guild.get_channel(int(c)) for c in cfg.get("channels", []) if c
        ]
        channels = [c for c in channels if c]
        log_channel = ctx.guild.get_channel(cfg.get("log_channel_id") or 0)

        embed = discord.Embed(title=f"{HONEYPOT_EMOJI} Honeypot Configuration", colour=discord.Colour(0x000000))
        embed.add_field(name="Enabled", value=E["ENABLED"] if cfg["enabled"] else E["DISABLED"], inline=True)
        embed.add_field(name="Action", value=cfg["action"].upper(), inline=True)
        embed.add_field(name="Total caught", value=str(cfg.get("total_moderated", 0)), inline=True)
        embed.add_field(
            name="Honeypot channels",
            value="\n".join(c.mention for c in channels) if channels else "None",
            inline=False,
        )
        embed.add_field(name="Log channel", value=log_channel.mention if log_channel else "Not set", inline=True)
        embed.add_field(
            name="Whitelist",
            value=f"{len(cfg.get('whitelist_users', []))} users · {len(cfg.get('whitelist_roles', []))} roles",
            inline=True,
        )
        embed.add_field(
            name="Experiments",
            value=(
                f"Timeout-first: {E['ENABLED'] if cfg.get('timeout_first') else E['DISABLED']}\n"
                f"Forward message: {E['ENABLED'] if cfg.get('forward_message') else E['DISABLED']}\n"
                f"DM user: {E['ENABLED'] if cfg.get('dm_user', True) else E['DISABLED']}\n"
                f"Warning message: {E['DISABLED'] if cfg.get('no_warning_msg') else E['ENABLED']}"
            ),
            inline=False,
        )
        await ctx.send(embed=embed, ephemeral=True)

    @honeypot.command(name="stats", description="Show per-channel honeypot catch statistics.")
    @commands.has_guild_permissions(manage_guild=True)
    async def stats(self, ctx: commands.Context):
        cfg = self._guild_cfg(ctx.guild.id)
        counts = cfg.get("moderated_counts", {})
        lines = []
        for cid, count in counts.items():
            ch = ctx.guild.get_channel(int(cid))
            name = ch.mention if ch else f"<#{cid}>"
            lines.append(f"{name}: **{count}** caught")
        embed = discord.Embed(
            title=f"{HONEYPOT_EMOJI} Honeypot Statistics",
            colour=discord.Colour(0x000000),
            description="\n".join(lines) if lines else "No moderation events recorded yet.",
        )
        embed.add_field(name="Total caught (all channels)", value=str(cfg.get("total_moderated", 0)), inline=False)
        await ctx.send(embed=embed)

    @honeypot.command(name="resetstats", description="Reset honeypot catch statistics.")
    @commands.has_guild_permissions(administrator=True)
    async def reset_stats(self, ctx: commands.Context):
        cfg = self._guild_cfg(ctx.guild.id)
        cfg["moderated_counts"] = {}
        cfg["total_moderated"] = 0
        cfg["warning_msg_ids"] = {}
        self._put_cfg(ctx.guild.id, cfg)
        await ctx.send(f"{HONEYPOT_EMOJI} Honeypot statistics have been reset.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Honeypot(bot))
