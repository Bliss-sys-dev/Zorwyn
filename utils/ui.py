"""Shared Components V2 reply helpers, rendered in the Clone (kitsu) design.

The public helpers keep their original signatures so the existing call sites
keep working; only the layout changes to match the Clone cards:

* ``### Title`` headings instead of bold titles,
* pastel event stripes on notices, no stripe on neutral cards,
* ``-#`` footers and dim skip/failure notes.

``utils/modcard.py`` is the single source of the Clone primitives.
"""
from __future__ import annotations

import asyncio
import logging as _logging
import time

import discord
from discord import ui

from utils import emojis as E
from utils.modcard import card, notice

BLACK = discord.Colour(0x010101)


class Accent:
    DEFAULT = BLACK
    SUCCESS = BLACK
    ERROR = BLACK
    WARNING = BLACK
    INFO = BLACK


# ─────────────────────────────────────────────────────────────────────────────
#  Neutral / refused replies
# ─────────────────────────────────────────────────────────────────────────────
def denied_container(reason: str) -> dict:
    """Clone ``ui.notice("error", …)``: red stripe, error icon, one message."""
    return notice("error", reason)


def action_result(
    target: str,
    detail: str,
    kind: str = "role_add",
    *,
    accent: discord.Colour | None = None,
    note: str | None = None,
) -> dict:
    """Minimal Clone result card:::

        ### Result
        ✓  @user
        →  @role
        -# optional note

    ``target`` identifies who was changed (usually a member mention) and
    ``detail`` is what changed (a role mention, a duration, …).
    """
    lines = [f"{E.SUCCESS}  {target}", f"{E.ARROW}  {detail}"]
    if note:
        lines.append(f"-# {note}")
    return card(title="Result", lines=lines)


def action_container(
    title: str,
    lines: list,
    accent: discord.Colour = None,
) -> dict:
    """Clone success card: ``### Title`` + the supplied lines."""
    return card(title=title, lines=lines, kind="success")


def info_container(
    title: str,
    body: str,
    thumbnail_url: str = None,
) -> dict:
    """Clone neutral card: ``### Title`` + body, optional thumbnail."""
    return card(title=title, lines=body, thumbnail=thumbnail_url)


def mod_action_container(
    action: str,
    target_name: str,
    moderator_name: str,
    reason: str = None,
    dm_done: bool = False,
    extra_lines: list = None,
    bot_avatar: str = None,
) -> dict:
    """Clone moderation result card (kept for API compatibility)."""
    reason_str = reason or "No reason provided"
    lines = [
        f"{E.SUCCESS if dm_done else E.ERROR}  **DM:** "
        f"{'Delivered' if dm_done else 'Failed'}",
        f"**Moderator:** {moderator_name}",
        f"**Reason:** {reason_str}",
    ]
    if extra_lines:
        lines.extend(f"**{line}**" for line in extra_lines)
    return card(
        title=action,
        lines=lines,
        footer=f"Target: {target_name}",
        thumbnail=bot_avatar,
    )


def ping_container(
    ws_ms: int,
    msg_ms: int,
    api_ms: int,
    bot_avatar: str,
) -> dict:
    """Clone latency card with the bot avatar as the thumbnail."""
    body = "\n".join([
        f"{E.PING}  **Websocket:** `{ws_ms} ms`",
        f"{E.PING}  **Message:** `{msg_ms} ms`",
        f"{E.PING}  **API:** `{api_ms} ms`",
    ])
    return card(title="Latency", lines=body, thumbnail=bot_avatar)


# ─────────────────────────────────────────────────────────────────────────────
#  Confirmation prompt
# ─────────────────────────────────────────────────────────────────────────────
class _ConfirmView(ui.LayoutView):
    def __init__(self, author_id: int, author_name: str):
        super().__init__(timeout=10)
        self.author_id   = author_id
        self.author_name = author_name
        self.value: bool = False
        self._build()

    def _build(self):
        self.clear_items()
        container = ui.Container(accent_color=discord.Colour(0xFFDAA1))
        container.add_item(ui.TextDisplay(content="### Confirm Action"))
        container.add_item(
            ui.TextDisplay(
                content=(
                    f"Are you sure **{self.author_name}**?\n"
                    f"You have `10s` to decide."
                )
            )
        )
        container.add_item(ui.Separator())

        row = ui.ActionRow(
            ui.Button(
                label="Confirm",
                style=discord.ButtonStyle.success,
                emoji=E.CONFIRM,
                custom_id="VISION_confirm_yes",
            ),
            ui.Button(
                label="Cancel",
                style=discord.ButtonStyle.secondary,
                emoji=E.REMOVE,
                custom_id="VISION_confirm_no",
            ),
        )
        row.children[0].callback = self._confirm
        row.children[1].callback = self._remove
        container.add_item(row)
        container.add_item(ui.TextDisplay(content="-# Prompt expires automatically"))
        self.add_item(container)

    async def _confirm(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                f"{E.DENIED} This is not your prompt!", ephemeral=True
            )
        self.value = True
        self.stop()
        await interaction.response.defer()

    async def _remove(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                f"{E.DENIED} This is not your prompt!", ephemeral=True
            )
        self.value = False
        self.stop()
        await interaction.response.defer()

    async def on_timeout(self):
        self.value = False
        self.stop()


