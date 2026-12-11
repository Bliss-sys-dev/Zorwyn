import logging as _logging
import asyncio
import time

import discord
from discord import ui
from utils import emojis as E

BLACK = discord.Colour(0x010101)


class Accent:
    DEFAULT = BLACK
    SUCCESS = BLACK
    ERROR   = BLACK
    WARNING = BLACK
    INFO    = BLACK


def denied_container(reason: str) -> dict:
    container = ui.Container(accent_color=BLACK)
    container.add_item(ui.TextDisplay(content="**Process Denied !**"))
    container.add_item(ui.TextDisplay(content=f"{E.DENIED}  {reason}"))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


def mod_action_container(
    action: str,
    target_name: str,
    moderator_name: str,
    reason: str = None,
    dm_done: bool = False,
    extra_lines: list = None,
    bot_avatar: str = None,
) -> dict:
    dm_emoji   = E.SUCCESS if dm_done else E.DENIED
    reason_str = reason or "No reason provided"

    extra = ""
    if extra_lines:
        extra = "\n" + "\n".join(f"> **{line}**" for line in extra_lines)

    body = (
        f"{E.TARGET}  {target_name}\n"
        f"{E.MODERATOR}  **Moderator :** {moderator_name}\n\n"
        f"{E.CHANNEL}\n"
        f"> **Dm Done ?** {dm_emoji}\n"
        f"> **Reason :** `{reason_str}`"
        f"{extra}"
    )

    container = ui.Container(accent_color=BLACK)
    if bot_avatar:
        section = ui.Section(accessory=ui.Thumbnail(media=bot_avatar))
        section.add_item(ui.TextDisplay(content=f"{E.SUCCESS}  **{action}**"))
        section.add_item(ui.TextDisplay(content=body))
        container.add_item(section)
    else:
        container.add_item(ui.TextDisplay(content=f"{E.SUCCESS}  **{action}**"))
        container.add_item(ui.TextDisplay(content=body))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


# ─────────────────────────────────────────────────────────────────────────────
#  Punch cards — used by role / mute style commands instead of the plain
#  "tick + two lines" containers, so add / remove / mute / unmute each have
#  their own look and pulse straight out of the animated emoji pack.
# ─────────────────────────────────────────────────────────────────────────────

# kind -> (headline icon, badge icon, pulse icon, accent colour)
_PUNCH_STYLE = {
    "role_add": (E.ROLE_ADD, E.HX_PLUS,  E.TICK_PULSE,    discord.Colour(0x2ECC71)),
    "role_rem": (E.ROLE_REM, E.HX_MINUS, E.WARNING_BLINK, discord.Colour(0xE67E22)),
    "mute":     (E.MUTE,     E.HX_MUTE,  E.SHIELD_PULSE,  discord.Colour(0xE74C3C)),
    "unmute":   (E.UNMUTE,   E.HX_MUTE,  E.VOICEMASTER_PULSE, discord.Colour(0x3498DB)),
}

_MASKED = "||`hidden`||"


def _chip(label: str, value: str) -> str:
    """A tiny inline stat block: one label line, one bold value line."""
    return f"-# {label}\n**{value}**"


def punch_card(
    kind: str,
    target: discord.abc.User | discord.Member | None = None,
    *,
    headline: str = "",
    badge: str = "",
    before: str | None = None,
    after: str | None = None,
    chips: list[tuple[str, str]] | None = None,
    moderator: str | None = None,
    reason: str | None = None,
    footer: str | None = None,
    accent: discord.Colour | None = None,
    thumbnail: str | None = None,
    notes: list[str] | None = None,
) -> dict:
    """A richer, "punch card" style result panel for role & mute changes.

    Layout::

        ┌ <pulse emoji>  ## Headline
        │ [avatar]  <plus/minus icon>  badge text
        │ <target>
        │ ─────────────────────────────
        │ Before   →   After
        │ ─────────────────────────────
        │ small-label / bold-value  (up to 4)
        │ ─────────────────────────────
        │ Moderator · Reason
        │ notes (skipped / failed lines)
        └ footer

    ``kind`` is one of ``role_add``, ``role_rem``, ``mute``, ``unmute`` and decides the
    icon set + accent colour; ``accent`` overrides the colour (e.g. the role's own colour).
    Every emoji comes from the shared registry, so it degrades to Unicode when the pack
    has not been uploaded yet. ``before``/``after`` are masked as a spoiler when given as
    ``None`` so the "what changed" strip still reads left-to-right.
    """
    _head_ico, badge_ico, pulse_ico, colour = _PUNCH_STYLE.get(kind, _PUNCH_STYLE["role_add"])
    colour = accent or colour

    container = ui.Container(accent_color=colour)

    container.add_item(ui.TextDisplay(content=f"{pulse_ico}  ## {headline or 'Done'}"))

    who = f"{E.TARGET}  **{target}**" if target is not None else ""
    section = ui.Section(accessory=ui.Thumbnail(media=thumbnail or (target.display_avatar.url if target else "")))
    if badge:
        section.add_item(ui.TextDisplay(content=f"{badge_ico}  {badge}"))
    if who:
        section.add_item(ui.TextDisplay(content=who))
    container.add_item(section)

    if before is not None or after is not None:
        container.add_item(ui.Separator())
        container.add_item(
            ui.TextDisplay(
                content=f"{E.ARROW}  {before or _MASKED}   {E.RIGHT_ARROW}   {after or _MASKED}"
            )
        )

    chips = [c for c in (chips or []) if c and c[1]]
    if chips:
        container.add_item(ui.Separator())
        for label, value in chips[:4]:
            container.add_item(ui.TextDisplay(content=_chip(label, value)))

    meta = []
    if moderator:
        meta.append(f"{E.MODERATOR} {moderator}")
    if reason:
        meta.append(f"{E.REASON} {reason}")
    if meta:
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content="  ·  ".join(meta)))

    notes = [n for n in (notes or []) if n]
    if notes:
        container.add_item(ui.TextDisplay(content="-# " + " • ".join(notes[:10])))

    if footer:
        container.add_item(ui.TextDisplay(content=f"-# {footer}"))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


