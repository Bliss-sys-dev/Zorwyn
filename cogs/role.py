"""Role management: multi-role assign/remove, create/delete/edit, info, icon,
history, limits, locks, autoroles, mass operations and temporary roles."""
from __future__ import annotations

import asyncio
import logging as _logging
import re
import shlex
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import aiohttp
import aiosqlite
import discord
from discord.ext import commands, tasks

from utils import emojis as E
from utils.category_help import CategoryHelpView, get_category
from utils.modcard import card, mod_notice, mod_result_container, notice, proof_urls
from utils.ui import confirmation_prompt


# Clone parity: role replies are the same primitives the Clone bot uses
# (ui.card / ui.notice). These adapters keep the existing call sites but render
# the Clone layout instead of the legacy Zorwyn containers.
def action_container(title, lines, thumbnail_url=None):
    return card(title=title, lines=lines, thumbnail=thumbnail_url)


def info_container(title, body, thumbnail_url=None):
    return card(title=title, lines=body, thumbnail=thumbnail_url)


def denied_container(reason):
    return notice("error", reason)


def _role_usage(prefix: str) -> dict:
    """Clone's ``role`` usage card."""
    p = prefix or "&"
    lines = [
        f"`{p}role <@user> <role1, role2>` · `{p}role assign <@user> <role1, role2>` · `{p}role remove <@user> <role1, role2>`",
        f"`{p}role create <name1, name2>` · `{p}role delete <roles | all>` · `{p}role edit <@role>`",
        f"`{p}role info <@role>` · `{p}role icon <@role>` · `{p}role history <@user> [page]`",
        f"`{p}role limit <@role> [max|0]` · `{p}role lock <@role>`",
        f"`{p}role autorole add <@role> <add|remove> <everyone|humans|bots> [delay] [remove_on_change]`",
        f"`{p}role autorole list` · `remove <@role>` · `reset`",
        f"`{p}role mass <all|humans|bots> <@role> <add|remove>` · `{p}role mass cancel`",
        f"`{p}role temp assign <@user> <@role> <duration> [reason]` · `{p}role temp extend <@user> <@role> <duration>`",
    ]
    return card(title="Role Management", lines=lines)

DB_DIR = Path("db")
DB_PATH = DB_DIR / "roles.db"
MAX_BULK_ROLES = 20
PACE = 0.35
MAX_AUTOROLE_DELAY = 600
MAX_TEMP_SECONDS = 365 * 24 * 3600

# A role with no colour is rendered on Discord as the default grey (#99AAB5).
_DEFAULT_ROLE_COLOUR = 0x99AAB5


def _role_colour(role: discord.Role) -> discord.Colour:
    return role.colour if role.colour.value else discord.Colour(_DEFAULT_ROLE_COLOUR)


def _role_text(roles: list[discord.Role]) -> str:
    """``@A @B`` for one or two roles, ``4 roles`` once the list gets long."""
    if not roles:
        return ""
    if len(roles) <= 2:
        return "  ".join(r.mention for r in roles)
    return f"**{len(roles)} roles**"


# ───────────────────────── database ─────────────────────────
@asynccontextmanager
async def _db():
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.execute("PRAGMA busy_timeout=8000")
        yield db