async def confirmation_prompt(ctx, bot_user) -> bool:
    view = _ConfirmView(
        author_id   = ctx.author.id,
        author_name = ctx.author.name,
    )
    msg = await ctx.send(view=view)
    await view.wait()
    try:
        await msg.delete()
    except Exception:
        _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
    return view.value


# ─────────────────────────────────────────────────────────────────────────────
#  Stats panel
# ─────────────────────────────────────────────────────────────────────────────
class _StatsPagedView(ui.LayoutView):
    """`stats` panel. Pages: Bot Info, Team, Partners, Partner Bots.

    Live: once `start_live(message)` is called the panel re-fetches its data through
    `provider()` every REFRESH_EVERY seconds and edits the message, for LIVE_SECONDS.
    After that it pauses; the Refresh button (or switching page) wakes it up again.
    """

    LIVE_SECONDS  = 600
    REFRESH_EVERY = 15

    def __init__(
        self,
        author_id: int,
        bot_name: str,
        bot_avatar: str,
        invite_url: str,
        support_url: str,
        snapshot: dict,
        provider=None,
    ):
        super().__init__(timeout=self.LIVE_SECONDS + 120)
        self.author_id   = author_id
        self.bot_name    = bot_name
        self.bot_avatar  = bot_avatar
        self.invite_url  = invite_url
        self.support_url = support_url
        self.snap        = snapshot
        self.provider    = provider
        self.message     = None
        self.live        = False
        self.current_page = 0
        self._task       = None
        self._last_press = 0.0
        self._build()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _n(x) -> str:
        try:
            return f"{int(x):,}"
        except Exception:
            return "0"

    def _live_line(self) -> str:
        ts = int(self.snap.get("updated") or time.time())
        if self.live:
            return f"-# 🟢 Live · updated <t:{ts}:R>"
        return f"-# ⚪ Paused · last update <t:{ts}:R> · press Refresh"

    def _header(self, title: str) -> ui.Section:
        section = ui.Section(accessory=ui.Thumbnail(media=self.bot_avatar))
        section.add_item(ui.TextDisplay(content=f"### {title}"))
        return section

    # ------------------------------------------------------------ pages
    def _page_bot_info(self) -> ui.Container:
        container = ui.Container()
        section   = ui.Section(accessory=ui.Thumbnail(media=self.bot_avatar))
        section.add_item(ui.TextDisplay(content="### System Info"))
        section.add_item(ui.TextDisplay(content=self.snap.get("bot_info_body", "")))
        container.add_item(section)
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content=self._live_line()))
        self._add_controls(container)
        return container

    def _page_team(self) -> ui.Container:
        container = ui.Container()
        section   = self._header("Team Info")
        team_data = self.snap.get("team_data", {})

        body_parts = []
        for role in ("Owner", "Developer", "Staff"):
            members = team_data.get(role, [])
            if not members:
                continue
            body_parts.append(f"__**{role}:**__")
            for i, (display_name, username, uid) in enumerate(members, start=1):
                body_parts.append(
                    f"`{i}.` [{display_name}](https://discord.com/users/{uid})  —  `{username}`"
                )
            body_parts.append("")

        if not body_parts:
            body_parts = ["*No team members configured.*"]

        section.add_item(ui.TextDisplay(content="\n".join(body_parts)))
        container.add_item(section)
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content=self._live_line()))
        self._add_controls(container)
        return container

    def _page_partners(self) -> ui.Container:
        container = ui.Container()
        section   = self._header("Partners")
        partners  = self.snap.get("partners", [])

        if not partners:
            body = "*No partner servers configured yet.*"
        else:
            total = sum(p.get("members", 0) for p in partners)
            lines = [f"**Total members :** `{self._n(total)}`  ·  **Partners :** `{len(partners)}`", ""]
            for i, p in enumerate(partners, start=1):
                name, link, members = p.get("name"), p.get("invite"), p.get("members", 0)
                label = f"[{name}]({link})" if link else f"**{name}**"
                lines.append(f"`{i}.` {label}  —  `{self._n(members)} members`")
            body = "\n".join(lines)

        section.add_item(ui.TextDisplay(content=body))
        container.add_item(section)
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content=self._live_line()))
        self._add_controls(container)
        return container

    def _page_partner_bots(self) -> ui.Container:
        container = ui.Container()
        section   = self._header("Partner Bots")
        bots      = self.snap.get("partner_bots", [])

        lines = []
        for b in bots:
            name, link, bid = b.get("name"), b.get("invite"), b.get("bot_id")
            label = f"[{name}]({link})" if link else f"**{name}**"
            lines.append(f"`{b.get('num')}.` {label}  —  <@{bid}>")
        body = "\n".join(lines) if lines else "*No partner bots configured yet.*"

        section.add_item(ui.TextDisplay(content=body))
        container.add_item(section)
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content=self._live_line()))
        self._add_controls(container)
        return container

    def _add_controls(self, container: ui.Container):
        select = ui.Select(
            placeholder="Select a page…",
            min_values=1,
            max_values=1,
            custom_id="stats_page_select",
            options=[
                discord.SelectOption(label="Bot Info", value="0",
                                     description="System & runtime information",
                                     default=(self.current_page == 0)),
                discord.SelectOption(label="Team Info", value="1",
                                     description="Owners, developers & staff",
                                     default=(self.current_page == 1)),
                discord.SelectOption(label="Partners", value="2",
                                     description="Partner servers & total members",
                                     default=(self.current_page == 2)),
                discord.SelectOption(label="Partner Bots", value="3",
                                     description="Bots we are partnered with",
                                     default=(self.current_page == 3)),
            ],
        )
        select.callback = self._on_select
        container.add_item(ui.ActionRow(select))

        refresh = ui.Button(label="Refresh", style=discord.ButtonStyle.secondary,
                            custom_id="stats_refresh")
        refresh.callback = self._on_refresh
        container.add_item(ui.ActionRow(
            refresh,
            ui.Button(label="Invite",  style=discord.ButtonStyle.link, url=self.invite_url),
            ui.Button(label="Support", style=discord.ButtonStyle.link, url=self.support_url),
        ))

    def _build(self):
        self.clear_items()
        page = {0: self._page_bot_info, 1: self._page_team, 2: self._page_partners}.get(
            self.current_page, self._page_partner_bots)
        self.add_item(page())

    # ------------------------------------------------------------ live loop
    def start_live(self, message):
        """Call once, right after the panel message is sent."""
        self.message = message
        self._wake()

    def _wake(self):
        if not self.provider or not self.message:
            return
        self.live = True
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self._loop())

    async def _refresh_data(self):
        if self.provider:
            self.snap = await self.provider()

    async def _loop(self):
        end = time.time() + self.LIVE_SECONDS
        try:
            while time.time() < end and not self.is_finished():
                await asyncio.sleep(self.REFRESH_EVERY)
                try:
                    await self._refresh_data()
                    self._build()
                    await self.message.edit(view=self)
                except discord.NotFound:
                    return                       # message deleted
                except discord.HTTPException:
                    continue                     # rate limit / hiccup: try next round
                except Exception:
                    continue
            self.live = False
            self._build()
            await self.message.edit(view=self)   # show "Paused"
        except asyncio.CancelledError:
            pass
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    async def on_timeout(self):
        self.live = False
        if self._task and not self._task.done():
            self._task.cancel()

    # ------------------------------------------------------------ callbacks
    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                f"{E.DENIED} This panel isn't for you!", ephemeral=True)
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        self.current_page = int(interaction.data["values"][0])
        self._build()
        await interaction.response.edit_message(view=self)
        if not self.live:
            self._wake()

    async def _on_refresh(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        now = time.time()
        if now - self._last_press < 3:
            return await interaction.response.defer()
        self._last_press = now
        await interaction.response.defer()
        try:
            await self._refresh_data()
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        self.live = bool(self.provider)
        self._build()
        await interaction.edit_original_response(view=self)
        self._wake()


def stats_paged_container(
    author_id: int,
    bot_name: str,
    bot_avatar: str,
    invite_url: str,
    support_url: str,
    snapshot: dict,
    provider=None,
) -> _StatsPagedView:
    return _StatsPagedView(
        author_id   = author_id,
        bot_name    = bot_name,
        bot_avatar  = bot_avatar,
        invite_url  = invite_url,
        support_url = support_url,
        snapshot    = snapshot,
        provider    = provider,
    )
