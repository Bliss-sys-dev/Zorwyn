"""Antinuke Control Center, security report and incident log.

This is a helper module, not a cog (it has no ``setup``), so it is imported by
``antinuke_core`` and never listed in ``main.py``.
"""
from __future__ import annotations

import time

import discord
from discord.ui import (
    LayoutView, Container, Section, TextDisplay, Separator,
    Thumbnail, ActionRow, Button, Select
)

from .antinuke_core import (
    ACCENT_COLOR, OWNER_IDS, E, FILTER_META, PUNISHMENTS, PUNISHMENT_META,
    DEFAULT_PUNISHMENT, LIMIT_MIN, LIMIT_MAX, WINDOW_CHOICES, TIMEOUT_CHOICES,
    default_limit, fmt_seconds, fmt_minutes, trigger_text,
    get_all_limits, get_all_punishments, get_settings, get_log_channel, get_panic,
    DEFAULT_SETTINGS,
    set_limit, set_punishments, set_setting, build_simple_container,
    _toggle_emoji,
)

# Filters that matter most when a server is being nuked.
CRITICAL = ("ban", "kick", "rldl", "chdl", "rlup", "memup", "botadd", "serverup")


# --------------------------------------------------------------------------- #
#  Small pure helpers (easy to unit-test)
# --------------------------------------------------------------------------- #

def bar(value: float, total: float, width: int = 10) -> str:
    total = max(total, 1)
    filled = max(0, min(width, round(width * value / total)))
    return "▰" * filled + "▱" * (width - filled)


def grade_for(score: int) -> str:
    if score >= 90:
        return "Fortress"
    if score >= 75:
        return "Hardened"
    if score >= 55:
        return "Guarded"
    if score >= 30:
        return "Exposed"
    return "Vulnerable"


def security_score(
    active: bool, filters: dict, punish: dict, limits: dict, has_log: bool,
    settings: dict = None,
) -> tuple[int, list[str]]:
    """Score 0-100 plus a few concrete suggestions."""
    if not active:
        return 0, ["Antinuke is **disabled**. Run the enable command to start protecting the server."]

    settings = settings or DEFAULT_SETTINGS
    keys = list(FILTER_META)
    on = [k for k in keys if filters.get(k)]
    on_critical = [k for k in CRITICAL if filters.get(k)]

    score = 55 * len(on) / len(keys)
    score += 15 * len(on_critical) / len(CRITICAL)
    score += 10 if has_log else 0
    if on:
        teeth = [k for k in on if punish.get(k, DEFAULT_PUNISHMENT) != "logonly"]
        score += 10 * len(teeth) / len(on)
        tight = [k for k in on if limits.get(k, default_limit(k))[0] <= 3]
        score += 4 * len(tight) / len(on)
    score += 3 if settings.get("auto_restore") else 0
    score += 3 if settings.get("auto_panic") else 0

    tips: list[str] = []
    missing_critical = [FILTER_META[k] for k in CRITICAL if not filters.get(k)]
    if missing_critical:
        tips.append("Turn on critical filters: " + ", ".join(f"**{m}**" for m in missing_critical[:4]) +
                    ("…" if len(missing_critical) > 4 else ""))
    if not has_log:
        tips.append("Set a log channel so you can see every incident.")
    soft = [FILTER_META[k] for k in on if punish.get(k) == "logonly"]
    if soft:
        tips.append("These filters only log and never punish: " + ", ".join(f"**{m}**" for m in soft[:3]))
    loose = [FILTER_META[k] for k in on if limits.get(k, default_limit(k))[0] > 5]
    if loose:
        tips.append("Very loose limits on: " + ", ".join(f"**{m}**" for m in loose[:3]))
    if not settings.get("auto_restore"):
        tips.append("Enable **auto-restore** so deleted channels and roles come back.")
    if not settings.get("auto_panic"):
        tips.append("Enable **auto-panic** to lock the server during a large attack.")
    if not settings.get("raid_enabled"):
        tips.append("Turn on the **raid shield** to stop mass joins.")
    return int(round(min(score, 100))), tips


# --------------------------------------------------------------------------- #
#  State loading
# --------------------------------------------------------------------------- #

