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

ACCENT = discord.Colour(0x2B2D31)
MAX_PROOFS = 3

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


def mod_notice(title: str, body: str) -> dict:
    """Compact notice card, used for errors and refusals."""
    container = ui.Container(accent_color=ACCENT)
    container.add_item(ui.TextDisplay(content=f"**{title}**"))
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
) -> dict:
    """Clone's titled ``ui.card`` layout for channel actions (lock, unlock, …).

    ``### title`` · the result line · optional reason · ``-# by moderator``.
    """
    container = ui.Container(accent_color=accent or ACCENT)
    container.add_item(ui.TextDisplay(
        content=f"### {icon}  {title}" if icon else f"### {title}"
    ))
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
) -> dict:
    """The moderation result card: ``<@target> has been <verb>.`` plus the details."""
    reason_text = str(reason or "No reason provided").replace("\n", "\n> ")
    lines = [
        f"**{moderator.name}**",
        "",
        "**Reason:**",
        f"> {reason_text}",
    ]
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
        ui.TextDisplay(content=f"{target.mention} has been {verb}."),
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
