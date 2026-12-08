import logging as _logging
import discord
from discord import ui
from discord.ext import commands
import json
import os
from utils.jsonstore import atomic_write_json, read_json
import io
import asyncio
import traceback
from datetime import datetime
from uuid import uuid4
from vision.emojis import E as _EMGR, partial as _EMOJI_PARTIAL
import re as _re

from utils.config import OWNER_IDS

def _mgr_partial(key: str) -> discord.PartialEmoji:
    return _EMOJI_PARTIAL(key)

E_TICKET     = _mgr_partial("TICKET")
E_SUCCESS    = _mgr_partial("SUCCESS")
E_ERROR      = _mgr_partial("ERROR")
E_LOCK       = _mgr_partial("VM_LOCK")
E_UNLOCK     = _mgr_partial("VM_UNLOCK")
E_CLAIM      = _mgr_partial("VM_CLAIM")
E_CLOSE      = _mgr_partial("VM_BAN")
E_DELETE     = _mgr_partial("DELETE")
E_REOPEN     = _mgr_partial("VM_RENAME")
E_TRANSCRIPT = _mgr_partial("GLOBAL")

S_FILTER   = _EMGR["GLOBAL"]
S_DOT      = _EMGR["ARROW"]
S_PLAYLIST = _EMGR["GLOBAL"]
S_ARROW_R  = _EMGR["ARROW"]
S_INFO     = _EMGR["ARROW"]
S_FAVOURITE= _EMGR["ARROW"]
S_SUCCESS  = _EMGR["SUCCESS"]
S_ERROR    = _EMGR["ERROR"]

BLACK     = discord.Colour(0x000000)
DATA_DIR  = "data"
DATA_FILE = os.path.join(DATA_DIR, "tickets.json")

COMMON_PREFIXES      = ("&", "!", ".", "?", ";", ",", "+", "-", ">", "$")
OPEN_CATEGORY_NAME   = "Zorwyn Tickets"
CLOSED_CATEGORY_NAME = "Closed Tickets"

if not os.path.exists(DATA_DIR):
    os.makedirs(DATA_DIR)


# ─── DATA HELPERS ────────────────────────────────────────────────────────────

def load_data() -> dict:
    """Read tickets.json (falls back to the .bak copy, never to a silent empty dict on a
    corrupt file, so a bad read can no longer wipe every server's tickets on the next save)."""
    data = read_json(DATA_FILE)
    return data if isinstance(data, dict) else {}

def save_data(data: dict):
    atomic_write_json(DATA_FILE, data)

def get_guild_data(guild_id: int) -> dict:
    data = load_data()
    gid  = str(guild_id)
    if gid not in data:
        data[gid] = {
            "panels":           {},   # panelId -> panel config
            "tickets":          {},
            "staffRoles":       [],
            "totalTickets":     0,
            "openCategoryId":   None,
            "closedCategoryId": None,
        }
        save_data(data)
    return data[gid]

def _new_panel_defaults(name: str = "Support Tickets") -> dict:
    """Return a fresh panel config dict."""
    return {
        "name":        name,          # admin-facing name e.g. "Channel 1 Panel"
        "title":       name,
        "description": "Need help? Select a category below to open a ticket.\nOur staff will assist you shortly.",
        "placeholder": "Select a category to open ticket",
        "ui_mode":     "dropdown",    # "dropdown" | "buttons"
        "thumbnail":   None,
        "image":       None,
        "enabled":     True,
        "logChannel":  None,
        "maxTickets":  3,
        "ticketMessage": "Welcome {user}! Please describe your issue and staff will assist you shortly.",
        "categories":  [],            # list of {name, description, emoji}
    }

def get_or_create_panel(gd: dict, panel_id: str) -> dict:
    if panel_id not in gd["panels"]:
        gd["panels"][panel_id] = _new_panel_defaults()
    return gd["panels"][panel_id]


# ─── UTILS ───────────────────────────────────────────────────────────────────

async def _get_or_create_category(
    guild: discord.Guild,
    gd: dict,
    key: str,
    name: str,
    staff_role_ids: list = None,
) -> discord.CategoryChannel | None:
    data = load_data()
    gid  = str(guild.id)
    if gid not in data:
        data[gid] = gd

    cat_id   = data[gid].get(key)
    category = None

    if cat_id:
        category = guild.get_channel(int(cat_id))
        if category and isinstance(category, discord.CategoryChannel):
            return category
        data[gid][key] = None

    for c in guild.categories:
        if c.name.lower() == name.lower():
            data[gid][key] = c.id
            save_data(data)
            return c

    try:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me:           discord.PermissionOverwrite(
                view_channel=True, manage_channels=True,
                send_messages=True, read_message_history=True,
            ),
        }
        if staff_role_ids:
            for rid in staff_role_ids:
                role = guild.get_role(int(rid))
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        view_channel=True, send_messages=True, read_message_history=True,
                    )
        category = await guild.create_category(name=name, overwrites=overwrites, reason="Auto-created by ticket system")
        data[gid][key] = category.id
        save_data(data)
        return category
    except Exception as e:
        print(f"[ticket] Failed to create category '{name}': {e}")
        return None

def quick_view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=BLACK)
    c.add_item(ui.TextDisplay(content=text))
    v.add_item(c)
    return v

def _safe_emoji_for_bot(bot: commands.Bot, emoji_str: str):
    if not emoji_str:
        return None
    if not emoji_str.startswith("<"):
        return emoji_str
    try:
        partial = discord.PartialEmoji.from_str(emoji_str)
        if partial.id is None:
            return emoji_str
        emoji_obj = bot.get_emoji(partial.id)
        return partial if emoji_obj is not None else None
    except Exception:
        return None

def _strip_prefix(text: str) -> str:
    if not text:
        return text
    text = text.strip()
    for prefix in COMMON_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix):].strip()
    return text

def _clean_username_for_channel(username: str) -> str:
    clean = "".join(c for c in username.lower() if c.isalnum() or c in "-_")
    return clean[:20] or "user"


# ─── PER-CATEGORY SETTINGS ───────────────────────────────────────────────────
# Every category in a panel can override how tickets opened from it behave. Anything
# missing from an older category simply falls back to these defaults.

CAT_DEFAULTS = {
    "enabled":        True,       # hidden from the public panel + can't be opened when False
    "welcomeTitle":   None,       # None -> "Welcome to Your Ticket"
    "welcomeMessage": None,       # None -> the panel's ticketMessage
    "staffRoles":     [],         # extra staff roles for this category only
    "inheritStaff":   True,       # also let the panel-wide staff roles see these tickets
    "pingStaff":      True,       # ping the staff roles when a ticket opens
    "requiredRoles":  [],         # member needs ANY of these roles to open (empty = everyone)
    "openCategoryId": None,       # Discord category the ticket channel is created in
    "logChannel":     None,       # overrides the panel log channel
    "maxTickets":     0,          # open tickets per user in THIS category (0 = panel limit only)
    "namePattern":    None,       # {number} {user} {category}
    "buttonStyle":    "primary",  # primary | secondary | success | danger (buttons UI mode)
}
DEFAULT_NAME_PATTERN = "ticket-{number}-{user}"
BUTTON_STYLES = {
    "primary":   discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success":   discord.ButtonStyle.success,
    "danger":    discord.ButtonStyle.danger,
}
_EMOJI_RE = _re.compile(r"^<a?:\w{2,32}:\d{15,22}>$")


def cat_get(cat: dict | None, key: str):
    default = CAT_DEFAULTS[key]
    if not cat:
        return list(default) if isinstance(default, list) else default
    value = cat.get(key, default)
    return list(value) if isinstance(value, list) else value


def ensure_cat_ids(panel: dict) -> bool:
    """Give every category a stable id (so renaming one never orphans its tickets)."""
    changed = False
    for c in panel.get("categories", []):
        if not c.get("id"):
            c["id"] = uuid4().hex[:8]
            changed = True
    return changed


def find_category(panel: dict, name: str) -> dict | None:
    for c in panel.get("categories", []):
        if c.get("name") == name:
            return c
    return None


def ticket_category(gd: dict, ticket: dict | None) -> dict | None:
    """The category config a ticket was opened from (by stable id, then by name)."""
    if not ticket:
        return None
    panel = gd.get("panels", {}).get(ticket.get("panelId", ""), {})
    cid = ticket.get("categoryId")
    if cid:
        for c in panel.get("categories", []):
            if c.get("id") == cid:
                return c
    return find_category(panel, ticket.get("category", ""))


def staff_ids_for(gd: dict, cat: dict | None) -> list[str]:
    """Role ids that count as staff for a ticket of this category."""
    glob = [str(r) for r in gd.get("staffRoles", [])]
    own  = [str(r) for r in cat_get(cat, "staffRoles")]
    ids  = (glob if cat_get(cat, "inheritStaff") else []) + own
    ids  = list(dict.fromkeys(ids))
    return ids or glob      # never leave a ticket with nobody allowed to manage it


def render_template(tpl: str, *, user: str, category: str, number: int, guild: str) -> str:
    return (tpl.replace("{user}", user)
               .replace("{category}", category)
               .replace("{ticket}", f"#{number:04d}")
               .replace("{number}", f"{number:04d}")
               .replace("{server}", guild))


def render_channel_name(pattern: str | None, number: int, username: str, category: str) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in category.lower()).strip("-")
    base = (pattern or DEFAULT_NAME_PATTERN)
    base = (base.replace("{number}", f"{number:04d}")
                .replace("{user}", _clean_username_for_channel(username))
                .replace("{category}", slug or "ticket"))
    name = "".join(ch for ch in base.lower().replace(" ", "-") if ch.isalnum() or ch in "-_")
    return (name or f"ticket-{number:04d}")[:100]



# ─── PUBLIC PANEL BUILDER ────────────────────────────────────────────────────