async def load_state(db, guild: discord.Guild) -> dict:
    gid = guild.id
    async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (gid,)) as cur:
        row = await cur.fetchone()
    active = bool(row and row[0])

    filters = {k: False for k in FILTER_META}
    async with db.execute("SELECT * FROM antinuke_filters WHERE guild_id = ?", (gid,)) as cur:
        row = await cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            for k in FILTER_META:
                if k in cols:
                    filters[k] = bool(row[cols.index(k)])

    return {
        "active": active,
        "filters": filters,
        "punish": await get_all_punishments(db, gid),
        "limits": await get_all_limits(db, gid),
        "settings": await get_settings(db, gid),
        "log_channel": await get_log_channel(db, guild),
        "panic": await get_panic(db, gid),
    }


async def _save_filter(db, guild_id: int, key: str, value: bool):
    await db.execute("INSERT OR IGNORE INTO antinuke_filters (guild_id) VALUES (?)", (guild_id,))
    await db.execute(f"UPDATE antinuke_filters SET {key} = ? WHERE guild_id = ?", (value, guild_id))
    await db.commit()


# --------------------------------------------------------------------------- #
#  Control Center
# --------------------------------------------------------------------------- #

class ConfigLayoutView(LayoutView):
    """Pick a filter, then tune its punishment, trigger limit and window."""

    def __init__(self, bot, db, guild: discord.Guild, author_id: int, state: dict, selected: str = "ban"):
        super().__init__(timeout=300)
        self.bot = bot
        self.db = db
        self.guild = guild
        self.author_id = author_id
        self.state = state
        self.sel = selected if selected in FILTER_META else "ban"
        self._build()

    # ---- rendering ------------------------------------------------------- #
    def _matrix(self) -> str:
        lines = []
        for k, label in FILTER_META.items():
            tog = _toggle_emoji(self.state["filters"].get(k, False))
            pun = PUNISHMENT_META[self.state["punish"].get(k, DEFAULT_PUNISHMENT)][0]
            cnt, win = self.state["limits"].get(k, default_limit(k))
            mark = "▸ " if k == self.sel else ""
            lines.append(f"{tog} {mark}**{label}** · `{pun}` · `{cnt}× / {fmt_seconds(win)}`")
        return "\n".join(lines)

    def _build(self):
        self.clear_items()
        st = self.state
        key = self.sel
        label = FILTER_META[key]
        on = st["filters"].get(key, False)
        pkey = st["punish"].get(key, DEFAULT_PUNISHMENT)
        cnt, win = st["limits"].get(key, default_limit(key))
        pname, pdesc = PUNISHMENT_META[pkey]
        dm = st["settings"]["dm_owner"]
        tmin = st["settings"]["timeout_minutes"]

        head = (
            f"# {E('SHIELD')}  Control Center\n"
            f"*Tune how Zorwyn reacts to each threat. Every change saves instantly.*"
        )
        if not st["active"]:
            head += f"\n\n{E('WARN')} **Antinuke is currently disabled.** Settings are saved but won't act until you enable it."

        detail = (
            f"### Editing · {label}\n"
            f"{E('ARROW')} **Filter:** {_toggle_emoji(on)}\n"
            f"{E('ARROW')} **Punishment:** `{pname}`: {pdesc}\n"
            f"{E('ARROW')} **Triggers:** {trigger_text(cnt, win)}\n"
            f"{E('ARROW')} **DM owner alerts:** {_toggle_emoji(dm)}\n"
            f"{E('ARROW')} **Timeout length:** `{fmt_minutes(tmin)}`\n"
            f"{E('ARROW')} **Auto-restore:** {_toggle_emoji(st['settings']['auto_restore'])} · "
            f"**Auto-panic:** {_toggle_emoji(st['settings']['auto_panic'])} · "
            f"**Raid shield:** {_toggle_emoji(st['settings']['raid_enabled'])}"
        )

        top = Section(
            TextDisplay(head),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(url=self.bot.user.display_avatar.url),
                description="Control Center",
            ),
        )

        filter_select = Select(
            placeholder="Choose a filter to edit…",
            options=[
                discord.SelectOption(
                    label=FILTER_META[k],
                    value=k,
                    description=(
                        f"{'On' if st['filters'].get(k) else 'Off'} · "
                        f"{PUNISHMENT_META[st['punish'].get(k, DEFAULT_PUNISHMENT)][0]} · "
                        f"{st['limits'].get(k, default_limit(k))[0]}× / "
                        f"{fmt_seconds(st['limits'].get(k, default_limit(k))[1])}"
                    ),
                    default=(k == key),
                )
                for k in FILTER_META
            ],
        )
        filter_select.callback = self._on_filter

        punish_select = Select(
            placeholder="Punishment for this filter…",
            options=[
                discord.SelectOption(
                    label=PUNISHMENT_META[p][0], value=p,
                    description=PUNISHMENT_META[p][1][:100], default=(p == pkey),
                )
                for p in PUNISHMENTS
            ],
        )
        punish_select.callback = self._on_punish

        toggle = Button(
            label="Disable filter" if on else "Enable filter",
            style=discord.ButtonStyle.danger if on else discord.ButtonStyle.success,
        )
        toggle.callback = self._on_toggle
        minus = Button(label="Limit −", style=discord.ButtonStyle.secondary, disabled=cnt <= LIMIT_MIN)
        minus.callback = self._on_minus
        plus = Button(label="Limit +", style=discord.ButtonStyle.secondary, disabled=cnt >= LIMIT_MAX)
        plus.callback = self._on_plus
        window = Button(label=f"Window: {fmt_seconds(win)}", style=discord.ButtonStyle.secondary)
        window.callback = self._on_window
        reset = Button(label="Reset", style=discord.ButtonStyle.secondary)
        reset.callback = self._on_reset

        dm_btn = Button(
            label=f"DM alerts: {'On' if dm else 'Off'}",
            style=discord.ButtonStyle.success if dm else discord.ButtonStyle.secondary,
        )
        dm_btn.callback = self._on_dm
        tmo_btn = Button(label=f"Timeout: {fmt_minutes(tmin)}", style=discord.ButtonStyle.secondary)
        tmo_btn.callback = self._on_timeout_len
        apply_all = Button(label="Copy to all filters", style=discord.ButtonStyle.primary)
        apply_all.callback = self._on_apply_all
        done = Button(label="Done", style=discord.ButtonStyle.success)
        done.callback = self._on_done

        def flag_btn(field: str, label: str):
            val = st["settings"][field]
            b = Button(
                label=f"{label}: {'On' if val else 'Off'}",
                style=discord.ButtonStyle.success if val else discord.ButtonStyle.secondary,
            )

            async def cb(interaction: discord.Interaction, _f=field):
                new = not self.state["settings"][_f]
                await set_setting(self.db, self.guild.id, _f, new)
                self.state["settings"][_f] = new
                await self._refresh(interaction)
            b.callback = cb
            return b

        restore_btn = flag_btn("auto_restore", "Auto-restore")
        panic_btn = flag_btn("auto_panic", "Auto-panic")
        raid_btn = flag_btn("raid_enabled", "Raid shield")

        self.add_item(Container(
            top,
            Separator(),
            TextDisplay(detail),
            Separator(),
            TextDisplay(f"**All filters**\n{self._matrix()}"),
            Separator(),
            ActionRow(filter_select),
            ActionRow(punish_select),
            ActionRow(toggle, minus, plus, window, reset),
            ActionRow(restore_btn, panic_btn, raid_btn),
            ActionRow(dm_btn, tmo_btn, apply_all, done),
            Separator(),
            TextDisplay("-# Limit = actions allowed before punishment · Window = how long they are counted"),
            accent_color=ACCENT_COLOR,
        ))

    async def _refresh(self, interaction: discord.Interaction):
        self._build()
        await interaction.response.edit_message(view=self)

    # ---- callbacks ------------------------------------------------------- #
    async def _on_filter(self, interaction: discord.Interaction):
        self.sel = interaction.data["values"][0]
        await self._refresh(interaction)

    async def _on_punish(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        await set_punishments(self.db, self.guild.id, {self.sel: value})
        self.state["punish"][self.sel] = value
        await self._refresh(interaction)

    async def _on_toggle(self, interaction: discord.Interaction):
        new = not self.state["filters"].get(self.sel, False)
        await _save_filter(self.db, self.guild.id, self.sel, new)
        self.state["filters"][self.sel] = new
        await self._refresh(interaction)

    async def _bump(self, interaction: discord.Interaction, delta: int):
        cnt, win = self.state["limits"].get(self.sel, default_limit(self.sel))
        cnt = max(LIMIT_MIN, min(LIMIT_MAX, cnt + delta))
        await set_limit(self.db, self.guild.id, self.sel, cnt, win)
        self.state["limits"][self.sel] = (cnt, win)
        await self._refresh(interaction)

    async def _on_minus(self, interaction: discord.Interaction):
        await self._bump(interaction, -1)

    async def _on_plus(self, interaction: discord.Interaction):
        await self._bump(interaction, +1)

    async def _on_window(self, interaction: discord.Interaction):
        cnt, win = self.state["limits"].get(self.sel, default_limit(self.sel))
        nxt = next((w for w in WINDOW_CHOICES if w > win), WINDOW_CHOICES[0])
        await set_limit(self.db, self.guild.id, self.sel, cnt, nxt)
        self.state["limits"][self.sel] = (cnt, nxt)
        await self._refresh(interaction)

    async def _on_reset(self, interaction: discord.Interaction):
        dflt = default_limit(self.sel)
        await set_limit(self.db, self.guild.id, self.sel, *dflt)
        await set_punishments(self.db, self.guild.id, {self.sel: DEFAULT_PUNISHMENT})
        self.state["limits"][self.sel] = dflt
        self.state["punish"][self.sel] = DEFAULT_PUNISHMENT
        await self._refresh(interaction)

    async def _on_dm(self, interaction: discord.Interaction):
        new = not self.state["settings"]["dm_owner"]
        await set_setting(self.db, self.guild.id, "dm_owner", new)
        self.state["settings"]["dm_owner"] = new
        await self._refresh(interaction)

    async def _on_timeout_len(self, interaction: discord.Interaction):
        cur = self.state["settings"]["timeout_minutes"]
        nxt = next((m for m in TIMEOUT_CHOICES if m > cur), TIMEOUT_CHOICES[0])
        await set_setting(self.db, self.guild.id, "timeout_minutes", nxt)
        self.state["settings"]["timeout_minutes"] = nxt
        await self._refresh(interaction)

    async def _on_apply_all(self, interaction: discord.Interaction):
        pkey = self.state["punish"].get(self.sel, DEFAULT_PUNISHMENT)
        cnt, win = self.state["limits"].get(self.sel, default_limit(self.sel))
        await set_punishments(self.db, self.guild.id, {k: pkey for k in FILTER_META})
        for k in FILTER_META:
            await set_limit(self.db, self.guild.id, k, cnt, win)
            self.state["punish"][k] = pkey
            self.state["limits"][k] = (cnt, win)
        await self._refresh(interaction)

    async def _on_done(self, interaction: discord.Interaction):
        self.stop()
        view = LayoutView(timeout=None)
        view.add_item(build_simple_container(
            f"{E('CHECK')} **Control Center saved.** Your antinuke now follows these rules.",
            footer="Run the status command to see your security score",
        ))
        await interaction.response.edit_message(view=view)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id and interaction.user.id not in OWNER_IDS:
            v = LayoutView(timeout=None)
            v.add_item(build_simple_container(f"{E('CROSS')} You cannot interact with this panel."))
            await interaction.response.send_message(view=v, ephemeral=True)
            return False
        return True


# --------------------------------------------------------------------------- #
#  Security report
# --------------------------------------------------------------------------- #

def _incident_line(row) -> str:
    _id, uid, fkey, action, pun, ok, _outcome, ts = row
    label = FILTER_META.get(fkey, fkey)
    pname = PUNISHMENT_META.get(pun, (pun,))[0]
    mark = E("CHECK") if ok else E("CROSS")
    return f"{mark} <t:{ts}:R> · **{label}** by <@{uid}> → `{pname}`"


def build_status_view(
    bot, guild: discord.Guild, state: dict, incidents: list,
    wl_count: int, owner_count: int, prefix: str,
) -> LayoutView:
    filters, punish, limits = state["filters"], state["punish"], state["limits"]
    cfg = state["settings"]
    score, tips = security_score(
        state["active"], filters, punish, limits, state["log_channel"] is not None, cfg
    )
    on = [k for k in FILTER_META if filters.get(k)]

    mix: dict[str, int] = {}
    for k in on:
        mix[punish.get(k, DEFAULT_PUNISHMENT)] = mix.get(punish.get(k, DEFAULT_PUNISHMENT), 0) + 1
    mix_text = " · ".join(
        f"{PUNISHMENT_META[p][0]} ×{n}" for p, n in sorted(mix.items(), key=lambda x: -x[1])
    ) or "None"

    log = state["log_channel"].mention if state["log_channel"] else "Not set"
    body = (
        f"# {E('SHIELD')}  Security Report\n"
        f"### {score}/100 · {grade_for(score)}\n"
        f"`{bar(score, 100, 12)}`\n\n"
        f"{E('ARROW')} **Status:** {_toggle_emoji(state['active'])}\n"
        f"{E('ARROW')} **Filters active:** {len(on)}/{len(FILTER_META)}\n"
        f"{E('ARROW')} **Punishments:** {mix_text}\n"
        f"{E('ARROW')} **Log channel:** {log}\n"
        f"{E('ARROW')} **Whitelisted:** {wl_count} · **Extra owners:** {owner_count}\n"
        f"{E('ARROW')} **DM owner alerts:** {_toggle_emoji(cfg['dm_owner'])}\n"
        f"{E('ARROW')} **Auto-restore:** {_toggle_emoji(cfg['auto_restore'])} · "
        f"**Auto-panic:** {_toggle_emoji(cfg['auto_panic'])} (at {cfg['panic_threshold']} incidents)\n"
        f"{E('ARROW')} **Raid shield:** {_toggle_emoji(cfg['raid_enabled'])}"
        + (f" · {cfg['raid_joins']} joins / {fmt_seconds(cfg['raid_window'])} → `{cfg['raid_action']}`"
           if cfg['raid_enabled'] else "")
        + (f"\n{E('ARROW')} **Panic mode:** {E('LOCK')} **ACTIVE** since <t:{state['panic']['since']}:R>"
           if state.get('panic', {}).get('active') and state['panic'].get('since') else "")
    )

    parts = [
        Section(
            TextDisplay(body),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(
                    url=(guild.icon.url if guild.icon else bot.user.display_avatar.url)
                ),
                description="Server",
            ),
        ),
        Separator(),
    ]

    if incidents:
        parts.append(TextDisplay("**Recent incidents**\n" + "\n".join(_incident_line(r) for r in incidents[:5])))
    else:
        parts.append(TextDisplay("**Recent incidents**\nNothing yet. Quiet is good."))

    if tips:
        parts.append(Separator())
        parts.append(TextDisplay("**Suggestions**\n" + "\n".join(f"{E('ARROW')} {t}" for t in tips[:4])))

    open_btn = Button(
        label="Open Control Center",
        style=discord.ButtonStyle.secondary,
        custom_id="open_config_panel",
    )
    parts += [Separator(), ActionRow(open_btn), TextDisplay(f"-# {guild.name} · {prefix}antinuke config to customize")]

    view = LayoutView(timeout=None)
    view.add_item(Container(*parts, accent_color=ACCENT_COLOR))
    return view