async def _init_db():
    async with _db() as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS role_meta (
                guild_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                max_members INTEGER DEFAULT 0,
                locked INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, role_id)
            );
            CREATE TABLE IF NOT EXISTS role_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                role_id INTEGER NOT NULL,
                role_name TEXT NOT NULL,
                ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_role_history
                ON role_history (guild_id, target_id, ts DESC);
            CREATE TABLE IF NOT EXISTS role_autoroles (
                guild_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                action   TEXT NOT NULL,
                target   TEXT NOT NULL,
                delay    INTEGER DEFAULT 0,
                remove_on_change INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, role_id, action, target)
            );
            CREATE TABLE IF NOT EXISTS role_temp (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                reason TEXT DEFAULT '',
                actor_id INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, role_id)
            );
        """)
        await db.commit()


async def _meta(gid: int, rid: int) -> tuple[int, bool]:
    async with _db() as db:
        async with db.execute(
            "SELECT max_members, locked FROM role_meta WHERE guild_id=? AND role_id=?",
            (gid, rid),
        ) as cur:
            row = await cur.fetchone()
    return (int(row[0] or 0), bool(row[1])) if row else (0, False)


async def _set_meta(gid: int, rid: int, *, max_members: Optional[int] = None,
                    locked: Optional[bool] = None):
    cur_max, cur_locked = await _meta(gid, rid)
    m = cur_max if max_members is None else max_members
    l = int(cur_locked if locked is None else locked)
    async with _db() as db:
        await db.execute(
            "INSERT INTO role_meta (guild_id, role_id, max_members, locked) VALUES (?,?,?,?) "
            "ON CONFLICT(guild_id, role_id) DO UPDATE SET "
            "max_members=excluded.max_members, locked=excluded.locked",
            (gid, rid, m, l),
        )
        await db.commit()


async def _history_add(gid: int, target_id: int, actor_id: int, action: str,
                       role: discord.Role):
    async with _db() as db:
        await db.execute(
            "INSERT INTO role_history (guild_id, target_id, actor_id, action, role_id, role_name, ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (gid, target_id, actor_id, action, role.id, role.name[:100], int(time.time())),
        )
        await db.commit()


async def _autoroles(gid: int) -> list[tuple]:
    async with _db() as db:
        async with db.execute(
            "SELECT role_id, action, target, delay, remove_on_change "
            "FROM role_autoroles WHERE guild_id=? ORDER BY role_id",
            (gid,),
        ) as cur:
            return await cur.fetchall()


def parse_duration(text: str) -> Optional[int]:
    text = (text or "").strip().lower()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    total = 0
    for num, unit in re.findall(r"(\d+)\s*([smhdw])", text):
        total += int(num) * units[unit]
    return total or None


def fmt_dur(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins and not days:
        parts.append(f"{mins}m")
    return " ".join(parts) or f"{seconds}s"


# ───────────────────────── edit view ─────────────────────────
class _RoleNameModal(discord.ui.Modal):
    def __init__(self, view: "RoleEditView", role: discord.Role):
        super().__init__(title="Rename role", timeout=180)
        self.view_ref = view
        self.role = role
        self.name = discord.ui.TextInput(label="New name", max_length=100,
                                         default=role.name)
        self.add_item(self.name)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            await self.role.edit(name=self.name.value.strip()[:100],
                                 reason=f"Renamed by {self.view_ref.ctx.author}")
        except discord.HTTPException as exc:
            return await interaction.response.send_message(
                f"Could not rename: {exc.text or exc}", ephemeral=True)
        await self.view_ref.refresh(interaction)


class _RoleColourModal(discord.ui.Modal):
    def __init__(self, view: "RoleEditView", role: discord.Role):
        super().__init__(title="Role colour", timeout=180)
        self.view_ref = view
        self.role = role
        self.colour = discord.ui.TextInput(
            label="Hex colour", placeholder="#5865F2 or 5865F2", max_length=7,
            default=f"#{role.colour.value:06X}" if role.colour.value else "#000000")
        self.add_item(self.colour)

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.colour.value.strip().lstrip("#")
        try:
            colour = discord.Colour(int(raw, 16))
        except ValueError:
            return await interaction.response.send_message(
                "Invalid hex colour. Example: `#5865F2`.", ephemeral=True)
        try:
            await self.role.edit(colour=colour,
                                 reason=f"Colour changed by {self.view_ref.ctx.author}")
        except discord.HTTPException as exc:
            return await interaction.response.send_message(
                f"Could not change colour: {exc.text or exc}", ephemeral=True)
        await self.view_ref.refresh(interaction)


class RoleEditView(discord.ui.LayoutView):
    def __init__(self, ctx: commands.Context, role: discord.Role):
        super().__init__(timeout=180)
        self.ctx = ctx
        self.role = role
        self.author_id = ctx.author.id
        self._build()

    def _build(self):
        self.clear_items()
        r = self.role
        di = r.display_icon
        if isinstance(di, str):
            icon_line = f"\n**Icon:** {di}"
        elif di is not None:
            icon_line = f"\n**Icon:** [view]({di.url})"
        else:
            icon_line = ""
        body = (
            f"### {E.ROLE} Editing {r.mention}\n"
            f"**Name:** `{r.name}`\n"
            f"**Colour:** `#{r.colour.value:06X}`\n"
            f"**Position:** `{r.position}`\n"
            f"**Hoisted:** `{'Yes' if r.hoist else 'No'}`\n"
            f"**Mentionable:** `{'Yes' if r.mentionable else 'No'}`"
            f"{icon_line}"
        )
        c = discord.ui.Container(accent_color=discord.Colour(0x010101))
        c.add_item(discord.ui.TextDisplay(body))
        c.add_item(discord.ui.Separator())
        row = discord.ui.ActionRow()
        for label, style, handler in (
            ("Rename", discord.ButtonStyle.secondary, self._rename),
            ("Colour", discord.ButtonStyle.secondary, self._colour),
            ("Hoist", discord.ButtonStyle.secondary, self._hoist),
            ("Mentionable", discord.ButtonStyle.secondary, self._mentionable),
            ("Delete", discord.ButtonStyle.danger, self._delete),
        ):
            btn = discord.ui.Button(label=label, style=style)
            btn.callback = handler
            row.add_item(btn)
        c.add_item(row)
        self.add_item(c)

    async def _owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the command author can use this panel.", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        fresh = self.ctx.guild.get_role(self.role.id)
        if fresh is not None:
            self.role = fresh
        self._build()
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    async def _rename(self, interaction: discord.Interaction):
        if await self._owner(interaction):
            await interaction.response.send_modal(_RoleNameModal(self, self.role))

    async def _colour(self, interaction: discord.Interaction):
        if await self._owner(interaction):
            await interaction.response.send_modal(_RoleColourModal(self, self.role))

    async def _hoist(self, interaction: discord.Interaction):
        if not await self._owner(interaction):
            return
        try:
            await self.role.edit(hoist=not self.role.hoist,
                                 reason=f"Hoist toggled by {self.ctx.author}")
        except discord.HTTPException as exc:
            return await interaction.response.send_message(
                f"Could not update: {exc.text or exc}", ephemeral=True)
        await self.refresh(interaction)

    async def _mentionable(self, interaction: discord.Interaction):
        if not await self._owner(interaction):
            return
        try:
            await self.role.edit(mentionable=not self.role.mentionable,
                                 reason=f"Mentionable toggled by {self.ctx.author}")
        except discord.HTTPException as exc:
            return await interaction.response.send_message(
                f"Could not update: {exc.text or exc}", ephemeral=True)
        await self.refresh(interaction)

    async def _delete(self, interaction: discord.Interaction):
        if not await self._owner(interaction):
            return
        await interaction.response.defer()
        if not await confirmation_prompt(self.ctx, self.ctx.bot.user):
            return await interaction.edit_original_response(view=self)
        name = self.role.name
        try:
            await self.role.delete(reason=f"Deleted by {self.ctx.author}")
        except discord.HTTPException as exc:
            return await interaction.edit_original_response(
                view=_result_view(f"Could not delete **{name}**: {exc.text or exc}"))
        self.stop()
        await interaction.edit_original_response(view=_result_view(f"Deleted **{name}**."))


def _result_view(text: str) -> discord.ui.LayoutView:
    v = discord.ui.LayoutView(timeout=None)
    c = discord.ui.Container(accent_color=discord.Colour(0x010101))
    c.add_item(discord.ui.TextDisplay(f"{E.SUCCESS} **{text}**"))
    v.add_item(c)
    return v


# ───────────────────────── cog ─────────────────────────
class Role(commands.Cog):

    def __init__(self, bot):
        self.bot = bot
        self._mass_ops: dict[int, asyncio.Event] = {}

    async def cog_load(self):
        await _init_db()
        self.temp_loop.start()

    async def cog_unload(self):
        self.temp_loop.cancel()
        for ev in self._mass_ops.values():
            ev.set()

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            raise commands.NoPrivateMessage("Role commands only work in a server.")
        return True

    # ── helpers ──────────────────────────────────────────────
    def _manage_error(self, ctx: commands.Context, role: discord.Role) -> Optional[str]:
        if role.is_default():
            return "`@everyone` can't be managed."
        if role.managed:
            return f"{role.mention} is managed by an integration."
        me = ctx.guild.me
        if me is None or role >= me.top_role:
            return f"{role.mention} is higher than or equal to my top role."
        if ctx.author.id != ctx.guild.owner_id and role >= ctx.author.top_role:
            return f"{role.mention} is higher than or equal to your top role."
        return None

    async def _limit_error(self, role: discord.Role, member: discord.Member) -> Optional[str]:
        max_members, locked = await _meta(role.guild.id, role.id)
        if locked:
            return f"{role.mention} is locked."
        if max_members and role not in member.roles and len(role.members) >= max_members:
            return f"{role.mention} is at its limit ({max_members} members)."
        return None

    async def _can_manage(self, ctx: commands.Context) -> bool:
        if not ctx.author.guild_permissions.manage_roles:
            await ctx.send(**denied_container("You need the **Manage Roles** permission."))
            return False
        if not ctx.guild.me.guild_permissions.manage_roles:
            await ctx.send(**denied_container("I need the **Manage Roles** permission."))
            return False
        return True

    async def _resolve_role(self, ctx: commands.Context, argument: str) -> discord.Role:
        """Resolve a role by mention, ID, or name (case-insensitive)."""
        argument = (argument or "").strip()
        if not argument:
            raise commands.BadArgument(argument)
        # Let discord.py handle mentions and IDs first.
        try:
            return await commands.RoleConverter().convert(ctx, argument)
        except commands.BadArgument:
            pass
        # Fall back to a case-insensitive name match (RoleConverter is case-sensitive).
        for role in ctx.guild.roles:
            if role.name.lower() == argument.lower():
                return role
        raise commands.BadArgument(argument)

    async def _resolve_roles(self, ctx: commands.Context, raw: str):
        raw = (raw or "").strip()
        if not raw:
            return [], []
        # Try the whole input first so a single role whose name contains spaces
        # (e.g. "Moderator Team") is recognised without quoting.
        try:
            role = await self._resolve_role(ctx, raw)
            return [role], []
        except commands.BadArgument:
            pass
        roles: list[discord.Role] = []
        bad: list[str] = []
        seen: set[int] = set()

        # Comma-separated entries are resolved independently (each may contain spaces).
        chunks = [c.strip() for c in raw.split(",") if c.strip()] if "," in raw else [raw]
        for chunk in chunks:
            # Tokenise, honouring quotes so "Role One" "Role Two" stays intact.
            if '"' in chunk or "'" in chunk:
                try:
                    toks = shlex.split(chunk)
                except ValueError:
                    toks = chunk.split()
            else:
                toks = chunk.split()
            if not toks:
                continue
            # Greedily match the longest run of tokens that names a real role,
            # so unquoted multi-word role names ("Moderator Team") work too.
            i = 0
            n = len(toks)
            while i < n:
                matched = False
                for j in range(n, i, -1):
                    candidate = " ".join(toks[i:j])
                    try:
                        role = await self._resolve_role(ctx, candidate)
                    except commands.BadArgument:
                        continue
                    if role.id not in seen:
                        seen.add(role.id)
                        roles.append(role)
                    i = j
                    matched = True
                    break
                if not matched:
                    bad.append(toks[i])
                    i += 1
        return roles, bad

    async def _assign(self, ctx, member: discord.Member, raw: str,
                      title: str = "Roles Assigned!"):
        roles, bad = await self._resolve_roles(ctx, raw)
        if not roles:
            return await ctx.send(**mod_notice(
                "Role Not Found", "Please provide a valid role mention, ID, or name."))
        added: list[discord.Role] = []
        skipped = [f"`{b}` not found" for b in bad]
        for role in roles:
            problem = self._manage_error(ctx, role)
            if problem is None:
                problem = await self._limit_error(role, member)
            if problem:
                skipped.append(problem)
                continue
            if role in member.roles:
                skipped.append(f"{role.mention} already present")
                continue
            try:
                await member.add_roles(role, reason=f"Role assigned by {ctx.author}")
            except discord.HTTPException as exc:
                skipped.append(f"{role.mention}: {(exc.text or str(exc))[:80]}")
                continue
            added.append(role)
            await _history_add(ctx.guild.id, member.id, ctx.author.id, "add", role)
        lines = [f"-# {s}" for s in skipped[:10]]
        if added:
            await ctx.send(**mod_result_container(
                verb      = f"given {_role_text(added)}",
                target    = member,
                moderator = ctx.author,
                proofs    = proof_urls(ctx),
                note      = " • ".join(skipped[:5]) if skipped else None,
            ))
        else:
            await ctx.send(**mod_notice(
                "Role Not Assigned",
                "\n".join(skipped[:10]) or "Nothing changed.",
            ))

    async def _remove_roles(self, ctx, member: discord.Member, raw: str,
                            title: str = "Roles Removed!"):
        roles, bad = await self._resolve_roles(ctx, raw)
        if not roles:
            return await ctx.send(**mod_notice(
                "Role Not Found", "Please provide a valid role mention, ID, or name."))
        removed: list[discord.Role] = []
        skipped = [f"`{b}` not found" for b in bad]
        for role in roles:
            problem = self._manage_error(ctx, role)
            if problem:
                skipped.append(problem)
                continue
            _, locked = await _meta(ctx.guild.id, role.id)
            if locked:
                skipped.append(f"{role.mention} is locked")
                continue
            if role not in member.roles:
                skipped.append(f"{role.mention} not present")
                continue
            try:
                await member.remove_roles(role, reason=f"Role removed by {ctx.author}")
            except discord.HTTPException as exc:
                skipped.append(f"{role.mention}: {(exc.text or str(exc))[:80]}")
                continue
            removed.append(role)
            await _history_add(ctx.guild.id, member.id, ctx.author.id, "remove", role)
        lines = [f"-# {s}" for s in skipped[:10]]
        if removed:
            await ctx.send(**mod_result_container(
                verb      = f"stripped of {_role_text(removed)}",
                target    = member,
                moderator = ctx.author,
                proofs    = proof_urls(ctx),
                note      = " • ".join(skipped[:5]) if skipped else None,
            ))
        else:
            await ctx.send(**mod_notice(
                "Role Not Removed",
                "\n".join(skipped[:10]) or "Nothing changed.",
            ))

    # ── group / bare command ─────────────────────────────────
    @commands.group(name="role", aliases=["r"], invoke_without_command=True)
    @commands.guild_only()
    async def role(self, ctx, member: discord.Member = None, *roles: str):
        if member is None:
            cat_key, cat_data = get_category("role")
            view = CategoryHelpView(
                ctx=ctx,
                category_key=cat_key,
                category_data=cat_data,
                bot_name=self.bot.BOT_NAME,
                prefix=ctx.prefix,
            )
            return await ctx.send(view=view)
        raw = " ".join(roles).strip()
        if not raw:
            return await ctx.send(**_role_usage(ctx.prefix))
        if not await self._can_manage(ctx):
            return
        await self._assign(ctx, member, raw, "Role Assigned!")

    @role.command(name="assign", aliases=["give"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_assign(self, ctx, member: discord.Member = None, *, roles: str = None):
        """Add one or more roles to a member."""
        if member is None or not (roles or "").strip():
            return await ctx.send(**_role_usage(ctx.prefix))
        await self._assign(ctx, member, roles, "Roles Assigned!")

    @role.command(name="add")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_add(self, ctx, member: discord.Member = None, *, roles: str = None):
        """Add roles (alias of assign)."""
        if member is None or not (roles or "").strip():
            return await ctx.send(**_role_usage(ctx.prefix))
        await self._assign(ctx, member, roles, "Roles Added!")

    @role.command(name="remove", aliases=["rm"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_remove(self, ctx, member: discord.Member = None, *, roles: str = None):
        """Remove one or more roles from a member."""
        if member is None or not (roles or "").strip():
            return await ctx.send(**_role_usage(ctx.prefix))
        await self._remove_roles(ctx, member, roles, "Roles Removed!")

    @role.command(name="create")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_create(self, ctx, *, names: str):
        """Create one or more comma-separated roles."""
        parts = [p.strip() for p in names.split(",") if p.strip()][:MAX_BULK_ROLES]
        if not parts:
            from utils.cmd_help import cmd_usage_view
            return await ctx.send(view=cmd_usage_view(ctx.prefix, "role"))
        created, failed = [], []
        for name in parts:
            try:
                role = await ctx.guild.create_role(
                    name=name[:100], reason=f"Created by {ctx.author}")
                created.append(role)
            except discord.HTTPException as exc:
                failed.append(f"`{name[:40]}`: {(exc.text or str(exc))[:60]}")
        lines = [f"{E.ROLE} {r.mention} (`{r.id}`)" for r in created]
        if failed:
            lines.append("-# " + " • ".join(failed[:10]))
        await ctx.send(**action_container(
            f"Created {len(created)} Role(s)!" if created else "No Roles Created",
            lines or ["Nothing changed."]))

    @role.command(name="delete")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_delete(self, ctx, *, targets: str):
        """Delete comma-separated roles, or `all` manageable roles."""
        key = targets.strip().lower()
        skipped: list[str] = []
        if key in ("all", "everyone", "*"):
            roles = [r for r in ctx.guild.roles if not self._manage_error(ctx, r)]
            label = f"all **{len(roles)}** manageable roles"
        else:
            resolved, bad = await self._resolve_roles(ctx, targets)
            skipped = [f"`{b}` not found" for b in bad]
            roles = []
            for role in resolved:
                problem = self._manage_error(ctx, role)
                if problem:
                    skipped.append(problem)
                else:
                    roles.append(role)
            label = f"**{len(roles)}** role(s)"
        if not roles:
            return await ctx.send(**denied_container(
                "No deletable roles found. Check my role position and try again."))
        if not await confirmation_prompt(ctx, self.bot.user):
            return
        deleted, failed = [], []
        for role in roles:
            name = role.name
            try:
                await role.delete(reason=f"Deleted by {ctx.author}")
                deleted.append(name)
            except discord.HTTPException as exc:
                failed.append(f"`{name[:40]}`: {(exc.text or str(exc))[:60]}")
        lines = [f"{E.REMOVE} Deleted **{len(deleted)}** role(s)"] + \
                [f"-# `{n}`" for n in deleted[:15]]
        if skipped:
            lines.append("-# " + " • ".join(skipped[:10]))
        if failed:
            lines.append("-# " + " • ".join(failed[:10]))
        await ctx.send(**action_container(f"Deleted {label}", lines))

    @role.command(name="edit")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_edit(self, ctx, *, role: str):
        """Open an interactive editor for name, colour, hoist, mentionable and delete."""
        resolved = None
        try:
            resolved = await self._resolve_role(ctx, role)
        except commands.BadArgument:
            return await ctx.send(**denied_container(f"Role `{role}` not found."))
        problem = self._manage_error(ctx, resolved)
        if problem:
            return await ctx.send(**denied_container(problem))
        await ctx.send(view=RoleEditView(ctx, resolved))

    @role.command(name="info")
    async def role_info(self, ctx, *, role: str):
        """Show detailed information about a role."""
        try:
            role = await self._resolve_role(ctx, role)
        except commands.BadArgument:
            return await ctx.send(**denied_container(f"Role `{role}` not found."))
        max_members, locked = await _meta(ctx.guild.id, role.id)
        di = role.display_icon
        if isinstance(di, str):
            icon = di
        elif di is not None:
            icon = f"[open]({di.url})"
        else:
            icon = "None"
        key_perms = [name.replace("_", " ").title() for name, value in
                     role.permissions if value and name in (
                         "administrator", "manage_guild", "manage_roles",
                         "manage_channels", "manage_messages", "kick_members",
                         "ban_members", "mention_everyone", "moderate_members")]
        body = (
            f"**Name:** {role.mention}\n"
            f"**ID:** `{role.id}`\n"
            f"**Colour:** `#{role.colour.value:06X}`\n"
            f"**Position:** `{role.position}`\n"
            f"**Members:** `{len(role.members)}`\n"
            f"**Hoisted:** `{'Yes' if role.hoist else 'No'}`\n"
            f"**Mentionable:** `{'Yes' if role.mentionable else 'No'}`\n"
            f"**Managed:** `{'Yes' if role.managed else 'No'}`\n"
            f"**Icon:** {icon}\n"
            f"**Limit:** `{max_members or 'none'}` • **Locked:** `{'yes' if locked else 'no'}`\n"
            f"**Created:** {discord.utils.format_dt(role.created_at, 'F')}\n\n"
            f"**Key permissions:** {', '.join(key_perms) or 'None'}"
        )
        thumb = di.url if di is not None and not isinstance(di, str) else None
        await ctx.send(**info_container(f"{E.ROLE} {role.name}", body, thumb))

    @role.command(name="icon")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_icon(self, ctx, *args: str):
        """Show a role icon, or set one from an emoji/URL (`remove` to clear)."""
        if not args:
            from utils.cmd_help import cmd_usage_view
            return await ctx.send(view=cmd_usage_view(ctx.prefix, "role"))
        # Resolve the role from the longest leading run of words so names with
        # spaces ("Moderator Team") work even when followed by an icon argument.
        role = None
        consumed = 0
        for j in range(len(args), 0, -1):
            candidate = " ".join(args[:j])
            try:
                role = await self._resolve_role(ctx, candidate)
                consumed = j
                break
            except commands.BadArgument:
                continue
        if role is None:
            return await ctx.send(**denied_container(f"Role `{args[0]}` not found."))
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        icon = " ".join(args[consumed:]).strip()
        if not icon:
            di = role.display_icon
            if di is None:
                return await ctx.send(**info_container(
                    "Role Icon", f"{role.mention} has no icon set."))
            if isinstance(di, str):
                return await ctx.send(**info_container(
                    "Role Icon", f"{role.mention} uses the emoji {di}."))
            v = discord.ui.LayoutView(timeout=None)
            c = discord.ui.Container(accent_color=discord.Colour(0x010101))
            c.add_item(discord.ui.Section(
                discord.ui.TextDisplay(f"{E.ROLE} **{role.name}**"),
                accessory=discord.ui.Thumbnail(media=discord.UnfurledMediaItem(url=di.url)),
            ))
            v.add_item(c)
            return await ctx.send(view=v)
        raw = icon.strip()
        try:
            if raw.lower() in ("remove", "none", "clear", "reset"):
                await role.edit(display_icon=None, reason=f"Icon cleared by {ctx.author}")
                return await ctx.send(**action_container("Role Icon Cleared",
                                                         [f"{E.ROLE} {role.mention}"]))
            if raw.startswith("http://") or raw.startswith("https://"):
                async with aiohttp.ClientSession(
                        timeout=aiohttp.ClientTimeout(total=15)) as session:
                    async with session.get(raw) as resp:
                        if resp.status != 200:
                            return await ctx.send(**denied_container(
                                f"Could not download that image (HTTP {resp.status})."))
                        data = await resp.read()
                if len(data) > 256 * 1024:
                    return await ctx.send(**denied_container(
                        "That image is larger than 256 KB."))
                await role.edit(display_icon=data, reason=f"Icon set by {ctx.author}")
            else:
                await role.edit(display_icon=raw, reason=f"Icon set by {ctx.author}")
        except discord.HTTPException as exc:
            return await ctx.send(**denied_container(
                f"Could not set the icon: {exc.text or exc}"))
        await ctx.send(**action_container("Role Icon Updated", [f"{E.ROLE} {role.mention}"]))

    @role.command(name="history")
    async def role_history(self, ctx, member: discord.Member, page: int = 1):
        """Show recent role changes for a member."""
        page = max(1, page)
        per = 10
        async with _db() as db:
            async with db.execute(
                "SELECT COUNT(*) FROM role_history WHERE guild_id=? AND target_id=?",
                (ctx.guild.id, member.id),
            ) as cur:
                total = (await cur.fetchone())[0]
            async with db.execute(
                "SELECT action, role_id, role_name, actor_id, ts FROM role_history "
                "WHERE guild_id=? AND target_id=? ORDER BY ts DESC LIMIT ? OFFSET ?",
                (ctx.guild.id, member.id, per, (page - 1) * per),
            ) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(**info_container(
                "Role History", f"No role changes recorded for {member.mention} yet."))
        lines = []
        for action, rid, rname, actor, ts in rows:
            icon = E.ROLE_ADD if action == "add" else E.ROLE_REM
            who = f"<@{actor}>" if actor else "unknown"
            lines.append(f"{icon} <t:{ts}:R> **{action}** `{rname}` (<@&{rid}>) • by {who}")
        pages = max(1, (total + per - 1) // per)
        body = "\n".join(lines) + f"\n\n-# Page {page}/{pages} • {total} entries"
        await ctx.send(**info_container(f"{E.ROLE} {member.display_name} — Role History", body,
                                        member.display_avatar.url))

    @role.command(name="limit")
    @commands.has_permissions(manage_roles=True)
    async def role_limit(self, ctx, role: discord.Role, maximum: int = None):
        """Set (or view) the maximum number of members a role may have. 0 clears."""
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        current, locked = await _meta(ctx.guild.id, role.id)
        if maximum is None:
            return await ctx.send(**info_container(
                "Role Limit",
                f"{role.mention} currently has **{len(role.members)}** member(s).\n"
                f"**Limit:** `{current or 'none'}` • **Locked:** `{'yes' if locked else 'no'}`"))
        if maximum < 0:
            return await ctx.send(**denied_container("The limit must be 0 or higher."))
        await _set_meta(ctx.guild.id, role.id, max_members=maximum)
        await ctx.send(**action_container(
            "Role Limit Updated",
            [f"{E.ROLE} {role.mention}",
             f"**Limit:** `{maximum or 'none'}`" + ("" if maximum else " (cleared)")]))

    @role.command(name="lock")
    @commands.has_permissions(manage_roles=True)
    async def role_lock(self, ctx, role: discord.Role, state: bool = None):
        """Lock or unlock a role so this bot won't assign/remove it."""
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        _, locked = await _meta(ctx.guild.id, role.id)
        new = (not locked) if state is None else state
        await _set_meta(ctx.guild.id, role.id, locked=new)
        await ctx.send(**action_container(
            "Role Locked" if new else "Role Unlocked",
            [f"{E.ROLE} {role.mention} is now **{'locked' if new else 'unlocked'}**."]))

    # ── autorole ─────────────────────────────────────────────
    @role.group(name="autorole", aliases=["autoroles"], invoke_without_command=True)
    @commands.has_permissions(administrator=True)
    async def role_autorole(self, ctx):
        p = ctx.prefix
        await ctx.send(**info_container(
            "Role Autorole",
            f"`{p}role autorole add <@role> <add|remove> <everyone|humans|bots> [delay] [remove_on_change]`\n"
            f"`{p}role autorole list`\n"
            f"`{p}role autorole remove <@role>`\n"
            f"`{p}role autorole reset`\n\n"
            "-# Delay is in seconds (max 600). remove_on_change removes the role when "
            "the member no longer matches the target."))

    @role_autorole.command(name="add")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def ara_add(self, ctx, role: discord.Role, action: str, target: str,
                      delay: int = 0, remove_on_change: bool = False):
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        action = action.lower()
        if action not in ("add", "remove"):
            return await ctx.send(**denied_container("Action must be `add` or `remove`."))
        target = {"all": "everyone", "everybody": "everyone", "everyone": "everyone",
                  "human": "humans", "humans": "humans",
                  "bot": "bots", "bots": "bots"}.get(target.lower())
        if not target:
            return await ctx.send(**denied_container(
                "Target must be `everyone`, `humans` or `bots`."))
        delay = max(0, min(int(delay), MAX_AUTOROLE_DELAY))
        async with _db() as db:
            await db.execute(
                "INSERT OR REPLACE INTO role_autoroles "
                "(guild_id, role_id, action, target, delay, remove_on_change) "
                "VALUES (?,?,?,?,?,?)",
                (ctx.guild.id, role.id, action, target, delay, int(remove_on_change)))
            await db.commit()
        await ctx.send(**action_container(
            "Autorole Saved",
            [f"{E.ROLE} {role.mention}",
             f"**Action:** `{action}` • **Target:** `{target}`",
             f"**Delay:** `{delay}s` • **Remove on change:** `{'yes' if remove_on_change else 'no'}`"]))

    @role_autorole.command(name="list", aliases=["show"])
    @commands.has_permissions(administrator=True)
    async def ara_list(self, ctx):
        rows = await _autoroles(ctx.guild.id)
        if not rows:
            return await ctx.send(**info_container(
                "Role Autoroles", "No autoroles configured."))
        lines = []
        for rid, action, target, delay, roc in rows:
            role = ctx.guild.get_role(rid)
            lines.append(
                f"• {role.mention if role else f'<deleted {rid}>'} — `{action}` "
                f"on `{target}` • delay `{delay}s` • remove-on-change `{'yes' if roc else 'no'}`")
        await ctx.send(**info_container(
            f"Role Autoroles [{len(rows)}]", "\n".join(lines[:40])))

    @role_autorole.command(name="remove", aliases=["delete", "rm"])
    @commands.has_permissions(administrator=True)
    async def ara_remove(self, ctx, role: discord.Role):
        async with _db() as db:
            cur = await db.execute(
                "DELETE FROM role_autoroles WHERE guild_id=? AND role_id=?",
                (ctx.guild.id, role.id))
            await db.commit()
        await ctx.send(**action_container(
            "Autorole Removed",
            [f"{E.ROLE} {role.mention}",
             f"Removed **{cur.rowcount}** rule(s)."]))

    @role_autorole.command(name="reset")
    @commands.has_permissions(administrator=True)
    async def ara_reset(self, ctx):
        if not await confirmation_prompt(ctx, self.bot.user):
            return
        async with _db() as db:
            cur = await db.execute(
                "DELETE FROM role_autoroles WHERE guild_id=?", (ctx.guild.id,))
            await db.commit()
        await ctx.send(**action_container(
            "Autoroles Reset", [f"Removed **{cur.rowcount}** rule(s)."]))

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.guild is None:
            return
        try:
            rows = await _autoroles(member.guild.id)
        except Exception:
            _logging.getLogger(__name__).debug("autorole fetch failed", exc_info=True)
            return
        for rid, action, target, delay, roc in rows:
            if self._target_match(member, target):
                asyncio.create_task(self._apply_autorole(member, rid, action, delay))
            elif roc and action == "add":
                role = member.guild.get_role(rid)
                if role is not None and role in member.roles:
                    asyncio.create_task(
                        self._apply_autorole(member, rid, "remove", delay))

    @staticmethod
    def _target_match(member: discord.Member, target: str) -> bool:
        if target == "humans":
            return not member.bot
        if target == "bots":
            return member.bot
        return True

    async def _apply_autorole(self, member: discord.Member, role_id: int,
                              action: str, delay: int):
        try:
            if delay:
                await asyncio.sleep(delay)
            role = member.guild.get_role(role_id)
            if role is None:
                return
            me = member.guild.me
            if me is None or role >= me.top_role or role.managed or role.is_default():
                return
            if action == "add" and role not in member.roles:
                await member.add_roles(role, reason="Autorole")
            elif action == "remove" and role in member.roles:
                await member.remove_roles(role, reason="Autorole (remove)")
        except discord.HTTPException:
            _logging.getLogger(__name__).debug("autorole apply failed", exc_info=True)

    # ── mass ─────────────────────────────────────────────────
    @role.group(name="mass", invoke_without_command=True)
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_mass(self, ctx, target: str = None, role: discord.Role = None,
                        action: str = None):
        """Add/remove one role for all, humans or bots."""
        if not target or role is None or not action:
            p = ctx.prefix
            return await ctx.send(**info_container(
                "Mass Roles",
                f"`{p}role mass <all|humans|bots> <@role> <add|remove>`\n"
                f"`{p}role mass cancel` — stop the running operation"))
        await self._mass_run(ctx, target, role, action)

    @role_mass.command(name="cancel", aliases=["stop"])
    @commands.has_permissions(manage_roles=True)
    async def role_mass_cancel(self, ctx):
        ev = self._mass_ops.get(ctx.guild.id)
        if not ev:
            return await ctx.send(**denied_container("No mass role operation is running."))
        ev.set()
        await ctx.send(**action_container(
            "Stopping", ["The operation will stop after the current member."]))

    async def _mass_run(self, ctx, target: str, role: discord.Role, action: str):
        action = action.lower()
        if action not in ("add", "remove"):
            return await ctx.send(**denied_container("Action must be `add` or `remove`."))
        if ctx.guild.id in self._mass_ops:
            return await ctx.send(**denied_container(
                f"An operation is already running. Use `{ctx.prefix}role mass cancel`."))
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        target_l = target.lower()
        if target_l in ("all", "everyone", "members"):
            target_name, filt = "all members", lambda m: True
        elif target_l in ("humans", "human"):
            target_name, filt = "humans", lambda m: not m.bot
        elif target_l in ("bots", "bot"):
            target_name, filt = "bots", lambda m: m.bot and m.id != ctx.guild.me.id
        else:
            return await ctx.send(**denied_container(
                "Target must be `all`, `humans` or `bots`."))

        members = [m for m in ctx.guild.members if filt(m)]
        me = ctx.guild.me
        max_members, locked = await _meta(ctx.guild.id, role.id)
        if locked:
            return await ctx.send(**denied_container(f"{role.mention} is locked."))
        if action == "add":
            todo = [m for m in members
                    if role not in m.roles and m.id != ctx.guild.owner_id
                    and m.top_role < me.top_role]
            if max_members:
                capacity = max(0, max_members - len(role.members))
                todo = todo[:capacity]
        else:
            todo = [m for m in members if role in m.roles]
        if not todo:
            return await ctx.send(**info_container(
                "Mass Roles", "Nothing to change — every target already matches."))

        ev = asyncio.Event()
        self._mass_ops[ctx.guild.id] = ev
        verb = "Adding" if action == "add" else "Removing"
        msg = await ctx.send(**action_container(
            f"{E.LOADING} {verb} {role.mention}",
            [f"Target: **{target_name}** • `0/{len(todo)}`"]))
        done = failed = 0
        reason = f"Mass role {action} by {ctx.author}"
        try:
            for member in todo:
                if ev.is_set():
                    break
                try:
                    if action == "add":
                        await member.add_roles(role, reason=reason)
                    else:
                        await member.remove_roles(role, reason=reason)
                    done += 1
                except discord.HTTPException:
                    failed += 1
                await asyncio.sleep(PACE)
                if (done + failed) % 10 == 0:
                    try:
                        await msg.edit(**action_container(
                            f"{E.LOADING} {verb} {role.mention}",
                            [f"Target: **{target_name}** • `{done + failed}/{len(todo)}` "
                             f"• ok `{done}` • failed `{failed}`"]))
                    except discord.HTTPException:
                        pass
        finally:
            self._mass_ops.pop(ctx.guild.id, None)
        stopped = " (cancelled)" if ev.is_set() else ""
        await msg.edit(**action_container(
            f"Mass Role {action.title()} Finished{stopped}",
            [f"{E.ROLE} {role.mention}",
             f"**Target:** {target_name}",
             f"**Changed:** `{done}` • **Failed:** `{failed}`"]))

    # ── temp roles ───────────────────────────────────────────
    @role.group(name="temp", aliases=["temporary"], invoke_without_command=True)
    async def role_temp(self, ctx):
        p = ctx.prefix
        await ctx.send(**info_container(
            "Temporary Roles",
            f"`{p}role temp assign <@user> <@role> <duration> [reason]`\n"
            f"`{p}role temp extend <@user> <@role> <duration>`\n"
            f"`{p}role temp list`\n"
            f"`{p}role temp remove <@user> <@role>`\n\n"
            "-# Duration examples: `30m`, `2h`, `7d`, `1w`."))

    @role_temp.command(name="assign", aliases=["add"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def temp_assign(self, ctx, member: discord.Member, role: discord.Role,
                          duration: str, *reason: str):
        reason = " ".join(reason).strip()[:300] or "No reason provided"
        seconds = parse_duration(duration)
        if not seconds:
            return await ctx.send(**denied_container(
                "Invalid duration. Examples: `30m`, `2h`, `7d`."))
        seconds = min(seconds, MAX_TEMP_SECONDS)
        problem = self._manage_error(ctx, role)
        if problem is None:
            problem = await self._limit_error(role, member)
        if problem:
            return await ctx.send(**denied_container(problem))
        if role not in member.roles:
            try:
                await member.add_roles(role, reason=f"Temporary role by {ctx.author}: {reason}")
            except discord.HTTPException as exc:
                return await ctx.send(**denied_container(
                    f"Could not add the role: {exc.text or exc}"))
        expires = int(time.time()) + seconds
        async with _db() as db:
            await db.execute(
                "INSERT OR REPLACE INTO role_temp "
                "(guild_id, user_id, role_id, expires_at, reason, actor_id) "
                "VALUES (?,?,?,?,?,?)",
                (ctx.guild.id, member.id, role.id, expires, reason[:300], ctx.author.id))
            await db.commit()
        await _history_add(ctx.guild.id, member.id, ctx.author.id, "add", role)
        await ctx.send(**action_container(
            "Temporary Role Assigned",
            [f"{E.ROLE_ADD} {role.mention} → {member.mention}",
             f"**Expires:** <t:{expires}:R>",
             f"**Reason:** {reason}"]))

    @role_temp.command(name="extend")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def temp_extend(self, ctx, member: discord.Member, role: discord.Role,
                          duration: str):
        seconds = parse_duration(duration)
        if not seconds:
            return await ctx.send(**denied_container(
                "Invalid duration. Examples: `30m`, `2h`, `7d`."))
        async with _db() as db:
            async with db.execute(
                "SELECT expires_at FROM role_temp WHERE guild_id=? AND user_id=? AND role_id=?",
                (ctx.guild.id, member.id, role.id),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return await ctx.send(**denied_container(
                    "That member has no temporary role on record. Use `role temp assign`."))
            new_expiry = max(int(time.time()), int(row[0])) + min(seconds, MAX_TEMP_SECONDS)
            await db.execute(
                "UPDATE role_temp SET expires_at=? WHERE guild_id=? AND user_id=? AND role_id=?",
                (new_expiry, ctx.guild.id, member.id, role.id))
            await db.commit()
        await ctx.send(**action_container(
            "Temporary Role Extended",
            [f"{E.ROLE} {role.mention} → {member.mention}",
             f"**New expiry:** <t:{new_expiry}:R>"]))

    @role_temp.command(name="list", aliases=["show"])
    async def temp_list(self, ctx):
        async with _db() as db:
            async with db.execute(
                "SELECT user_id, role_id, expires_at, reason FROM role_temp "
                "WHERE guild_id=? ORDER BY expires_at LIMIT 50",
                (ctx.guild.id,),
            ) as cur:
                rows = await cur.fetchall()
        if not rows:
            return await ctx.send(**info_container(
                "Temporary Roles", "No temporary roles are active."))
        lines = []
        for uid, rid, expires, reason in rows:
            role = ctx.guild.get_role(rid)
            lines.append(f"• <@{uid}> — {role.mention if role else f'<deleted {rid}>'} "
                         f"• <t:{expires}:R>\n-# {reason[:80]}")
        await ctx.send(**info_container(
            f"Temporary Roles [{len(rows)}]", "\n".join(lines[:40])))

    @role_temp.command(name="remove", aliases=["rm", "delete"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def temp_remove(self, ctx, member: discord.Member, role: discord.Role):
        async with _db() as db:
            cur = await db.execute(
                "DELETE FROM role_temp WHERE guild_id=? AND user_id=? AND role_id=?",
                (ctx.guild.id, member.id, role.id))
            await db.commit()
        if not cur.rowcount:
            return await ctx.send(**denied_container("No temporary role record found."))
        if role in member.roles:
            try:
                await member.remove_roles(role, reason=f"Temporary role removed by {ctx.author}")
            except discord.HTTPException as exc:
                return await ctx.send(**denied_container(
                    f"Record removed, but Discord refused the role change: {exc.text or exc}"))
        await _history_add(ctx.guild.id, member.id, ctx.author.id, "remove", role)
        await ctx.send(**action_container(
            "Temporary Role Removed", [f"{E.ROLE_REM} {role.mention} from {member.mention}"]))

    @tasks.loop(seconds=30)
    async def temp_loop(self):
        now = int(time.time())
        async with _db() as db:
            async with db.execute(
                "SELECT guild_id, user_id, role_id FROM role_temp WHERE expires_at<=?",
                (now,),
            ) as cur:
                rows = await cur.fetchall()
            if rows:
                await db.execute("DELETE FROM role_temp WHERE expires_at<=?", (now,))
                await db.commit()
        for gid, uid, rid in rows:
            guild = self.bot.get_guild(gid)
            if guild is None:
                continue
            member = guild.get_member(uid)
            if member is None:
                try:
                    member = await guild.fetch_member(uid)
                except discord.HTTPException:
                    continue
            role = guild.get_role(rid)
            if role is None or role not in member.roles:
                continue
            try:
                await member.remove_roles(role, reason="Temporary role expired")
                await _history_add(gid, uid, self.bot.user.id, "expired", role)
            except discord.HTTPException:
                _logging.getLogger(__name__).debug("temp role expiry failed", exc_info=True)

    @temp_loop.before_loop
    async def _before_temp_loop(self):
        await self.bot.wait_until_ready()

    # ── legacy mass helpers (kept for compatibility) ─────────
    async def _legacy_mass(self, ctx, role, filt, label, action):
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        _, locked = await _meta(ctx.guild.id, role.id)
        if locked:
            return await ctx.send(**denied_container(f"{role.mention} is locked."))
        msg = await ctx.send(**action_container(
            f"{E.LOADING} Processing…", [f"{action.title()} {role.mention} for {label}…"]))
        count = 0
        for member in ctx.guild.members:
            if not filt(member):
                continue
            if action == "add" and role not in member.roles:
                try:
                    await member.add_roles(role, reason=f"Mass role by {ctx.author}")
                    count += 1
                    await asyncio.sleep(0.4)
                except discord.HTTPException:
                    pass
            elif action == "remove" and role in member.roles:
                try:
                    await member.remove_roles(role, reason=f"Mass role by {ctx.author}")
                    count += 1
                    await asyncio.sleep(0.4)
                except discord.HTTPException:
                    pass
        await msg.edit(**action_container(
            f"{action.title()} Finished",
            [f"{E.ROLE} {role.mention}",
             f"**{label}:** `{count}` member(s) changed"]))

    @role.command(name="all")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_all(self, ctx, role: discord.Role):
        if await confirmation_prompt(ctx, self.bot.user):
            await self._legacy_mass(ctx, role, lambda m: True, "All Members", "add")

    @role.command(name="humans")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_humans(self, ctx, role: discord.Role):
        await self._legacy_mass(ctx, role, lambda m: not m.bot, "Humans", "add")

    @role.command(name="bots")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_bots(self, ctx, role: discord.Role):
        await self._legacy_mass(ctx, role, lambda m: m.bot, "Bots", "add")

    @role.command(name="rename")
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_rename(self, ctx, role: discord.Role, *, name: str):
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        old = role.name
        try:
            await role.edit(name=name[:100], reason=f"Renamed by {ctx.author}")
        except discord.HTTPException as exc:
            return await ctx.send(**denied_container(f"Could not rename: {exc.text or exc}"))
        await ctx.send(**action_container("Role Renamed", [
            f"**Old:** `{old}`", f"**New:** {role.mention}"]))

    @role.command(name="colour", aliases=["color"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def role_colour(self, ctx, role: discord.Role, colour: str):
        problem = self._manage_error(ctx, role)
        if problem:
            return await ctx.send(**denied_container(problem))
        try:
            c = discord.Colour(int(colour.lstrip("#"), 16))
        except ValueError:
            return await ctx.send(**denied_container("Invalid hex! Example: `#ff0000`"))
        try:
            await role.edit(colour=c, reason=f"Colour changed by {ctx.author}")
        except discord.HTTPException as exc:
            return await ctx.send(**denied_container(f"Could not change: {exc.text or exc}"))
        await ctx.send(**action_container("Role Colour Changed", [
            f"{E.ROLE} {role.mention}", f"**Colour:** `#{colour.lstrip('#').upper()}`"]))

    @commands.command(name="rrole")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def rrole(self, ctx, role: discord.Role):
        await self._legacy_mass(ctx, role, lambda m: True, "All Members", "remove")

    @commands.command(name="rrolehumans", aliases=["rrolehuman"])
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def rrolehumans(self, ctx, role: discord.Role):
        await self._legacy_mass(ctx, role, lambda m: not m.bot, "Humans", "remove")

    @commands.command(name="rrolebots", aliases=["rrolebot"])
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def rrolebots(self, ctx, role: discord.Role):
        await self._legacy_mass(ctx, role, lambda m: m.bot, "Bots", "remove")

    @commands.command(name="rroleall")
    @commands.has_permissions(administrator=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def rroleall(self, ctx, role: discord.Role):
        if await confirmation_prompt(ctx, self.bot.user):
            await self._legacy_mass(ctx, role, lambda m: True, "Everyone", "remove")


async def setup(bot):
    await bot.add_cog(Role(bot))