def build_public_panel(bot, panel: dict, panel_id: str) -> ui.LayoutView:
    """
    Builds the user-facing panel.
    panel_id is embedded in custom_ids so the interaction handler knows
    which panel was triggered — this is what fixes the cross-panel bleed.
    """
    cats     = panel.get("categories", [])
    ui_mode  = panel.get("ui_mode", "dropdown")

    view      = ui.LayoutView(timeout=None)
    container = ui.Container(accent_color=BLACK)

    container.add_item(ui.TextDisplay(content=f"{S_FAVOURITE}  **{panel['title']}**"))
    container.add_item(ui.Separator())
    container.add_item(ui.TextDisplay(content=panel["description"]))

    if panel.get("image"):
        try:
            container.add_item(ui.MediaGallery(ui.MediaGalleryItem(media=panel["image"])))
        except Exception:
            container.add_item(ui.TextDisplay(content=f"[Image]({panel['image']})"))

    container.add_item(ui.Separator())

    if not cats:
        # no categories — single open button
        row = ui.ActionRow()
        ticket_emoji = _safe_emoji_for_bot(bot, str(E_TICKET))
        row.add_item(ui.Button(
            label="Open Ticket",
            emoji=ticket_emoji if isinstance(ticket_emoji, discord.PartialEmoji) else None,
            style=discord.ButtonStyle.primary,
            custom_id=f"ticket_open_general:{panel_id}",
        ))
        container.add_item(row)

    else:
        # disabled categories are hidden, but every visible one keeps its ORIGINAL index so
        # custom_ids of panels that were already sent keep working.
        visible = [(i, c) for i, c in enumerate(cats[:25]) if cat_get(c, "enabled")]

        if not visible:
            container.add_item(ui.TextDisplay(content="No ticket categories are available right now."))

        elif ui_mode == "buttons":
            for chunk_start in range(0, len(visible), 5):
                row = ui.ActionRow()
                for global_idx, cat in visible[chunk_start:chunk_start + 5]:
                    emoji_obj = _safe_emoji_for_bot(bot, cat["emoji"])
                    row.add_item(ui.Button(
                        label=cat["name"][:25],
                        emoji=emoji_obj if isinstance(emoji_obj, discord.PartialEmoji) else None,
                        style=BUTTON_STYLES.get(cat_get(cat, "buttonStyle"), discord.ButtonStyle.primary),
                        custom_id=f"ticket_btn:{panel_id}:{global_idx}",
                    ))
                container.add_item(row)

        else:
            row     = ui.ActionRow()
            options = []
            for global_idx, cat in visible:
                emoji_obj = _safe_emoji_for_bot(bot, cat["emoji"])
                options.append(discord.SelectOption(
                    label=cat["name"],
                    description=cat["description"][:50],
                    value=f"cat_{global_idx}",
                    emoji=emoji_obj,
                    default=False,
                ))
            select = ui.Select(
                custom_id=f"ticket_category_select:{panel_id}",
                placeholder=panel["placeholder"],
                min_values=1,
                max_values=1,
                options=options,
            )
            row.add_item(select)
            container.add_item(row)

    view.add_item(container)
    return view


# ─── ADMIN PANEL BUILDERS ────────────────────────────────────────────────────

def build_main_panel(cog, guild: discord.Guild, gd: dict, panel_id: str) -> ui.LayoutView:
    panel       = get_or_create_panel(gd, panel_id)
    cats        = panel.get("categories", [])
    open_count  = sum(1 for t in gd.get("tickets", {}).values() if not t.get("closed"))
    staff_roles = ", ".join(f"<@&{r}>" for r in gd.get("staffRoles", [])) or "None"
    log_str     = f"<#{panel['logChannel']}>" if panel.get("logChannel") else "`Not Set`"
    ui_mode_str = "`Buttons`" if panel.get("ui_mode") == "buttons" else "`Dropdown`"
    all_panels  = gd.get("panels", {})

    view      = ui.LayoutView(timeout=600)
    container = ui.Container(accent_color=BLACK)

    container.add_item(ui.TextDisplay(content=f"{S_FILTER}  **Ticket Panel — {panel['name']}**"))
    container.add_item(ui.Separator())
    container.add_item(ui.TextDisplay(content=(
        f"{S_DOT}  **Status:** {'`✓ Active`' if panel['enabled'] else '`✗ Disabled`'}\n"
        f"{S_DOT}  **Title:** {panel['title']}\n"
        f"{S_DOT}  **UI Mode:** {ui_mode_str}\n"
        f"{S_DOT}  **Categories:** {len(cats)}/25\n"
        f"{S_DOT}  **Open Tickets:** {open_count}\n"
        f"{S_DOT}  **Max/User:** {panel['maxTickets']}\n"
        f"{S_DOT}  **Logs:** {log_str}\n"
        f"{S_DOT}  **Staff Roles:** {staff_roles}\n"
        f"{S_DOT}  **Panels in guild:** {len(all_panels)}"
    )))
    container.add_item(ui.Separator())

    row1 = ui.ActionRow()
    row1.add_item(ui.Button(label="Title",       style=discord.ButtonStyle.secondary, custom_id=f"tp_title:{panel_id}"))
    row1.add_item(ui.Button(label="Description", style=discord.ButtonStyle.secondary, custom_id=f"tp_desc:{panel_id}"))
    row1.add_item(ui.Button(label="Placeholder", style=discord.ButtonStyle.secondary, custom_id=f"tp_placeholder:{panel_id}"))
    container.add_item(row1)

    row2 = ui.ActionRow()
    row2.add_item(ui.Button(label="Thumbnail",      style=discord.ButtonStyle.secondary, custom_id=f"tp_thumbnail:{panel_id}"))
    row2.add_item(ui.Button(label="Image",          style=discord.ButtonStyle.secondary, custom_id=f"tp_image:{panel_id}"))
    row2.add_item(ui.Button(label="Ticket Message", style=discord.ButtonStyle.secondary, custom_id=f"tp_ticketmsg:{panel_id}"))
    container.add_item(row2)

    row3 = ui.ActionRow()
    row3.add_item(ui.Button(label="Max Tickets", style=discord.ButtonStyle.secondary, custom_id=f"tp_maxtickets:{panel_id}"))
    row3.add_item(ui.Button(label="Log Channel", style=discord.ButtonStyle.primary,   custom_id=f"tp_logs:{panel_id}"))
    row3.add_item(ui.Button(label="Staff Roles", style=discord.ButtonStyle.primary,   custom_id=f"tp_staffroles:{panel_id}"))
    container.add_item(row3)

    row4 = ui.ActionRow()
    row4.add_item(ui.Button(
        label="UI: Dropdown" if panel.get("ui_mode") == "buttons" else "UI: Buttons",
        style=discord.ButtonStyle.secondary,
        custom_id=f"tp_toggleui:{panel_id}",
    ))
    row4.add_item(ui.Button(label="Categories", style=discord.ButtonStyle.primary, custom_id=f"tp_categories:{panel_id}"))
    row4.add_item(ui.Button(
        label="Disable" if panel["enabled"] else "Enable",
        style=discord.ButtonStyle.danger if panel["enabled"] else discord.ButtonStyle.success,
        custom_id=f"tp_toggle:{panel_id}",
    ))
    container.add_item(row4)

    row5 = ui.ActionRow()
    row5.add_item(ui.Button(label="⟵ All Panels", style=discord.ButtonStyle.secondary, custom_id="tp_panel_list"))
    row5.add_item(ui.Button(label="Send Panel",   style=discord.ButtonStyle.success,   custom_id=f"tp_send:{panel_id}"))
    row5.add_item(ui.Button(label="Delete Panel", style=discord.ButtonStyle.danger,    custom_id=f"tp_delete_panel:{panel_id}"))
    container.add_item(row5)

    view.add_item(container)
    cog._bind_main_callbacks(view)
    return view

def build_panel_list_view(cog, guild: discord.Guild, gd: dict, viewer_id: int | None = None) -> ui.LayoutView:
    """Shows all panels in this guild with options to open or create new."""
    panels = gd.get("panels", {})

    view      = ui.LayoutView(timeout=600)
    container = ui.Container(accent_color=BLACK)
    container.add_item(ui.TextDisplay(content=f"{S_FILTER}  **Ticket Panels** ({len(panels)} panels)"))
    container.add_item(ui.Separator())

    if not panels:
        container.add_item(ui.TextDisplay(content="No panels yet. Create one to get started!"))
    else:
        lines = []
        for pid, p in panels.items():
            cat_count = len(p.get("categories", []))
            status    = "✓" if p.get("enabled") else "✗"
            lines.append(f"`{status}` **{p['name']}** — {cat_count} categor{'y' if cat_count == 1 else 'ies'} | `{p.get('ui_mode','dropdown')}`"
                         + (f" | preset: {p['preset']}" if p.get("preset") else ""))
        container.add_item(ui.TextDisplay(content="\n".join(lines)))

    container.add_item(ui.Separator())

    row1 = ui.ActionRow()
    row1.add_item(ui.Button(label="+ New Panel", style=discord.ButtonStyle.success, custom_id="tp_new_panel"))
    container.add_item(row1)

    # dropdown to open existing panel
    if panels:
        row2    = ui.ActionRow()
        options = [
            discord.SelectOption(
                label=p["name"][:25],
                description=f"{len(p.get('categories',[]))} categories | {p.get('ui_mode','dropdown')}",
                value=pid,
            )
            for pid, p in list(panels.items())[:25]
        ]
        select = ui.Select(
            custom_id="tp_panel_select",
            placeholder="Open a panel to configure...",
            options=options,
        )
        row2.add_item(select)
        container.add_item(row2)

    view.add_item(container)
    cog._bind_main_callbacks(view)
    return view

def build_category_panel(cog, gd: dict, panel_id: str) -> ui.LayoutView:
    panel = get_or_create_panel(gd, panel_id)
    cats  = panel.get("categories", [])

    view      = ui.LayoutView(timeout=600)
    container = ui.Container(accent_color=BLACK)
    container.add_item(ui.TextDisplay(content=f"{S_PLAYLIST}  **Categories** ({len(cats)}/25) — {panel['name']}"))
    container.add_item(ui.Separator())

    if not cats:
        container.add_item(ui.TextDisplay(content="No categories yet. Add one!"))
    else:
        lines = []
        for i, c in enumerate(cats):
            flags = []
            if not cat_get(c, "enabled"):         flags.append("disabled")
            if cat_get(c, "staffRoles"):          flags.append(f"{len(cat_get(c, 'staffRoles'))} staff role(s)")
            if cat_get(c, "requiredRoles"):       flags.append("role-locked")
            if cat_get(c, "welcomeMessage"):      flags.append("custom welcome")
            extra = f"  `{' • '.join(flags)}`" if flags else ""
            lines.append(f"**{i+1}.** {c['emoji']} **{c['name']}**{extra}\n{S_ARROW_R} {c['description']}")
        container.add_item(ui.TextDisplay(content="\n\n".join(lines)))

    container.add_item(ui.Separator())

    row1 = ui.ActionRow()
    row1.add_item(ui.Button(label="Add Category", style=discord.ButtonStyle.success,   custom_id=f"tp_addcat:{panel_id}"))
    row1.add_item(ui.Button(label="⟵ Back",       style=discord.ButtonStyle.secondary, custom_id=f"tp_main_from_cat:{panel_id}"))
    container.add_item(row1)

    if cats:
        row2    = ui.ActionRow()
        options = []
        for i, c in enumerate(cats[:25]):
            emoji_obj = _safe_emoji_for_bot(cog.bot, c["emoji"])
            options.append(discord.SelectOption(
                label=c["name"],
                description=c["description"][:50],
                value=f"edit_{i}",
                emoji=emoji_obj,
            ))
        select = ui.Select(
            custom_id=f"tp_catselect:{panel_id}",
            placeholder="Select a category to edit (welcome msg, roles, channels...)",
            options=options,
        )
        row2.add_item(select)
        container.add_item(row2)

    view.add_item(container)
    cog._bind_main_callbacks(view)
    return view


# ─── SEND PICKER ─────────────────────────────────────────────────────────────

