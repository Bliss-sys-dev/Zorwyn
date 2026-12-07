"""
Global Command Control  -  MADE BY DSG STUDIOS | DSG BACKEND

Owner-only. Global settings sit ABOVE every server setting: if something is disabled
here, no server (and no trusted admin) can turn it back on.

  &globalcontrol (&gc)                     status overview
  &gc modules                              every module: enabled / disabled / protected
  &gc disabled                             everything currently disabled (+ reason, who, when)
  &gc features                             known feature flags and their state
  &gc disable <command|module|feature> <name> [reason]
  &gc enable  <command|module|feature> <name>
  &gc emergency on [reason]                emergency shutdown: disables EVERY non-essential module
  &gc emergency off                        lifts the emergency shutdown (restores the previous state)
  &gc restoreall                           re-enable everything (asks for confirmation)
  &gc history [amount]                     configuration history

"module" = the cog file name, e.g. `ticket` for cogs/ticket.py.
"command" = the full command name, e.g. `warn` or `ticket setup` (disabling a group disables its subcommands).
"feature" = a feature flag other code checks, e.g. `ai_chat` (disabling `ai` disables every `ai_*` feature).

------------------------------------------------------------------------------------
WHERE DISABLED THINGS ARE BLOCKED
------------------------------------------------------------------------------------
  * prefix commands           -> global bot check
  * slash commands            -> app command tree check (chained after devjsk's blacklist check)
  * hybrid commands           -> both of the above
  * buttons / selects / modals-> ui interaction check (the owning module is found from the
                                 class that defines the view, i.e. cogs/<module>.py)
  * event listeners           -> listeners of a disabled module are skipped (on_message, on_member_join, ...)
  * AI requests / anything else -> call the API below before doing the work

  Views that override `interaction_check` WITHOUT calling super() skip the generic button
  guard (their commands are still blocked). For those, add one line:
      reason = globalcontrol.block_text(module="ticket"); if reason: ...

------------------------------------------------------------------------------------
USE IT FROM OTHER COGS (e.g. the DSG AI modules)
------------------------------------------------------------------------------------
    from cogs.globalcontrol import is_feature_enabled, is_module_enabled, is_command_enabled, block_text

    if not is_feature_enabled("ai_chat"): return
    reason = block_text(command="ban", module="moderation")   # None if allowed, text if blocked
    register_feature("ai_chat", "AI chat replies")             # makes it show up in &gc features

Safeguards: ESSENTIAL_MODULES / ESSENTIAL_COMMANDS can never be disabled (not even by the
owner, and not by emergency shutdown), so you can never lock yourself out.
"""
from __future__ import annotations

import logging as _logging
import asyncio
import difflib
import json
import time
from pathlib import Path
from typing import Awaitable, Callable, Literal, Optional

import aiosqlite
import discord
from discord import app_commands, ui
from discord.ext import commands

# ── Owner config (safe loader: works even if utils/config.py is missing) ─────
import json as _cfg_json
import os as _cfg_os
from pathlib import Path as _CfgPath

try:
    from utils.config import DEVELOPER_ID, OWNER_IDS, add_developer, remove_developer
except Exception:
    try:
        from config import DEVELOPER_ID, OWNER_IDS  # root config.py, if you have one
        add_developer = remove_developer = None
    except Exception:
        DEVELOPER_ID, OWNER_IDS, add_developer, remove_developer = 0, set(), None, None

    def _cfg_ids(*names):
        found = set()
        for n in names:
            for part in str(_cfg_os.getenv(n, "")).replace(";", ",").replace(" ", ",").split(","):
                if part.strip().isdigit():
                    found.add(int(part.strip()))
        return found

    _env_ids = _cfg_ids("OWNER_IDS", "OWNER_ID", "DEVELOPER_ID", "DEVELOPER_IDS", "OWNERS")
    # >>> Agar .env me IDs nahi hain to yaha apni Discord ID daal do: <<<
    _MANUAL_OWNER_IDS: set = set()
    _extra_file = _CfgPath("db") / "developers.json"
    try:
        _extra = {int(x) for x in _cfg_json.loads(_extra_file.read_text("utf-8"))}
    except Exception:
        _extra = set()

    if not isinstance(OWNER_IDS, set):
        OWNER_IDS = set()
    OWNER_IDS |= _env_ids | _MANUAL_OWNER_IDS | _extra
    if not DEVELOPER_ID:
        _prim = _cfg_ids("DEVELOPER_ID", "OWNER_ID") or _MANUAL_OWNER_IDS or _env_ids
        DEVELOPER_ID = min(_prim) if _prim else 0
    if DEVELOPER_ID:
        OWNER_IDS.add(DEVELOPER_ID)

    def _save_extra():
        try:
            _extra_file.parent.mkdir(exist_ok=True)
            _extra_file.write_text(_cfg_json.dumps(sorted(_extra)), "utf-8")
        except Exception:
            import logging
            logging.getLogger("vision").exception("Could not save extra developers file")

    def add_developer(uid: int) -> bool:
        if uid in OWNER_IDS:
            return False
        OWNER_IDS.add(uid)
        _extra.add(uid)
        _save_extra()
        return True

    def remove_developer(uid: int) -> bool:
        if uid == DEVELOPER_ID or uid not in _extra:
            return False
        OWNER_IDS.discard(uid)
        _extra.discard(uid)
        _save_extra()
        return True

