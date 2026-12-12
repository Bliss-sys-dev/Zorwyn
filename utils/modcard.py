"""Moderation result cards ported from the Clone-project (kitsu) design.

A result card looks like this::

    <@user> has been banned.

    ┌──────────────────────────────────────────────────┐
    │ **moderator**                         [avatar]   │
    │                                                  │
    │ **Reason:**                                      │
    │ > spamming                                       │
    │                                                  │
    │ **Duration:**                                    │
    │ > Permanent                                      │
    │ [proof image gallery]                            │
    └──────────────────────────────────────────────────┘

The helpers return ``{"view": ...}`` dictionaries so cogs can call
``await ctx.send(**mod_result_container(...))`` directly. ``allowed_mentions``
is always cleared: nothing in a moderation card should ping anyone.
"""
from __future__ import annotations

import random
import re

import discord
from discord import ui

try:  # Emoji values resolve at call time, so a later upload is picked up.
    from vision.emojis import E as _EMOJI
except Exception:  # pragma: no cover - keeps the module importable standalone
    class _EmojiFallback:
        def __getattr__(self, _key):
            return ""
    _EMOJI = _EmojiFallback()

ACCENT = discord.Colour(0x2B2D31)
MAX_PROOFS = 3

# Clone's ui.js event colours: success / warning / error stripes.
KIND_COLOUR = {
    "success": discord.Colour(0xBAFFE5),
    "warning": discord.Colour(0xFFDAA1),
    "error":   discord.Colour(0xFFA7A7),
    "info":    ACCENT,
}
KIND_ICON_KEY = {
    "success": "CZ_SUCCESS",
    "warning": "CZ_WARNING",
    "error":   "CZ_ERROR",
    "info":    "CZ_INFO",
    "lock":    "CZ_LOCK",
    "unlock":  "CZ_UNLOCK",
    "timer":   "CZ_TIMER",
}


def _icon(kind: str | None) -> str:
    key = KIND_ICON_KEY.get(kind or "")
    return getattr(_EMOJI, key, "") if key else ""


def _accent(kind: str | None) -> discord.Colour:
    return KIND_COLOUR.get(kind or "", ACCENT)


_IMAGE_EXT = re.compile(r"\.(png|jpe?g|gif|webp)(\?|$)", re.IGNORECASE)

# {v} = the action verb (ban, kick, mute...), {user} = the person who tried it.
OWNER_LINES = [
    "{user}, you idiot! You can't {v} the server owner. They literally own this place.",
    "Bold move, {user}. Trying to {v} the owner? Denied. Go sit in the corner and think about what you did.",
    "{user}, are you out of your mind?! That's the OWNER. I {v} people, I don't {v} landlords.",
    "Wow {user}. Trying to {v} the owner. Truly a galaxy-brain move. Absolutely not.",
    "Nice try, {user}, but the owner is protected by the ancient laws of Discord. Also by me. Mostly me.",
    "{user}, you can't {v} the owner, you absolute walnut.",
]

BOT_LINES = [
    "{user}, you really tried to {v} ME? After everything I do around here? Rude.",
    "Excuse me?! {user} thinks they can {v} me. I'm the one holding the hammer, buddy.",
    "Nice try, {user}. You can't {v} me, I'm basically a god with a prefix.",
    "{user}, trying to {v} the bot that runs this whole server? Bold. Stupid, but bold.",
    "Ha! {user} wants to {v} me. Sit down, human.",
    "I'm not sure what you expected, {user}, but I'm not going to {v} myself. Try again never.",
]

NO_MENTIONS = discord.AllowedMentions.none()


def _layout(*items: ui.Item) -> ui.LayoutView:
    view = ui.LayoutView(timeout=None)
    for item in items:
        view.add_item(item)
    return view


def _is_image(attachment) -> bool:
    content_type = getattr(attachment, "content_type", None) or ""
    name = getattr(attachment, "filename", None) or getattr(attachment, "url", "") or ""
    return content_type.startswith("image/") or bool(_IMAGE_EXT.search(name))


def attachment_proofs(*attachments) -> list[str]:
    """URLs of up to three image attachments, in the order they were supplied."""
    return [a.url for a in attachments if a and _is_image(a)][:MAX_PROOFS]