def action_container(
    title: str,
    lines: list,
    accent: discord.Colour = None,
) -> dict:
    container = ui.Container(accent_color=accent or BLACK)
    container.add_item(ui.TextDisplay(content=f"{E.SUCCESS}  **{title}**"))
    if lines:
        container.add_item(ui.TextDisplay(content="\n".join(lines)))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


def info_container(
    title: str,
    body: str,
    thumbnail_url: str = None,
) -> dict:
    container = ui.Container(accent_color=BLACK)
    if thumbnail_url:
        section = ui.Section(accessory=ui.Thumbnail(media=thumbnail_url))
        section.add_item(ui.TextDisplay(content=f"**{title}**"))
        section.add_item(ui.TextDisplay(content=body))
        container.add_item(section)
    else:
        container.add_item(ui.TextDisplay(content=f"**{title}**"))
        container.add_item(ui.TextDisplay(content=body))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


def ping_container(
    ws_ms: int,
    msg_ms: int,
    api_ms: int,
    bot_avatar: str,
) -> dict:
    body = (
        f"__**Websocket Latency**__ :  `{ws_ms} ms`\n"
        f"__**Message Latency**__  : `{msg_ms} ms`\n"
        f"__**API Latency**__   :  `{api_ms} ms`"
    )
    container = ui.Container(accent_color=BLACK)
    section   = ui.Section(accessory=ui.Thumbnail(media=bot_avatar))
    section.add_item(ui.TextDisplay(content=f"{E.PING}  **Bot's Latency**"))
    section.add_item(ui.TextDisplay(content=body))
    container.add_item(section)

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return {"view": view}


class _ConfirmView(ui.LayoutView):
    def __init__(self, author_id: int, author_name: str):
        super().__init__(timeout=10)
        self.author_id   = author_id
        self.author_name = author_name
        self.value: bool = False
        self._build()

    def _build(self):
        self.clear_items()
        container = ui.Container(accent_color=BLACK)
        container.add_item(
            ui.TextDisplay(content=f"**Do you want to continue?** {E.PROMPT}")
        )
        container.add_item(
            ui.TextDisplay(
                content=(
                    f"\u200b\n"
                    f"Are you sure **{self.author_name}** ?"
                    f" You have `10s` to decide."
                )
            )
        )
        container.add_item(ui.Separator())

        row = ui.ActionRow(
            ui.Button(
                label="Confirm",
                style=discord.ButtonStyle.secondary,
                emoji=E.CONFIRM,
                custom_id="VISION_confirm_yes",
            ),
            ui.Button(
                label="Remove",
                style=discord.ButtonStyle.danger,
                emoji=E.REMOVE,
                custom_id="VISION_confirm_no",
            ),
        )
        row.children[0].callback = self._confirm
        row.children[1].callback = self._remove
        container.add_item(row)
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
        section.add_item(ui.TextDisplay(content=f"## {E.INFO}  {self.bot_name} — {title}"))
        return section

    # ------------------------------------------------------------ pages
    def _page_bot_info(self) -> ui.Container:
        container = ui.Container(accent_color=BLACK)
        section   = ui.Section(accessory=ui.Thumbnail(media=self.bot_avatar))
        section.add_item(ui.TextDisplay(content=f"## {E.PING}  {self.bot_name} — System Info"))
        section.add_item(ui.TextDisplay(content=self.snap.get("bot_info_body", "")))
        container.add_item(section)
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay(content=self._live_line()))
        self._add_controls(container)
        return container

    def _page_team(self) -> ui.Container:
        container = ui.Container(accent_color=BLACK)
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
        container = ui.Container(accent_color=BLACK)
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
        container = ui.Container(accent_color=BLACK)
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

