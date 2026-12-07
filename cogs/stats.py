import logging as _logging
import asyncio
import copy
import os
import platform
import re
import time

import discord
import psutil
from discord.ext import commands

from utils.ui import stats_paged_container, info_container, denied_container
from utils import emojis as E
from utils.jsonstore import atomic_write_json, read_json
from utils.config import DEVELOPER_ID, TEAM_IDS, OWNER_IDS, HOME_GUILD_ID, SUPPORT_SERVER

CONFIG_PATH = "data/stats_config.json"
LIVE_TTL    = 30     # seconds a partner lookup is reused (keeps Discord API calls low)

DEFAULT_CONFIG = {
    "team": {
        "Owner":     [],
        "Developer": [],
        "Staff":     [],
    },
    "partners":     [None] * 10,
    "partner_bots": [None] * 10,
}

MAX_PARTNER_BOTS = 10
MAX_PARTNERS     = 10


def _load_config() -> dict:
    data = read_json(CONFIG_PATH, lambda: copy.deepcopy(DEFAULT_CONFIG))
    if not isinstance(data, dict):
        data = copy.deepcopy(DEFAULT_CONFIG)
    for k, v in DEFAULT_CONFIG.items():
        data.setdefault(k, copy.deepcopy(v))
    team = data.setdefault("team", {})
    for role in ("Owner", "Developer", "Staff"):
        team.setdefault(role, [])
    while len(data["partners"]) < MAX_PARTNERS:
        data["partners"].append(None)
    while len(data.get("partner_bots", [])) < MAX_PARTNER_BOTS:
        data.setdefault("partner_bots", []).append(None)
    return data


def _save_config(cfg: dict):
    atomic_write_json(CONFIG_PATH, cfg)


def dev_only():
    async def predicate(ctx):
        if ctx.author.id in OWNER_IDS or await ctx.bot.is_owner(ctx.author):
            return True
        raise commands.NotOwner("Only the bot developer can use this.")
    return commands.check(predicate)


