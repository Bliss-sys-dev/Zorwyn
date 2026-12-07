"""
Roleall & Bulk Role Manager
MADE BY DSG STUDIOS | DSG BACKEND

Drop this file in `cogs/` and add "cogs.bulkrole" to COGS in main.py.
It does NOT touch your old `role all / humans / bots` or `rroleall` commands.

  &bulkrole add    <humans|bots|all|selected> <@roles…> [@members…]
  &bulkrole remove <humans|bots|all|selected> <@roles…> [@members…]
  &bulkrole cancel         stop the running operation
  &bulkrole status         progress of the running operation
  &bulkrole logs           last operations
  &bulkrole log <id>       full details of one operation
  &bulkrole logchannel [#channel]

Examples
  &bulkrole add humans @Member @Verified
  &bulkrole remove bots @OldRole
  &bulkrole add selected @VIP @User1 @User2 @User3

Safety: confirmation first, role hierarchy respected (you AND the bot), managed /
@everyone roles refused, one operation per server at a time, ~0.7s pace per member,
Cancel button, every run is logged. All data is per server.
"""
from __future__ import annotations

import logging as _logging
import asyncio
import time
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import ui
from discord.ext import commands

# ── Central emoji manager (safe loader: works even if `vision` is missing) ───
_EMOJI_DEFAULTS = {
    "SUCCESS": "✓", "ERROR": "✕", "RELOAD": "↻", "INFO": "ⓘ", "DOT": "•",
    "BOT_ICON": "◈", "STATS": "▥", "PING": "ϟ", "RAM": "▣", "CPU": "⚙",
    "CLOCK": "◷", "PYTHON": "⌘", "DISCORD_ICO": "◉", "CODE": "〈〉",
    "TERMINAL": "▸_", "DB": "▤", "SHUTDOWN": "⏻", "USER": "◉",
    "CHANNEL": "▤", "SETTINGS": "⚙", "TRASH": "⌫", "LOAD": "⇧",
    "UNLOAD": "⇩", "DENIED": "⊘",
}


class _EmojiManager:
    def __init__(self):
        self._src = None
        for _path in ("vision.emojis", "utils.emojis", "emojis"):
            try:
                _mod = __import__(_path, fromlist=["*"])
            except Exception:
                continue
            self._src = getattr(_mod, "E", None) or _mod
            break

    def __getitem__(self, key):
        key = str(key).upper()
        src = self._src
        if src is not None:
            try:
                val = src[key]
                if val:
                    return str(val)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            try:
                val = getattr(src, key)
                if isinstance(val, str) and val:
                    return val
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        return _EMOJI_DEFAULTS.get(key, "•")


_EMGR = _EmojiManager()

DB_DIR = Path("db")
DB_PATH = DB_DIR / "bulkrole.db"
ACCENT = discord.Colour(0x010101)
BRAND = "-# MADE BY DSG STUDIOS • DSG BACKEND"
PACE = 0.7              # seconds between members (rate-limit protection)
UPDATE_EVERY = 4.0      # seconds between progress message edits
MAX_ROLES = 5
TARGETS = {
    "humans": "Humans Only", "human": "Humans Only",
    "bots": "Bots Only", "bot": "Bots Only",
    "all": "All Members", "everyone": "All Members", "members": "All Members",
    "selected": "Selected Members", "select": "Selected Members",
}


def ES(key: str) -> str:
    try:
        return _EMGR[key.upper()]
    except Exception:
        return ""


def _blocks(*blocks: str, title: Optional[str] = None, rows: tuple = ()) -> ui.Container:
    c = ui.Container(accent_color=ACCENT)
    if title:
        c.add_item(ui.TextDisplay(f"**{title}**"))
        c.add_item(ui.Separator())
    for b in blocks:
        c.add_item(ui.TextDisplay(b))
    for r in rows:
        c.add_item(r)
    c.add_item(ui.Separator(visible=False))
    c.add_item(ui.TextDisplay(BRAND))
    return c


def _view(*blocks: str, title: Optional[str] = None) -> ui.LayoutView:
    v = ui.LayoutView()
    v.add_item(_blocks(*blocks, title=title))
    return v


def _ok(t): return _view(f"{ES('success')} {t}")
def _err(t): return _view(f"{ES('error')} {t}")


def _bar(done: int, total: int) -> str:
    n = 10 if not total else int(10 * done / total)
    return "█" * n + "░" * (10 - n)


