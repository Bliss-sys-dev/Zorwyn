import logging as _logging
import discord
from discord.ext import commands
from discord.ui import (
    LayoutView, Container, Section, TextDisplay,
    Separator, Thumbnail
)
import asyncio
import time
from collections import defaultdict
from datetime import timedelta

from .antinuke_core import (
    ACCENT_COLOR, OWNER_IDS, E, DBManager, FILTER_META, PUNISHMENT_META,
    MAX_TIMEOUT_MIN, DEFAULT_TIMEOUT_MIN,
    is_whitelisted, is_filter_enabled,
    get_punishment, get_log_channel,
    get_limit, get_settings, record_incident, fmt_seconds, fmt_minutes,
    get_panic, save_panic, AUTO_PANIC_WINDOW,
)

# (guild_id, actor_id, filter_key) -> timestamps of recent offences
_hits: dict = defaultdict(list)
# dedupe_key -> last seen. Some actions raise two gateway events (for example
# an audit-log entry AND a member/guild update); they must count once.
_recent: dict = {}
DEDUPE_SECONDS = 2.0


def _is_duplicate(key, now: float) -> bool:
    if key is None:
        return False
    if len(_recent) > 2000:
        for k in [k for k, t in _recent.items() if now - t > 30]:
            _recent.pop(k, None)
    last = _recent.get(key)
    _recent[key] = now
    return last is not None and now - last < DEDUPE_SECONDS


def _register_hit(key, limit: int, window: int, now: float) -> tuple[bool, int]:
    """Record one offence. Returns (limit_reached, hits_in_window)."""
    timeline = [t for t in _hits[key] if now - t <= window]
    timeline.append(now)
    if len(timeline) >= limit:
        _hits.pop(key, None)          # start fresh after punishing
        return True, len(timeline)
    _hits[key] = timeline
    if len(_hits) > 5000:
        for k in [k for k, tl in _hits.items() if not tl or now - tl[-1] > 600]:
            _hits.pop(k, None)
    return False, len(timeline)


async def execute_punishment(
    guild: discord.Guild,
    offender: discord.Member,
    punishment: str,
    reason: str,
    timeout_minutes: int = DEFAULT_TIMEOUT_MIN,
) -> tuple[bool, str]:
    """Apply the configured punishment and report the real outcome.

    Never silently report a punishment as successful when Discord rejected it.
    """
    try:
        if punishment == "ban":
            await guild.ban(
                offender,
                reason=f"[Antinuke] {reason}",
                delete_message_seconds=0,
            )
            return True, "Banned"
        if punishment == "kick":
            await offender.kick(reason=f"[Antinuke] {reason}")
            return True, "Kicked"
        if punishment == "logonly":
            return True, "Logged only (no action taken)"
        if punishment == "timeout":
            minutes = max(1, min(int(timeout_minutes), MAX_TIMEOUT_MIN))
            await offender.timeout(
                timedelta(minutes=minutes), reason=f"[Antinuke] {reason}"
            )
            return True, f"Timed out for {fmt_minutes(minutes)}"
        if punishment == "stripstaff":
            dangerous = discord.Permissions(
                administrator=True, ban_members=True, kick_members=True,
                manage_guild=True, manage_roles=True, manage_channels=True,
                manage_webhooks=True, mention_everyone=True,
                manage_messages=True, manage_threads=True,
            )
            roles_to_remove = [
                role for role in offender.roles
                if role != guild.default_role
                and (role.permissions.value & dangerous.value)
            ]
            if not roles_to_remove:
                return False, "No elevated staff roles were available to remove"

            removed = []
            failed = []
            for role in roles_to_remove:
                try:
                    await offender.remove_roles(
                        role, reason=f"[Antinuke StripStaff] {reason}"
                    )
                    removed.append(role.name)
                    await asyncio.sleep(0.3)
                except (discord.Forbidden, discord.HTTPException) as exc:
                    failed.append(f"{role.name}: {exc}")

            if failed:
                summary = f"Partially stripped ({len(removed)}/{len(roles_to_remove)} roles removed)"
                return False, summary + "; failed: " + ", ".join(failed[:3])
            return True, f"Staff roles stripped ({len(removed)} removed)"

        return False, f"Unknown punishment configured: {punishment!r}"
    except discord.Forbidden:
        return False, "Failed: Discord denied the action (check bot permissions and role hierarchy)"
    except discord.HTTPException as exc:
        return False, f"Failed: Discord API error ({exc})"


