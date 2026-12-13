"""Clone-project (kitsu) moderation UI, ported to discord.py Components V2.

Direct ports of the Clone services:
  services/ui.js        -> notice() / card() with the event stripe colours
  services/modCard.js   -> mod_result_container() (the ban/kick/mute result card)
  services/modGuard.js  -> protected_target() (owner/bot refusals)
  services/modProof.js  -> proof_urls() / attachment_proofs()
  services/chanTools.js -> action_card() (lock/unlock single-line card)
  services/text/moderation/modReply -> mod_notice()

Emoji keys mirror Clone's ``media/emojis.json``; the artwork is the same pack
imported into Zorwyn as ``cz_*`` (registry keys ``CZ_*``). ``vision.emojis.E``
resolves at call time, so the real custom emoji appears as soon as the startup
upload finishes.
"""
from __future__ import annotations

import random
import re

import discord
from discord import ui

try:  # resolved at call time so a later upload is picked up
    from vision.emojis import E as _EMOJI
except Exception:  # pragma: no cover - keeps the module importable standalone
    class _EmojiFallback:
        def __getattr__(self, _key):
            return ""
    _EMOJI = _EmojiFallback()

MAX_PROOFS = 3
NO_MENTIONS = discord.AllowedMentions.none()

# modCard.js / modReply accent (the neutral grey container).
ACCENT = discord.Colour(0x2B2D31)

# ui.js STRIPE: only events get a pastel stripe; base is left with no accent.
COLOUR = {
    "success": discord.Colour(0xBAFFE5),
    "warning": discord.Colour(0xFFDAA1),
    "error":   discord.Colour(0xFFA7A7),
}

# Clone emoji key -> Zorwyn registry key (same artwork, cz_ prefix).
_EMOJI_KEY = {
    "success":        "CZ_SUCCESS",
    "error":          "CZ_ERROR",
    "warning":        "CZ_WARNING",
    "info":           "CZ_INFO",
    "timer":          "CZ_TIMER",
    "lock":           "CZ_LOCK",
    "unlock":         "CZ_UNLOCK",
    "hide":           "CZ_HIDE",
    "unhide":         "CZ_UNHIDE",
    "delete":         "CZ_DELETE",
    "verified":       "CZ_VERIFIED",
    "cat_moderation": "CZ_CAT_MODERATION",
}


def emoji(key: str) -> str:
    """Custom emoji tag for a Clone emoji key (fallback glyph until uploaded)."""
    registry_key = _EMOJI_KEY.get(key)
    return getattr(_EMOJI, registry_key, "") if registry_key else ""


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


def _box(kind: str = "base") -> ui.Container:
    """ui.js ``box``: an accent stripe for events, no accent at all for base."""
    colour = COLOUR.get(kind)
    return ui.Container(accent_color=colour) if colour else ui.Container()


_SOFT = re.compile(r"^([A-Z])(?=[a-z'\u2019])")


def _soft(message: str) -> str:
    """ui.js ``soft``: lower-case the first letter of a short reply."""
    if not isinstance(message, str):
        return message
    return _SOFT.sub(lambda m: m.group(1).lower(), message, count=1)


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


# ── ui.js ────────────────────────────────────────────────────────────────
def notice(kind: str, message: str, *, footer: str = None) -> dict:
    """ui.notice: coloured stripe, icon, one message, optional footer."""
    icon = emoji(kind)
    message = _soft(message)
    container = _box(kind)
    container.add_item(ui.TextDisplay(content=f"{icon} {message}" if icon else str(message)))
    if footer:
        container.add_item(ui.TextDisplay(content=f"-# {footer}"))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