# ── Emojis (safe: missing names fall back to a plain emoji) ──────────────────
try:
    from utils import emojis as _E_MOD
except Exception:
    _E_MOD = None


class _EmojiProxy:
    _DEFAULTS = {"DENIED": "🚫"}

    def __getattr__(self, name):
        val = getattr(_E_MOD, name, None) if _E_MOD is not None else None
        return val if val else self._DEFAULTS.get(name, "•")


E = _EmojiProxy()

DB_PATH = Path("db") / "globalcontrol.db"
ACCENT = discord.Colour(0x010101)
NO_PINGS = discord.AllowedMentions.none()
BRAND = "-# MADE BY DSG STUDIOS  •  DSG BACKEND"
MAX_HISTORY = 5000
LOCK = "🔒"

# These can NEVER be disabled (manually, by emergency shutdown, or by editing the DB).
ESSENTIAL_MODULES = frozenset({
    "globalcontrol", "trustedadmin", "multiserver",   # the control systems themselves
    "help", "prefix", "devjsk", "guild_join",          # help, prefix, owner/dev tools, guild bookkeeping
})
ESSENTIAL_COMMANDS = frozenset({
    "globalcontrol", "gc", "globalcmd", "trustedadmin", "ta", "tadmin", "help", "prefix",
})
# Lifecycle events are never skipped, so a re-enabled module is always in a sane state.
UNGATED_EVENTS = frozenset({
    "on_ready", "on_connect", "on_disconnect", "on_resumed", "on_shard_ready", "on_shard_connect",
    "on_shard_disconnect", "on_shard_resumed", "on_guild_available", "on_guild_unavailable",
    "on_guild_join", "on_guild_remove", "on_error", "on_command_error", "on_app_command_error",
    "on_socket_raw_receive", "on_socket_raw_send", "on_raw_presence_update",
})

# Feature flags the bot knows about. Other cogs can add theirs with register_feature().
FEATURES: dict[str, str] = {
    "ai":                "Master switch: every AI feature",
    "ai_chat":           "AI chat replies (mentions / replies)",
    "ai_moderation":     "AI moderation",
    "ai_assistant":      "AI server assistant",
    "ai_tickets":        "AI ticket support",
    "ai_commands":       "AI natural-language commands",
    "ai_memory":         "AI context memory",
    "ai_translation":    "AI smart translation",
    "ai_summarizer":     "AI conversation summarizer",
    "ai_search":         "AI smart search",
    "ai_staff":          "AI staff assistant",
    "ai_faq":            "AI smart FAQ",
    "ai_insights":       "AI server activity insights",
    "ai_personality":    "AI personality system",
    "ai_rules":          "AI rule explainer",
    "ai_suggestions":    "AI command suggestions",
    "ai_members":        "AI member information assistant",
}


def register_feature(name: str, description: str = "") -> None:
    FEATURES.setdefault(name.lower(), description or name)


def _now() -> int:
    return int(time.time())


def _clip(text: str, limit: int = 3300) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _view(*blocks: str) -> ui.LayoutView:
    view = ui.LayoutView(timeout=None)
    box = ui.Container(accent_color=ACCENT)
    for block in blocks:
        box.add_item(ui.TextDisplay(content=_clip(block)))
    box.add_item(ui.TextDisplay(content=BRAND))
    view.add_item(box)
    return view