async def send_log(
    bot, guild, action: str, offender, reason: str, punishment: str,
    filter_key: str = None, trigger: str = None, dm_owner: bool = False,
):
    db = await DBManager().connect()
    channel = await get_log_channel(db, guild)
    if not channel and not dm_owner:
        return

    offender_mention = offender.mention if hasattr(offender, 'mention') else str(offender)
    offender_id = offender.id if hasattr(offender, 'id') else 'Unknown'

    body = (
        f"**Action:** `{action}`\n"
        + (f"**Filter:** {FILTER_META.get(filter_key, filter_key)}\n" if filter_key else "")
        + f"**Offender:** {offender_mention} (`{offender_id}`)\n"
        + f"**Reason:** {reason}\n"
        + (f"**Trigger:** {trigger}\n" if trigger else "")
        + f"**Punishment Outcome:** `{punishment}`\n"
        + f"**Time:** <t:{int(time.time())}:F>"
    )

    section = Section(
        TextDisplay(f"# {E('SHIELD')}  Antinuke Triggered\n{body}"),
        accessory=Thumbnail(
            media=discord.UnfurledMediaItem(
                url=offender.display_avatar.url if hasattr(offender, 'display_avatar') else bot.user.display_avatar.url
            ),
            description="Offender"
        )
    )

    container = Container(
        section,
        Separator(),
        TextDisplay(f"-# {guild.name} • Antinuke Log System"),
        accent_color=ACCENT_COLOR
    )

    view = LayoutView(timeout=None)
    view.add_item(container)

    if channel:
        try:
            await channel.send(view=view)
        except (discord.Forbidden, discord.HTTPException):
            pass

    if dm_owner:
        try:
            owner = guild.owner or await bot.fetch_user(guild.owner_id)
            dm_view = LayoutView(timeout=None)
            dm_view.add_item(Container(
                TextDisplay(f"# {E('WARN')}  Antinuke alert · {guild.name}\n{body}"),
                accent_color=ACCENT_COLOR,
            ))
            await owner.send(view=dm_view)
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            pass


async def fetch_audit_actor(
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: int = None,
    wait: float = 0.7
):
    await asyncio.sleep(wait)
    try:
        async for entry in guild.audit_logs(limit=5, action=action):
            if (time.time() - entry.created_at.timestamp()) > 15:
                continue
            if target_id and entry.target and entry.target.id != target_id:
                continue
            return entry.user
    except (discord.Forbidden, discord.HTTPException):
        return None
    return None


async def send_notice(bot, guild: discord.Guild, title: str, body: str, dm_owner: bool = False):
    """Generic log-channel (and optional owner DM) notice."""
    db = await DBManager().connect()
    channel = await get_log_channel(db, guild)

    def make():
        v = LayoutView(timeout=None)
        v.add_item(Container(
            TextDisplay(f"# {title}\n{body}"),
            Separator(),
            TextDisplay(f"-# {guild.name} • Antinuke"),
            accent_color=ACCENT_COLOR,
        ))
        return v

    if channel:
        try:
            await channel.send(view=make())
        except (discord.Forbidden, discord.HTTPException):
            pass
    if dm_owner:
        try:
            owner = guild.owner or await bot.fetch_user(guild.owner_id)
            await owner.send(view=make())
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            pass


