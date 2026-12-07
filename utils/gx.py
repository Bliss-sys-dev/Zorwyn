"""Shared helpers for the Garuda-parity cogs (cogs/gx_*.py).

* ``Store``      - per-guild JSON settings (atomic write + .bak, same helpers the rest of Zorwyn uses)
* ``ok/err/info`` - Components V2 reply cards in the Zorwyn look
* ``Pager``      - small button paginator (Components V2)
* ``attach``     - add a subcommand to a group that already exists in another cog
* ``parse_duration`` / ``fmt_duration`` - "10m", "1h30m", "2d" <-> seconds
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Callable, Iterable

import discord
from discord import ui
from discord.ext import commands

from utils.jsonstore import atomic_write_json, read_json

log = logging.getLogger("zorwyn.gx")

BLACK = discord.Colour(0x000000)
DATA_DIR = os.path.join("data", "gx")

TICK, CROSS, DOT, ARROW = "✅", "❌", "•", "➜"


# --------------------------------------------------------------------------- #
#  storage
# --------------------------------------------------------------------------- #
class Store:
    """data/gx/<name>.json  ->  {"<guild_id>": {...}}   (plus a "_global" bucket)."""

    def __init__(self, name: str, default: Callable[[], dict] | dict | None = None):
        self.path = os.path.join(DATA_DIR, f"{name}.json")
        self._default = default or {}
        self._data: dict | None = None

    def _load(self) -> dict:
        if self._data is None:
            self._data = read_json(self.path, dict)
        return self._data

    def g(self, guild_id: int | str) -> dict:
        """Live settings dict for a guild (created with defaults on first access)."""
        data = self._load()
        key = str(guild_id)
        if key not in data:
            d = self._default() if callable(self._default) else dict(self._default)
            data[key] = d
        else:  # fill in new default keys without touching existing values
            base = self._default() if callable(self._default) else self._default
            for k, v in base.items():
                if k not in data[key]:
                    data[key][k] = v.copy() if hasattr(v, "copy") else v
        return data[key]

    def has(self, guild_id: int | str) -> bool:
        return str(guild_id) in self._load()

    def all(self) -> dict:
        return self._load()

    def save(self) -> None:
        if self._data is not None:
            try:
                atomic_write_json(self.path, self._data)
            except OSError:
                log.exception("could not save %s", self.path)

    def drop(self, guild_id: int | str) -> None:
        self._load().pop(str(guild_id), None)
        self.save()


# --------------------------------------------------------------------------- #
#  reply cards
# --------------------------------------------------------------------------- #
def card(title: str | None = None, body: str | None = None, footer: str | None = None,
         *, accent: discord.Colour | None = None) -> ui.LayoutView:
    view = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=accent or BLACK)
    if title:
        c.add_item(ui.TextDisplay(f"**{title}**"))
    if body:
        if title:
            c.add_item(ui.Separator())
        # TextDisplay is capped (4000 chars); split long bodies over several blocks
        for i in range(0, len(body), 3800):
            c.add_item(ui.TextDisplay(body[i:i + 3800]))
    if footer:
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(f"-# {footer}"))
    view.add_item(c)
    return view


async def _send(ctx, view: ui.LayoutView):
    try:
        return await ctx.send(view=view)
    except discord.HTTPException:
        log.debug("could not send reply", exc_info=True)


async def ok(ctx, text: str, title: str | None = None):
    return await _send(ctx, card(title, f"{TICK} {text}"))


async def err(ctx, text: str, title: str | None = None):
    return await _send(ctx, card(title, f"{CROSS} {text}"))


async def info(ctx, title: str, body: str | None = None, footer: str | None = None):
    return await _send(ctx, card(title, body, footer))


async def usage(ctx, text: str):
    p = ctx.clean_prefix if hasattr(ctx, "clean_prefix") else ctx.prefix
    return await _send(ctx, card(None, f"{DOT} **Usage:** `{p}{text}`"))


# --------------------------------------------------------------------------- #
#  pagination
# --------------------------------------------------------------------------- #
class Pager(ui.LayoutView):
    def __init__(self, ctx, title: str, lines: list[str], per_page: int = 10, footer: str = ""):
        super().__init__(timeout=120)
        self.ctx, self.title, self.lines, self.per, self.footer = ctx, title, lines, per_page, footer
        self.page = 0
        self._build()

    @property
    def pages(self) -> int:
        return max(1, -(-len(self.lines) // self.per))

    def _build(self):
        self.clear_items()
        chunk = self.lines[self.page * self.per:(self.page + 1) * self.per]
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(f"**{self.title}** `[{len(self.lines)}]`"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay("\n".join(chunk) if chunk else "-# Nothing here yet."))
        c.add_item(ui.Separator(visible=False))
        c.add_item(ui.TextDisplay(f"-# Page {self.page + 1}/{self.pages}" + (f" • {self.footer}" if self.footer else "")))
        self.add_item(c)
        if self.pages > 1:
            prev = ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt = ui.Button(label="Next", style=discord.ButtonStyle.secondary, disabled=self.page >= self.pages - 1)
            prev.callback, nxt.callback = self._prev, self._next
            self.add_item(ui.ActionRow(prev, nxt))

    async def _own(self, i: discord.Interaction) -> bool:
        if i.user.id != self.ctx.author.id:
            await i.response.send_message("This menu is not yours.", ephemeral=True)
            return False
        return True

    async def _prev(self, i: discord.Interaction):
        if await self._own(i):
            self.page = max(0, self.page - 1)
            self._build()
            await i.response.edit_message(view=self)

    async def _next(self, i: discord.Interaction):
        if await self._own(i):
            self.page = min(self.pages - 1, self.page + 1)
            self._build()
            await i.response.edit_message(view=self)


async def paginate(ctx, title: str, lines: Iterable[str], per_page: int = 10, footer: str = ""):
    return await ctx.send(view=Pager(ctx, title, list(lines), per_page, footer))


# --------------------------------------------------------------------------- #
#  command plumbing
# --------------------------------------------------------------------------- #
def attach(bot: commands.Bot, group_name: str, *cmds: commands.Command) -> list[str]:
    """Add ``cmds`` as subcommands of an existing group. Returns the names that were added.

    Names that already exist on the group are skipped, so loading this twice or colliding with
    another cog can never break the bot.
    """
    grp = bot.get_command(group_name)
    added: list[str] = []
    if not isinstance(grp, commands.Group):
        log.warning("gx.attach: group %r not found", group_name)
        return added
    for cmd in cmds:
        names = {cmd.name, *cmd.aliases}
        if any(grp.get_command(n) for n in names):
            continue
        grp.add_command(cmd)
        added.append(cmd.name)
    return added


def detach(bot: commands.Bot, group_name: str, names: Iterable[str]) -> None:
    grp = bot.get_command(group_name)
    if isinstance(grp, commands.Group):
        for n in names:
            grp.remove_command(n)


def can_act(ctx, member: discord.Member) -> bool:
    """True when ctx.author outranks ``member`` (owner always passes)."""
    if ctx.author.id == ctx.guild.owner_id:
        return True
    return member.top_role < ctx.author.top_role


# --------------------------------------------------------------------------- #
#  time helpers
# --------------------------------------------------------------------------- #
_DUR = re.compile(r"(\d+)\s*(w|d|h|m|s)", re.I)
_MULT = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


def parse_duration(text: str) -> int | None:
    """'1h30m' -> 5400. Bare numbers are minutes. None when it can't be parsed."""
    text = (text or "").strip().lower()
    if not text:
        return None
    if text.isdigit():
        return int(text) * 60
    found = _DUR.findall(text)
    if not found or "".join(a + b for a, b in found) != text.replace(" ", ""):
        return None
    return sum(int(n) * _MULT[u.lower()] for n, u in found)