async def init_db():
    DB_DIR.mkdir(exist_ok=True)
    async with aiosqlite.connect(str(DB_PATH)) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS bulk_settings (
                guild_id INTEGER PRIMARY KEY, log_channel INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS bulk_logs (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id  INTEGER NOT NULL,
                user_id   INTEGER NOT NULL,
                action    TEXT NOT NULL,
                target    TEXT NOT NULL,
                roles     TEXT NOT NULL,
                total     INTEGER DEFAULT 0,
                success   INTEGER DEFAULT 0,
                skipped   INTEGER DEFAULT 0,
                failed    INTEGER DEFAULT 0,
                status    TEXT DEFAULT 'running',
                errors    TEXT DEFAULT '',
                started   INTEGER NOT NULL,
                finished  INTEGER DEFAULT 0
            );
        """)
        # a restart kills running operations: mark them honestly
        await db.execute("UPDATE bulk_logs SET status='interrupted', finished=? WHERE status='running'",
                         (int(time.time()),))
        await db.commit()


# ───────────────────────── interactive views ─────────────────────────

class ConfirmView(ui.LayoutView):
    def __init__(self, author_id: int, summary: str):
        super().__init__(timeout=60)
        self.author_id = author_id
        self.result: Optional[bool] = None
        yes = ui.Button(label="Confirm", style=discord.ButtonStyle.danger)
        no = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        yes.callback = self._yes
        no.callback = self._no
        row = ui.ActionRow()
        row.add_item(yes)
        row.add_item(no)
        self.add_item(_blocks(summary, title="Confirm Bulk Operation", rows=(row,)))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the person who ran the command can use this.",
                                                    ephemeral=True)
            return False
        return True

    async def _yes(self, interaction: discord.Interaction):
        self.result = True
        await interaction.response.defer()
        self.stop()

    async def _no(self, interaction: discord.Interaction):
        self.result = False
        await interaction.response.defer()
        self.stop()


class Operation:
    def __init__(self, guild_id: int, author_id: int, action: str, target: str, roles: list[discord.Role],
                 members: list[discord.Member], log_id: int):
        self.guild_id, self.author_id, self.action, self.target = guild_id, author_id, action, target
        self.roles, self.members, self.log_id = roles, members, log_id
        self.total = len(members)
        self.done = self.success = self.skipped = self.failed = 0
        self.errors: list[str] = []
        self.cancel = asyncio.Event()
        self.started = time.time()
        self.message: Optional[discord.Message] = None

    @property
    def roles_text(self) -> str:
        return ", ".join(r.mention for r in self.roles)


class ProgressView(ui.LayoutView):
    def __init__(self, op: Operation, final: Optional[str] = None):
        super().__init__(timeout=None)
        self.op = op
        verb = "Adding" if op.action == "add" else "Removing"
        title = f"Bulk Role • {final}" if final else f"Bulk Role • {verb} roles"
        elapsed = int(time.time() - op.started)
        body = (f"{ES('dot')} Roles: {op.roles_text}\n"
                f"{ES('dot')} Target: **{op.target}**\n"
                f"`{_bar(op.done, op.total)}` **{op.done}/{op.total}**\n"
                f"{ES('success')} Done: `{op.success}`  •  Skipped: `{op.skipped}`  •  "
                f"{ES('error')} Failed: `{op.failed}`\n"
                f"{ES('dot')} Time: `{elapsed}s`  •  Log ID: `#{op.log_id}`")
        rows = ()
        if not final:
            btn = ui.Button(label="Cancel operation", style=discord.ButtonStyle.danger)
            btn.callback = self._cancel
            row = ui.ActionRow()
            row.add_item(btn)
            rows = (row,)
        self.add_item(_blocks(body, title=title, rows=rows))

    async def _cancel(self, interaction: discord.Interaction):
        perms = interaction.user.guild_permissions
        if interaction.user.id != self.op.author_id and not perms.administrator:
            return await interaction.response.send_message("Only the starter or an admin can cancel.",
                                                           ephemeral=True)
        self.op.cancel.set()
        await interaction.response.send_message("Cancelling after the current member…", ephemeral=True)


# ───────────────────────── cog ─────────────────────────

class BulkRole(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.ops: dict[int, Operation] = {}       # guild_id -> running operation

    async def cog_load(self):
        await init_db()

    async def cog_unload(self):
        for op in self.ops.values():
            op.cancel.set()

    # parsing ------------------------------------------------------------------
    async def _parse(self, ctx, tokens: tuple[str, ...]):
        roles, members = [], []
        for t in tokens:
            try:
                roles.append(await commands.RoleConverter().convert(ctx, t))
                continue
            except commands.BadArgument:
                pass
            try:
                members.append(await commands.MemberConverter().convert(ctx, t))
            except commands.BadArgument:
                raise commands.BadArgument(f"I couldn't find a role or member named `{t}`.")
        # de-duplicate, keep order
        return list(dict.fromkeys(roles)), list(dict.fromkeys(members))

    def _check_roles(self, ctx, roles: list[discord.Role]) -> Optional[str]:
        if not roles:
            return "Mention at least one role."
        if len(roles) > MAX_ROLES:
            return f"Maximum {MAX_ROLES} roles per operation."
        me = ctx.guild.me
        for r in roles:
            if r.is_default():
                return "`@everyone` can't be assigned."
            if r.managed:
                return f"{r.mention} is managed by an integration and can't be assigned."
            if r >= me.top_role:
                return f"{r.mention} is higher than (or equal to) my top role. Move my role above it."
            if ctx.author.id != ctx.guild.owner_id and r >= ctx.author.top_role:
                return f"{r.mention} is higher than (or equal to) your top role."
        return None

    async def _targets(self, ctx, kind: str, picked: list[discord.Member]) -> list[discord.Member]:
        if kind == "Selected Members":
            return picked
        if not ctx.guild.chunked:
            await ctx.guild.chunk()
        if kind == "Humans Only":
            return [m for m in ctx.guild.members if not m.bot]
        if kind == "Bots Only":
            return [m for m in ctx.guild.members if m.bot and m.id != ctx.guild.me.id]
        return [m for m in ctx.guild.members if m.id != ctx.guild.me.id]

    # core ---------------------------------------------------------------------
    async def _start(self, ctx, action: str, target_raw: str, tokens: tuple[str, ...]):
        if ctx.guild.id in self.ops:
            return await ctx.send(view=_err(
                f"An operation is already running here. Use `{ctx.prefix}bulkrole status` or `cancel`."))
        kind = TARGETS.get(target_raw.lower())
        if not kind:
            return await ctx.send(view=_err("Target must be `humans`, `bots`, `all` or `selected`."))
        try:
            roles, picked = await self._parse(ctx, tokens)
        except commands.BadArgument as e:
            return await ctx.send(view=_err(str(e)))
        problem = self._check_roles(ctx, roles)
        if problem:
            return await ctx.send(view=_err(problem))
        if kind == "Selected Members" and not picked:
            return await ctx.send(view=_err("Mention the members too, e.g. "
                                            f"`{ctx.prefix}bulkrole {action} selected @Role @User1 @User2`."))

        members = await self._targets(ctx, kind, picked)
        want_add = action == "add"
        # only members that actually need a change
        todo = [m for m in members if any((r in m.roles) != want_add for r in roles)]
        already = len(members) - len(todo)
        if not todo:
            return await ctx.send(view=_ok(f"Nothing to do. {len(members)} member(s) already match."))

        # confirmation
        summary = (f"{ES('dot')} Action: **{'Add' if want_add else 'Remove'}** "
                   f"{', '.join(r.mention for r in roles)}\n"
                   f"{ES('dot')} Target: **{kind}**\n"
                   f"{ES('dot')} Members to change: **{len(todo)}** "
                   f"(already fine: {already})\n"
                   f"{ES('dot')} Estimated time: ~**{int(len(todo) * PACE)}s**")
        cview = ConfirmView(ctx.author.id, summary)
        prompt = await ctx.send(view=cview)
        await cview.wait()
        if cview.result is not True:
            try:
                await prompt.edit(view=_view("Operation cancelled." if cview.result is False
                                             else "Confirmation timed out."))
            except discord.HTTPException:
                pass
            return
        if ctx.guild.id in self.ops:                           # someone else started meanwhile
            return await prompt.edit(view=_err("Another operation started in the meantime."))

        # log row + run
        async with aiosqlite.connect(str(DB_PATH)) as db:
            cur = await db.execute(
                "INSERT INTO bulk_logs (guild_id, user_id, action, target, roles, total, started) "
                "VALUES (?,?,?,?,?,?,?)",
                (ctx.guild.id, ctx.author.id, action, kind, ",".join(str(r.id) for r in roles),
                 len(todo), int(time.time())))
            log_id = cur.lastrowid
            await db.commit()
        op = Operation(ctx.guild.id, ctx.author.id, action, kind, roles, todo, log_id)
        op.skipped = 0
        self.ops[ctx.guild.id] = op
        op.message = prompt
        try:
            await prompt.edit(view=ProgressView(op))
            await self._run(ctx, op)
        finally:
            self.ops.pop(ctx.guild.id, None)

    async def _run(self, ctx, op: Operation):
        me = ctx.guild.me
        want_add = op.action == "add"
        reason = f"Bulk role {op.action} by {ctx.author} ({ctx.author.id}) • op #{op.log_id}"
        last_edit = 0.0
        status = "completed"
        try:
            for member in op.members:
                if op.cancel.is_set():
                    status = "cancelled"
                    break
                op.done += 1
                change = [r for r in op.roles if (r in member.roles) != want_add]
                if not change:
                    op.skipped += 1
                elif member.id == ctx.guild.owner_id or member.top_role >= me.top_role:
                    op.skipped += 1                      # Discord does not allow editing these members
                    self._note(op, member, "higher or equal role than the bot / server owner")
                else:
                    try:
                        if want_add:
                            await member.add_roles(*change, reason=reason, atomic=False)
                        else:
                            await member.remove_roles(*change, reason=reason, atomic=False)
                        op.success += 1
                    except discord.Forbidden:
                        op.failed += 1
                        self._note(op, member, "missing permissions")
                    except discord.HTTPException as e:
                        op.failed += 1
                        self._note(op, member, f"Discord error {e.status}/{e.code}")
                    await asyncio.sleep(PACE)

                if time.time() - last_edit > UPDATE_EVERY:
                    last_edit = time.time()
                    try:
                        await op.message.edit(view=ProgressView(op))
                    except discord.HTTPException:
                        pass
                # a flood of failures means something is wrong (role deleted, perms removed): stop
                if op.failed >= 25 and op.failed > op.success:
                    status = "aborted"
                    op.errors.append("Aborted: too many failures.")
                    break
        except Exception as e:                           # never leave the lock held
            status = "error"
            op.errors.append(f"Unexpected error: {e}")

        await self._finish(ctx, op, status)

    @staticmethod
    def _note(op: Operation, member: discord.Member, why: str):
        if len(op.errors) < 15:
            op.errors.append(f"{member} ({member.id}): {why}")

    async def _finish(self, ctx, op: Operation, status: str):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "UPDATE bulk_logs SET total=?, success=?, skipped=?, failed=?, status=?, errors=?, finished=? "
                "WHERE id=?", (op.total, op.success, op.skipped, op.failed, status,
                               "\n".join(op.errors), int(time.time()), op.log_id))
            await db.commit()
        label = {"completed": "Completed", "cancelled": "Cancelled", "aborted": "Aborted",
                 "error": "Error"}[status]
        try:
            await op.message.edit(view=ProgressView(op, final=label))
        except discord.HTTPException:
            await ctx.send(view=ProgressView(op, final=label))
        cfg = await self._fetch_one("SELECT log_channel FROM bulk_settings WHERE guild_id=?", (op.guild_id,))
        ch = ctx.guild.get_channel(cfg[0]) if cfg and cfg[0] else None
        if ch:
            try:
                await ch.send(view=ProgressView(op, final=f"{label} • by {ctx.author}"))
            except discord.HTTPException:
                pass

    async def _fetch_one(self, sql, args=()):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(sql, args) as cur:
                return await cur.fetchone()

    # commands -----------------------------------------------------------------
    @commands.group(name="bulkrole", aliases=["bulkroles", "broles", "roleall"], invoke_without_command=True)
    @commands.guild_only()
    @commands.has_permissions(manage_roles=True)
    async def bulkrole(self, ctx):
        p = ctx.prefix
        await ctx.send(view=_view(
            f"`{p}bulkrole add <humans|bots|all|selected> <@roles…> [@members…]`\n"
            f"`{p}bulkrole remove <humans|bots|all|selected> <@roles…> [@members…]`\n"
            f"`{p}bulkrole cancel` — stop the running operation\n"
            f"`{p}bulkrole status` — live progress\n"
            f"`{p}bulkrole logs` — recent operations\n"
            f"`{p}bulkrole log <id>` — operation details\n"
            f"`{p}bulkrole logchannel [#channel]` — post results in a channel\n\n"
            f"**Examples**\n`{p}bulkrole add humans @Member @Verified`\n"
            f"`{p}bulkrole remove bots @OldRole`\n`{p}bulkrole add selected @VIP @User1 @User2`",
            title="Bulk Role Manager"))

    @bulkrole.command(name="add", aliases=["give", "assign"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def add(self, ctx, target: str, *tokens: str):
        await self._start(ctx, "add", target, tokens)

    @bulkrole.command(name="remove", aliases=["rm", "take"])
    @commands.has_permissions(manage_roles=True)
    @commands.bot_has_permissions(manage_roles=True)
    async def remove(self, ctx, target: str, *tokens: str):
        await self._start(ctx, "remove", target, tokens)

    @bulkrole.command(name="cancel", aliases=["stop"])
    @commands.has_permissions(manage_roles=True)
    async def cancel(self, ctx):
        op = self.ops.get(ctx.guild.id)
        if not op:
            return await ctx.send(view=_err("No bulk operation is running."))
        op.cancel.set()
        await ctx.send(view=_ok("Cancelling after the current member…"))

    @bulkrole.command(name="status", aliases=["progress"])
    @commands.has_permissions(manage_roles=True)
    async def status(self, ctx):
        op = self.ops.get(ctx.guild.id)
        if not op:
            return await ctx.send(view=_err("No bulk operation is running."))
        await ctx.send(view=ProgressView(op, final="Status"))

    @bulkrole.command(name="logs", aliases=["history"])
    @commands.has_permissions(manage_roles=True)
    async def logs(self, ctx):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            async with db.execute(
                "SELECT id, user_id, action, target, success, failed, status, started FROM bulk_logs "
                "WHERE guild_id=? ORDER BY id DESC LIMIT 10", (ctx.guild.id,)) as cur:
                rows = await cur.fetchall()
        lines = [f"`#{i}` <t:{ts}:R> <@{u}> • **{a}** {t} • ✅{s} ❌{f} • `{st}`"
                 for i, u, a, t, s, f, st, ts in rows]
        await ctx.send(view=_view("\n".join(lines) or "No operations yet.", title="Bulk Role Logs"))

    @bulkrole.command(name="log", aliases=["detail"])
    @commands.has_permissions(manage_roles=True)
    async def log(self, ctx, log_id: int):
        row = await self._fetch_one(
            "SELECT user_id, action, target, roles, total, success, skipped, failed, status, errors, started, "
            "finished FROM bulk_logs WHERE id=? AND guild_id=?", (log_id, ctx.guild.id))
        if not row:
            return await ctx.send(view=_err(f"No log `#{log_id}` in this server."))
        u, a, t, roles, total, s, sk, f, st, errs, start, fin = row
        names = ", ".join(f"<@&{r}>" for r in roles.split(",") if r)
        await ctx.send(view=_view(
            f"{ES('dot')} By: <@{u}> • <t:{start}:f>\n{ES('dot')} Action: **{a}** • Target: **{t}**\n"
            f"{ES('dot')} Roles: {names}\n{ES('dot')} Status: `{st}`"
            + (f" • took `{fin - start}s`" if fin else "") + "\n"
            f"{ES('dot')} Total `{total}` • Done `{s}` • Skipped `{sk}` • Failed `{f}`",
            f"**Errors**\n```{errs[:900] or 'None'}```",
            title=f"Bulk Role Log #{log_id}"))

    @bulkrole.command(name="logchannel", aliases=["logs-channel"])
    @commands.has_permissions(manage_guild=True)
    async def logchannel(self, ctx, channel: Optional[discord.TextChannel] = None):
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute(
                "INSERT INTO bulk_settings (guild_id, log_channel) VALUES (?,?) "
                "ON CONFLICT(guild_id) DO UPDATE SET log_channel=excluded.log_channel",
                (ctx.guild.id, channel.id if channel else 0))
            await db.commit()
        await ctx.send(view=_ok(f"Results will be posted in {channel.mention}." if channel
                                else "Log channel removed."))

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        op = self.ops.get(guild.id)
        if op:
            op.cancel.set()
        async with aiosqlite.connect(str(DB_PATH)) as db:
            await db.execute("DELETE FROM bulk_logs WHERE guild_id=?", (guild.id,))
            await db.execute("DELETE FROM bulk_settings WHERE guild_id=?", (guild.id,))
            await db.commit()


async def setup(bot):
    await bot.add_cog(BulkRole(bot))