class Stats(commands.Cog):

    def __init__(self, bot):
        self.bot      = bot
        self.config   = _load_config()
        self._home_id = HOME_GUILD_ID or 0
        self._inv_cache: dict = {}          # invite code -> (time, data | None)
        self._snap_cache      = (0.0, None) # (time, partner snapshot)
        self._snap_lock       = asyncio.Lock()
        self._dirty           = False
        psutil.cpu_percent(interval=None)   # prime: later calls are non-blocking

    # ------------------------------------------------------------------ helpers
    def _slots(self) -> list:
        return self.config.setdefault("partners", [None] * MAX_PARTNERS)

    def _slot_ok(self, place: int) -> bool:
        return 1 <= place <= MAX_PARTNERS

    def _bot_slot_ok(self, place: int) -> bool:
        return 1 <= place <= MAX_PARTNER_BOTS

    @staticmethod
    def _invite_code(text: str) -> str:
        text = (text or "").strip().split("?")[0].rstrip("/")
        code = text.split("/")[-1]
        return code if re.fullmatch(r"[A-Za-z0-9-]{2,32}", code or "") else ""

    @staticmethod
    def _default_bot_invite(bot_id: int) -> str:
        return f"https://discord.com/oauth2/authorize?client_id={bot_id}&scope=bot%20applications.commands"

    # ------------------------------------------------------------------ events
    @commands.Cog.listener()
    async def on_ready(self):
        if self.config.get("_seeded"):
            return
        plan = [("Owner", DEVELOPER_ID), ("Developer", DEVELOPER_ID)] + [("Staff", i) for i in sorted(TEAM_IDS)]
        for role, uid in plan:
            lst = self.config["team"].setdefault(role, [])
            if any((m[2] if len(m) >= 3 else m[1]) == uid for m in lst):
                continue
            try:
                u = await self.bot.fetch_user(uid)
            except Exception as e:
                print(f"[stats] could not seed {role} {uid}: {e}")
                return
            lst.append([getattr(u, "global_name", None) or u.name, u.name, u.id])
        self.config["_seeded"] = True
        _save_config(self.config)

    # ------------------------------------------------------------------ formatters
    def _uptime(self) -> str:
        s = int(time.time() - self.bot.start_time)
        d, s = divmod(s, 86400)
        h, s = divmod(s, 3600)
        m, s = divmod(s, 60)
        return f"{d}d {h}h {m}m {s}s"

    @staticmethod
    def _fmt(n: int) -> str:
        if n >= 1_000_000:
            return f"{n/1_000_000:.1f}M"
        if n >= 1_000:
            return f"{n/1_000:.1f}K"
        return str(n)

    # ------------------------------------------------------------------ page builders
    def _build_bot_info(self, guild=None) -> str:
        # member_count can be None when GUILD_MEMBERS intent is off; guard with or 0
        total_users    = sum(g.member_count or 0 for g in self.bot.guilds)
        total_guilds   = len(self.bot.guilds)
        total_channels = sum(len(g.channels) for g in self.bot.guilds)
        uptime         = self._uptime()
        ws_ms          = round(self.bot.latency * 1000)

        proc      = psutil.Process()
        mem_mb    = proc.memory_info().rss / 1024 / 1024
        cpu_pct   = psutil.cpu_percent(interval=None)
        py_ver    = platform.python_version()
        dpy_ver   = discord.__version__
        shards    = self.bot.shard_count or 1
        cur_shard = getattr(guild, "shard_id", 0) if guild else 0
        total_cmd = len(list(self.bot.walk_commands()))
        os_str    = f"{platform.system()} {platform.release()}"

        body = (
            f"### {E.INFO}  General\n"
            f"> {E.INFO} **Servers :** `{self._fmt(total_guilds)}` {E.INFO} **Users :** `{self._fmt(total_users)}` {E.INFO} **Channels :** `{self._fmt(total_channels)}`\n"
            f"> {E.INFO} **Commands :** `{total_cmd}`\n"
            f"### {E.SYSTEM}  System\n"
            f"> {E.CPU} **CPU :** `{cpu_pct}%` {E.MEMORY} **RAM :** `{mem_mb:.1f} MB`\n"
            f"> {E.INFO} **OS :** `{os_str}` {E.INFO} **Python :** `{py_ver}` {E.INFO} **dpy :** `{dpy_ver}`\n"
            f"### {E.UPTIME}  Runtime\n"
            f"> {E.PING} **Latency :** `{ws_ms} ms` {E.SHARD_OK} **Shard :** `{cur_shard}/{shards}` {E.UPTIME} **Uptime :** `{uptime}`"
        )
        return body

    def _build_team_data(self) -> dict:
        out = {}
        for role in ("Owner", "Developer", "Staff"):
            members = self.config["team"].get(role, [])
            normalized = []
            for m in members:
                if len(m) == 2:
                    name, uid = m
                    normalized.append((name, name, uid))
                elif len(m) >= 3:
                    normalized.append((m[0], m[1], m[2]))
            out[role] = normalized
        return out

    # ---- live lookups -------------------------------------------------
    async def _fetch_invite(self, code: str):
        """Invite lookup with member counts. Works for servers Zorwyn is NOT in."""
        if not code:
            return None
        hit = self._inv_cache.get(code)
        if hit and time.time() - hit[0] < LIVE_TTL:
            return hit[1]
        data = None
        try:
            inv = await self.bot.fetch_invite(code, with_counts=True, with_expiration=True)
            g = inv.guild
            data = {
                "guild_id": getattr(g, "id", 0),
                "name":     getattr(g, "name", None),
                "members":  inv.approximate_member_count or 0,
                "expires":  inv.expires_at,
            }
        except (discord.NotFound, discord.HTTPException):
            data = None
        self._inv_cache[code] = (time.time(), data)
        return data

    async def _server_live(self, slot: dict) -> dict:
        gid     = slot.get("guild_id") or 0
        name    = slot.get("name") or "Unknown Server"
        members = slot.get("members", 0) or 0
        invite  = slot.get("invite", "")
        g = self.bot.get_guild(gid) if gid else None
        if g:                                    # Zorwyn is in it: exact + instant
            members = g.member_count or members
            if not slot.get("name_locked"):
                name = g.name
        else:                                    # not in it: use the invite link
            info = await self._fetch_invite(self._invite_code(invite))
            if info:
                members = info["members"] or members
                if not slot.get("name_locked") and info["name"]:
                    name = info["name"]
        if members != slot.get("members") or name != slot.get("name"):
            slot["members"], slot["name"] = members, name       # remember last known
            self._dirty = True
        return {"name": name, "invite": invite, "members": members}

    def _bot_entry(self, num: int, slot: dict) -> dict:
        bot_id = slot.get("bot_id", 0)
        name   = slot.get("name") or "Unknown bot"
        if not slot.get("name_locked"):
            u = self.bot.get_user(bot_id)
            if u:
                name = u.display_name
        return {
            "num": num, "name": name, "bot_id": bot_id,
            "invite": slot.get("invite") or self._default_bot_invite(bot_id),
        }

    async def _partner_snapshot(self) -> dict:
        async with self._snap_lock:
            ts, cached = self._snap_cache
            if cached and time.time() - ts < 10:
                return cached
            self._dirty = False
            partners = []
            for slot in self._slots():
                if slot:
                    partners.append(await self._server_live(slot))
            bots = []
            for i, slot in enumerate(self.config.get("partner_bots", []), start=1):
                if slot:
                    bots.append(self._bot_entry(i, slot))
            if self._dirty:
                _save_config(self.config)
            snap = {"partners": partners, "bots": bots}
            self._snap_cache = (time.time(), snap)
            return snap

    async def _snapshot(self, guild=None) -> dict:
        p = await self._partner_snapshot()
        return {
            "bot_info_body": self._build_bot_info(guild),
            "team_data":     self._build_team_data(),
            "partners":      p["partners"],
            "partner_bots":  p["bots"],
            "updated":       int(time.time()),
        }

    # ------------------------------------------------------------------ commands
    @commands.command(name="stats", aliases=["botstats", "botinfo", "bi"])
    async def stats(self, ctx):
        await ctx.typing()
        guild = ctx.guild

        async def provider():
            return await self._snapshot(guild)

        view = stats_paged_container(
            author_id   = ctx.author.id,
            bot_name    = self.bot.BOT_NAME,
            bot_avatar  = self.bot.user.display_avatar.url,
            invite_url  = getattr(self.bot, "INVITE_URL", self.bot.SUPPORT_SERVER),
            support_url = self.bot.SUPPORT_SERVER,
            snapshot    = await provider(),
            provider    = provider,
        )
        msg = await ctx.send(view=view)
        view.start_live(msg)

    @commands.command(name="uptime", aliases=["up"])
    async def uptime(self, ctx):
        await ctx.send(**info_container(f"Uptime {E.UPTIME}", f"`{self._uptime()}`"))

    @commands.command(name="system", aliases=["sys"])
    async def system(self, ctx):
        proc   = psutil.Process()
        mem_mb = proc.memory_info().rss / 1024 / 1024
        cpu    = psutil.cpu_percent(interval=0.5)
        body = (
            f"{E.CPU} **CPU :** `{cpu}%`\n"
            f"{E.MEMORY} **RAM :** `{mem_mb:.1f} MB`\n"
            f"{E.INFO} **OS :** `{platform.system()} {platform.release()}`\n"
            f"{E.INFO} **Python :** `{platform.python_version()}`\n"
            f"{E.INFO} **discord.py :** `{discord.__version__}`"
        )
        await ctx.send(**info_container(f"{E.SYSTEM} System Info", body))

    # ------------------------------------------------------------------ team (dev only)
    @commands.group(name="team", invoke_without_command=True)
    @dev_only()
    async def team_grp(self, ctx):
        await ctx.send(**info_container(
            f"{E.INFO} Team Management",
            f"Use:\n"
            f"> `{ctx.prefix}team owner @user` — add to Owner\n"
            f"> `{ctx.prefix}team developer @user` — add to Developer\n"
            f"> `{ctx.prefix}team staff @user` — add to Staff\n"
            f"> `{ctx.prefix}team remove @user [role]` — remove from role (or all)\n\n"
            f"Note: A user can be in **multiple roles** at the same time."
        ))

    async def _team_add(self, ctx, role: str, user: discord.User):
        display_name = getattr(user, "global_name", None) or user.display_name or user.name
        existing = self.config["team"].setdefault(role, [])
        for m in existing:
            if (m[2] if len(m) >= 3 else m[1]) == user.id:
                return await ctx.send(**denied_container(f"{user.mention} is already in **{role}**."))
        existing.append([display_name, user.name, user.id])
        _save_config(self.config)
        await ctx.send(**info_container(f"{E.SUCCESS} Team Updated", f"Added {user.mention} as **{role}**."))

    @team_grp.command(name="owner")
    @dev_only()
    async def team_owner(self, ctx, user: discord.User):
        await self._team_add(ctx, "Owner", user)

    @team_grp.command(name="developer", aliases=["dev"])
    @dev_only()
    async def team_dev(self, ctx, user: discord.User):
        await self._team_add(ctx, "Developer", user)

    @team_grp.command(name="staff")
    @dev_only()
    async def team_staff(self, ctx, user: discord.User):
        await self._team_add(ctx, "Staff", user)

    @team_grp.command(name="remove", aliases=["rm", "delete"])
    @dev_only()
    async def team_remove(self, ctx, user: discord.User, *, role: str = None):
        if role:
            role = role.capitalize()
            if role not in ("Owner", "Developer", "Staff"):
                return await ctx.send(**denied_container("Role must be `owner`, `developer`, or `staff`."))
            before = len(self.config["team"].get(role, []))
            self.config["team"][role] = [
                m for m in self.config["team"].get(role, [])
                if (m[2] if len(m) >= 3 else m[1]) != user.id
            ]
            if len(self.config["team"][role]) < before:
                _save_config(self.config)
                return await ctx.send(**info_container(f"{E.SUCCESS} Team Updated", f"Removed {user.mention} from **{role}**."))
            return await ctx.send(**denied_container(f"{user.mention} is not in **{role}**."))

        removed_from = []
        for r in ("Owner", "Developer", "Staff"):
            before = len(self.config["team"].get(r, []))
            self.config["team"][r] = [
                m for m in self.config["team"].get(r, [])
                if (m[2] if len(m) >= 3 else m[1]) != user.id
            ]
            if len(self.config["team"][r]) < before:
                removed_from.append(r)
        if removed_from:
            _save_config(self.config)
            await ctx.send(**info_container(f"{E.SUCCESS} Team Updated", f"Removed {user.mention} from: **{', '.join(removed_from)}**."))
        else:
            await ctx.send(**denied_container(f"{user.mention} is not in the team."))

    # ------------------------------------------------------------------ partner (dev only)
    @commands.group(name="partner", invoke_without_command=True)
    @dev_only()
    async def partner_grp(self, ctx, place: int = None, *, target: str = None):
        if place is None or not target:
            rows = [f"> `#{i}` {s.get('name') or 'Unknown'}  (`{s.get('guild_id') or 0}`)  —  `{s.get('members', 0)}` members"
                    for i, s in enumerate(self._slots(), start=1) if s]
            cur = "\n".join(rows) if rows else "> *(none)*"
            return await ctx.send(**info_container(
                f"{E.INFO} Partner Management",
                f"Shown on `{ctx.prefix}stats` → Partners (member counts are live).\n\n"
                f"> `{ctx.prefix}partner <1-{MAX_PARTNERS}> <guild_id | invite_link>` — add / replace\n"
                f"> `{ctx.prefix}partner remove <number>` — delete\n"
                f"> `{ctx.prefix}partner setinvite <number> <invite_url>` — edit invite\n"
                f"> `{ctx.prefix}partner setname <number> <name>` — edit name\n\n"
                f"Tip: if {self.bot.BOT_NAME} is not in that server, use a **permanent invite link**.\n\n"
                f"**Current partners**\n{cur}"
            ))
        if not self._slot_ok(place):
            return await ctx.send(**denied_container(f"Number must be between **1** and **{MAX_PARTNERS}**."))

        target     = target.strip()
        guild      = None
        guild_id   = 0
        name       = None
        members    = 0
        invite_url = ""

        if target.isdigit():
            guild_id = int(target)
            guild    = self.bot.get_guild(guild_id)
            if not guild:
                return await ctx.send(**denied_container(
                    f"I'm not in server `{guild_id}`. Use its **invite link** instead:\n"
                    f"`{ctx.prefix}partner {place} https://discord.gg/xxxx`"))
        else:
            code = self._invite_code(target)
            info = await self._fetch_invite(code) if code else None
            if not info:
                return await ctx.send(**denied_container("That invite is invalid or expired."))
            guild_id   = info["guild_id"]
            name       = info["name"]
            members    = info["members"]
            invite_url = f"https://discord.gg/{code}"
            guild      = self.bot.get_guild(guild_id)
            if info.get("expires"):
                await ctx.send(**info_container(
                    f"{E.INFO} Heads up",
                    "That invite **expires**. Use a permanent one so the link keeps working."))

        if guild:
            name    = guild.name
            members = guild.member_count or members
            if not invite_url:
                try:
                    invites = [i for i in await guild.invites() if not i.max_age and not i.max_uses]
                    if invites:
                        invite_url = invites[0].url
                    else:
                        ch = guild.system_channel or next(
                            (c for c in guild.text_channels
                             if c.permissions_for(guild.me).create_instant_invite), None)
                        if ch:
                            invite_url = (await ch.create_invite(max_age=0, max_uses=0, reason="Partner link")).url
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        self._slots()[place - 1] = {
            "guild_id":    guild_id,
            "name":        name or f"Server {guild_id}",
            "invite":      invite_url,
            "members":     members,
            "name_locked": False,
        }
        _save_config(self.config)
        self._snap_cache = (0.0, None)
        await ctx.send(**info_container(
            f"{E.SUCCESS} Partner Set",
            f"**Partner #{place}** saved:\n"
            f"> **Name :** {name}\n> **Members :** {members:,}\n"
            f"> **Invite :** {invite_url or '`(not set — use setinvite)`'}"
        ))

    @partner_grp.command(name="remove", aliases=["rm", "delete"])
    @dev_only()
    async def partner_remove(self, ctx, place: int):
        if not self._slot_ok(place) or not self._slots()[place - 1]:
            return await ctx.send(**denied_container(f"Partner **#{place}** does not exist."))
        slot = self._slots()[place - 1]
        self._slots()[place - 1] = None
        _save_config(self.config)
        self._snap_cache = (0.0, None)
        await ctx.send(**info_container(f"{E.SUCCESS} Partner Removed", f"Removed **#{place} {slot.get('name')}**."))

    @partner_grp.command(name="setinvite", aliases=["invite"])
    @dev_only()
    async def partner_setinvite(self, ctx, place: int, *, invite_url: str):
        if not self._slot_ok(place) or not self._slots()[place - 1]:
            return await ctx.send(**denied_container(f"Partner **#{place}** does not exist. Add it first."))
        self._slots()[place - 1]["invite"] = invite_url.strip()
        _save_config(self.config)
        await ctx.send(**info_container(f"{E.SUCCESS} Invite Updated", f"Invite for **#{place}** set to:\n{invite_url}"))

    @partner_grp.command(name="setname", aliases=["name"])
    @dev_only()
    async def partner_setname(self, ctx, place: int, *, name: str):
        if not self._slot_ok(place) or not self._slots()[place - 1]:
            return await ctx.send(**denied_container(f"Partner **#{place}** does not exist. Add it first."))
        self._slots()[place - 1]["name"]        = name[:100]
        self._slots()[place - 1]["name_locked"] = True
        _save_config(self.config)
        await ctx.send(**info_container(f"{E.SUCCESS} Name Updated", f"Name for **#{place}** set to: **{name}**"))

    # ------------------------------------------------------------------ partnerbot (dev only)
    @commands.group(name="partnerbot", aliases=["pbot", "partnerbots"], invoke_without_command=True)
    @dev_only()
    async def partnerbot_grp(self, ctx, place: int = None, bot_id: int = None):
        if place is None or bot_id is None:
            snap = await self._partner_snapshot()
            rows = [f"`{b['num']}.` [{b['name']}]({b['invite']}) — `{b['bot_id']}`" for b in snap["bots"]]
            cur = "\n".join(rows) if rows else "*No partner bots yet.*"
            return await ctx.send(**info_container(
                f"{E.INFO} Partner Bot Management",
                f"Shown on `{ctx.prefix}stats` → Partner Bots.\n\n"
                f"> `{ctx.prefix}partnerbot <1-{MAX_PARTNER_BOTS}> <bot_id>` — add / replace\n"
                f"> `{ctx.prefix}partnerbot remove <number>` — remove\n"
                f"> `{ctx.prefix}partnerbot setinvite <number> <invite_url>` — set invite link\n"
                f"> `{ctx.prefix}partnerbot setname <number> <name>` — set custom name\n\n"
                f"**Current partner bots**\n{cur}"
            ))
        if not self._bot_slot_ok(place):
            return await ctx.send(**denied_container(f"Number must be between **1** and **{MAX_PARTNER_BOTS}**."))
        try:
            user = await self.bot.fetch_user(bot_id)
        except discord.NotFound:
            return await ctx.send(**denied_container("No Discord account found with that ID."))
        except discord.HTTPException:
            return await ctx.send(**denied_container("Couldn't look that ID up. Try again."))
        if not user.bot:
            return await ctx.send(**denied_container(f"**{user}** is not a bot account."))
        self.config["partner_bots"][place - 1] = {
            "bot_id":     user.id,
            "name":       user.display_name,
            "name_locked": False,
            "invite":     self._default_bot_invite(user.id),
        }
        _save_config(self.config)
        self._snap_cache = (0.0, None)
        await ctx.send(**info_container(
            f"{E.SUCCESS} Partner Bot Set",
            f"**Partner Bot #{place}** saved: **{user.display_name}** (`{user.id}`)\n"
            f"Invite: {self._default_bot_invite(user.id)}"
        ))

    @partnerbot_grp.command(name="remove", aliases=["rm", "delete"])
    @dev_only()
    async def partnerbot_remove(self, ctx, place: int):
        if not self._bot_slot_ok(place):
            return await ctx.send(**denied_container(f"Number must be between **1** and **{MAX_PARTNER_BOTS}**."))
        slot = self.config["partner_bots"][place - 1]
        if not slot:
            return await ctx.send(**denied_container(f"Partner bot **#{place}** is empty."))
        self.config["partner_bots"][place - 1] = None
        _save_config(self.config)
        self._snap_cache = (0.0, None)
        await ctx.send(**info_container(f"{E.SUCCESS} Partner Bot Removed", f"Removed **#{place} {slot.get('name')}**."))

    @partnerbot_grp.command(name="setinvite", aliases=["invite"])
    @dev_only()
    async def partnerbot_setinvite(self, ctx, place: int, *, invite_url: str):
        if not self._bot_slot_ok(place) or not self.config["partner_bots"][place - 1]:
            return await ctx.send(**denied_container(f"Partner bot **#{place}** is empty. Add it first."))
        self.config["partner_bots"][place - 1]["invite"] = invite_url.strip()
        _save_config(self.config)
        await ctx.send(**info_container(f"{E.SUCCESS} Invite Updated", f"Invite for **#{place}** updated."))

    @partnerbot_grp.command(name="setname", aliases=["name"])
    @dev_only()
    async def partnerbot_setname(self, ctx, place: int, *, name: str):
        if not self._bot_slot_ok(place) or not self.config["partner_bots"][place - 1]:
            return await ctx.send(**denied_container(f"Partner bot **#{place}** is empty. Add it first."))
        slot = self.config["partner_bots"][place - 1]
        slot["name"], slot["name_locked"] = name[:100], True
        _save_config(self.config)
        await ctx.send(**info_container(f"{E.SUCCESS} Name Updated", f"Name for **#{place}** set to: **{name[:100]}**"))


async def setup(bot):
    await bot.add_cog(Stats(bot))