# --------------------------------------------------------------------------- #
#  Panic mode: lock every channel for @everyone, restore it later exactly
# --------------------------------------------------------------------------- #

PANIC_PERMS = ("send_messages", "send_messages_in_threads")
_panic_busy: set = set()


def _lockable_channels(guild: discord.Guild) -> list:
    return list(guild.text_channels) + list(getattr(guild, "forums", []))


async def activate_panic(bot, guild: discord.Guild, reason: str) -> tuple[str, int, int]:
    """Lock the server. Returns (state, locked, failed); state is
    'done', 'already' or 'busy'."""
    if guild.id in _panic_busy:
        return "busy", 0, 0
    db = await DBManager().connect()
    current = await get_panic(db, guild.id)
    if current["active"]:
        return "already", len(current["locked"]), 0

    _panic_busy.add(guild.id)
    locked: dict = {}
    failed = 0
    since = int(time.time())
    try:
        await save_panic(db, guild.id, True, since, reason, locked)
        everyone = guild.default_role
        for i, ch in enumerate(_lockable_channels(guild)):
            ow = ch.overwrites_for(everyone)
            prior = {p: getattr(ow, p) for p in PANIC_PERMS}
            if all(v is False for v in prior.values()):
                continue                      # already locked by the server itself
            for p in PANIC_PERMS:
                setattr(ow, p, False)
            try:
                await ch.set_permissions(
                    everyone, overwrite=ow, reason=f"[Antinuke Panic] {reason}"
                )
                locked[str(ch.id)] = prior
            except (discord.Forbidden, discord.HTTPException):
                failed += 1
            if i % 15 == 14:
                await save_panic(db, guild.id, True, since, reason, locked)
            await asyncio.sleep(0.25)

        try:   # also pause invites where the library/API supports it
            await guild.edit(invites_disabled=True, reason=f"[Antinuke Panic] {reason}")
            locked["__invites__"] = True
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        await save_panic(db, guild.id, True, since, reason, locked)
    finally:
        _panic_busy.discard(guild.id)
    return "done", len([k for k in locked if k != "__invites__"]), failed


async def deactivate_panic(bot, guild: discord.Guild) -> tuple[str, int]:
    """Unlock everything panic mode locked. Returns (state, restored)."""
    if guild.id in _panic_busy:
        return "busy", 0
    db = await DBManager().connect()
    current = await get_panic(db, guild.id)
    if not current["active"]:
        return "inactive", 0

    _panic_busy.add(guild.id)
    restored = 0
    try:
        everyone = guild.default_role
        for cid, prior in current["locked"].items():
            if cid == "__invites__":
                continue
            ch = guild.get_channel(int(cid))
            if ch is None:
                continue
            ow = ch.overwrites_for(everyone)
            for p in PANIC_PERMS:
                setattr(ow, p, prior.get(p))
            try:
                await ch.set_permissions(
                    everyone, overwrite=None if ow.is_empty() else ow,
                    reason="[Antinuke Panic] Lockdown lifted"
                )
                restored += 1
            except (discord.Forbidden, discord.HTTPException):
                pass
            await asyncio.sleep(0.25)
        if current["locked"].get("__invites__"):
            try:
                await guild.edit(invites_disabled=False, reason="[Antinuke Panic] Lockdown lifted")
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        await save_panic(db, guild.id, False, None, None, {})
    finally:
        _panic_busy.discard(guild.id)
    return "done", restored