def fmt_duration(seconds: int | float) -> str:
    seconds = int(seconds)
    if seconds <= 0:
        return "0s"
    parts = []
    for name, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{name}")
            seconds %= size
    return " ".join(parts)


def now() -> float:
    return time.time()


def short(text: Any, n: int = 100) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def yn(flag: bool) -> str:
    return "Enabled" if flag else "Disabled"


def ch_mention(guild: discord.Guild, cid: int | None) -> str:
    if not cid:
        return "`Not set`"
    ch = guild.get_channel(cid)
    return ch.mention if ch else f"`deleted ({cid})`"


def role_mention(guild: discord.Guild, rid: int | None) -> str:
    if not rid:
        return "`Not set`"
    r = guild.get_role(rid)
    return r.mention if r else f"`deleted ({rid})`"


# --------------------------------------------------------------------------- #
#  confirmation prompt
# --------------------------------------------------------------------------- #
class _Confirm(ui.LayoutView):
    def __init__(self, ctx, text: str, timeout: float = 30):
        super().__init__(timeout=timeout)
        self.ctx, self.value = ctx, None
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(text))
        yes = ui.Button(label="Confirm", style=discord.ButtonStyle.danger)
        no = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        yes.callback, no.callback = self._yes, self._no
        c.add_item(ui.ActionRow(yes, no))
        self.add_item(c)

    async def interaction_check(self, i: discord.Interaction) -> bool:
        if i.user.id != self.ctx.author.id:
            await i.response.send_message("This prompt is not yours.", ephemeral=True)
            return False
        return True

    async def _yes(self, i: discord.Interaction):
        self.value = True
        await i.response.defer()
        self.stop()

    async def _no(self, i: discord.Interaction):
        self.value = False
        await i.response.defer()
        self.stop()


async def confirm(ctx, text: str, timeout: float = 30) -> bool:
    """Ask the author to confirm a destructive action. True only on an explicit Confirm click."""
    view = _Confirm(ctx, f"{text}\n-# Confirm within {int(timeout)}s.", timeout)
    msg = await ctx.send(view=view)
    await view.wait()
    try:
        await msg.delete()
    except discord.HTTPException:
        pass
    return bool(view.value)