def _stem(module_name: str) -> Optional[str]:
    """'cogs.ticket' -> 'ticket'. None for anything that is not a cog module."""
    if module_name.startswith("cogs."):
        return module_name.rsplit(".", 1)[-1]
    return None


def module_of(obj) -> Optional[str]:
    """The cog module (file name) a command / app command / view / cog belongs to."""
    cog = obj if isinstance(obj, commands.Cog) else (getattr(obj, "cog", None) or getattr(obj, "binding", None))
    if cog is None:
        return None
    return _stem(type(cog).__module__)


# ----------------------------------------------------------------------------------
# Store
# ----------------------------------------------------------------------------------
class GCStore:
    def __init__(self, db: aiosqlite.Connection):
        self.db = db
        self._lock = asyncio.Lock()
        self.disabled: dict[tuple[str, str], dict] = {}   # (kind, name) -> {reason, by, at, source}
        self.emergency: Optional[dict] = None             # {by, at, reason}

    async def init(self) -> None:
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS gc_disabled (
                kind TEXT NOT NULL, name TEXT NOT NULL, reason TEXT, by INTEGER NOT NULL,
                at INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'manual',
                PRIMARY KEY (kind, name)
            );
            CREATE TABLE IF NOT EXISTS gc_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS gc_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, kind TEXT, name TEXT,
                by INTEGER NOT NULL, detail TEXT, at INTEGER NOT NULL
            );
        """)
        await self.db.commit()

    async def load(self) -> None:
        self.disabled.clear()
        cur = await self.db.execute("SELECT kind, name, reason, by, at, source FROM gc_disabled")
        for r in await cur.fetchall():
            self.disabled[(r["kind"], r["name"])] = {
                "reason": r["reason"], "by": r["by"], "at": r["at"], "source": r["source"]}
        cur = await self.db.execute("SELECT value FROM gc_state WHERE key='emergency'")
        row = await cur.fetchone()
        try:
            self.emergency = json.loads(row["value"]) if row else None
        except ValueError:
            self.emergency = None

    async def _hist(self, action: str, kind: Optional[str], name: Optional[str], by: int, detail: str = "") -> None:
        await self.db.execute(
            "INSERT INTO gc_history (action, kind, name, by, detail, at) VALUES (?,?,?,?,?,?)",
            (action, kind, name, by, detail[:300], _now()))
        await self.db.execute("DELETE FROM gc_history WHERE id <= (SELECT MAX(id) FROM gc_history) - ?", (MAX_HISTORY,))

    async def disable(self, kind: str, name: str, by: int, reason: Optional[str], source: str = "manual") -> bool:
        async with self._lock:
            if (kind, name) in self.disabled:
                return False
            entry = {"reason": reason, "by": by, "at": _now(), "source": source}
            self.disabled[(kind, name)] = entry          # cache first: effective immediately
            await self.db.execute(
                "INSERT OR REPLACE INTO gc_disabled (kind, name, reason, by, at, source) VALUES (?,?,?,?,?,?)",
                (kind, name, reason, by, entry["at"], source))
            await self._hist("disable", kind, name, by, reason or "")
            await self.db.commit()
            return True

    async def enable(self, kind: str, name: str, by: int) -> bool:
        async with self._lock:
            if (kind, name) not in self.disabled:
                return False
            self.disabled.pop((kind, name), None)
            await self.db.execute("DELETE FROM gc_disabled WHERE kind=? AND name=?", (kind, name))
            await self._hist("enable", kind, name, by)
            await self.db.commit()
            return True

    async def restore_all(self, by: int) -> int:
        async with self._lock:
            n = len(self.disabled)
            self.disabled.clear()
            self.emergency = None
            await self.db.execute("DELETE FROM gc_disabled")
            await self.db.execute("DELETE FROM gc_state WHERE key='emergency'")
            await self._hist("restoreall", None, None, by, f"{n} item(s) re-enabled")
            await self.db.commit()
            return n

    async def emergency_on(self, modules: list[str], by: int, reason: Optional[str]) -> int:
        """Disable every given module that is not already disabled. Returns count, or -1 if already active."""
        async with self._lock:
            if self.emergency:
                return -1
            ts, text = _now(), f"EMERGENCY: {reason or 'no reason given'}"
            added = 0
            for m in modules:
                if m in ESSENTIAL_MODULES or ("module", m) in self.disabled:
                    continue  # essentials are immune; manual disables stay manual
                self.disabled[("module", m)] = {"reason": text, "by": by, "at": ts, "source": "emergency"}
                await self.db.execute(
                    "INSERT OR REPLACE INTO gc_disabled (kind, name, reason, by, at, source) VALUES (?,?,?,?,?,?)",
                    ("module", m, text, by, ts, "emergency"))
                added += 1
            self.emergency = {"by": by, "at": ts, "reason": reason or ""}
            await self.db.execute("INSERT OR REPLACE INTO gc_state (key, value) VALUES ('emergency', ?)",
                                  (json.dumps(self.emergency),))
            await self._hist("emergency_on", None, None, by, f"{added} module(s) shut down - {reason or ''}")
            await self.db.commit()
            return added

    async def emergency_off(self, by: int) -> int:
        """Remove only what the emergency disabled. Returns count, or -1 if no emergency is active."""
        async with self._lock:
            if not self.emergency:
                return -1
            gone = [k for k, v in self.disabled.items() if v["source"] == "emergency"]
            for k in gone:
                self.disabled.pop(k, None)
            self.emergency = None
            await self.db.execute("DELETE FROM gc_disabled WHERE source='emergency'")
            await self.db.execute("DELETE FROM gc_state WHERE key='emergency'")
            await self._hist("emergency_off", None, None, by, f"{len(gone)} module(s) restored")
            await self.db.commit()
            return len(gone)

    async def history(self, limit: int = 12):
        cur = await self.db.execute("SELECT * FROM gc_history ORDER BY id DESC LIMIT ?", (limit,))
        return await cur.fetchall()


_store: Optional[GCStore] = None


# ----------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------
def find_block(*, command: Optional[str] = None, module: Optional[str] = None,
               feature: Optional[str] = None) -> Optional[tuple[str, str, dict]]:
    """Return (kind, name, entry) of the first global block that applies, else None."""
    s = _store
    if not s or not s.disabled:
        return None
    if module in ESSENTIAL_MODULES:
        module = None
    if command:
        command = command.lower().strip()
        if command.split()[0] in ESSENTIAL_COMMANDS:
            command = None
    if module:
        e = s.disabled.get(("module", module))
        if e:
            return "module", module, e
    if command:
        parts = command.split()
        for i in range(1, len(parts) + 1):          # a disabled group also disables its subcommands
            n = " ".join(parts[:i])
            e = s.disabled.get(("command", n))
            if e:
                return "command", n, e
    if feature:
        f = feature.lower()
        for n in ([f, "ai"] if f.startswith("ai_") else [f]):
            e = s.disabled.get(("feature", n))
            if e:
                return "feature", n, e
    return None


def _describe(hit: tuple[str, str, dict]) -> str:
    kind, name, e = hit
    emergency = e["source"] == "emergency"
    head = f"{E.DENIED}  **{'Emergency shutdown' if emergency else 'Disabled globally'}**"
    body = f"The {kind} `{name}` is currently disabled by the bot owner."
    if e.get("reason") and not emergency:
        body += f"\n**Reason:** {e['reason']}"
    elif emergency:
        body += f"\n{e.get('reason') or ''}".rstrip()
    return f"{head}\n{body}"


def block_text(*, command: Optional[str] = None, module: Optional[str] = None,
               feature: Optional[str] = None) -> Optional[str]:
    """None if allowed. Otherwise a ready-to-send explanation."""
    hit = find_block(command=command, module=module, feature=feature)
    return _describe(hit) if hit else None


def is_command_enabled(command: str, module: Optional[str] = None) -> bool:
    return find_block(command=command, module=module) is None


def is_module_enabled(module: str) -> bool:
    return find_block(module=module) is None


def is_feature_enabled(feature: str) -> bool:
    return find_block(feature=feature) is None


# ----------------------------------------------------------------------------------
# Confirm button
# ----------------------------------------------------------------------------------
class _Confirm(ui.LayoutView):
    def __init__(self, author_id: int, prompt: str, on_confirm: Callable[[], Awaitable[str]]):
        super().__init__(timeout=60)
        self.author_id, self.on_confirm = author_id, on_confirm
        self.message: Optional[discord.Message] = None
        yes = ui.Button(label="Confirm", style=discord.ButtonStyle.danger)
        no = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        yes.callback, no.callback = self._yes, self._no
        self.add_item(ui.Container(ui.TextDisplay(content=prompt), ui.ActionRow(yes, no),
                                   ui.TextDisplay(content=BRAND), accent_color=ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id or interaction.user.id not in OWNER_IDS:
            await interaction.response.send_message("This confirmation is not for you.", ephemeral=True)
            return False
        return True

    async def _yes(self, interaction: discord.Interaction):
        self.stop()
        result = await self.on_confirm()
        await interaction.response.edit_message(view=_view(result))

    async def _no(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(view=_view(f"{E.DENIED}  **Cancelled.** Nothing was changed."))

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=_view(f"{E.DENIED}  **Confirmation expired.** Nothing was changed."))
            except discord.HTTPException:
                pass


Kind = Literal["command", "module", "feature"]


# ----------------------------------------------------------------------------------
# Cog
# ----------------------------------------------------------------------------------
class GlobalControl(commands.Cog):
    """Owner-only global command control."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.db: Optional[aiosqlite.Connection] = None
        self.store: Optional[GCStore] = None
        self._orig_tree_check = None
        self._my_tree_check = None
        self._orig_item_check = None
        self._my_item_check = None
        self._orig_modal_check = None
        self._my_modal_check = None
        self._orig_run_event = None
        self._my_run_event = None
        self._had_run_event_attr = False

    # ---- lifecycle ----
    async def cog_load(self):
        global _store
        DB_PATH.parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        self.db.row_factory = aiosqlite.Row
        self.store = GCStore(self.db)
        await self.store.init()
        await self.store.load()
        _store = self.store
        self._install_hooks()

    async def cog_unload(self):
        global _store
        self._remove_hooks()
        _store = None
        if self.db:
            await self.db.close()

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.author.id in OWNER_IDS:
            return True
        raise commands.NotOwner("Owner only.")

    # ---- enforcement hooks ----
    def _install_hooks(self) -> None:
        bot = self.bot
        bot.add_check(self._prefix_check)

        # slash commands: chain onto whatever tree check exists (devjsk's blacklist check)
        orig_tree = bot.tree.interaction_check

        async def tree_check(interaction: discord.Interaction) -> bool:
            if not await orig_tree(interaction):
                return False
            cmd = interaction.command
            if cmd is None:
                return True
            hit = find_block(command=cmd.qualified_name, module=module_of(cmd))
            if not hit:
                return True
            await self._deny_interaction(interaction, _describe(hit))
            return False

        self._orig_tree_check, self._my_tree_check = orig_tree, tree_check
        bot.tree.interaction_check = tree_check

        # buttons / selects / modals: found through the class that defines the view
        async def guard(item_or_modal, interaction: discord.Interaction) -> bool:
            try:
                owner = getattr(item_or_modal, "view", None) or item_or_modal
                hit = find_block(module=_stem(type(owner).__module__))
                if hit:
                    await self._deny_interaction(interaction, _describe(hit))
                    return False
            except Exception as err:  # the guard must never break unrelated interactions
                print(f"[globalcontrol] interaction guard error: {err}")
            return True

        for attr, label in (("Item", "item"), ("Modal", "modal")):
            cls = getattr(discord.ui, attr, None)
            orig = getattr(cls, "interaction_check", None) if cls else None
            if orig is None:
                print(f"[globalcontrol] discord.ui.{attr}.interaction_check not found; {label} guard skipped")
                continue

            async def patched(self_, interaction, _orig=orig):
                if not await _orig(self_, interaction):
                    return False
                return await guard(self_, interaction)

            setattr(self, f"_orig_{label}_check", orig)
            setattr(self, f"_my_{label}_check", patched)
            setattr(cls, "interaction_check", patched)

        # event listeners of disabled modules are skipped
        if hasattr(bot, "_run_event"):
            orig_run = bot._run_event
            self._had_run_event_attr = "_run_event" in vars(bot)

            async def run_event(coro, event_name, *args, **kwargs):
                try:
                    owner = getattr(coro, "__self__", None)
                    if (isinstance(owner, commands.Cog) and event_name not in UNGATED_EVENTS
                            and find_block(module=module_of(owner))):
                        return
                except Exception as err:
                    print(f"[globalcontrol] listener guard error: {err}")
                return await orig_run(coro, event_name, *args, **kwargs)

            self._orig_run_event, self._my_run_event = orig_run, run_event
            bot._run_event = run_event
        else:
            print("[globalcontrol] bot._run_event not found; listener guard skipped")

    def _remove_hooks(self) -> None:
        bot = self.bot
        try:
            bot.remove_check(self._prefix_check)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        # only undo a patch if nobody patched on top of it afterwards
        if self._my_tree_check is not None and bot.tree.interaction_check is self._my_tree_check:
            bot.tree.interaction_check = self._orig_tree_check
        for attr, label in (("Item", "item"), ("Modal", "modal")):
            cls = getattr(discord.ui, attr, None)
            mine = getattr(self, f"_my_{label}_check")
            if cls is not None and mine is not None and cls.__dict__.get("interaction_check") is mine:
                setattr(cls, "interaction_check", getattr(self, f"_orig_{label}_check"))
        if self._my_run_event is not None and getattr(bot, "_run_event", None) is self._my_run_event:
            if self._had_run_event_attr:
                bot._run_event = self._orig_run_event
            else:
                vars(bot).pop("_run_event", None)

    async def _prefix_check(self, ctx: commands.Context) -> bool:
        cmd = ctx.command
        if cmd is None:
            return True
        hit = find_block(command=cmd.qualified_name, module=module_of(cmd))
        if not hit:
            return True
        try:
            await ctx.send(view=_view(_describe(hit)), allowed_mentions=NO_PINGS, ephemeral=True)
        except discord.HTTPException:
            pass
        # DisabledCommand is not a CheckFailure, so the main error handler stays silent
        # and the user gets exactly one message (the one above).
        raise commands.DisabledCommand(f"{cmd.qualified_name} is disabled globally")

    @staticmethod
    async def _deny_interaction(interaction: discord.Interaction, text: str) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(view=_view(text), ephemeral=True)
            else:
                await interaction.response.send_message(view=_view(text), ephemeral=True)
        except discord.HTTPException:
            pass

    # ---- helpers ----
    def _loaded_modules(self) -> list[str]:
        return sorted({m for c in self.bot.cogs.values() if (m := _stem(type(c).__module__))})

    async def _reply(self, ctx: commands.Context, *blocks: str):
        await ctx.send(view=_view(*blocks), allowed_mentions=NO_PINGS, ephemeral=True)

    def _find_command(self, name: str) -> Optional[tuple[str, Optional[str]]]:
        cmd = self.bot.get_command(name)
        if cmd:
            return cmd.qualified_name.lower(), module_of(cmd)
        parts = name.split()
        node = self.bot.tree.get_command(parts[0]) if parts else None
        for p in parts[1:]:
            node = node.get_command(p) if node is not None and hasattr(node, "get_command") else None
        if node is not None:
            return node.qualified_name.lower(), module_of(node)
        return None

    def _resolve(self, kind: str, raw: str) -> tuple[Optional[str], Optional[str]]:
        """Returns (canonical name, error). Also enforces the essential-functionality safeguards."""
        name = " ".join(raw.lower().strip().split())
        if kind == "module":
            name = name.removeprefix("cogs.").removesuffix(".py")
            mods = self._loaded_modules()
            if name not in mods:
                near = difflib.get_close_matches(name, mods, n=3)
                return None, f"No module named `{name}`." + (f" Did you mean: {', '.join(f'`{n}`' for n in near)}?" if near else "")
            if name in ESSENTIAL_MODULES:
                return None, f"{LOCK} `{name}` is an essential module and can never be disabled."
            return name, None
        if kind == "command":
            found = self._find_command(name)
            if not found:
                allc = [c.qualified_name for c in self.bot.walk_commands()]
                near = difflib.get_close_matches(name, allc, n=3)
                return None, f"No command named `{name}`." + (f" Did you mean: {', '.join(f'`{n}`' for n in near)}?" if near else "")
            canon, mod = found
            if canon.split()[0] in ESSENTIAL_COMMANDS or mod in ESSENTIAL_MODULES:
                return None, f"{LOCK} `{canon}` is an essential command and can never be disabled."
            return canon, None
        if name not in FEATURES:
            near = difflib.get_close_matches(name, list(FEATURES), n=3)
            return None, f"Unknown feature `{name}`. Use `&gc features`." + (f" Did you mean: {', '.join(f'`{n}`' for n in near)}?" if near else "")
        return name, None

    # ---- commands ----
    @commands.hybrid_group(name="globalcontrol", aliases=["gc", "globalcmd"],
                           description="Global command control (owner only)", invoke_without_command=True)
    @app_commands.default_permissions(administrator=True)  # hidden from normal members in the slash picker
    async def globalcontrol(self, ctx: commands.Context):
        await self.gc_status(ctx)

    @globalcontrol.command(name="status", description="Overview of global restrictions")
    async def gc_status(self, ctx: commands.Context):
        s = self.store
        counts = {k: sum(1 for (kk, _) in s.disabled if kk == k) for k in ("module", "command", "feature")}
        if s.emergency:
            em = (f"{E.WARNING}  **EMERGENCY SHUTDOWN ACTIVE**  -  since <t:{s.emergency['at']}:R> by <@{s.emergency['by']}>"
                  + (f"\n{s.emergency['reason']}" if s.emergency["reason"] else ""))
        else:
            em = f"{E.SUCCESS}  No emergency shutdown."
        pre = ctx.clean_prefix
        await self._reply(
            ctx, "# Global Command Control", em,
            f"**Disabled:** `{counts['module']}` modules  •  `{counts['command']}` commands  •  `{counts['feature']}` features\n"
            f"**Protected modules:** {', '.join(f'`{m}`' for m in sorted(ESSENTIAL_MODULES))}",
            f"`{pre}gc modules` `{pre}gc disabled` `{pre}gc features` `{pre}gc history`\n"
            f"`{pre}gc disable|enable <command|module|feature> <name>`\n"
            f"`{pre}gc emergency on|off`  `{pre}gc restoreall`")

    @globalcontrol.command(name="modules", description="Show every module and its state")
    async def gc_modules(self, ctx: commands.Context):
        lines = []
        for m in self._loaded_modules():
            if m in ESSENTIAL_MODULES:
                mark = f"{LOCK}"
            else:
                mark = E.DENIED if ("module", m) in self.store.disabled else E.SUCCESS
            lines.append(f"{mark} `{m}`")
        off = sum(1 for (k, _) in self.store.disabled if k == "module")
        await self._reply(ctx, f"# Modules ({len(lines)})  -  {off} disabled", "  ".join(lines),
                          f"-# {E.SUCCESS} enabled   {E.DENIED} disabled   {LOCK} protected")

    @globalcontrol.command(name="disabled", description="Everything that is currently disabled")
    async def gc_disabled(self, ctx: commands.Context):
        if not self.store.disabled:
            return await self._reply(ctx, "# Disabled", f"{E.SUCCESS}  Nothing is disabled.")
        lines = []
        for (kind, name), e in sorted(self.store.disabled.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            tag = " **[emergency]**" if e["source"] == "emergency" else ""
            why = f"  -  {e['reason']}" if e["reason"] and e["source"] != "emergency" else ""
            lines.append(f"`{kind}` `{name}`{tag}{why}  -  <@{e['by']}> <t:{e['at']}:R>")
        await self._reply(ctx, f"# Disabled ({len(lines)})", "\n".join(lines))

    @globalcontrol.command(name="features", description="Feature flags and their state")
    async def gc_features(self, ctx: commands.Context):
        lines = []
        for name, desc in sorted(FEATURES.items()):
            mark = E.DENIED if find_block(feature=name) else E.SUCCESS
            lines.append(f"{mark} `{name}` - {desc}")
        await self._reply(ctx, "# Features", "\n".join(lines))

    @globalcontrol.command(name="disable", description="Globally disable a command, module or feature")
    async def gc_disable(self, ctx: commands.Context, kind: Kind, name: str, *, reason: Optional[str] = None):
        canon, err = self._resolve(kind, name)
        if err:
            return await self._reply(ctx, f"{E.DENIED}  {err}")
        if (kind, canon) in self.store.disabled:
            return await self._reply(ctx, f"{E.DENIED}  {kind} `{canon}` is already disabled.")

        async def do() -> str:
            if await self.store.disable(kind, canon, ctx.author.id, reason):
                return f"{E.SUCCESS}  **Disabled globally**\n{kind} `{canon}`" + (f"\n**Reason:** {reason}" if reason else "")
            return f"{E.DENIED}  {kind} `{canon}` is already disabled."

        if kind == "module":  # a whole module is a big switch: ask first
            view = _Confirm(ctx.author.id, f"{E.WARNING}  **Disable the whole `{canon}` module?**\n"
                            "Its commands, buttons and listeners stop working in every server.", do)
            view.message = await ctx.send(view=view, allowed_mentions=NO_PINGS)
        else:
            await self._reply(ctx, await do())

    @globalcontrol.command(name="enable", description="Re-enable a globally disabled command, module or feature")
    async def gc_enable(self, ctx: commands.Context, kind: Kind, name: str):
        canon = " ".join(name.lower().split())
        if kind == "module":
            canon = canon.removeprefix("cogs.").removesuffix(".py")
        if not await self.store.enable(kind, canon, ctx.author.id):
            return await self._reply(ctx, f"{E.DENIED}  {kind} `{canon}` is not disabled.")
        await self._reply(ctx, f"{E.SUCCESS}  **Re-enabled**\n{kind} `{canon}`")

    @globalcontrol.command(name="emergency", description="Emergency shutdown of all non-essential modules")
    async def gc_emergency(self, ctx: commands.Context, mode: Literal["on", "off"], *, reason: Optional[str] = None):
        if mode == "off":
            n = await self.store.emergency_off(ctx.author.id)
            if n < 0:
                return await self._reply(ctx, f"{E.DENIED}  No emergency shutdown is active.")
            return await self._reply(ctx, f"{E.SUCCESS}  **Emergency lifted**\n{n} module(s) restored.")
        if self.store.emergency:
            return await self._reply(ctx, f"{E.DENIED}  An emergency shutdown is already active.")
        targets = [m for m in self._loaded_modules() if m not in ESSENTIAL_MODULES]

        async def do() -> str:
            n = await self.store.emergency_on(targets, ctx.author.id, reason)
            if n < 0:
                return f"{E.DENIED}  An emergency shutdown is already active."
            return (f"{E.WARNING}  **EMERGENCY SHUTDOWN ACTIVE**\n{n} module(s) disabled in every server.\n"
                    f"Lift it with `{ctx.clean_prefix}gc emergency off`.")

        view = _Confirm(ctx.author.id, f"{E.WARNING}  **Emergency shutdown?**\n"
                        f"This disables **{len(targets)}** modules everywhere. Protected modules stay online "
                        "so you can lift it.", do)
        view.message = await ctx.send(view=view, allowed_mentions=NO_PINGS)

    @globalcontrol.command(name="restoreall", description="Re-enable everything that is disabled")
    async def gc_restoreall(self, ctx: commands.Context):
        n = len(self.store.disabled)
        if not n:
            return await self._reply(ctx, f"{E.DENIED}  Nothing is disabled.")

        async def do() -> str:
            return f"{E.SUCCESS}  **Restored**\n{await self.store.restore_all(ctx.author.id)} item(s) re-enabled."

        view = _Confirm(ctx.author.id, f"{E.WARNING}  **Re-enable all `{n}` disabled items** (and end any emergency)?", do)
        view.message = await ctx.send(view=view, allowed_mentions=NO_PINGS)

    @globalcontrol.command(name="history", description="Configuration history")
    async def gc_history(self, ctx: commands.Context, amount: int = 12):
        rows = await self.store.history(max(1, min(amount, 25)))
        if not rows:
            return await self._reply(ctx, "# Configuration History", "No changes yet.")
        lines = []
        for r in rows:
            target = f" {r['kind']} `{r['name']}`" if r["name"] else ""
            detail = f"  -  {r['detail']}" if r["detail"] else ""
            lines.append(f"<t:{r['at']}:R>  `{r['action']}`{target}  by <@{r['by']}>{detail}")
        await self._reply(ctx, "# Configuration History", "\n".join(lines))


async def setup(bot: commands.Bot):
    await bot.add_cog(GlobalControl(bot))