async def _auto_panic_check(bot, guild: discord.Guild, settings: dict):
    """Lock the server when several incidents land inside a short window."""
    if not settings["auto_panic"]:
        return
    db = await DBManager().connect()
    since = int(time.time()) - AUTO_PANIC_WINDOW
    async with db.execute(
        "SELECT COUNT(*) FROM antinuke_incidents WHERE guild_id = ? AND ts >= ?",
        (guild.id, since)
    ) as cur:
        recent = (await cur.fetchone())[0]
    if recent < settings["panic_threshold"]:
        return
    state, locked, failed = await activate_panic(
        bot, guild, f"Auto-panic: {recent} incidents in {AUTO_PANIC_WINDOW}s"
    )
    if state == "done":
        await send_notice(
            bot, guild, f"{E('LOCK')}  Auto-Panic Activated",
            f"**{recent}** antinuke incidents in {AUTO_PANIC_WINDOW}s, so the server was locked.\n"
            f"**Channels locked:** {locked}" + (f" · **failed:** {failed}" if failed else "") +
            "\nRun the panic command with `off` when it is safe.",
            dm_owner=settings["dm_owner"],
        )


# --------------------------------------------------------------------------- #
#  Auto-restore: rebuild what an offender deleted
# --------------------------------------------------------------------------- #

# (guild_id, actor_id, filter_key) -> [(timestamp, kind, snapshot object)]
_restore_queue: dict = defaultdict(list)


def _queue_restore(key, kind: str, obj, now: float):
    q = [e for e in _restore_queue[key] if now - e[0] <= 600][-49:]
    q.append((now, kind, obj))
    _restore_queue[key] = q


async def _restore_items(guild: discord.Guild, items: list) -> tuple[list, list]:
    ok, bad = [], []
    for _, kind, obj in items:
        try:
            if kind == "channel":
                new = await obj.clone(reason="[Antinuke Restore] Deleted by a flagged user")
                try:
                    await new.edit(position=obj.position)
                except (discord.Forbidden, discord.HTTPException):
                    pass
                ok.append(f"#{obj.name}")
            elif kind == "role" and not obj.managed:
                new = await guild.create_role(
                    name=obj.name, permissions=obj.permissions, colour=obj.colour,
                    hoist=obj.hoist, mentionable=obj.mentionable,
                    reason="[Antinuke Restore] Deleted by a flagged user",
                )
                try:
                    await new.edit(position=obj.position)
                except (discord.Forbidden, discord.HTTPException):
                    pass
                ok.append(f"@{obj.name}")
        except (discord.Forbidden, discord.HTTPException) as exc:
            bad.append(f"{getattr(obj, 'name', '?')}: {exc}")
        await asyncio.sleep(0.5)
    return ok, bad


# --------------------------------------------------------------------------- #
#  Raid shield: join floods and brand-new accounts
# --------------------------------------------------------------------------- #

_joins: dict = defaultdict(list)       # guild_id -> [(ts, member_id)]
_raid_until: dict = {}                 # guild_id -> ts until which every joiner is hit
RAID_LOCKDOWN_SECONDS = 60