def card(
    *,
    title: str = None,
    lines=None,
    footer: str = None,
    kind: str = "base",
    thumbnail: str = None,
) -> dict:
    """ui.card: ``### title`` + body (+ footer), optional thumbnail section."""
    if lines is None:
        body = None
    elif isinstance(lines, (list, tuple)):
        body = "\n".join(str(x) for x in lines if x)
    else:
        body = str(lines)

    container = _box(kind)
    if thumbnail:
        text = "\n".join(x for x in (f"### {title}" if title else None, body) if x)
        section = ui.Section(accessory=ui.Thumbnail(media=thumbnail))
        section.add_item(ui.TextDisplay(content=text))
        container.add_item(section)
    else:
        if title:
            container.add_item(ui.TextDisplay(content=f"### {title}"))
        if body:
            container.add_item(ui.TextDisplay(content=body))
    if footer:
        container.add_item(ui.TextDisplay(content=f"-# {footer}"))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


_TITLE_LINE = re.compile(r"^\*\*(.+?)\*\*$")


def panel(text, *, kind: str = "base", thumbnail: str = None) -> ui.LayoutView:
    """Clone ``ui.card`` for free-form markdown text.

    A leading ``**Title**`` line is promoted to the Clone ``### Title`` heading;
    everything else is kept verbatim. Neutral panels carry no stripe, while
    ``kind`` adds the pastel event stripe. Returns the ``LayoutView`` so the
    dozens of local ``_view(text)`` helpers can keep returning a view.
    """
    text = "" if text is None else str(text)
    lines = text.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        match = _TITLE_LINE.match(stripped)
        if match:
            lines[i] = f"### {match.group(1)}"
        break

    body = "\n".join(lines).strip("\n")
    container = _box(kind)
    if thumbnail:
        section = ui.Section(accessory=ui.Thumbnail(media=thumbnail))
        section.add_item(ui.TextDisplay(content=body))
        container.add_item(section)
    else:
        container.add_item(ui.TextDisplay(content=body))
    return _layout(container)


# ── chanTools.js ─────────────────────────────────────────────────────────
def action_card(
    *,
    line: str,
    note: str = None,
    kind: str = "warning",
    icon: str | None = None,
) -> dict:
    """Channel action card: one icon-prefixed line plus an optional ``-# note``."""
    glyph = emoji(kind) if icon is None else icon
    container = _box(kind)
    container.add_item(ui.TextDisplay(content=f"{glyph} {line}" if glyph else line))
    if note:
        container.add_item(ui.TextDisplay(content=f"-# {note}"))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


# ── moderation modReply (grey title card) ────────────────────────────────
def mod_notice(title: str, body: str) -> dict:
    """Clone ``modReply``: grey container, **title**, divider, body. No emoji."""
    container = ui.Container(accent_color=ACCENT)
    container.add_item(ui.TextDisplay(content=f"**{title}**"))
    container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small, visible=True))
    container.add_item(ui.TextDisplay(content=body))
    return {"view": _layout(container), "allowed_mentions": NO_MENTIONS}


# ── modCard.js ───────────────────────────────────────────────────────────
def mod_result_container(
    *,
    verb: str,
    target,
    moderator,
    reason: str = None,
    duration: str = None,
    proofs: list[str] | None = None,
    note: str = None,
) -> dict:
    """Build Clone's moderation result layout.

    ``<@target> has been <verb>.`` then a grey container holding the moderator,
    the reason, the duration and the target's avatar, plus a proof gallery.
    The reason block is skipped when no reason was supplied (role changes have
    none), matching the command's own arguments.
    """
    lines = [f"**{moderator.name}**"]
    if reason is not None and str(reason).strip():
        reason_text = str(reason).replace("\n", "\n> ")
        lines += ["", "**Reason:**", f"> {reason_text}"]
    if duration:
        lines += ["", "**Duration:**", f"> {duration}"]

    section = ui.Section(accessory=ui.Thumbnail(media=target.display_avatar.with_size(256).url))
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
        ui.TextDisplay(content=f"{target.mention} has been {verb}."),
        container,
    )
    return {"view": view, "allowed_mentions": NO_MENTIONS}


# ── modGuard.js ──────────────────────────────────────────────────────────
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