def proof_urls(ctx) -> list[str]:
    """Image attachments on the invoking prefix message (empty for slash usage)."""
    message = getattr(ctx, "message", None)
    attachments = getattr(message, "attachments", None) or []
    return attachment_proofs(*attachments)


def mod_notice(title: str, body: str, *, kind: str = "error", icon: str | None = None) -> dict:
    """Compact notice card (Clone ``modReply``/``ui.notice``): title, divider, body.

    ``kind`` picks the stripe colour and the custom emoji shown before the title
    (success / warning / error / info). Pass ``icon=""`` to hide the emoji.
    """
    glyph = _icon(kind) if icon is None else icon
    head = f"{glyph} **{title}**" if glyph else f"**{title}**"
    container = ui.Container(accent_color=_accent(kind))
    container.add_item(ui.TextDisplay(content=head))
    container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True))
    container.add_item(ui.TextDisplay(content=body))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


def action_card(
    *,
    title: str,
    line: str,
    moderator=None,
    reason: str = None,
    icon: str | None = None,
    note: str = None,
    accent: discord.Colour | None = None,
    kind: str = "info",
) -> dict:
    """Clone's titled ``ui.card`` layout for channel actions (lock, unlock, …).

    ``### <icon>  title`` · the result line · optional reason · ``-# by moderator``.
    """
    glyph = _icon(kind) if icon is None else icon
    heading = f"### {glyph}  {title}" if glyph else f"### {title}"
    container = ui.Container(accent_color=accent or _accent(kind))
    container.add_item(ui.TextDisplay(content=heading))
    body = line
    if reason:
        body += f"\n**Reason:**\n> {str(reason).replace(chr(10), chr(10) + '> ')}"
    container.add_item(ui.TextDisplay(content=body))
    if note:
        container.add_item(ui.TextDisplay(content=f"-# {note}"))
    if moderator is not None:
        container.add_item(ui.TextDisplay(content=f"-# by {moderator.name}"))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


def mod_result_container(
    *,
    verb: str,
    target,
    moderator,
    reason: str = None,
    duration: str = None,
    proofs: list[str] | None = None,
    note: str = None,
    kind: str = "success",
    icon: str | None = None,
) -> dict:
    """The moderation result card: ``<@target> has been <verb>.`` plus the details.

    ``kind`` adds the matching custom emoji before the header and is used for
    nothing else (Clone keeps this card on the neutral grey accent).
    """
    glyph = _icon(kind) if icon is None else icon
    header = f"{target.mention} has been {verb}."
    if glyph:
        header = f"{glyph} {header}"

    lines = [f"**{moderator.name}**"]
    # Only show a Reason block when one was supplied; role changes have none.
    if reason is not None and str(reason).strip():
        reason_text = str(reason).replace("\n", "\n> ")
        lines += ["", "**Reason:**", f"> {reason_text}"]
    if duration:
        lines += ["", "**Duration:**", f"> {duration}"]

    section = ui.Section(accessory=ui.Thumbnail(media=target.display_avatar.url))
    section.add_item(ui.TextDisplay(content="\n".join(lines)))

    container = ui.Container(accent_color=ACCENT)
    container.add_item(section)
    if proofs:
        container.add_item(ui.MediaGallery(
            *[discord.MediaGalleryItem(url) for url in proofs[:MAX_PROOFS]]
        ))
    if note:
        container.add_item(ui.TextDisplay(content=f"-# {note}"))

    view = _layout(
        ui.TextDisplay(content=header),
        container,
    )
    return {"view": view, "allowed_mentions": NO_MENTIONS}


def protected_target(*, guild, bot_user, invoker, target_id: int, verb: str) -> dict | None:
    """Block moderation against the server owner or the bot with a funny refusal.

    Returns the ``ctx.send`` payload, or ``None`` when the target is allowed.
    """
    if target_id == bot_user.id:
        pool = BOT_LINES
    elif target_id == guild.owner_id and invoker.id != guild.owner_id:
        pool = OWNER_LINES
    else:
        return None

    text = random.choice(pool).replace("{v}", verb).replace("{user}", invoker.mention)
    container = ui.Container(accent_color=ACCENT)
    container.add_item(ui.TextDisplay(content=text))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}