async def handle_join(bot, member: discord.Member):
    if member.bot:
        return                          # covered by the Bot Add filter
    guild = member.guild
    if member.id in OWNER_IDS or member.id == guild.owner_id:
        return

    db = await DBManager().connect()
    async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild.id,)) as cur:
        row = await cur.fetchone()
    if not row or not row[0]:
        return
    settings = await get_settings(db, guild.id)
    if not settings["raid_enabled"]:
        return
    async with db.execute(
        "SELECT 1 FROM extraowners WHERE guild_id = ? AND owner_id = ?", (guild.id, member.id)
    ) as cur:
        if await cur.fetchone():
            return

    now = time.time()
    action = settings["raid_action"]
    tmin = settings["timeout_minutes"]

    async def hit(m, why):
        ok, outcome = await execute_punishment(guild, m, action, why, timeout_minutes=tmin)
        try:
            await record_incident(db, guild.id, m.id, "raid", why, action, ok, outcome)
        except Exception as exc:
            print(f"[AntiNuke] could not record raid incident: {exc}")
        return ok, outcome

    # 1) account-age gate
    min_age = settings["raid_min_age"]
    if min_age > 0:
        age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
        if age_days < min_age:
            ok, outcome = await hit(member, f"Account younger than {min_age} day(s)")
            await send_notice(
                bot, guild, f"{E('SHIELD')}  Raid Shield · New Account",
                f"{member.mention} (`{member.id}`) is **{age_days:.1f}** day(s) old "
                f"(minimum {min_age}).\n**Outcome:** `{outcome if ok else 'NOT APPLIED: ' + outcome}`",
                dm_owner=settings["dm_owner"],
            )
            return

    # 2) already inside a raid lockdown window: hit every joiner
    if now < _raid_until.get(guild.id, 0):
        await hit(member, "Joined during an active raid")
        return

    # 3) join-flood detection
    window = settings["raid_window"]
    tl = [(t, i) for t, i in _joins[guild.id] if now - t <= window]
    tl.append((now, member.id))
    _joins[guild.id] = tl
    if len(_joins) > 2000:
        for g in [g for g, v in _joins.items() if not v or now - v[-1][0] > 600]:
            _joins.pop(g, None)
    if len(tl) < settings["raid_joins"]:
        return

    _raid_until[guild.id] = now + RAID_LOCKDOWN_SECONDS
    _joins[guild.id] = []
    done = failed = 0
    for _, mid in tl:
        m = guild.get_member(mid)
        if not m or m.bot:
            continue
        ok, _ = await hit(m, f"Part of a join flood ({len(tl)} joins in {fmt_seconds(window)})")
        done += 1 if ok else 0
        failed += 0 if ok else 1
        await asyncio.sleep(0.3)

    await send_notice(
        bot, guild, f"{E('WARN')}  Raid Detected",
        f"**{len(tl)}** members joined within {fmt_seconds(window)}.\n"
        f"**Action:** `{PUNISHMENT_META[action][0]}` · **applied:** {done}"
        + (f" · **failed:** {failed}" if failed else "")
        + f"\nEvery new joiner is also hit for the next {RAID_LOCKDOWN_SECONDS}s.",
        dm_owner=settings["dm_owner"],
    )
    if settings["auto_panic"]:
        state, locked, _f = await activate_panic(bot, guild, "Auto-panic: raid detected")
        if state == "done":
            await send_notice(
                bot, guild, f"{E('LOCK')}  Auto-Panic Activated",
                f"Raid detected, **{locked}** channels locked.", dm_owner=settings["dm_owner"],
            )