def build_incidents_view(bot, guild: discord.Guild, incidents: list) -> LayoutView:
    if not incidents:
        body = "No incidents recorded yet. Quiet is good."
    else:
        body = "\n".join(_incident_line(r) for r in incidents)
    view = LayoutView(timeout=None)
    view.add_item(Container(
        Section(
            TextDisplay(f"# {E('SHIELD')}  Incident Log\n{body}"),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url),
                description="Incidents",
            ),
        ),
        Separator(),
        TextDisplay(f"-# {guild.name} · last {len(incidents)} incident(s)"),
        accent_color=ACCENT_COLOR,
    ))
    return view


def build_matrix_text(state: dict) -> str:
    lines = []
    for k, label in FILTER_META.items():
        tog = _toggle_emoji(state["filters"].get(k, False))
        pun = PUNISHMENT_META[state["punish"].get(k, DEFAULT_PUNISHMENT)][0]
        cnt, win = state["limits"].get(k, default_limit(k))
        lines.append(f"{tog} **{label}** · `{pun}` · `{cnt}× / {fmt_seconds(win)}`")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  Permission scan
# --------------------------------------------------------------------------- #

_DANGEROUS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels",
    "ban_members", "kick_members", "manage_webhooks", "mention_everyone",
)


def _has_danger(perms: discord.Permissions) -> bool:
    return any(getattr(perms, p, False) for p in _DANGEROUS)