class SendPanelPickerView(ui.LayoutView):
    def __init__(self, cog, author_id: int, panel_id: str):
        super().__init__(timeout=120)
        self.cog       = cog
        self.author_id = author_id
        self.panel_id  = panel_id
        self._build()

    def _build(self):
        c = ui.Container(accent_color=BLACK)
        c.add_item(ui.TextDisplay(content=f"## {S_INFO}  Send Panel"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content="Select the channel where you want to send this ticket panel."))
        c.add_item(ui.Separator(visible=False))

        ch_select          = ui.ChannelSelect(
            placeholder="Choose a channel...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            custom_id="sp_chan_select",
        )
        ch_select.callback = self._on_channel_pick
        c.add_item(ui.ActionRow(ch_select))
        c.add_item(ui.Separator(visible=False))

        row          = ui.ActionRow()
        here_btn     = ui.Button(label="Send Here", style=discord.ButtonStyle.success, custom_id="sp_here")
        cancel_btn   = ui.Button(label="Cancel",    style=discord.ButtonStyle.danger,  custom_id="sp_cancel")
        here_btn.callback   = self._on_here
        cancel_btn.callback = self._on_cancel
        row.add_item(here_btn)
        row.add_item(cancel_btn)
        c.add_item(row)
        self.add_item(c)

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=quick_view("Only the command user can use this!"), ephemeral=True)
            return False
        return True

    async def _send_panel_to(self, interaction: discord.Interaction, target):
        gd = get_guild_data(interaction.guild.id)
        panel = gd["panels"].get(self.panel_id)
        if not panel:
            return await interaction.response.edit_message(view=quick_view(f"{S_ERROR}  Panel not found!"))

        if not isinstance(target, (discord.TextChannel, discord.Thread)):
            return await interaction.response.edit_message(view=quick_view(f"{S_ERROR}  That channel type can't receive messages!"))

        perms = target.permissions_for(interaction.guild.me)
        if not (perms.send_messages and perms.view_channel):
            return await interaction.response.edit_message(view=quick_view(f"{S_ERROR}  No permission to send in {target.mention}!"))

        try:
            public_view = build_public_panel(self.cog.bot, panel, self.panel_id)
            sent_msg = await target.send(view=public_view, allowed_mentions=discord.AllowedMentions.none())
            try:
                d = load_data()
                pl = d.get(str(interaction.guild.id), {}).get("panels", {}).get(self.panel_id)
                if pl is not None:
                    sent = [x for x in pl.get("sent", []) if x[1] != sent_msg.id]
                    sent.append([target.id, sent_msg.id])
                    pl["sent"] = sent[-25:]
                    save_data(d)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            await interaction.response.edit_message(view=quick_view(f"{S_SUCCESS}  **Panel sent to** {target.mention}!"))
        except discord.HTTPException as e:
            traceback.print_exc()
            await interaction.response.edit_message(view=quick_view(f"{S_ERROR}  Failed: `{e}`"))

    async def _on_channel_pick(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        values = interaction.data.get("values", [])
        if not values:
            return await interaction.response.send_message(view=quick_view("No channel selected!"), ephemeral=True)
        channel = interaction.guild.get_channel(int(values[0]))
        if not channel:
            return await interaction.response.send_message(view=quick_view("Channel not found!"), ephemeral=True)
        await self._send_panel_to(interaction, channel)

    async def _on_here(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        await self._send_panel_to(interaction, interaction.channel)

    async def _on_cancel(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        await interaction.response.edit_message(view=quick_view(f"{S_INFO}  Cancelled."))


# ─── TICKET STAFF CHECKS ─────────────────────────────────────────────────────

def _staff_allowed(member: discord.Member, gd: dict, ticket: dict | None) -> bool:
    """True if `member` may manage this ticket (category-aware). With no staff roles
    configured anywhere, everyone may (the old behaviour)."""
    ids = set(staff_ids_for(gd, ticket_category(gd, ticket)))
    if not ids:
        return True
    perms = member.guild_permissions
    if perms.administrator or perms.manage_channels:
        return True
    return bool(ids.intersection({str(r.id) for r in member.roles}))

async def _ticket_check_staff(interaction: discord.Interaction) -> bool:
    gd     = get_guild_data(interaction.guild.id)
    ticket = gd.get("tickets", {}).get(str(interaction.channel.id)) if interaction.channel else None
    if not _staff_allowed(interaction.user, gd, ticket):
        await interaction.response.send_message(view=quick_view("You don't have a staff role!"), ephemeral=True)
        return False
    return True

async def _ticket_check_staff_ctx(ctx: commands.Context) -> bool:
    gd     = get_guild_data(ctx.guild.id)
    ticket = gd.get("tickets", {}).get(str(ctx.channel.id))
    if not _staff_allowed(ctx.author, gd, ticket):
        await ctx.send(view=quick_view("You don't have a staff role!"))
        return False
    return True

def _is_ticket_staff(member: discord.Member, gd: dict, ticket: dict | None = None) -> bool:
    perms = member.guild_permissions
    if perms.administrator or perms.manage_channels:
        return True
    staff_roles = set(staff_ids_for(gd, ticket_category(gd, ticket)))
    return bool(staff_roles.intersection({str(r.id) for r in member.roles}))


# ─── TICKET LIFECYCLE ────────────────────────────────────────────────────────

async def _do_close_ticket(cog, channel: discord.TextChannel, closer: discord.Member, original_msg=None):
    data  = load_data()
    gid   = str(channel.guild.id)
    ch_id = str(channel.id)

    ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
    if not ticket:
        return False, "Ticket not found!"
    if ticket.get("closed"):
        return False, "Ticket is already closed!"

    ticket["closed"]   = True
    ticket["closedBy"] = closer.id
    ticket["closedAt"] = datetime.now().isoformat()
    save_data(data)

    creator = channel.guild.get_member(ticket["creatorId"])
    if creator:
        try:
            await channel.set_permissions(creator, view_channel=False, send_messages=False)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    gd          = get_guild_data(channel.guild.id)
    staff_roles = gd.get("staffRoles", [])
    closed_cat  = await _get_or_create_category(
        channel.guild, gd, "closedCategoryId", CLOSED_CATEGORY_NAME, staff_role_ids=staff_roles,
    )

    creator_name = "user"
    if creator:
        creator_name = _clean_username_for_channel(creator.name)
    else:
        try:
            user_obj     = await cog.bot.fetch_user(ticket["creatorId"])
            creator_name = _clean_username_for_channel(user_obj.name)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    new_name = f"closed-{creator_name}"
    try:
        edit_kwargs = {"name": new_name}
        if closed_cat:
            edit_kwargs["category"]          = closed_cat
            edit_kwargs["sync_permissions"]  = False
        await channel.edit(**edit_kwargs, reason=f"Ticket closed by {closer}")
    except discord.HTTPException as e:
        print(f"[ticket close] rename/move failed: {e}")

    v = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=BLACK)
    c.add_item(ui.TextDisplay(content="## Ticket Closed"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(content=(
        f"> **Creator   :** <@{ticket['creatorId']}>\n"
        f"> **Closed By :** {closer.mention}\n"
        f"> **Time      :** {discord.utils.format_dt(datetime.now(), style='F')}"
    )))
    c.add_item(ui.Separator())

    closed  = ClosedTicketHandler(cog, channel.id)
    bot     = cog.bot
    em_reo  = _safe_emoji_for_bot(bot, str(E_REOPEN))
    em_trn  = _safe_emoji_for_bot(bot, str(E_TRANSCRIPT))
    em_del  = _safe_emoji_for_bot(bot, str(E_DELETE))

    row   = ui.ActionRow()
    b_reo = ui.Button(label="Reopen",     emoji=em_reo if isinstance(em_reo, discord.PartialEmoji) else None, style=discord.ButtonStyle.success, custom_id="ct_reopen")
    b_trn = ui.Button(label="Transcript", emoji=em_trn if isinstance(em_trn, discord.PartialEmoji) else None, style=discord.ButtonStyle.primary, custom_id="ct_transcript")
    b_del = ui.Button(label="Delete",     emoji=em_del if isinstance(em_del, discord.PartialEmoji) else None, style=discord.ButtonStyle.danger,  custom_id="ct_delete")
    b_reo.callback = closed._reopen
    b_trn.callback = closed._transcript
    b_del.callback = closed._delete
    row.add_item(b_reo)
    row.add_item(b_trn)
    row.add_item(b_del)
    c.add_item(row)
    v.add_item(c)
    await channel.send(view=v, allowed_mentions=discord.AllowedMentions.none())

    if original_msg:
        try:
            await original_msg.edit(view=None)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    return True, "Ticket closed!"

async def _do_delete_ticket(cog, channel: discord.TextChannel, deleter: discord.Member):
    try:
        messages = [m async for m in channel.history(limit=None, oldest_first=True)]
        content  = f"Transcript for #{channel.name} in {channel.guild.name}\n" + "=" * 60 + "\n\n"
        for m in messages:
            ts       = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
            content += f"[{ts}] {m.author.display_name}: {m.clean_content}\n"
            for a in m.attachments:
                content += f"   [Attachment] {a.url}\n"
        file = discord.File(io.BytesIO(content.encode("utf-8")), filename=f"transcript-{channel.name}.txt")
        try:
            await deleter.send(content=f"📝 Transcript for **#{channel.name}** in **{channel.guild.name}**", file=file)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
    except Exception:
        _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    data = load_data()
    gid  = str(channel.guild.id)
    if gid in data and str(channel.id) in data[gid].get("tickets", {}):
        del data[gid]["tickets"][str(channel.id)]
        save_data(data)

    try:
        await channel.delete(reason=f"Ticket deleted by {deleter}")
    except Exception:
        return False
    return True


# ─── CLOSED TICKET HANDLER ───────────────────────────────────────────────────

class ClosedTicketHandler:
    def __init__(self, cog, channel_id: int):
        self.cog        = cog
        self.channel_id = channel_id

    async def _reopen(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        await interaction.response.defer(ephemeral=True)
        data  = load_data()
        gid   = str(interaction.guild.id)
        ch_id = str(self.channel_id)

        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await interaction.followup.send(view=quick_view("Ticket not found!"), ephemeral=True)

        ticket["closed"]   = False
        ticket["closedBy"] = None
        ticket["closedAt"] = None
        save_data(data)

        creator = interaction.guild.get_member(ticket["creatorId"])
        if creator:
            try:
                await interaction.channel.set_permissions(creator, view_channel=True, send_messages=True)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        gd          = get_guild_data(interaction.guild.id)
        staff_roles = gd.get("staffRoles", [])
        open_cat    = await _get_or_create_category(
            interaction.guild, gd, "openCategoryId", OPEN_CATEGORY_NAME, staff_role_ids=staff_roles,
        )

        creator_name = "user"
        if creator:
            creator_name = _clean_username_for_channel(creator.name)
        else:
            try:
                user_obj     = await self.cog.bot.fetch_user(ticket["creatorId"])
                creator_name = _clean_username_for_channel(user_obj.name)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        t_num    = ticket.get("ticketNumber", 0)
        new_name = f"ticket-{t_num:04d}-{creator_name}"
        try:
            edit_kwargs = {"name": new_name}
            if open_cat:
                edit_kwargs["category"]         = open_cat
                edit_kwargs["sync_permissions"] = False
            await interaction.channel.edit(**edit_kwargs, reason=f"Ticket reopened by {interaction.user}")
        except Exception as e:
            print(f"[ticket reopen] rename/move failed: {e}")

        await _send_ticket_welcome(self.cog, interaction.channel, ticket, reopen=True)
        try:
            await interaction.message.edit(view=None)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        await interaction.followup.send(view=quick_view("Reopened!"), ephemeral=True)

    async def _transcript(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        await self._make_transcript(interaction, delete_after=False)

    async def _delete(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        await self._make_transcript(interaction, delete_after=True)

    async def _make_transcript(self, interaction: discord.Interaction, delete_after: bool):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ch = interaction.guild.get_channel(self.channel_id)
        if not ch:
            return await interaction.followup.send(view=quick_view("Channel not found!"), ephemeral=True)

        messages = [m async for m in ch.history(limit=None, oldest_first=True)]
        content  = f"Transcript for #{ch.name} in {interaction.guild.name}\n" + "=" * 60 + "\n\n"
        for m in messages:
            ts       = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
            content += f"[{ts}] {m.author.display_name}: {m.clean_content}\n"
            for a in m.attachments:
                content += f"   [Attachment] {a.url}\n"

        file = discord.File(io.BytesIO(content.encode("utf-8")), filename=f"transcript-{ch.name}.txt")
        try:
            await interaction.user.send(content=f"📝 Transcript for **#{ch.name}** in **{interaction.guild.name}**", file=file)
            await interaction.followup.send(view=quick_view("Transcript sent to your DMs!"), ephemeral=True)
        except Exception:
            await interaction.followup.send(content="Couldn't DM — sending here:", file=file, ephemeral=True)

        if delete_after:
            await interaction.followup.send(view=quick_view("Channel deleting in **10s**..."), ephemeral=True)
            await asyncio.sleep(10)
            try:
                await ch.delete()
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            data = load_data()
            gid  = str(interaction.guild.id)
            if gid in data and str(self.channel_id) in data[gid].get("tickets", {}):
                del data[gid]["tickets"][str(self.channel_id)]
                save_data(data)


# ─── TICKET WELCOME ──────────────────────────────────────────────────────────

async def _send_ticket_welcome(cog, channel: discord.TextChannel, ticket: dict, reopen: bool = False):
    gd       = get_guild_data(channel.guild.id)
    guild    = channel.guild
    user     = guild.get_member(ticket["creatorId"]) or await cog.bot.fetch_user(ticket["creatorId"])
    cat_name = ticket.get("category", "Support")
    t_num    = ticket.get("ticketNumber", 0)

    panel_id  = ticket.get("panelId", "")
    panel_cfg = gd.get("panels", {}).get(panel_id, {})
    cat_cfg   = ticket_category(gd, ticket)
    cat_emoji = cat_cfg["emoji"] if cat_cfg else "🎫"

    ticket_message_tpl = (
        cat_get(cat_cfg, "welcomeMessage")
        or panel_cfg.get("ticketMessage")
        or "Welcome {user}! Please describe your issue and staff will assist you shortly."
    )
    user_mention = user.mention if hasattr(user, "mention") else f"<@{ticket['creatorId']}>"
    welcome_text = render_template(
        ticket_message_tpl, user=user_mention, category=cat_name, number=t_num, guild=guild.name,
    )
    welcome_title = "Ticket Reopened" if reopen else (cat_get(cat_cfg, "welcomeTitle") or "Welcome to Your Ticket")

    v = ui.LayoutView(timeout=None)
    c = ui.Container(accent_color=BLACK)
    c.add_item(ui.TextDisplay(content=f"**{welcome_title}**"))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(content=(
        f"**Ticket ID:** `#{t_num:04d}`\n"
        f"**Category:** {cat_emoji} `{cat_name}`\n"
        f"**Opened By:** {user_mention}\n"
        f"**Opened At:** {discord.utils.format_dt(datetime.now(), style='F')}"
    )))
    c.add_item(ui.Separator())
    c.add_item(ui.TextDisplay(content=f"> {welcome_text}"))
    c.add_item(ui.Separator())

    bot    = cog.bot
    em_lock = _safe_emoji_for_bot(bot, str(E_LOCK))
    em_unlk = _safe_emoji_for_bot(bot, str(E_UNLOCK))
    em_clm  = _safe_emoji_for_bot(bot, str(E_CLAIM))
    em_cls  = _safe_emoji_for_bot(bot, str(E_CLOSE))

    handler = TicketControlHandler(cog, channel.id)
    row     = ui.ActionRow()
    b_lock  = ui.Button(label="Lock",   emoji=em_lock if isinstance(em_lock, discord.PartialEmoji) else None, style=discord.ButtonStyle.secondary, custom_id="t_lock")
    b_unlk  = ui.Button(label="Unlock", emoji=em_unlk if isinstance(em_unlk, discord.PartialEmoji) else None, style=discord.ButtonStyle.secondary, custom_id="t_unlock")
    b_clm   = ui.Button(label="Claim",  emoji=em_clm  if isinstance(em_clm,  discord.PartialEmoji) else None, style=discord.ButtonStyle.primary,   custom_id="t_claim")
    b_cls   = ui.Button(label="Close",  emoji=em_cls  if isinstance(em_cls,  discord.PartialEmoji) else None, style=discord.ButtonStyle.danger,    custom_id="t_close")
    b_lock.callback = handler._lock
    b_unlk.callback = handler._unlock
    b_clm.callback  = handler._claim
    b_cls.callback  = handler._close
    row.add_item(b_lock)
    row.add_item(b_unlk)
    row.add_item(b_clm)
    row.add_item(b_cls)
    c.add_item(row)
    v.add_item(c)
    return await channel.send(view=v, allowed_mentions=discord.AllowedMentions.none())


# ─── TICKET CONTROL HANDLER ──────────────────────────────────────────────────

class TicketControlHandler:
    def __init__(self, cog, channel_id: int):
        self.cog        = cog
        self.channel_id = channel_id

    async def _lock(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        data  = load_data()
        gid   = str(interaction.guild.id)
        ch_id = str(self.channel_id)

        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await interaction.response.send_message(view=quick_view("Ticket not found!"), ephemeral=True)
        if ticket.get("locked"):
            return await interaction.response.send_message(view=quick_view("Already locked!"), ephemeral=True)

        creator = interaction.guild.get_member(ticket["creatorId"])
        if creator:
            try:
                await interaction.channel.set_permissions(creator, send_messages=False)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        ticket["locked"] = True
        save_data(data)
        await interaction.response.send_message(view=quick_view(f"Ticket **locked** by {interaction.user.mention}."))

    async def _unlock(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        data  = load_data()
        gid   = str(interaction.guild.id)
        ch_id = str(self.channel_id)

        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await interaction.response.send_message(view=quick_view("Ticket not found!"), ephemeral=True)
        if not ticket.get("locked"):
            return await interaction.response.send_message(view=quick_view("Already unlocked!"), ephemeral=True)

        creator = interaction.guild.get_member(ticket["creatorId"])
        if creator:
            try:
                await interaction.channel.set_permissions(creator, send_messages=True)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        ticket["locked"] = False
        save_data(data)
        await interaction.response.send_message(view=quick_view(f"Ticket **unlocked** by {interaction.user.mention}."))

    async def _claim(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        data  = load_data()
        gid   = str(interaction.guild.id)
        ch_id = str(self.channel_id)

        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await interaction.response.send_message(view=quick_view("Ticket not found!"), ephemeral=True)
        if ticket.get("claimedBy"):
            return await interaction.response.send_message(
                view=quick_view(f"Already claimed by <@{ticket['claimedBy']}>!"), ephemeral=True
            )

        ticket["claimedBy"] = interaction.user.id
        save_data(data)
        await interaction.response.send_message(view=quick_view(f"Claimed by {interaction.user.mention}!"))

    async def _close(self, interaction: discord.Interaction):
        if not await _ticket_check_staff(interaction): return
        await interaction.response.defer(ephemeral=True)
        success, msg = await _do_close_ticket(self.cog, interaction.channel, interaction.user, original_msg=interaction.message)
        if not success:
            return await interaction.followup.send(view=quick_view(msg), ephemeral=True)
        await interaction.followup.send(view=quick_view("Ticket closed!"), ephemeral=True)


# ─── AWAIT MESSAGE HELPER ────────────────────────────────────────────────────

async def await_message(bot, channel, user_id, timeout=30.0):
    def check(m):
        return m.author.id == user_id and m.channel.id == channel.id
    try:
        msg = await bot.wait_for("message", check=check, timeout=timeout)
    except asyncio.TimeoutError:
        return None
    try:
        await msg.delete()
    except Exception:
        _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
    return _strip_prefix(msg.content)


# ─── COG ─────────────────────────────────────────────────────────────────────

# ─── CATEGORY EDITOR (per-category settings, panel style) ───────────────────

class _CatTextModal(ui.Modal):
    def __init__(self, title: str, label: str, current: str | None, on_done, *,
                 style=discord.TextStyle.short, max_length: int = 100,
                 required: bool = True, placeholder: str | None = None):
        super().__init__(title=title[:45], timeout=300)
        self._on_done = on_done
        self.inp = ui.TextInput(
            label=label[:45], default=(current or "")[:max_length] or None, style=style,
            max_length=max_length, required=required, placeholder=placeholder,
        )
        self.add_item(self.inp)

    async def on_submit(self, interaction: discord.Interaction):
        await self._on_done(interaction, str(self.inp.value).strip())


class CategoryEditorView(ui.LayoutView):
    """Edit one ticket category from the panel: text, welcome message, roles, channels, limits."""

    def __init__(self, cog, author_id: int, guild: discord.Guild, panel_id: str, idx: int, page: str = "main"):
        super().__init__(timeout=600)
        self.cog, self.author_id, self.guild = cog, author_id, guild
        self.panel_id, self.idx, self.page = panel_id, idx, page
        self._build()

    # ── data helpers ──────────────────────────────────────────────────────
    def _load(self):
        data  = load_data()
        gd    = data.get(str(self.guild.id)) or get_guild_data(self.guild.id)
        data[str(self.guild.id)] = gd
        panel = gd.get("panels", {}).get(self.panel_id)
        if not panel:
            return data, None, None
        if ensure_cat_ids(panel):
            save_data(data)
        cats = panel.get("categories", [])
        cat  = cats[self.idx] if 0 <= self.idx < len(cats) else None
        return data, panel, cat

    def _save(self, **fields) -> bool:
        data, panel, cat = self._load()
        if cat is None:
            return False
        cat.update(fields)
        save_data(data)
        return True

    def _sync_later(self):
        asyncio.create_task(self.cog.refresh_sent_panels(self.guild, self.panel_id))

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(view=quick_view("Only the command user can use this!"), ephemeral=True)
            return False
        return True

    async def _show(self, interaction: discord.Interaction, page: str | None = None):
        if page:
            self.page = page
        self.clear_items()
        self._build()
        await interaction.response.edit_message(view=self)

    # ── small builders ────────────────────────────────────────────────────
    def _goto(self, page: str):
        async def cb(interaction: discord.Interaction):
            if not await self._check(interaction): return
            await self._show(interaction, page)
        return cb

    def _btn(self, label, cb, style=discord.ButtonStyle.secondary, disabled=False) -> ui.Button:
        b = ui.Button(label=label, style=style, disabled=disabled)
        b.callback = cb
        return b

    def _row(self, *buttons) -> ui.ActionRow:
        row = ui.ActionRow()
        for b in buttons:
            row.add_item(b)
        return row

    @staticmethod
    def _roles_txt(ids) -> str:
        return ", ".join(f"<@&{r}>" for r in ids) or "`None`"

    @staticmethod
    def _short(text: str | None, n: int = 70) -> str:
        if not text:
            return ""
        text = text.replace("\n", " ")
        return text if len(text) <= n else text[: n - 1] + "…"

    # ── page router ───────────────────────────────────────────────────────
    def _build(self):
        data, panel, cat = self._load()
        c = ui.Container(accent_color=BLACK)
        if cat is None:
            c.add_item(ui.TextDisplay(content="**This category no longer exists.**"))
            c.add_item(self._row(self._btn("⟵ Back", self._on_back)))
            self.add_item(c)
            return
        gd = data[str(self.guild.id)]
        {
            "main":     self._page_main,
            "staff":    self._page_staff,
            "required": self._page_required,
            "opencat":  self._page_opencat,
            "log":      self._page_log,
            "delete":   self._page_delete,
        }.get(self.page, self._page_main)(c, gd, panel, cat)
        self.add_item(c)

    # ── main page ─────────────────────────────────────────────────────────
    def _page_main(self, c: ui.Container, gd: dict, panel: dict, cat: dict):
        enabled = cat_get(cat, "enabled")
        open_id = cat_get(cat, "openCategoryId")
        log_id  = cat_get(cat, "logChannel")
        cmax    = cat_get(cat, "maxTickets")
        c.add_item(ui.TextDisplay(content=f"## {cat.get('emoji', '🎫')}  Edit Category — {cat['name']}"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content=(
            f"{S_DOT}  **Panel:** {panel.get('name', self.panel_id)}\n"
            f"{S_DOT}  **Status:** {'`✓ Active`' if enabled else '`✗ Disabled (hidden)`'}\n"
            f"{S_DOT}  **Description:** {cat['description']}\n"
            f"{S_DOT}  **Button Style:** `{cat_get(cat, 'buttonStyle').title()}` *(buttons UI mode)*"
        )))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content=(
            f"{S_DOT}  **Welcome Title:** {('`' + cat_get(cat, 'welcomeTitle') + '`') if cat_get(cat, 'welcomeTitle') else '`Default`'}\n"
            f"{S_DOT}  **Welcome Message:** {('`' + self._short(cat_get(cat, 'welcomeMessage')) + '`') if cat_get(cat, 'welcomeMessage') else '`Panel default`'}\n"
            f"{S_DOT}  **Channel Name:** `{cat_get(cat, 'namePattern') or DEFAULT_NAME_PATTERN}`\n"
            f"{S_DOT}  **Max / User:** {('`' + str(cmax) + '`') if cmax else '`Panel limit`'}"
        )))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content=(
            f"{S_DOT}  **Staff Roles:** {self._roles_txt(cat_get(cat, 'staffRoles'))}"
            f"  *(+ panel staff: {'on' if cat_get(cat, 'inheritStaff') else 'off'})*\n"
            f"{S_DOT}  **Ping Staff:** `{'On' if cat_get(cat, 'pingStaff') else 'Off'}`\n"
            f"{S_DOT}  **Required Roles:** {self._roles_txt(cat_get(cat, 'requiredRoles'))}\n"
            f"{S_DOT}  **Open In:** {f'<#{open_id}>' if open_id else '`Default (Zorwyn Tickets)`'}\n"
            f"{S_DOT}  **Log Channel:** {f'<#{log_id}>' if log_id else '`Panel default`'}"
        )))
        c.add_item(ui.Separator())

        B = discord.ButtonStyle
        c.add_item(self._row(
            self._btn("Name", self._on_name), self._btn("Description", self._on_desc), self._btn("Emoji", self._on_emoji),
        ))
        c.add_item(self._row(
            self._btn("Welcome Message", self._on_welcome_msg, B.primary),
            self._btn("Welcome Title", self._on_welcome_title),
            self._btn("Channel Name", self._on_name_pattern),
        ))
        c.add_item(self._row(
            self._btn("Staff Roles", self._goto("staff"), B.primary),
            self._btn("Required Roles", self._goto("required"), B.primary),
            self._btn("Open In", self._goto("opencat"), B.primary),
            self._btn("Log Channel", self._goto("log"), B.primary),
        ))
        c.add_item(self._row(
            self._btn("Max / User", self._on_max),
            self._btn(f"Style: {cat_get(cat, 'buttonStyle').title()}", self._on_style),
            self._btn(f"Ping: {'On' if cat_get(cat, 'pingStaff') else 'Off'}", self._on_ping),
            self._btn(f"Panel Staff: {'On' if cat_get(cat, 'inheritStaff') else 'Off'}", self._on_inherit),
            self._btn("Disable" if enabled else "Enable", self._on_toggle, B.danger if enabled else B.success),
        ))
        c.add_item(self._row(
            self._btn("⟵ Back", self._on_back),
            self._btn("Preview Welcome", self._on_preview, B.success),
            self._btn("Update Live Panels", self._on_sync),
            self._btn("Delete", self._goto("delete"), B.danger),
        ))

    # ── sub pages ─────────────────────────────────────────────────────────
    def _sub_header(self, c: ui.Container, cat: dict, title: str, blurb: str):
        c.add_item(ui.TextDisplay(content=f"## {cat.get('emoji', '🎫')}  {title} — {cat['name']}"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(content=blurb))
        c.add_item(ui.Separator(visible=False))

    def _role_page(self, c, cat, key: str, title: str, blurb: str):
        current = [str(r) for r in cat_get(cat, key)]
        self._sub_header(c, cat, title, f"{blurb}\n\n**Current:** {self._roles_txt(current)}")
        roles = [r for r in (self.guild.get_role(int(x)) for x in current if x.isdigit()) if r]
        sel = ui.RoleSelect(placeholder="Pick roles (deselect all to clear)...", min_values=0, max_values=10,
                            default_values=roles)

        async def cb(interaction: discord.Interaction):
            if not await self._check(interaction): return
            self._save(**{key: [str(v) for v in interaction.data.get("values", [])]})
            await self._show(interaction)
        sel.callback = cb
        c.add_item(ui.ActionRow(sel))
        c.add_item(self._row(self._btn("⟵ Back", self._goto("main"))))

    def _page_staff(self, c, gd, panel, cat):
        self._role_page(c, cat, "staffRoles", "Staff Roles",
                        "These roles can see and manage tickets opened from **this category only**.\n"
                        "Panel-wide staff roles are added on top unless you turn **Panel Staff** off.")

    def _page_required(self, c, gd, panel, cat):
        self._role_page(c, cat, "requiredRoles", "Required Roles",
                        "Members need **at least one** of these roles to open a ticket here.\n"
                        "Leave empty to let everyone open it.")

    def _channel_page(self, c, cat, key: str, title: str, blurb: str, types: list):
        cur = cat_get(cat, key)
        self._sub_header(c, cat, title, f"{blurb}\n\n**Current:** {f'<#{cur}>' if cur else '`Default`'}")
        channel = self.guild.get_channel(int(cur)) if cur and str(cur).isdigit() else None
        sel = ui.ChannelSelect(placeholder="Choose a channel...", channel_types=types,
                               min_values=0, max_values=1, default_values=[channel] if channel else [])

        async def cb(interaction: discord.Interaction):
            if not await self._check(interaction): return
            vals = interaction.data.get("values", [])
            self._save(**{key: str(vals[0]) if vals else None})
            await self._show(interaction)
        sel.callback = cb
        c.add_item(ui.ActionRow(sel))

        async def reset(interaction: discord.Interaction):
            if not await self._check(interaction): return
            self._save(**{key: None})
            await self._show(interaction)
        c.add_item(self._row(
            self._btn("⟵ Back", self._goto("main")),
            self._btn("Reset to Default", reset, discord.ButtonStyle.danger),
        ))

    def _page_opencat(self, c, gd, panel, cat):
        self._channel_page(c, cat, "openCategoryId", "Open Tickets In",
                           "New tickets from this category are created inside this **Discord category**.\n"
                           "If it's full or missing, the default ticket category is used.",
                           [discord.ChannelType.category])

    def _page_log(self, c, gd, panel, cat):
        self._channel_page(c, cat, "logChannel", "Log Channel",
                           "Ticket-created logs for this category go to this channel instead of the panel's log channel.",
                           [discord.ChannelType.text, discord.ChannelType.news])

    def _page_delete(self, c, gd, panel, cat):
        self._sub_header(c, cat, "Delete Category",
                         f"Delete **{cat['name']}** from this panel?\n"
                         "Open tickets stay open, but the category's custom settings are gone.")
        c.add_item(self._row(
            self._btn("Yes, delete", self._on_delete_confirm, discord.ButtonStyle.danger),
            self._btn("Cancel", self._goto("main")),
        ))

    # ── callbacks: text edits (modals) ────────────────────────────────────
    async def _on_name(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i: discord.Interaction, val: str):
            data, panel, cat = self._load()
            if cat is None or not val:
                return await i.response.send_message(view=quick_view("Name can't be empty."), ephemeral=True)
            old, new = cat["name"], val[:25]
            cat["name"] = new
            gid = str(self.guild.id)
            for t in data[gid].get("tickets", {}).values():     # keep existing tickets linked
                if t.get("panelId") == self.panel_id and (t.get("categoryId") == cat["id"] or t.get("category") == old):
                    t["category"], t["categoryId"] = new, cat["id"]
            save_data(data)
            self._sync_later()
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal("Category Name", "Name (max 25)", cat["name"], done, max_length=25))

    async def _on_desc(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            if val: self._save(description=val[:50]); self._sync_later()
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal("Description", "Short description (max 50)", cat["description"], done, max_length=50))

    async def _on_emoji(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            if not val:
                val = "🎫"
            if val.startswith("<") and not _EMOJI_RE.match(val):
                return await i.response.send_message(
                    view=quick_view("That custom emoji isn't valid. Use e.g. `🎫` or `<:name:123456789012345678>`."), ephemeral=True)
            self._save(emoji=val); self._sync_later()
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal("Category Emoji", "Emoji", cat.get("emoji", "🎫"), done, max_length=64, required=False))

    async def _on_welcome_msg(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, panel, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            self._save(welcomeMessage=val or None)
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal(
            "Welcome Message", "Message (empty = panel default)", cat_get(cat, "welcomeMessage"), done,
            style=discord.TextStyle.paragraph, max_length=1000, required=False,
            placeholder="Hi {user}! Tell us about your {category} issue. Ticket {ticket} in {server}.",
        ))

    async def _on_welcome_title(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            self._save(welcomeTitle=val or None)
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal(
            "Welcome Title", "Title (empty = default)", cat_get(cat, "welcomeTitle"), done, max_length=80, required=False))

    async def _on_name_pattern(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            self._save(namePattern=val or None)
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal(
            "Channel Name", "Pattern (empty = default)", cat_get(cat, "namePattern"), done, max_length=60, required=False,
            placeholder="{category}-{number}-{user}",
        ))

    async def _on_max(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is None: return await self._show(interaction)

        async def done(i, val):
            try:
                n = int(val or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 10:
                return await i.response.send_message(view=quick_view("Send a number from **0** to **10** (0 = panel limit)."), ephemeral=True)
            self._save(maxTickets=n)
            await self._show(i)
        await interaction.response.send_modal(_CatTextModal(
            "Max Tickets / User", "0 = use the panel limit", str(cat_get(cat, "maxTickets")), done, max_length=2, required=False))

    # ── callbacks: toggles & actions ──────────────────────────────────────
    async def _toggle(self, interaction: discord.Interaction, key: str, sync: bool = False):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is not None:
            self._save(**{key: not cat_get(cat, key)})
            if sync: self._sync_later()
        await self._show(interaction)

    async def _on_toggle(self, interaction):  await self._toggle(interaction, "enabled", sync=True)
    async def _on_ping(self, interaction):    await self._toggle(interaction, "pingStaff")
    async def _on_inherit(self, interaction): await self._toggle(interaction, "inheritStaff")

    async def _on_style(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, _, cat = self._load()
        if cat is not None:
            order = list(BUTTON_STYLES)
            cur   = cat_get(cat, "buttonStyle")
            nxt   = order[(order.index(cur) + 1) % len(order)] if cur in order else order[0]
            self._save(buttonStyle=nxt); self._sync_later()
        await self._show(interaction)

    async def _on_preview(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        _, panel, cat = self._load()
        if cat is None: return await self._show(interaction)
        tpl   = cat_get(cat, "welcomeMessage") or panel.get("ticketMessage", "Welcome {user}!")
        text  = render_template(tpl, user=interaction.user.mention, category=cat["name"], number=1, guild=self.guild.name)
        title = cat_get(cat, "welcomeTitle") or "Welcome to Your Ticket"
        await interaction.response.send_message(
            view=quick_view(f"**Preview — {title}**\n\n> {text}"), ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _on_sync(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        await interaction.response.defer(ephemeral=True)
        n = await self.cog.refresh_sent_panels(self.guild, self.panel_id)
        await interaction.followup.send(view=quick_view(
            f"Updated **{n}** live panel message{'s' if n != 1 else ''}." if n else
            "No live panel messages to update. Panels sent from now on are tracked automatically."), ephemeral=True)

    async def _on_delete_confirm(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        data, panel, cat = self._load()
        if cat is not None:
            panel["categories"].pop(self.idx)
            save_data(data)
            self._sync_later()
        await self._on_back(interaction)

    async def _on_back(self, interaction: discord.Interaction):
        if not await self._check(interaction): return
        gd   = get_guild_data(self.guild.id)
        view = build_category_panel(self.cog, gd, self.panel_id)
        await interaction.response.edit_message(view=view)
        self.cog._panel_msgs[interaction.message.id] = (interaction.user.id, self.panel_id)
        self.stop()


class TicketCog(commands.Cog, name="Ticket System"):
    def __init__(self, bot):
        self.bot         = bot
        self._panel_msgs = {}   # message_id -> (author_id, panel_id)

    # ── keep already-sent public panels in sync ───────────────────────────

    async def refresh_sent_panels(self, guild: discord.Guild, panel_id: str) -> int:
        """Re-render every public panel message we've sent for `panel_id`. Returns how many updated."""
        try:
            data  = load_data()
            panel = data.get(str(guild.id), {}).get("panels", {}).get(panel_id)
            if not panel:
                return 0
            updated, dead = 0, set()
            for ch_id, msg_id in list(panel.get("sent", [])):
                ch = guild.get_channel(int(ch_id)) or guild.get_thread(int(ch_id))
                if ch is None:
                    dead.add(msg_id)
                    continue
                try:
                    msg = await ch.fetch_message(int(msg_id))
                    await msg.edit(view=build_public_panel(self.bot, panel, panel_id))
                    updated += 1
                except discord.NotFound:
                    dead.add(msg_id)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            if dead:
                data2 = load_data()
                p2 = data2.get(str(guild.id), {}).get("panels", {}).get(panel_id)
                if p2 is not None:
                    p2["sent"] = [x for x in p2.get("sent", []) if x[1] not in dead]
                    save_data(data2)
            return updated
        except Exception:
            traceback.print_exc()
            return 0

    # ── callback binding ──────────────────────────────────────────────────

    def _bind_main_callbacks(self, view: ui.LayoutView):
        for item in view.walk_children():
            if isinstance(item, ui.Button):
                cid     = item.custom_id or ""
                handler = self._get_button_handler(cid)
                if handler:
                    item.callback = handler
            elif isinstance(item, ui.Select):
                cid     = item.custom_id or ""
                handler = self._get_select_handler(cid)
                if handler:
                    item.callback = handler

    def _get_button_handler(self, cid: str):
        # cid format: "action:panel_id" or just "action"
        base = cid.split(":")[0]
        mapping = {
            "tp_new_panel":    self._cb_new_panel,
            "tp_panel_list":   self._cb_panel_list,
            "tp_title":        self._cb_title,
            "tp_desc":         self._cb_desc,
            "tp_placeholder":  self._cb_placeholder,
            "tp_thumbnail":    self._cb_thumbnail,
            "tp_image":        self._cb_image,
            "tp_ticketmsg":    self._cb_ticketmsg,
            "tp_maxtickets":   self._cb_maxtickets,
            "tp_logs":         self._cb_logs,
            "tp_staffroles":   self._cb_staffroles,
            "tp_toggle":       self._cb_toggle,
            "tp_toggleui":     self._cb_toggleui,
            "tp_categories":   self._cb_categories,
            "tp_main_from_cat":self._cb_main_from_cat,
            "tp_addcat":       self._cb_addcat,
            "tp_send":         self._cb_send,
            "tp_delete_panel": self._cb_delete_panel,
        }
        return mapping.get(base)

    def _get_select_handler(self, cid: str):
        base = cid.split(":")[0]
        mapping = {
            "tp_panel_select": self._cb_panel_select,
            "tp_catselect":    self._cb_catselect,
        }
        return mapping.get(base)

    def _extract_panel_id(self, interaction: discord.Interaction) -> str | None:
        """Pull panel_id from custom_id or from _panel_msgs store."""
        cid   = interaction.data.get("custom_id", "")
        parts = cid.split(":")
        if len(parts) >= 2:
            return parts[1]
        # fall back to stored panel_id
        entry = self._panel_msgs.get(interaction.message.id)
        if entry:
            return entry[1]
        return None

    # ── panel owner check ──────────────────────────────────────────────────

    async def _check_panel_owner(self, interaction: discord.Interaction) -> bool:
        entry = self._panel_msgs.get(interaction.message.id)
        if entry and interaction.user.id != entry[0]:
            await interaction.response.send_message(view=quick_view("Only the command user can use this!"), ephemeral=True)
            return False
        return True

    # ── generic prompt helper ──────────────────────────────────────────────

    async def _prompt_and_update(self, interaction, panel_id, prompt_text, updater, timeout=30.0):
        await interaction.response.send_message(
            view=quick_view(f"{prompt_text}\n\n*Timeout: {int(timeout)}s*"),
            ephemeral=True,
        )

        input_text = await await_message(self.bot, interaction.channel, interaction.user.id, timeout)
        if not input_text:
            return await interaction.edit_original_response(view=quick_view("Timed out!"))

        data = load_data()
        gid  = str(interaction.guild.id)
        if gid not in data:
            data[gid] = get_guild_data(interaction.guild.id)
        if "panels" not in data[gid]:
            data[gid]["panels"] = {}
        if panel_id not in data[gid]["panels"]:
            data[gid]["panels"][panel_id] = _new_panel_defaults()

        updater(input_text, data, gid, panel_id)
        save_data(data)

        await interaction.edit_original_response(view=quick_view("Updated!"))
        asyncio.create_task(self.refresh_sent_panels(interaction.guild, panel_id))

        try:
            new_view = build_main_panel(self, interaction.guild, data[gid], panel_id)
            await interaction.message.edit(view=new_view)
            self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── panel list / new panel ─────────────────────────────────────────────

    async def _cb_panel_list(self, interaction: discord.Interaction):
        if not await self._check_panel_owner(interaction): return
        gd       = get_guild_data(interaction.guild.id)
        new_view = build_panel_list_view(self, interaction.guild, gd, interaction.user.id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, None)

    async def _cb_panel_select(self, interaction: discord.Interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = interaction.data["values"][0]
        gd       = get_guild_data(interaction.guild.id)
        new_view = build_main_panel(self, interaction.guild, gd, panel_id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_new_panel(self, interaction: discord.Interaction):
        if not await self._check_panel_owner(interaction): return
        await interaction.response.send_message(
            view=quick_view("**New Panel**\nSend the panel name (e.g. `Channel 2 Panel`).\n\n*Timeout: 30s*"),
            ephemeral=True,
        )
        input_text = await await_message(self.bot, interaction.channel, interaction.user.id, 30.0)
        if not input_text:
            return await interaction.edit_original_response(view=quick_view("Timed out!"))

        panel_id = str(uuid4())
        data     = load_data()
        gid      = str(interaction.guild.id)
        if gid not in data:
            data[gid] = get_guild_data(interaction.guild.id)
        if "panels" not in data[gid]:
            data[gid]["panels"] = {}
        data[gid]["panels"][panel_id] = _new_panel_defaults(input_text[:50])
        save_data(data)

        await interaction.edit_original_response(view=quick_view(f"Panel **{input_text[:50]}** created!"))
        try:
            new_view = build_main_panel(self, interaction.guild, data[gid], panel_id)
            await interaction.message.edit(view=new_view)
            self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    async def _cb_delete_panel(self, interaction: discord.Interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        if not panel_id:
            return await interaction.response.send_message(view=quick_view("Panel not found!"), ephemeral=True)

        data = load_data()
        gid  = str(interaction.guild.id)
        p    = data.get(gid, {}).get("panels", {}).pop(panel_id, None)
        if p:
            save_data(data)
        await interaction.response.send_message(view=quick_view(f"Panel **{p['name'] if p else panel_id}** deleted."), ephemeral=True)
        try:
            new_view = build_panel_list_view(self, interaction.guild, data[gid], interaction.user.id)
            await interaction.message.edit(view=new_view)
            self._panel_msgs[interaction.message.id] = (interaction.user.id, None)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── panel settings callbacks ───────────────────────────────────────────

    async def _cb_title(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        await self._prompt_and_update(
            interaction, panel_id,
            "**Edit Title**\nSend the new panel title.",
            lambda val, d, gid, pid: d[gid]["panels"][pid].update({"title": val}),
        )

    async def _cb_desc(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        await self._prompt_and_update(
            interaction, panel_id,
            "**Edit Description**\nSend the new panel description.",
            lambda val, d, gid, pid: d[gid]["panels"][pid].update({"description": val}),
        )

    async def _cb_placeholder(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        await self._prompt_and_update(
            interaction, panel_id,
            "**Edit Placeholder**\nSend the dropdown placeholder text.",
            lambda val, d, gid, pid: d[gid]["panels"][pid].update({"placeholder": val[:150]}),
        )

    async def _cb_thumbnail(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        def upd(val, d, gid, pid):
            d[gid]["panels"][pid]["thumbnail"] = None if val.lower() == "remove" else val
        await self._prompt_and_update(interaction, panel_id, "**Set Thumbnail**\nSend an image URL. `remove` to clear.", upd)

    async def _cb_image(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        def upd(val, d, gid, pid):
            d[gid]["panels"][pid]["image"] = None if val.lower() == "remove" else val
        await self._prompt_and_update(interaction, panel_id, "**Set Image**\nSend an image URL. `remove` to clear.", upd)

    async def _cb_ticketmsg(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        await self._prompt_and_update(
            interaction, panel_id,
            "**Edit Ticket Message**\nUse `{user}` for mention.",
            lambda val, d, gid, pid: d[gid]["panels"][pid].update({"ticketMessage": val}),
        )

    async def _cb_maxtickets(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd = get_guild_data(interaction.guild.id)
        p  = gd["panels"].get(panel_id, {})
        def upd(val, d, gid, pid):
            try:
                n = int(val)
                if 1 <= n <= 10:
                    d[gid]["panels"][pid]["maxTickets"] = n
            except ValueError:
                pass
        await self._prompt_and_update(
            interaction, panel_id,
            f"**Max Tickets Per User**\nSend a number (1-10).\nCurrent: **{p.get('maxTickets',3)}**",
            upd,
        )

    async def _cb_logs(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        def upd(val, d, gid, pid):
            if val.lower() == "disable":
                d[gid]["panels"][pid]["logChannel"] = None
            else:
                ch_id = val.replace("<","").replace(">","").replace("#","").strip()
                if ch_id.isdigit() and interaction.guild.get_channel(int(ch_id)):
                    d[gid]["panels"][pid]["logChannel"] = ch_id
        await self._prompt_and_update(
            interaction, panel_id,
            "**Log Channel**\nMention a channel or send ID.\n`disable` to remove.",
            upd,
        )

    async def _cb_staffroles(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd       = get_guild_data(interaction.guild.id)
        current  = ", ".join(f"<@&{r}>" for r in gd.get("staffRoles", [])) or "None"
        def upd(val, d, gid, pid):
            if val.lower() == "clear":
                d[gid]["staffRoles"] = []
            else:
                role_id = val.replace("<","").replace(">","").replace("@","").replace("&","").strip()
                if not role_id.isdigit(): return
                if "staffRoles" not in d[gid]: d[gid]["staffRoles"] = []
                if role_id in d[gid]["staffRoles"]:
                    d[gid]["staffRoles"] = [r for r in d[gid]["staffRoles"] if r != role_id]
                elif interaction.guild.get_role(int(role_id)):
                    d[gid]["staffRoles"].append(role_id)
        await self._prompt_and_update(
            interaction, panel_id,
            f"**Staff Roles**\nCurrent: {current}\n\nMention a role to add/remove.\n`clear` to wipe all.",
            upd,
        )

    async def _cb_toggle(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        data = load_data()
        gid  = str(interaction.guild.id)
        if gid not in data:
            data[gid] = get_guild_data(interaction.guild.id)
        data[gid]["panels"][panel_id]["enabled"] = not data[gid]["panels"][panel_id]["enabled"]
        save_data(data)
        asyncio.create_task(self.refresh_sent_panels(interaction.guild, panel_id))
        new_view = build_main_panel(self, interaction.guild, data[gid], panel_id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_toggleui(self, interaction):
        """Toggle between dropdown and buttons UI mode."""
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        data = load_data()
        gid  = str(interaction.guild.id)
        if gid not in data:
            data[gid] = get_guild_data(interaction.guild.id)
        p       = data[gid]["panels"][panel_id]
        current = p.get("ui_mode", "dropdown")
        p["ui_mode"] = "buttons" if current == "dropdown" else "dropdown"
        save_data(data)
        asyncio.create_task(self.refresh_sent_panels(interaction.guild, panel_id))
        new_view = build_main_panel(self, interaction.guild, data[gid], panel_id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_categories(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd       = get_guild_data(interaction.guild.id)
        new_view = build_category_panel(self, gd, panel_id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_main_from_cat(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd       = get_guild_data(interaction.guild.id)
        new_view = build_main_panel(self, interaction.guild, gd, panel_id)
        await interaction.response.edit_message(view=new_view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_addcat(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd       = get_guild_data(interaction.guild.id)
        p        = gd["panels"].get(panel_id, {})
        if len(p.get("categories", [])) >= 25:
            return await interaction.response.send_message(view=quick_view("Max 25 categories!"), ephemeral=True)

        await interaction.response.send_message(
            view=quick_view(
                "**Add Category**\n\nFormat:\n`Name | Description | Emoji`\n\n"
                "**Example:**\n`General Support | Help with general issues | 🎫`\n\n*Timeout: 60s*"
            ),
            ephemeral=True,
        )

        input_text = await await_message(self.bot, interaction.channel, interaction.user.id, 60.0)
        if not input_text:
            return await interaction.edit_original_response(view=quick_view("Timed out!"))

        parts   = [pt.strip() for pt in input_text.split("|")]
        new_cat = {
            "name":        (parts[0] if len(parts) > 0 else "Support")[:25],
            "description": (parts[1] if len(parts) > 1 else "Open a support ticket")[:50],
            "emoji":       (parts[2] if len(parts) > 2 else "🎫"),
            "id":          uuid4().hex[:8],
        }

        data = load_data()
        gid  = str(interaction.guild.id)
        if gid not in data:
            data[gid] = get_guild_data(interaction.guild.id)
        data[gid]["panels"][panel_id]["categories"].append(new_cat)
        save_data(data)

        await interaction.edit_original_response(view=quick_view(
            f"**Category Added!**\n\n**Name:** {new_cat['name']}\n**Desc:** {new_cat['description']}\n**Emoji:** {new_cat['emoji']}\n\n"
            f"Pick it from the dropdown to set its welcome message, roles, channels and more."
        ))
        asyncio.create_task(self.refresh_sent_panels(interaction.guild, panel_id))
        try:
            new_view = build_category_panel(self, data[gid], panel_id)
            await interaction.message.edit(view=new_view)
            self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    async def _cb_catselect(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        try:
            idx = int(interaction.data["values"][0].replace("edit_", ""))
        except Exception:
            return
        view = CategoryEditorView(self, interaction.user.id, interaction.guild, panel_id, idx)
        await interaction.response.edit_message(view=view)
        self._panel_msgs[interaction.message.id] = (interaction.user.id, panel_id)

    async def _cb_send(self, interaction):
        if not await self._check_panel_owner(interaction): return
        panel_id = self._extract_panel_id(interaction)
        gd       = get_guild_data(interaction.guild.id)
        p        = gd["panels"].get(panel_id, {})

        if not p.get("enabled"):
            return await interaction.response.send_message(view=quick_view("Panel is **disabled**!"), ephemeral=True)
        if not p.get("categories"):
            return await interaction.response.send_message(view=quick_view("Add at least **1 category** first!"), ephemeral=True)

        picker = SendPanelPickerView(self, interaction.user.id, panel_id)
        await interaction.response.send_message(view=picker, ephemeral=True)

    # ── interaction router ─────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        cid = interaction.data.get("custom_id", "")

        # format: "ticket_category_select:panel_id"
        if cid.startswith("ticket_category_select:"):
            panel_id = cid.split(":", 1)[1]
            try:
                val = interaction.data["values"][0]
                idx = int(val.replace("cat_", ""))
                # reset the select so it doesn't stay selected
                try:
                    gd         = get_guild_data(interaction.guild.id)
                    panel      = gd["panels"].get(panel_id, {})
                    fresh_view = build_public_panel(self.bot, panel, panel_id)
                    await interaction.message.edit(view=fresh_view)
                except Exception as e:
                    print(f"[select reset failed] {e}")
                await self._open_ticket(interaction, panel_id, idx)
            except Exception as e:
                traceback.print_exc()
                try:
                    await interaction.response.send_message(view=quick_view(f"Error: `{e}`"), ephemeral=True)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        elif cid.startswith("ticket_btn:"):
            # format: "ticket_btn:panel_id:cat_idx"
            parts    = cid.split(":")
            panel_id = parts[1]
            cat_idx  = int(parts[2])
            try:
                await self._open_ticket(interaction, panel_id, cat_idx)
            except Exception as e:
                traceback.print_exc()
                try:
                    await interaction.response.send_message(view=quick_view(f"Error: `{e}`"), ephemeral=True)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        elif cid.startswith("ticket_open_general:"):
            panel_id = cid.split(":", 1)[1]
            try:
                await self._open_ticket(interaction, panel_id, None)
            except Exception as e:
                traceback.print_exc()
                try:
                    await interaction.response.send_message(view=quick_view(f"Error: `{e}`"), ephemeral=True)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── open ticket ────────────────────────────────────────────────────────

    async def _open_ticket(self, interaction: discord.Interaction, panel_id: str, cat_idx: int | None):
        try:
            await interaction.response.defer(ephemeral=True)
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        gd    = get_guild_data(interaction.guild.id)
        guild = interaction.guild
        user  = interaction.user
        panel = gd["panels"].get(panel_id, {})

        if not panel.get("enabled", True):
            return await interaction.followup.send(view=quick_view("This ticket panel is currently disabled."), ephemeral=True)

        open_count = sum(
            1 for t in gd.get("tickets", {}).values()
            if not t.get("closed") and t.get("creatorId") == user.id
        )
        max_tickets = panel.get("maxTickets", 3)
        if open_count >= max_tickets:
            return await interaction.followup.send(
                view=quick_view(f"You already have **{max_tickets}** open ticket{'s' if max_tickets != 1 else ''}!"),
                ephemeral=True,
            )

        # make sure every category has a stable id (older panels don't)
        _d0 = load_data()
        _p0 = _d0.get(str(guild.id), {}).get("panels", {}).get(panel_id)
        if _p0 is not None and ensure_cat_ids(_p0):
            save_data(_d0)
            gd, panel = _d0[str(guild.id)], _p0

        cats     = panel.get("categories", [])
        cat      = cats[cat_idx] if (cat_idx is not None and cat_idx < len(cats)) else None
        cat_name = cat["name"] if cat else "Support"

        # ── per-category rules ──
        if cat:
            if not cat_get(cat, "enabled"):
                return await interaction.followup.send(
                    view=quick_view("This ticket category is currently disabled."), ephemeral=True)

            required = [str(r) for r in cat_get(cat, "requiredRoles")]
            if required and not user.guild_permissions.administrator \
                    and not set(required).intersection({str(r.id) for r in user.roles}):
                return await interaction.followup.send(
                    view=quick_view(f"You need one of these roles to open **{cat_name}** tickets: "
                                    + ", ".join(f"<@&{r}>" for r in required)),
                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

            cat_max = int(cat_get(cat, "maxTickets") or 0)
            if cat_max:
                in_cat = sum(
                    1 for t in gd.get("tickets", {}).values()
                    if not t.get("closed") and t.get("creatorId") == user.id
                    and t.get("panelId") == panel_id
                    and (t.get("categoryId") == cat.get("id") if t.get("categoryId") else t.get("category") == cat_name)
                )
                if in_cat >= cat_max:
                    return await interaction.followup.send(
                        view=quick_view(f"You already have **{cat_max}** open **{cat_name}** ticket{'s' if cat_max != 1 else ''}!"),
                        ephemeral=True)

        staff_roles = staff_ids_for(gd, cat)

        custom_open = None
        if cat and cat_get(cat, "openCategoryId") and str(cat_get(cat, "openCategoryId")).isdigit():
            _ch = guild.get_channel(int(cat_get(cat, "openCategoryId")))
            if isinstance(_ch, discord.CategoryChannel):
                custom_open = _ch
        open_cat = custom_open or await _get_or_create_category(
            guild, gd, "openCategoryId", OPEN_CATEGORY_NAME, staff_role_ids=staff_roles,
        )

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user:               discord.PermissionOverwrite(
                view_channel=True, send_messages=True, attach_files=True,
                embed_links=True, read_message_history=True,
            ),
            guild.me:           discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True,
                manage_messages=True, attach_files=True, embed_links=True,
                read_message_history=True,
            ),
        }

        staff_pings = []
        for rid in staff_roles:
            role = guild.get_role(int(rid))
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True,
                    embed_links=True, read_message_history=True,
                )
                if cat_get(cat, "pingStaff"):
                    staff_pings.append(role.mention)

        data = load_data()
        gid  = str(guild.id)
        if gid not in data:
            data[gid] = gd
        data[gid]["totalTickets"] = data[gid].get("totalTickets", 0) + 1
        t_num                     = data[gid]["totalTickets"]

        clean_name = _clean_username_for_channel(user.name)

        try:
            create_kwargs = dict(
                name=render_channel_name(cat_get(cat, "namePattern"), t_num, user.name, cat_name),
                overwrites=overwrites,
                topic=f"Ticket by {user} | Category: {cat_name}",
            )
            if open_cat:
                create_kwargs["category"] = open_cat
            try:
                new_ch = await guild.create_text_channel(**create_kwargs)
            except discord.HTTPException:
                if not custom_open:
                    raise
                # custom category full / unusable -> fall back to the default ticket category
                fallback = await _get_or_create_category(
                    guild, gd, "openCategoryId", OPEN_CATEGORY_NAME, staff_role_ids=staff_roles)
                if fallback:
                    create_kwargs["category"] = fallback
                else:
                    create_kwargs.pop("category", None)
                new_ch = await guild.create_text_channel(**create_kwargs)
        except discord.Forbidden:
            return await interaction.followup.send(view=quick_view("**No permission!** I need `Manage Channels`."), ephemeral=True)
        except Exception as e:
            traceback.print_exc()
            return await interaction.followup.send(view=quick_view(f"**Couldn't create channel!**\n`{e}`"), ephemeral=True)

        if "tickets" not in data[gid]:
            data[gid]["tickets"] = {}
        data[gid]["tickets"][str(new_ch.id)] = {
            "creatorId":    user.id,
            "category":     cat_name,
            "panelId":      panel_id,          # <-- store which panel opened this
            "categoryId":   cat.get("id") if cat else None,
            "createdAt":    datetime.now().isoformat(),
            "closed":       False,
            "locked":       False,
            "claimedBy":    None,
            "ticketNumber": t_num,
        }
        save_data(data)

        pings_line = user.mention
        if staff_pings:
            pings_line += " • " + " ".join(staff_pings)

        try:
            await new_ch.send(content=pings_line, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        try:
            ticket_dict = data[gid]["tickets"][str(new_ch.id)]
            await _send_ticket_welcome(self, new_ch, ticket_dict)
        except Exception as e:
            print(f"[ticket welcome failed] {e}")
            traceback.print_exc()
            try:
                tpl     = panel.get("ticketMessage", "Welcome {user}!")
                gd_msg  = tpl.replace("{user}", user.mention)
                await new_ch.send(content=f"## Ticket `#{t_num:04d}` — {cat_name}\n\n{gd_msg}")
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        log_ch_id = cat_get(cat, "logChannel") or panel.get("logChannel")
        if log_ch_id:
            log_ch = guild.get_channel(int(log_ch_id))
            if log_ch:
                try:
                    lv = ui.LayoutView(timeout=None)
                    lc = ui.Container(accent_color=BLACK)
                    lc.add_item(ui.TextDisplay(content="## Ticket Created"))
                    lc.add_item(ui.Separator())
                    lc.add_item(ui.TextDisplay(content=(
                        f"> **Creator    :** {user.mention}\n"
                        f"> **Channel    :** {new_ch.mention}\n"
                        f"> **Category   :** `{cat_name}`\n"
                        f"> **Panel      :** `{panel.get('name', panel_id)}`\n"
                        f"> **Number     :** `#{t_num:04d}`\n"
                        f"> **Time       :** {discord.utils.format_dt(datetime.now(), style='F')}"
                    )))
                    lv.add_item(lc)
                    await log_ch.send(view=lv, allowed_mentions=discord.AllowedMentions.none())
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

        try:
            await interaction.followup.send(view=quick_view(f"**Your ticket has been created:** {new_ch.mention}"), ephemeral=True)
        except Exception:
            try:
                await interaction.user.send(f"Your ticket was created: {new_ch.mention}")
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    # ── slash command ──────────────────────────────────────────────────────

    @commands.hybrid_group(name="ticket", fallback="panel", invoke_without_command=True,
                           description="Open the ticket system configuration panel.")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def ticket_cmd(self, ctx: commands.Context):
        gd       = get_guild_data(ctx.guild.id)
        new_view = build_panel_list_view(self, ctx.guild, gd, ctx.author.id)

        if ctx.interaction:
            await ctx.interaction.response.send_message(view=new_view)
            msg = await ctx.interaction.original_response()
        else:
            msg = await ctx.send(view=new_view)

        self._panel_msgs[msg.id] = (ctx.author.id, None)

    # ── prefix commands ────────────────────────────────────────────────────

    @commands.command(name="tclose", aliases=["closeticket"])
    @commands.guild_only()
    async def tclose_cmd(self, ctx: commands.Context):
        data  = load_data()
        gid   = str(ctx.guild.id)
        ch_id = str(ctx.channel.id)
        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await ctx.send(view=quick_view("This is not a ticket channel!"))
        if not await _ticket_check_staff_ctx(ctx): return
        if ticket.get("closed"):
            return await ctx.send(view=quick_view("This ticket is already closed!"))
        success, msg = await _do_close_ticket(self, ctx.channel, ctx.author)
        if not success:
            return await ctx.send(view=quick_view(msg))
        try:
            await ctx.message.delete()
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    @commands.command(name="tdelete", aliases=["deleteticket"])
    @commands.guild_only()
    async def tdelete_cmd(self, ctx: commands.Context):
        data  = load_data()
        gid   = str(ctx.guild.id)
        ch_id = str(ctx.channel.id)
        ticket = data.get(gid, {}).get("tickets", {}).get(ch_id)
        if not ticket:
            return await ctx.send(view=quick_view("This is not a ticket channel!"))
        if not await _ticket_check_staff_ctx(ctx): return
        await ctx.send(view=quick_view("**Deleting ticket in 5 seconds...**\nTranscript will be sent to your DMs."))
        await asyncio.sleep(5)
        await _do_delete_ticket(self, ctx.channel, ctx.author)

    @commands.command(name="tadd", aliases=["ticketadd"])
    @commands.guild_only()
    async def tadd_cmd(self, ctx: commands.Context, member: discord.Member):
        data   = load_data()
        gid    = str(ctx.guild.id)
        ticket = data.get(gid, {}).get("tickets", {}).get(str(ctx.channel.id))
        if not ticket:
            return await ctx.send(view=quick_view("This is not a ticket channel!"))
        if not _is_ticket_staff(ctx.author, data[gid], ticket):
            return await ctx.send(view=quick_view("Only ticket staff can add members!"))
        if member.bot:
            return await ctx.send(view=quick_view("You can't add a bot to a ticket!"))
        if member.id == ticket.get("creatorId"):
            return await ctx.send(view=quick_view("That member already owns this ticket!"))
        current = ctx.channel.overwrites_for(member)
        if current.view_channel is True:
            return await ctx.send(view=quick_view(f"{member.mention} is already in this ticket!"))
        try:
            await ctx.channel.set_permissions(
                member,
                view_channel=True,
                send_messages=not ticket.get("closed", False),
                attach_files=True,
                embed_links=True,
                read_message_history=True,
                reason=f"Ticket add by {ctx.author}",
            )
        except discord.Forbidden:
            return await ctx.send(view=quick_view("**No permission!** I need `Manage Channels`."))
        except discord.HTTPException as e:
            return await ctx.send(view=quick_view(f"Couldn't add the member: `{e}`"))
        await ctx.send(
            view=quick_view(f"{S_SUCCESS}  {member.mention} was **added** to this ticket by {ctx.author.mention}."),
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    @commands.command(name="tremove", aliases=["ticketremove"])
    @commands.guild_only()
    async def tremove_cmd(self, ctx: commands.Context, member: discord.Member):
        data   = load_data()
        gid    = str(ctx.guild.id)
        ticket = data.get(gid, {}).get("tickets", {}).get(str(ctx.channel.id))
        if not ticket:
            return await ctx.send(view=quick_view("This is not a ticket channel!"))
        if not _is_ticket_staff(ctx.author, data[gid], ticket):
            return await ctx.send(view=quick_view("Only ticket staff can remove members!"))
        if member.id == ticket.get("creatorId"):
            return await ctx.send(view=quick_view("You can't remove the ticket owner!"))
        if member.id == ctx.guild.me.id:
            return await ctx.send(view=quick_view("I can't remove myself from the ticket!"))
        if ctx.channel.overwrites_for(member).is_empty():
            return await ctx.send(view=quick_view(
                f"{member.mention} was not added to this ticket by a member override."
            ))
        try:
            await ctx.channel.set_permissions(member, overwrite=None, reason=f"Ticket remove by {ctx.author}")
        except discord.Forbidden:
            return await ctx.send(view=quick_view("**No permission!** I need `Manage Channels`."))
        except discord.HTTPException as e:
            return await ctx.send(view=quick_view(f"Couldn't remove the member: `{e}`"))
        await ctx.send(
            view=quick_view(f"{S_SUCCESS}  {member.mention} was **removed** from this ticket by {ctx.author.mention}."),
            allowed_mentions=discord.AllowedMentions(users=True),
        )

    @commands.command(name="ticketsync", aliases=["tsync"])
    @commands.is_owner()
    async def ticket_sync(self, ctx):
        try:
            synced    = await self.bot.tree.sync()
            guild_ok  = 0
            for guild in self.bot.guilds:
                try:
                    self.bot.tree.copy_global_to(guild=guild)
                    await self.bot.tree.sync(guild=guild)
                    guild_ok += 1
                except Exception:
                    pass
            cmds_list = "\n".join(f"`/{c.name}`" for c in synced) or "*None*"
            await ctx.send(view=quick_view(
                f"**Synced {len(synced)} global slash commands!**\n"
                f"Published to {guild_ok}/{len(self.bot.guilds)} servers.\n\n{cmds_list}"
            ))
        except Exception as e:
            traceback.print_exc()
            await ctx.send(view=quick_view(f"Sync failed: `{e}`"))


async def setup(bot):
    await bot.add_cog(TicketCog(bot))