async def handle_violation(
    bot, guild: discord.Guild, actor,
    filter_key: str, action_text: str, dedupe_key=None, extra: dict = None
):
    """extra (optional):
        restore_kind / restore : "channel"/"role" snapshot to rebuild if the
                                  offender gets punished
        remove_bot             : id of a bot to kick when the offender is punished
    """
    if not actor:
        return
    if actor.bot and actor.id == bot.user.id:
        return

    db = await DBManager().connect()

    if not await is_filter_enabled(db, guild.id, filter_key):
        return

    if actor.id in OWNER_IDS or actor.id == guild.owner_id:
        return

    member = guild.get_member(actor.id)
    if not member:
        return

    # Pass the member's roles so role whitelists actually work.
    if await is_whitelisted(
        db, guild.id, actor.id, filter_key,
        role_ids=[r.id for r in member.roles if r != guild.default_role]
    ):
        return

    async with db.execute(
        "SELECT 1 FROM extraowners WHERE guild_id = ? AND owner_id = ?",
        (guild.id, actor.id)
    ) as cur:
        if await cur.fetchone():
            return

    now = time.time()
    if _is_duplicate(
        (guild.id, actor.id, filter_key, dedupe_key) if dedupe_key is not None else None, now
    ):
        return

    settings = await get_settings(db, guild.id)
    key = (guild.id, actor.id, filter_key)
    if extra and extra.get("restore") is not None and settings["auto_restore"]:
        _queue_restore(key, extra.get("restore_kind", "channel"), extra["restore"], now)

    limit, window = await get_limit(db, guild.id, filter_key)
    reached, hits = _register_hit(key, limit, window, now)
    if not reached:
        return

    punishment = await get_punishment(db, guild.id, filter_key)
    succeeded, outcome = await execute_punishment(
        guild, member, punishment, action_text,
        timeout_minutes=settings["timeout_minutes"],
    )
    shown = outcome if succeeded else f"NOT APPLIED: {outcome}"

    trigger = (
        "first action" if limit <= 1
        else f"{hits}/{limit} actions within {fmt_seconds(window)}"
    )
    try:
        await record_incident(
            db, guild.id, member.id, filter_key, action_text,
            punishment, succeeded, outcome
        )
    except Exception as exc:  # never let bookkeeping stop a punishment
        print(f"[AntiNuke] could not record incident: {exc}")

    await send_log(
        bot, guild, action_text, member, action_text, shown,
        filter_key=filter_key, trigger=trigger, dm_owner=settings["dm_owner"],
    )

    # Lock the server first if this is part of a bigger attack.
    if settings["auto_panic"]:
        asyncio.create_task(_auto_panic_check(bot, guild, settings))

    notes = []
    if extra and extra.get("remove_bot"):
        bot_member = guild.get_member(extra["remove_bot"])
        if bot_member:
            try:
                await bot_member.kick(reason="[Antinuke] Bot added by a flagged user")
                notes.append(f"Removed bot **{bot_member}**")
            except (discord.Forbidden, discord.HTTPException) as exc:
                notes.append(f"Could not remove bot **{bot_member}**: {exc}")

    items = [e for e in _restore_queue.pop(key, []) if now - e[0] <= max(window, 30)]
    if items and settings["auto_restore"]:
        ok, bad = await _restore_items(guild, items)
        if ok:
            notes.append("Restored: " + ", ".join(f"`{n}`" for n in ok[:10]))
            if any(n.startswith("@") for n in ok):
                notes.append("Role members must be re-assigned manually")
        if bad:
            notes.append("Could not restore: " + "; ".join(bad[:3]))

    if notes:
        await send_notice(
            bot, guild, f"{E('RECOVERY')}  Antinuke Recovery",
            "\n".join(f"{E('ARROW')} {n}" for n in notes),
        )