def run_scan(guild: discord.Guild, state: dict) -> tuple[list[str], list[str], list[str]]:
    """Returns (problems, warnings, passes). Pure inspection, changes nothing."""
    problems: list[str] = []
    warnings: list[str] = []
    ok: list[str] = []
    me = guild.me

    if state["active"]:
        ok.append("Antinuke is enabled.")
    else:
        problems.append("Antinuke is **disabled**.")

    # bot permissions
    if me.guild_permissions.administrator:
        ok.append("Zorwyn has **Administrator**.")
    else:
        need = ["ban_members", "kick_members", "manage_roles", "manage_channels",
                "view_audit_log", "moderate_members", "manage_guild"]
        missing = [n.replace("_", " ").title() for n in need if not getattr(me.guild_permissions, n, False)]
        if missing:
            problems.append("Zorwyn is missing: " + ", ".join(f"**{m}**" for m in missing))
        else:
            ok.append("Zorwyn has every permission it needs.")

    # hierarchy: who can the bot not punish?
    top = me.top_role
    unreachable = [
        r for r in guild.roles
        if r != guild.default_role and not r.managed
        and _has_danger(r.permissions) and r.position >= top.position
    ]
    if unreachable:
        names = ", ".join(r.mention for r in unreachable[:4])
        problems.append(
            f"These powerful roles are **at or above** Zorwyn's role, so it cannot punish their members: {names}. "
            f"Drag Zorwyn's role to the top."
        )
    else:
        ok.append("Zorwyn's role sits above every powerful role.")

    # @everyone
    bad_everyone = [p.replace("_", " ").title() for p in _DANGEROUS if getattr(guild.default_role.permissions, p, False)]
    if bad_everyone:
        problems.append("**@everyone** has dangerous permissions: " + ", ".join(bad_everyone))
    else:
        ok.append("@everyone has no dangerous permissions.")

    # admin roles / admin bots
    admin_roles = [r for r in guild.roles if r.permissions.administrator and not r.managed and r != guild.default_role]
    if admin_roles:
        warnings.append(
            f"{len(admin_roles)} role(s) have **Administrator**: "
            + ", ".join(r.mention for r in admin_roles[:4]) + ("…" if len(admin_roles) > 4 else "")
        )
    admin_bots = [
        m for m in guild.members
        if m.bot and m.id != guild.me.id and m.guild_permissions.administrator
    ]
    if admin_bots:
        warnings.append(
            f"{len(admin_bots)} other bot(s) have Administrator: "
            + ", ".join(m.mention for m in admin_bots[:4]) + ". Only keep ones you trust."
        )
    admins = [m for m in guild.members if not m.bot and m.guild_permissions.administrator and m.id != guild.owner_id]
    if len(admins) > 5:
        warnings.append(f"**{len(admins)}** humans hold Administrator. Fewer is safer.")

    if state["log_channel"] is None:
        warnings.append("No antinuke log channel is set.")
    else:
        ok.append("Log channel is set.")
    if state["settings"]["auto_restore"]:
        ok.append("Auto-restore is on.")
    return problems, warnings, ok


def build_scan_view(bot, guild: discord.Guild, state: dict) -> LayoutView:
    problems, warnings, ok = run_scan(guild, state)
    risk = "High risk" if problems else ("Medium risk" if warnings else "Looks solid")

    parts = [f"# {E('SHIELD')}  Permission Scan\n### {risk}"]
    if problems:
        parts.append("**Problems**\n" + "\n".join(f"{E('CROSS')} {t}" for t in problems))
    if warnings:
        parts.append("**Warnings**\n" + "\n".join(f"{E('WARN')} {t}" for t in warnings))
    if ok:
        parts.append("**Passing**\n" + "\n".join(f"{E('CHECK')} {t}" for t in ok))
    text = "\n\n".join(parts)
    if len(text) > 3500:
        text = text[:3490] + "…"

    view = LayoutView(timeout=None)
    view.add_item(Container(
        Section(
            TextDisplay(text),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url),
                description="Scan",
            ),
        ),
        Separator(),
        TextDisplay(f"-# {guild.name} · read-only scan, nothing was changed"),
        accent_color=ACCENT_COLOR,
    ))
    return view