class AntiNukeModules(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self.db_manager = DBManager()
        self.db = None
        self.bot.loop.create_task(self._init())

    async def _init(self):
        self.db = await self.db_manager.connect()

    @commands.Cog.listener()
    async def on_member_join(self, member):
        try:
            await handle_join(self.bot, member)
        except Exception as exc:   # a raid-shield bug must never break joins
            print(f"[AntiNuke] raid shield error: {exc}")

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):
        actor = await fetch_audit_actor(guild, discord.AuditLogAction.ban, user.id)
        await handle_violation(self.bot, guild, actor, "ban", f"Banned {user}")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        actor = await fetch_audit_actor(member.guild, discord.AuditLogAction.kick, member.id)
        if actor:
            await handle_violation(self.bot, member.guild, actor, "kick", f"Kicked {member}")

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        guild = entry.guild
        actor = entry.user
        if not actor or actor.id == self.bot.user.id:
            return

        action = entry.action

        if action == discord.AuditLogAction.member_prune:
            await handle_violation(self.bot, guild, actor, "prune", "Member prune executed")

        elif action == discord.AuditLogAction.webhook_create:
            await handle_violation(self.bot, guild, actor, "webhookcr", "Webhook created")
        elif action == discord.AuditLogAction.webhook_delete:
            await handle_violation(self.bot, guild, actor, "webhookdl", "Webhook deleted")
        elif action == discord.AuditLogAction.webhook_update:
            await handle_violation(self.bot, guild, actor, "webhookup", "Webhook updated")

        elif action == discord.AuditLogAction.bot_add:
            await handle_violation(
                self.bot, guild, actor, "botadd", f"Added bot {entry.target}",
                extra={"remove_bot": getattr(entry.target, "id", None)}
            )

        elif action == discord.AuditLogAction.guild_update:
            await handle_violation(
                self.bot, guild, actor, "serverup", "Server settings updated",
                dedupe_key="guild"
            )

        elif action == discord.AuditLogAction.member_role_update:
            if entry.target and entry.target.id != actor.id:
                await handle_violation(
                    self.bot, guild, actor, "memup", f"Updated roles for {entry.target}",
                    dedupe_key=entry.target.id
                )

    @commands.Cog.listener()
    async def on_guild_role_create(self, role):
        actor = await fetch_audit_actor(role.guild, discord.AuditLogAction.role_create, role.id)
        await handle_violation(self.bot, role.guild, actor, "rlcr", f"Created role {role.name}")

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        actor = await fetch_audit_actor(role.guild, discord.AuditLogAction.role_delete, role.id)
        await handle_violation(
            self.bot, role.guild, actor, "rldl", f"Deleted role {role.name}",
            extra={"restore_kind": "role", "restore": role}
        )


    @commands.Cog.listener()
    async def on_guild_role_update(self, before, after):
        if (before.permissions != after.permissions
                or before.name != after.name
                or before.color != after.color):
            actor = await fetch_audit_actor(
                after.guild, discord.AuditLogAction.role_update, after.id
            )
            await handle_violation(
                self.bot, after.guild, actor, "rlup", f"Updated role {after.name}"
            )

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        actor = await fetch_audit_actor(
            channel.guild, discord.AuditLogAction.channel_create, channel.id
        )
        await handle_violation(
            self.bot, channel.guild, actor, "chcr", f"Created channel #{channel.name}"
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        actor = await fetch_audit_actor(
            channel.guild, discord.AuditLogAction.channel_delete, channel.id
        )
        await handle_violation(
            self.bot, channel.guild, actor, "chdl", f"Deleted channel #{channel.name}",
            extra={"restore_kind": "channel", "restore": channel}
        )

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before, after):
        if before.name == after.name and before.overwrites == after.overwrites:
            return
        actor = await fetch_audit_actor(
            after.guild, discord.AuditLogAction.channel_update, after.id
        )
        await handle_violation(
            self.bot, after.guild, actor, "chup", f"Updated channel #{after.name}"
        )

    @commands.Cog.listener()
    async def on_member_update(self, before, after):
        before_roles = set(before.roles)
        after_roles = set(after.roles)
        removed = before_roles - after_roles
        added = after_roles - before_roles

        if not removed and not added:
            return

        changed_roles = removed | added
        important = any(
            r.permissions.administrator or r.permissions.ban_members
            or r.permissions.kick_members or r.permissions.manage_guild
            or r.permissions.manage_roles or r.permissions.manage_channels
            for r in changed_roles
        )
        if not important:
            return

        actor = await fetch_audit_actor(
            after.guild, discord.AuditLogAction.member_role_update, after.id
        )
        if not actor or actor.id == after.id:
            return
        await handle_violation(
            self.bot, after.guild, actor, "memup",
            f"Changed staff roles for {after}",
            dedupe_key=after.id
        )

    @commands.Cog.listener()
    async def on_guild_update(self, before, after):
        if (before.name == after.name
                and before.icon == after.icon
                and before.vanity_url_code == after.vanity_url_code
                and before.banner == after.banner):
            return
        actor = await fetch_audit_actor(after, discord.AuditLogAction.guild_update)
        await handle_violation(
            self.bot, after, actor, "serverup", "Server settings updated",
            dedupe_key="guild"
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if not (message.mention_everyone or "@everyone" in message.content or "@here" in message.content):
            return

        # The 3-in-10s default now lives in the per-filter limit, so the
        # threshold is configurable like every other filter.
        await handle_violation(
            self.bot, message.guild, message.author, "meneve",
            "Mass @everyone / @here mention spam"
        )


async def setup(bot):
    await bot.add_cog(AntiNukeModules(bot))
