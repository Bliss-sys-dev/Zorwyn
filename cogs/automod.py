
"""
AutoMod cog - powered by Discord's *native* AutoMod rules.

Every server that enables AutoMod gets exactly 10 rules created through the
API, which is the maximum Discord allows one app to own per server:

    6 x keyword  |  1 x spam  |  1 x keyword preset  |  1 x mention spam
    1 x member profile

Discord enforces the rules itself (no message scanning in the bot), and the
app earns the "Uses AutoMod" badge once it owns 100+ rules across all servers
(10 servers x 10 rules).

Requires discord.py >= 2.6 and the bot permissions Manage Server and
Moderate Members.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple, Optional

import aiosqlite
import discord
from discord.ext import commands
from discord.ui import (
    ActionRow, Button, Container, LayoutView, Section, Select, Separator,
    TextDisplay, Thumbnail,
)

from vision.emojis import E as _EMGR
from utils.config import BOT_NAME, OWNER_IDS

log = logging.getLogger(__name__)

ACCENT_COLOR = 0x000000
DB_PATH = "db/automod.db"

_KEY_MAP = {
    "CHECK": "SUCCESS", "CROSS": "ERROR", "ENABLED": "ENABLED",
    "DISABLED": "DISABLED", "GEARS": "LOADING", "INFO": "INFO",
    "SHIELD": "AUTOMOD", "ARROW": "ARROW", "WARN": "WARNING",
    "LOCK": "LOCK", "CONFIG": "ARROW", "BAT": "ARROW",
    "TIMER": "ARROW", "MUTE": "MUTE", "TRASH": "TRASH",
}


def E(key: str) -> str:
    return _EMGR[_KEY_MAP.get(key, key)]


# --------------------------------------------------------------------------- #
#  Rule catalogue - exactly 10 rules
# --------------------------------------------------------------------------- #

PUNISHMENTS = ("Delete", "Mute", "Kick", "Ban")
_PUNISH_ALIASES = {
    "delete": "Delete", "del": "Delete", "block": "Delete",
    "mute": "Mute", "auto mute": "Mute", "automute": "Mute", "timeout": "Mute",
    "kick": "Kick", "ban": "Ban",
}

NATIVE_TIMEOUT_KINDS = {"keyword", "mention"}   # Discord only allows a native timeout action here
MAX_TIMEOUT_MINUTES = 40320                     # 4 weeks, Discord's limit
MAX_KEYWORDS = 1000
MAX_KEYWORD_LEN = 60
MAX_EXEMPT_ROLES = 20
MAX_EXEMPT_CHANNELS = 50
MENTION_LIMIT = 5

# Discord's hard cap on rules per trigger type, per guild (shared with every app).
RULE_CAPS = {
    "keyword": 6,
    "spam": 1,
    "preset": 1,
    "mention": 1,
    "profile": 1,
}


@dataclass(frozen=True)
class RuleSpec:
    key: str
    title: str
    kind: str            # keyword | spam | preset | mention | profile
    summary: str
    punishment: str = "Delete"
    mute: int = 5

    @property
    def name(self) -> str:
        return f"{BOT_NAME} | {self.title}"[:100]


RULES: tuple[RuleSpec, ...] = (
    RuleSpec("words", "Blocked Words", "keyword",
             "Blocks your custom word list (`bl add`). Supports *wildcards*.", "Mute", 5),
    RuleSpec("invites", "Invite Links", "keyword",
             "Blocks Discord invites (discord.gg, discord.com/invite, dsc.gg).", "Mute", 12),
    RuleSpec("scams", "Scam & Phishing", "keyword",
             "Blocks fake Nitro/Steam links, lookalike Discord domains, IP loggers.", "Mute", 60),
    RuleSpec("nsfw", "NSFW Links", "keyword",
             "Blocks links to adult websites.", "Delete", 5),
    RuleSpec("zalgo", "Zalgo & Unicode Abuse", "keyword",
             "Blocks Zalgo text and invisible / bidi-character abuse.", "Delete", 5),
    RuleSpec("flood", "Emoji & Symbol Flood", "keyword",
             "Blocks 10+ emojis in a row and walls of box/braille symbols.", "Mute", 1),
    RuleSpec("spam", "Spam Content", "spam",
             "Discord's spam detector for suspected spam and mass-posted content.", "Mute", 12),
    RuleSpec("preset", "Profanity & Slurs", "preset",
             "Discord's built-in profanity, sexual-content and slur lists.", "Delete", 5),
    RuleSpec("mentions", "Mass Mentions", "mention",
             f"Blocks messages with {MENTION_LIMIT}+ mentions, mention-raid protection on.", "Mute", 3),
    RuleSpec("profile", "Profile Filter", "profile",
             "Blocks bad usernames, nicknames and bios (blocked words + invites).", "Delete", 5),
)
SPECS: dict[str, RuleSpec] = {r.key: r for r in RULES}
assert len(RULES) == 10 and len(SPECS) == 10

_TRIGGER_KIND = {
    discord.AutoModRuleTriggerType.keyword: "keyword",
    discord.AutoModRuleTriggerType.spam: "spam",
    discord.AutoModRuleTriggerType.keyword_preset: "preset",
    discord.AutoModRuleTriggerType.mention_spam: "mention",
    discord.AutoModRuleTriggerType.member_profile: "profile",
}

DEFAULT_WORDS = ["kys", "kill yourself", "dox", "doxx", "doxing", "swatting"]

INVITE_REGEX = (
    r"(?i)(?:discord(?:app)?\.(?:gg|io|me|li|plus)|discord(?:app)?\.com/invite"
    r"|dsc\.gg|invite\.gg)/+[A-Za-z0-9_-]+"
)

SCAM_KEYWORDS = [
    "*free nitro*", "*nitro giveaway*", "*claim your nitro*", "*claim your gift*",
    "*discord-nitro*", "*discordnitro*", "*discord-gift*", "*discordgift*",
    "*gift-nitro*", "*nitro-gift*", "*dlscord*", "*discorcl*", "*discrod*",
    "*disc0rd*", "*steamcommunlty*", "*steamcomminuty*", "*steamcommunnity*",
    "*grabify*", "*iplogger*", "*2no.co*", "*leancoding*",
]

NSFW_KEYWORDS = [
    "*pornhub*", "*xvideos*", "*xnxx*", "*xhamster*", "*redtube*", "*youporn*",
    "*brazzers*", "*onlyfans.com*", "*rule34*", "*nhentai*", "*hentai.*",
    "*e621.net*", "*chaturbate*", "*stripchat*",
]

ZALGO_REGEX = [
    r"[\x{0300}-\x{036F}\x{0483}-\x{0489}\x{1AB0}-\x{1AFF}\x{1DC0}-\x{1DFF}"
    r"\x{20D0}-\x{20FF}\x{FE20}-\x{FE2F}]{3,}",
    r"[\x{200B}-\x{200F}\x{202A}-\x{202E}\x{2060}-\x{2064}\x{2066}-\x{2069}]{3,}",
]

FLOOD_REGEX = [
    r"(?:<a?:[A-Za-z0-9_]{2,32}:[0-9]{17,20}>\s*|[\x{1F300}-\x{1FAFF}\x{2600}-\x{27BF}]\x{FE0F}?\s*){10,}",
    r"[\x{2500}-\x{259F}\x{2800}-\x{28FF}]{12,}",
]


# --------------------------------------------------------------------------- #
#  Storage - one shared SQLite connection
# --------------------------------------------------------------------------- #

class RuleCfg(NamedTuple):
    enabled: bool
    punishment: str
    mute: int


_SCHEMA = """
CREATE TABLE IF NOT EXISTS automod (
    guild_id INTEGER PRIMARY KEY,
    enabled  INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS automod_rule_cfg (
    guild_id     INTEGER,
    key          TEXT,
    enabled      INTEGER DEFAULT 1,
    punishment   TEXT    DEFAULT 'Delete',
    mute_minutes INTEGER DEFAULT 5,
    PRIMARY KEY (guild_id, key)
);
CREATE TABLE IF NOT EXISTS automod_ignored (
    guild_id INTEGER,
    type     TEXT,
    id       INTEGER,
    PRIMARY KEY (guild_id, type, id)
);
CREATE TABLE IF NOT EXISTS automod_logging (
    guild_id    INTEGER PRIMARY KEY,
    log_channel INTEGER
);
CREATE TABLE IF NOT EXISTS automod_blacklist (
    guild_id INTEGER,
    word     TEXT,
    PRIMARY KEY (guild_id, word)
);
"""

_GUILD_TABLES = ("automod", "automod_rule_cfg", "automod_ignored",
                 "automod_logging", "automod_blacklist")


class Store:
    def __init__(self):
        self.db: Optional[aiosqlite.Connection] = None

    async def open(self):
        Path(DB_PATH).parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.executescript(_SCHEMA)
        await self.db.commit()

    async def close(self):
        if self.db:
            await self.db.close()
            self.db = None

    async def is_enabled(self, gid: int) -> bool:
        async with self.db.execute("SELECT enabled FROM automod WHERE guild_id=?", (gid,)) as c:
            r = await c.fetchone()
        return bool(r and r[0])

    async def has_row(self, gid: int) -> bool:
        async with self.db.execute("SELECT 1 FROM automod WHERE guild_id=?", (gid,)) as c:
            return await c.fetchone() is not None

    async def set_enabled(self, gid: int, value: bool):
        await self.db.execute(
            "INSERT INTO automod (guild_id, enabled) VALUES (?,?) "
            "ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled",
            (gid, int(value)),
        )
        await self.db.commit()

    async def get_cfgs(self, gid: int) -> dict[str, RuleCfg]:
        async with self.db.execute(
            "SELECT key, enabled, punishment, mute_minutes FROM automod_rule_cfg WHERE guild_id=?",
            (gid,),
        ) as c:
            rows = {r[0]: RuleCfg(bool(r[1]), r[2], int(r[3])) for r in await c.fetchall()}
        return {s.key: rows.get(s.key, RuleCfg(True, s.punishment, s.mute)) for s in RULES}

    async def save_cfgs(self, gid: int, changes: dict[str, dict]):
        """changes = {key: {enabled?, punishment?, mute?}} - merged onto current values."""
        current = await self.get_cfgs(gid)
        for key, delta in changes.items():
            cur = current[key]
            new = RuleCfg(
                delta.get("enabled", cur.enabled),
                delta.get("punishment", cur.punishment),
                delta.get("mute", cur.mute),
            )
            await self.db.execute(
                "INSERT INTO automod_rule_cfg (guild_id, key, enabled, punishment, mute_minutes) "
                "VALUES (?,?,?,?,?) ON CONFLICT(guild_id, key) DO UPDATE SET "
                "enabled=excluded.enabled, punishment=excluded.punishment, "
                "mute_minutes=excluded.mute_minutes",
                (gid, key, int(new.enabled), new.punishment, new.mute),
            )
        await self.db.commit()

    async def seed_defaults(self, gid: int):
        await self.db.executemany(
            "INSERT OR IGNORE INTO automod_rule_cfg (guild_id, key, enabled, punishment, mute_minutes) "
            "VALUES (?,?,1,?,?)",
            [(gid, s.key, s.punishment, s.mute) for s in RULES],
        )
        async with self.db.execute(
            "SELECT COUNT(*) FROM automod_blacklist WHERE guild_id=?", (gid,)
        ) as c:
            if (await c.fetchone())[0] == 0:
                await self.db.executemany(
                    "INSERT OR IGNORE INTO automod_blacklist (guild_id, word) VALUES (?,?)",
                    [(gid, w) for w in DEFAULT_WORDS],
                )
        await self.db.commit()

    async def get_ignored(self, gid: int) -> tuple[list[int], list[int]]:
        async with self.db.execute(
            "SELECT type, id FROM automod_ignored WHERE guild_id=?", (gid,)
        ) as c:
            rows = await c.fetchall()
        return ([r[1] for r in rows if r[0] == "channel"],
                [r[1] for r in rows if r[0] == "role"])

    async def add_ignored(self, gid: int, kind: str, target_id: int) -> bool:
        cur = await self.db.execute(
            "INSERT OR IGNORE INTO automod_ignored (guild_id, type, id) VALUES (?,?,?)",
            (gid, kind, target_id),
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def clear_ignored(self, gid: int):
        await self.db.execute("DELETE FROM automod_ignored WHERE guild_id=?", (gid,))
        await self.db.commit()

    async def get_log_channel(self, gid: int) -> Optional[int]:
        async with self.db.execute(
            "SELECT log_channel FROM automod_logging WHERE guild_id=?", (gid,)
        ) as c:
            r = await c.fetchone()
        return r[0] if r else None

    async def set_log_channel(self, gid: int, channel_id: Optional[int]):
        if channel_id is None:
            await self.db.execute("DELETE FROM automod_logging WHERE guild_id=?", (gid,))
        else:
            await self.db.execute(
                "INSERT INTO automod_logging (guild_id, log_channel) VALUES (?,?) "
                "ON CONFLICT(guild_id) DO UPDATE SET log_channel=excluded.log_channel",
                (gid, channel_id),
            )
        await self.db.commit()

    async def get_words(self, gid: int) -> list[str]:
        async with self.db.execute(
            "SELECT word FROM automod_blacklist WHERE guild_id=? ORDER BY rowid", (gid,)
        ) as c:
            return [r[0] for r in await c.fetchall()]

    async def add_words(self, gid: int, words: list[str]) -> int:
        added = 0
        for w in words:
            cur = await self.db.execute(
                "INSERT OR IGNORE INTO automod_blacklist (guild_id, word) VALUES (?,?)", (gid, w)
            )
            added += cur.rowcount
        await self.db.commit()
        return added

    async def remove_word(self, gid: int, word: str) -> bool:
        cur = await self.db.execute(
            "DELETE FROM automod_blacklist WHERE guild_id=? AND word=?", (gid, word)
        )
        await self.db.commit()
        return cur.rowcount > 0

    async def wipe_guild(self, gid: int):
        for tbl in _GUILD_TABLES:
            await self.db.execute(f"DELETE FROM {tbl} WHERE guild_id=?", (gid,))
        await self.db.commit()


# --------------------------------------------------------------------------- #
#  Native rule builders
# --------------------------------------------------------------------------- #

_REQUIRED_LIB = (
    ("AutoModRuleTriggerType", "member_profile"),
    ("AutoModRuleEventType", "member_update"),
    ("AutoModRuleActionType", "block_member_interactions"),
)


def assert_library():
    missing = [f"{c}.{a}" for c, a in _REQUIRED_LIB if not hasattr(getattr(discord, c, None), a)]
    if missing:
        raise RuntimeError(
            "AutoMod needs discord.py >= 2.6 (missing: " + ", ".join(missing) + "). "
            "Run: pip install -U discord.py"
        )


def clean_word(raw: str) -> Optional[str]:
    w = " ".join(raw.strip().lower().split())
    return w if w and len(w) <= MAX_KEYWORD_LEN else None


def build_trigger(spec: RuleSpec, words: list[str]) -> discord.AutoModTrigger:
    T = discord.AutoModRuleTriggerType
    if spec.key == "words":
        return discord.AutoModTrigger(type=T.keyword, keyword_filter=words[:MAX_KEYWORDS])
    if spec.key == "invites":
        return discord.AutoModTrigger(type=T.keyword, regex_patterns=[INVITE_REGEX])
    if spec.key == "scams":
        return discord.AutoModTrigger(type=T.keyword, keyword_filter=SCAM_KEYWORDS)
    if spec.key == "nsfw":
        return discord.AutoModTrigger(type=T.keyword, keyword_filter=NSFW_KEYWORDS)
    if spec.key == "zalgo":
        return discord.AutoModTrigger(type=T.keyword, regex_patterns=ZALGO_REGEX)
    if spec.key == "flood":
        return discord.AutoModTrigger(type=T.keyword, regex_patterns=FLOOD_REGEX)
    if spec.kind == "spam":
        return discord.AutoModTrigger(type=T.spam)
    if spec.kind == "preset":
        return discord.AutoModTrigger(
            type=T.keyword_preset,
            presets=discord.AutoModPresets(profanity=True, sexual_content=True, slurs=True),
        )
    if spec.kind == "mention":
        return discord.AutoModTrigger(
            type=T.mention_spam, mention_limit=MENTION_LIMIT, mention_raid_protection=True,
        )
    if spec.kind == "profile":
        return discord.AutoModTrigger(
            type=T.member_profile,
            keyword_filter=words[:MAX_KEYWORDS],
            regex_patterns=[INVITE_REGEX],
        )
    raise ValueError(f"Unknown rule: {spec.key}")


def merge_keyword_trigger(carrier: RuleSpec, extras: list[RuleSpec],
                          words: list[str]) -> discord.AutoModTrigger:
    """Combine keyword rules into one trigger (used when Discord's per-type cap
    is full because another app owns one of the slots)."""
    a = build_trigger(carrier, words)
    kw = list(a.keyword_filter or [])
    rx = list(a.regex_patterns or [])
    for extra in extras:
        b = build_trigger(extra, words)
        for w in b.keyword_filter or []:
            if w not in kw:
                kw.append(w)
        for r in b.regex_patterns or []:
            if r not in rx:
                rx.append(r)
    kwargs = {"type": discord.AutoModRuleTriggerType.keyword}
    if kw:
        kwargs["keyword_filter"] = kw[:MAX_KEYWORDS]
    if rx:
        kwargs["regex_patterns"] = rx
    return discord.AutoModTrigger(**kwargs)


def build_actions(spec: RuleSpec, cfg: RuleCfg, log_channel_id: Optional[int],
                  can_timeout: bool) -> list[discord.AutoModRuleAction]:
    Action = discord.AutoModRuleAction
    if spec.kind == "profile":
        actions = [Action(type=discord.AutoModRuleActionType.block_member_interactions)]
    else:
        actions = [Action(custom_message=f"Blocked by {BOT_NAME} AutoMod ({spec.title})."[:150])]
    if cfg.punishment == "Mute" and spec.kind in NATIVE_TIMEOUT_KINDS and can_timeout:
        minutes = max(1, min(cfg.mute, MAX_TIMEOUT_MINUTES))
        actions.append(Action(duration=timedelta(minutes=minutes)))
    if log_channel_id:
        actions.append(Action(channel_id=log_channel_id))
    return actions


def event_type_for(spec: RuleSpec) -> discord.AutoModRuleEventType:
    ev = discord.AutoModRuleEventType
    return ev.member_update if spec.kind == "profile" else ev.message_send


# --------------------------------------------------------------------------- #
#  UI helpers
# --------------------------------------------------------------------------- #

def _toggle_emoji(state: bool) -> str:
    return E("ENABLED") if state else E("DISABLED")


def build_container(bot, title: str, body: str, footer: str = None,
                    thumbnail_url: str = None) -> Container:
    thumb_url = thumbnail_url or bot.user.display_avatar.url
    section = Section(
        TextDisplay(f"# {title}\n{body}"),
        accessory=Thumbnail(media=discord.UnfurledMediaItem(url=thumb_url), description="AutoMod"),
    )
    parts = [section, Separator()]
    if footer:
        parts.append(TextDisplay(f"-# {footer}"))
    return Container(*parts, accent_color=ACCENT_COLOR)


def build_simple_container(text: str, footer: str = None) -> Container:
    parts = [TextDisplay(text)]
    if footer:
        parts += [Separator(), TextDisplay(f"-# {footer}")]
    return Container(*parts, accent_color=ACCENT_COLOR)


def notice(text: str, footer: str = None) -> LayoutView:
    v = LayoutView(timeout=None)
    v.add_item(build_simple_container(text, footer))
    return v


def panel_view(bot, title: str, body: str, footer: str = None) -> LayoutView:
    v = LayoutView(timeout=None)
    v.add_item(build_container(bot, title, body, footer))
    return v


def is_authorized(ctx) -> bool:
    return (
        ctx.author.id in OWNER_IDS
        or ctx.author.id == ctx.guild.owner_id
        or ctx.author.guild_permissions.administrator
    )


def _rule_line(spec: RuleSpec, cfg: RuleCfg, live: Optional[dict], active: bool) -> str:
    if not cfg.enabled:
        mark = E("DISABLED")
    elif live is not None and active and not live.get(spec.key):
        mark = "\u26a0\ufe0f"
    else:
        mark = E("ENABLED")
    return f"{E('ARROW')} **{spec.title} :** {mark}"


def build_rules_text(cfgs: dict, live: Optional[dict], active: bool) -> str:
    on = sum(1 for s in RULES
             if cfgs[s.key].enabled and (live is None or live.get(s.key) or not active))
    lines = "\n".join(_rule_line(s, cfgs[s.key], live, active) for s in RULES)
    return f"**Native rules [{on}/10 active]:**\n{lines}"


def _pun_text(cfg: RuleCfg) -> str:
    return f"{cfg.punishment} ({cfg.mute}m)" if cfg.punishment == "Mute" else cfg.punishment


def build_settings_text(cfgs: dict) -> str:
    return "\n\n".join(
        f"{E('ARROW')} **{s.title}** {_toggle_emoji(cfgs[s.key].enabled)}\n"
        f"   \u2514 Punishment: `{_pun_text(cfgs[s.key])}`"
        for s in RULES
    )


def build_details_text() -> str:
    return "\n\n".join(f"{E('ARROW')} **{s.title}**\n{s.summary}" for s in RULES)


async def _deny(interaction: discord.Interaction):
    await interaction.response.send_message(
        view=notice(f"{E('CROSS')} You cannot interact with this panel."), ephemeral=True
    )


def _may_use(interaction: discord.Interaction, author_id: int) -> bool:
    return interaction.user.id == author_id or interaction.user.id in OWNER_IDS


class RuleToggleSelect(Select):
    def __init__(self, main: "AutoModMainView"):
        self.main = main
        super().__init__(
            placeholder="Select which rules stay enabled\u2026",
            min_values=0,
            max_values=len(RULES),
            options=[
                discord.SelectOption(label=s.title, description=s.summary[:90], value=s.key,
                                     default=main.cfgs[s.key].enabled)
                for s in RULES
            ],
            custom_id="automod_rule_select",
        )

    async def callback(self, interaction: discord.Interaction):
        m = self.main
        if not _may_use(interaction, m.author_id):
            return await _deny(interaction)
        await interaction.response.defer()
        selected = set(self.values)
        changes = {
            s.key: {"enabled": s.key in selected}
            for s in RULES if m.cfgs[s.key].enabled != (s.key in selected)
        }
        if changes:
            await m.cog.store.save_cfgs(m.guild.id, changes)
            await m.cog.sync_guild(m.guild, only=set(changes),
                                   reason=f"AutoMod toggled by {interaction.user}")
        await m.reload()
        await interaction.edit_original_response(view=m)


class AutoModMainView(LayoutView):
    def __init__(self, cog: "AutoMod", guild: discord.Guild, cfgs: dict, live: Optional[dict],
                 prefix: str, author_id: int, active: bool):
        super().__init__(timeout=180)
        self.cog, self.guild = cog, guild
        self.cfgs, self.live = cfgs, live
        self.prefix, self.author_id, self.active = prefix, author_id, active
        self._build()

    def _build(self):
        self.clear_items()
        body = (
            f"*Toggle rules below. `{self.prefix}automod settings` edits punishments, "
            f"`{self.prefix}automod rules` explains each rule.*\n\n"
            + build_rules_text(self.cfgs, self.live, self.active)
        )
        if "COMMUNITY" not in (self.guild.features or []):
            body += ("\n\n-# Profile Filter is unavailable here: Discord only allows it in "
                     "Community servers (Server Settings > Enable Community).")
        section = Section(
            TextDisplay(f"# {E('CONFIG')}  AutoMod Configuration\n{body}"),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(url=self.cog.bot.user.display_avatar.url),
                description="AutoMod",
            ),
        )
        settings_btn = Button(label="Settings", style=discord.ButtonStyle.secondary,
                              custom_id="am_view_settings")
        settings_btn.callback = self._open_settings
        rules_btn = Button(label="Show Rules", style=discord.ButtonStyle.secondary,
                           custom_id="am_show_rules")
        rules_btn.callback = self._show_rules
        sync_btn = Button(label="Sync", style=discord.ButtonStyle.primary, custom_id="am_sync")
        sync_btn.callback = self._sync
        done_btn = Button(label="Done", style=discord.ButtonStyle.success, custom_id="am_setup_done")
        done_btn.callback = self._done

        status = "Enabled" if self.active else "Disabled"
        self.add_item(Container(
            section, Separator(),
            ActionRow(RuleToggleSelect(self)),
            ActionRow(settings_btn, rules_btn, sync_btn, done_btn),
            Separator(),
            TextDisplay(f"-# Status: {status} \u2022 {self.prefix}automod enable/disable"),
            accent_color=ACCENT_COLOR,
        ))

    async def reload(self):
        self.cfgs = await self.cog.store.get_cfgs(self.guild.id)
        self.live = await self.cog.live_state(self.guild)
        self._build()

    async def _open_settings(self, interaction: discord.Interaction):
        if not _may_use(interaction, self.author_id):
            return await _deny(interaction)
        cfgs = await self.cog.store.get_cfgs(self.guild.id)
        await interaction.response.send_message(
            view=AutoModSettingsView(self.cog, self.guild, cfgs, self.author_id),
            ephemeral=True,
        )

    async def _show_rules(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            view=panel_view(self.cog.bot, f"{E('INFO')}  AutoMod Rules", build_details_text(),
                            "10 native Discord AutoMod rules"),
            ephemeral=True,
        )

    async def _sync(self, interaction: discord.Interaction):
        if not _may_use(interaction, self.author_id):
            return await _deny(interaction)
        await interaction.response.defer()
        await self.cog.sync_guild(self.guild, reason=f"AutoMod sync by {interaction.user}")
        await self.reload()
        await interaction.edit_original_response(view=self)

    async def _done(self, interaction: discord.Interaction):
        if not _may_use(interaction, self.author_id):
            return await _deny(interaction)
        self.stop()
        await interaction.response.edit_message(view=notice(
            f"{E('CHECK')} **AutoMod setup complete!** Discord now enforces your rules.",
            f"Use {self.prefix}automod manage to reconfigure anytime",
        ))


class RuleConfigSelect(Select):
    def __init__(self, cog, guild, cfgs: dict, author_id: int):
        self.cog, self.guild, self.author_id = cog, guild, author_id
        super().__init__(
            placeholder="Select a rule to configure\u2026",
            options=[
                discord.SelectOption(label=s.title, value=s.key,
                                     description=f"Punishment: {_pun_text(cfgs[s.key])}"[:100])
                for s in RULES
            ],
            custom_id="automod_config_select",
        )

    async def callback(self, interaction: discord.Interaction):
        if not _may_use(interaction, self.author_id):
            return await _deny(interaction)
        spec = SPECS[self.values[0]]
        cfg = (await self.cog.store.get_cfgs(self.guild.id))[spec.key]
        await interaction.response.send_modal(RuleConfigModal(self.cog, self.guild, spec, cfg))


class RuleConfigModal(discord.ui.Modal):
    def __init__(self, cog, guild, spec: RuleSpec, cfg: RuleCfg):
        super().__init__(title=f"Configure: {spec.title}"[:45])
        self.cog, self.guild, self.spec = cog, guild, spec
        self.pun_input = discord.ui.TextInput(
            label="Punishment (Delete / Mute / Kick / Ban)",
            default=cfg.punishment, required=True, max_length=15,
        )
        self.mute_input = discord.ui.TextInput(
            label="Mute length in minutes (used by Mute)",
            default=str(cfg.mute), required=True, max_length=5,
        )
        self.add_item(self.pun_input)
        self.add_item(self.mute_input)

    async def on_submit(self, interaction: discord.Interaction):
        pun = _PUNISH_ALIASES.get(self.pun_input.value.strip().lower())
        if not pun:
            return await interaction.response.send_message(
                view=notice(f"{E('CROSS')} Invalid punishment. Use `Delete`, `Mute`, `Kick` or `Ban`."),
                ephemeral=True)
        raw = self.mute_input.value.strip()
        if not raw.isdigit() or not 1 <= int(raw) <= MAX_TIMEOUT_MINUTES:
            return await interaction.response.send_message(
                view=notice(f"{E('CROSS')} Mute length must be 1-{MAX_TIMEOUT_MINUTES} minutes."),
                ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await self.cog.store.save_cfgs(
            self.guild.id, {self.spec.key: {"punishment": pun, "mute": int(raw)}})
        res = await self.cog.sync_guild(self.guild, only={self.spec.key},
                                        reason=f"AutoMod rule edited by {interaction.user}")
        problem = res.get(self.spec.key, "")
        tail = "" if problem in ("created", "updated", "merged", "skipped", "") else f"\n{E('WARN')} {problem}"
        await interaction.followup.send(
            view=notice(f"{E('CHECK')} **{self.spec.title}** updated!\n> Punishment: `{pun}`"
                        + (f"\n> Mute: `{raw}m`" if pun == "Mute" else "") + tail),
            ephemeral=True)


class AutoModSettingsView(LayoutView):
    def __init__(self, cog, guild, cfgs: dict, author_id: int):
        super().__init__(timeout=180)
        body = (
            "*Pick a rule to change its punishment. Blocking is always done by Discord; "
            "Kick, Ban and extra Mutes are applied by the bot.*\n\n" + build_settings_text(cfgs)
        )
        section = Section(
            TextDisplay(f"# {E('BAT')}  AutoMod Settings\n{body}"),
            accessory=Thumbnail(
                media=discord.UnfurledMediaItem(url=cog.bot.user.display_avatar.url),
                description="AutoMod Settings"),
        )
        self.add_item(Container(
            section, Separator(),
            ActionRow(RuleConfigSelect(cog, guild, cfgs, author_id)),
            Separator(),
            TextDisplay("-# Select a rule above to edit its punishment"),
            accent_color=ACCENT_COLOR,
        ))


class ConfirmLayoutView(LayoutView):
    def __init__(self, bot, ctx, title: str, body: str):
        super().__init__(timeout=60)
        self.ctx, self.value = ctx, None
        section = Section(
            TextDisplay(f"# {title}\n{body}"),
            accessory=Thumbnail(media=discord.UnfurledMediaItem(url=bot.user.display_avatar.url),
                                description="Confirmation"),
        )
        yes = Button(label="Confirm", style=discord.ButtonStyle.success, custom_id="am_confirm_yes")
        no = Button(label="Cancel", style=discord.ButtonStyle.danger, custom_id="am_confirm_no")
        yes.callback, no.callback = self._confirm, self._cancel
        self.add_item(Container(
            section, Separator(), ActionRow(yes, no), Separator(),
            TextDisplay("-# This action requires confirmation"),
            accent_color=ACCENT_COLOR,
        ))

    async def _confirm(self, interaction):
        self.value = True
        self.stop()
        await interaction.response.defer()

    async def _cancel(self, interaction):
        self.value = False
        self.stop()
        await interaction.response.defer()

    async def interaction_check(self, interaction):
        if interaction.user != self.ctx.author and interaction.user.id not in OWNER_IDS:
            await _deny(interaction)
            return False
        return True


# --------------------------------------------------------------------------- #
#  Cog
# --------------------------------------------------------------------------- #

class AutoMod(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = Store()
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._rule_keys: dict[int, dict[int, Optional[str]]] = {}
        self._type_counts: dict[int, dict[str, int]] = {}
        self._covered: dict[int, dict[str, str]] = {}
        self._migrate_task: Optional[asyncio.Task] = None

    async def cog_load(self):
        assert_library()
        await self.store.open()
        self._migrate_task = asyncio.create_task(self._migrate_legacy_guilds())

    async def cog_unload(self):
        if self._migrate_task:
            self._migrate_task.cancel()
        await self.store.close()

    async def _migrate_legacy_guilds(self):
        """On start: (1) enable AutoMod by default in servers that never chose,
        (2) create native rules for enabled servers that own none, and
        (3) refresh rule names after a bot rename. A rule an admin deleted on
        purpose is not restored while the others still exist."""
        try:
            await self.bot.wait_until_ready()
            for guild in list(self.bot.guilds):
                try:
                    if await self.provision_guild(guild):
                        await asyncio.sleep(2)
                        continue
                    if not await self.store.is_enabled(guild.id):
                        continue
                    mine = await self._managed_rules(guild)
                    stale = any(r.name != SPECS[k].name for k, r in mine.items())
                    if not mine or stale:
                        await self.sync_guild(guild, reason=f"{BOT_NAME} AutoMod migration")
                        await asyncio.sleep(2)
                except discord.HTTPException:
                    continue
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("AutoMod startup provisioning failed")

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await asyncio.sleep(3)  # let the bot's role/permissions settle
        try:
            await self.provision_guild(guild)
        except Exception:
            log.exception("AutoMod default setup failed for %s", guild.id)

    # ---------------- native rule engine ----------------

    async def _managed_rules(self, guild: discord.Guild) -> dict[str, discord.AutoModRule]:
        """Fetch the guild's rules, refresh the rule-id cache, return the ones we own,
        keyed by rule key. Matching uses the rule title (the part after ' | '), so rules
        created under an old bot name are still recognised instead of duplicated."""
        rules = await guild.fetch_automod_rules()
        by_title = {s.title.casefold(): s.key for s in RULES}
        keys = self._rule_keys.setdefault(guild.id, {})
        mine: dict[str, discord.AutoModRule] = {}
        unclaimed: list[discord.AutoModRule] = []
        deleted: set[int] = set()
        for r in rules:
            ours = r.creator_id == self.bot.user.id
            tail = r.name.split(" | ", 1)[-1].casefold()
            key = by_title.get(tail)
            if key is not None and not (ours or " | " in r.name):
                # Don't hijack another app's plainly-titled rule.
                key = None
            if key is None and ours:
                # Older builds may have titled rules differently; accept any rule
                # that contains one of our titles so it is reused instead of recreated.
                key = next((s.key for s in RULES if s.title.casefold() in r.name.casefold()), None)
            keys[r.id] = key
            if key is None:
                if ours:
                    unclaimed.append(r)
                continue
            if key in mine:  # duplicate - would eat Discord's per-type rule limit
                try:
                    await r.delete(reason="Duplicate AutoMod rule")
                    deleted.add(r.id)
                except discord.HTTPException:
                    pass
                continue
            mine[key] = r
        # Adopt leftover rules created by this app under an old/unknown title into
        # any unused slot of the same trigger type. This stops the per-type limit
        # errors when a previous deployment already created the full rule set.
        used = set(mine)
        for r in unclaimed:
            kind = _TRIGGER_KIND.get(r.trigger.type)
            spec = next((s for s in RULES if s.kind == kind and s.key not in used), None)
            if spec is None:
                try:
                    await r.delete(reason="Duplicate AutoMod rule")
                    deleted.add(r.id)
                except discord.HTTPException:
                    pass
                continue
            mine[spec.key] = r
            used.add(spec.key)
            keys[r.id] = spec.key
        # Count every remaining rule by trigger type (including rules owned by other
        # apps) so we never try to create past Discord's per-type cap.
        counts: dict[str, int] = defaultdict(int)
        for r in rules:
            if r.id in deleted:
                continue
            kind = _TRIGGER_KIND.get(r.trigger.type)
            if kind:
                counts[kind] += 1
        self._type_counts[guild.id] = counts
        return mine

    async def live_state(self, guild: discord.Guild) -> Optional[dict[str, bool]]:
        """key -> whether the native rule currently exists (None if it can't be read)."""
        try:
            mine = await self._managed_rules(guild)
        except discord.HTTPException:
            return None
        state = {s.key: s.key in mine for s in RULES}
        for covered in self._covered.get(guild.id, {}):
            state[covered] = True
        return state

    @staticmethod
    def _explain(exc: discord.HTTPException) -> str:
        code = getattr(exc, "code", 0)
        text = exc.text or str(exc)
        if "AUTO_MODERATION_MAX_RULES_OF_TYPE_EXCEEDED" in text or code == 30032:
            return ("Discord's per-type AutoMod rule limit is reached - delete an "
                    "unused AutoMod rule (Server Settings > AutoMod), then run automod sync")
        if code == 50035:
            return f"Discord rejected the rule settings: {text[:90]}"
        return text[:120]

    async def provision_guild(self, guild: discord.Guild) -> bool:
        """Enable AutoMod by default for a server that has never made a choice.
        Servers that ran `automod disable` keep a row (enabled=0) and are left alone."""
        if not self.store.db or await self.store.has_row(guild.id):
            return False
        me = guild.me
        if me is None or not me.guild_permissions.manage_guild:
            return False  # retried on next start / when permissions are fixed via `automod enable`
        await self.store.seed_defaults(guild.id)
        await self.store.set_enabled(guild.id, True)
        results = await self.sync_guild(guild, reason=f"{BOT_NAME} AutoMod enabled by default")
        bad = self._failures(results)
        if bad:
            reasons = sorted({str(results[k]) for k in results
                              if results[k] not in ("created", "updated", "merged", "skipped")})
            log.warning(
                "AutoMod default setup incomplete in %s (%d/%d rules): %s",
                guild.id, len(bad), len(results), " | ".join(reasons)[:300],
            )
        return True

    async def sync_guild(self, guild: discord.Guild, *, only: Optional[set[str]] = None,
                         reason: Optional[str] = None) -> dict[str, str]:
        """Create / update the native rules so they match the saved config.
        Returns {key: 'created' | 'updated' | 'skipped' | <error text>}."""
        async with self._locks[guild.id]:
            master = await self.store.is_enabled(guild.id)
            cfgs = await self.store.get_cfgs(guild.id)
            words = await self.store.get_words(guild.id) or list(DEFAULT_WORDS)
            ch_ids, role_ids = await self.store.get_ignored(guild.id)
            log_id = await self.store.get_log_channel(guild.id)
            if log_id and guild.get_channel(log_id) is None:
                log_id = None

            exempt_roles = [discord.Object(id=r) for r in role_ids
                            if guild.get_role(r)][:MAX_EXEMPT_ROLES]
            exempt_channels = [discord.Object(id=c) for c in ch_ids
                               if guild.get_channel(c)][:MAX_EXEMPT_CHANNELS]
            can_timeout = guild.me.guild_permissions.moderate_members
            # Discord only allows the member-profile trigger in Community servers.
            # Without that feature it answers 403 even for an Administrator bot.
            community = "COMMUNITY" in (guild.features or [])
            reason = reason or f"{BOT_NAME} AutoMod sync"

            try:
                existing = await self._managed_rules(guild)
            except discord.HTTPException:
                return {s.key: "Missing permission: Manage Server"
                        for s in RULES if not only or s.key in only}

            results: dict[str, str] = {}
            keys = self._rule_keys.setdefault(guild.id, {})
            counts = self._type_counts.get(guild.id, {})
            prev_covered = dict(self._covered.get(guild.id, {}))
            cover_plan: dict[str, str] = {}
            for spec in RULES:
                if only and spec.key not in only:
                    continue
                if spec.kind == "profile" and not community:
                    results[spec.key] = "skipped"  # needs a Community server
                    continue
                rule = existing.get(spec.key)
                if rule is None and not master:
                    results[spec.key] = "skipped"
                    continue
                cfg = cfgs[spec.key]
                if rule is None and counts.get(spec.kind, 0) >= RULE_CAPS.get(spec.kind, 99):
                    # Discord's per-type cap is already full (often a rule owned by
                    # another app). For keyword rules we can still keep the protection
                    # by folding this rule's patterns into another keyword rule we own.
                    carrier = next(
                        (s.key for s in RULES
                         if s.kind == spec.kind and s.key != spec.key and s.key in existing
                         and s.punishment == spec.punishment), None,
                    ) or next(
                        (s.key for s in RULES
                         if s.kind == spec.kind and s.key != spec.key and s.key in existing), None,
                    )
                    if carrier and spec.kind == "keyword" and cfg.enabled and master:
                        cover_plan[spec.key] = carrier
                        results[spec.key] = "merged"
                    else:
                        results[spec.key] = "skipped"
                    continue
                kwargs = dict(
                    name=spec.name,
                    event_type=event_type_for(spec),
                    trigger=build_trigger(spec, words),
                    actions=build_actions(spec, cfg, log_id, can_timeout),
                    enabled=master and cfg.enabled,
                    exempt_roles=exempt_roles,
                    exempt_channels=exempt_channels,
                    reason=reason,
                )
                try:
                    if rule is not None:
                        await rule.edit(**kwargs)
                        results[spec.key] = "updated"
                    else:
                        rule = await guild.create_automod_rule(**kwargs)
                        results[spec.key] = "created"
                        counts[spec.kind] = counts.get(spec.kind, 0) + 1
                    keys[rule.id] = spec.key
                except discord.Forbidden:
                    perms = guild.me.guild_permissions
                    if not perms.manage_guild:
                        results[spec.key] = "Missing permission: Manage Server"
                    elif spec.kind == "profile" and not perms.moderate_members:
                        results[spec.key] = "Missing permission: Moderate Members (profile filter)"
                    elif spec.kind == "profile":
                        results[spec.key] = ("Discord refused the profile rule "
                                             "(it needs a Community server)")
                    elif not perms.moderate_members:
                        results[spec.key] = "Missing permission: Moderate Members"
                    else:
                        results[spec.key] = "Missing permission (Manage Server / Moderate Members)"
                except discord.HTTPException as exc:
                    results[spec.key] = self._explain(exc)

            # Apply (or remove) the merged keyword patterns. Rebuild every carrier
            # that was covered before or is covered now, so disabling a rule or a
            # slot becoming free cleans the old combined trigger up.
            covered = {m: c for m, c in cover_plan.items() if c in existing}
            self._covered[guild.id] = covered
            for carrier in set(prev_covered.values()) | set(covered.values()):
                rule = existing.get(carrier)
                if rule is None:
                    continue
                extras = [SPECS[m] for m, c in covered.items() if c == carrier]
                trigger = (merge_keyword_trigger(SPECS[carrier], extras, words)
                           if extras else build_trigger(SPECS[carrier], words))
                try:
                    await rule.edit(trigger=trigger,
                                    reason=f"{BOT_NAME} AutoMod keyword merge")
                except discord.HTTPException:
                    log.debug("Could not update merged trigger for %s", carrier, exc_info=True)
            return results

    async def delete_rules(self, guild: discord.Guild, reason: str):
        async with self._locks[guild.id]:
            try:
                mine = await self._managed_rules(guild)
            except discord.HTTPException:
                return
            for rule in mine.values():
                try:
                    await rule.delete(reason=reason)
                except discord.HTTPException:
                    pass
            self._rule_keys.pop(guild.id, None)
            self._type_counts.pop(guild.id, None)
            self._covered.pop(guild.id, None)

    @staticmethod
    def _failures(results: dict[str, str]) -> list[str]:
        return [f"{E('CROSS')} **{SPECS[k].title}:** {v}"
                for k, v in results.items() if v not in ("created", "updated", "merged", "skipped")]

    # ---------------- shared command helpers ----------------

    async def _denied(self, ctx):
        await ctx.send(view=notice(
            f"# {E('LOCK')} Access Restricted\n"
            f"> You need **Administrator** permission or be the **Server Owner**.",
            ctx.guild.name))

    async def _not_enabled(self, ctx):
        await ctx.send(view=panel_view(
            self.bot, f"{E('CROSS')}  AutoMod Not Enabled",
            f"AutoMod is not enabled on **{ctx.guild.name}**.\n\n"
            f"> Status: {E('DISABLED')} Disabled\n> Enable with `{ctx.prefix}automod enable`",
            ctx.guild.name))

    async def _gate(self, ctx, *, need_enabled: bool = True) -> bool:
        if not is_authorized(ctx):
            await self._denied(ctx)
            return False
        if need_enabled and not await self.store.is_enabled(ctx.guild.id):
            await self._not_enabled(ctx)
            return False
        return True

    async def _main_view(self, ctx) -> AutoModMainView:
        cfgs = await self.store.get_cfgs(ctx.guild.id)
        live = await self.live_state(ctx.guild)
        # If Discord's keyword slots are all taken (often by another app), fold the
        # blocked rule into one we own once, so the panel stops showing a false warning.
        if live is not None:
            counts = self._type_counts.get(ctx.guild.id, {})
            blocked = [s for s in RULES
                       if s.kind == "keyword" and not live.get(s.key)
                       and counts.get("keyword", 0) >= RULE_CAPS["keyword"]]
            if blocked:
                await self.sync_guild(ctx.guild, only={s.key for s in blocked},
                                       reason=f"{BOT_NAME} AutoMod keyword merge")
                live = await self.live_state(ctx.guild)
        return AutoModMainView(self, ctx.guild, cfgs, live, ctx.prefix, ctx.author.id,
                               await self.store.is_enabled(ctx.guild.id))

    async def _confirm(self, ctx, title: str, body: str) -> Optional[discord.Message]:
        view = ConfirmLayoutView(self.bot, ctx, title, body)
        msg = await ctx.send(view=view)
        await view.wait()
        if not view.value:
            await msg.edit(view=notice(f"{E('CROSS')} Cancelled."))
            return None
        return msg

    # ---------------- commands ----------------

    @commands.group(name="automod", aliases=["am", "amod"], invoke_without_command=True)
    @commands.guild_only()
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def automod(self, ctx):
        if not await self._gate(ctx):
            return
        await ctx.send(view=await self._main_view(ctx))

    @automod.command(name="help", aliases=["commands", "cmds"])
    @commands.guild_only()
    @commands.cooldown(1, 3, commands.BucketType.user)
    async def automod_help(self, ctx):
        try:
            from utils.category_help import send_category_help
            if await send_category_help(ctx, "automod", self.bot):
                return
        except ImportError:
            pass
        await ctx.send(view=notice(f"{E('CROSS')} AutoMod help is not available."))

    @automod.command(name="enable")
    @commands.guild_only()
    @commands.cooldown(1, 8, commands.BucketType.guild)
    async def automod_enable(self, ctx):
        if not await self._gate(ctx, need_enabled=False):
            return
        if not ctx.guild.me.guild_permissions.manage_guild:
            return await ctx.send(view=notice(
                f"{E('CROSS')} I need the **Manage Server** permission to create AutoMod rules."))
        if await self.store.is_enabled(ctx.guild.id):
            msg = await ctx.send(view=notice(f"{E('GEARS')} AutoMod is already on - repairing rules\u2026"))
            results = await self.sync_guild(ctx.guild, reason=f"AutoMod repaired by {ctx.author}")
            await msg.edit(view=await self._main_view(ctx))
            problems = self._failures(results)
            if problems:
                await ctx.send(view=notice(
                    f"{E('WARN')} **Some rules could not be created:**\n" + "\n".join(problems),
                    f"Fix the issue, then run {ctx.prefix}automod sync"))
            return

        msg = await ctx.send(view=notice(f"{E('GEARS')} Creating the 10 AutoMod rules\u2026"))
        await self.store.seed_defaults(ctx.guild.id)
        await self.store.set_enabled(ctx.guild.id, True)
        results = await self.sync_guild(ctx.guild, reason=f"AutoMod enabled by {ctx.author}")

        await msg.edit(view=await self._main_view(ctx))
        problems = self._failures(results)
        if problems:
            await ctx.send(view=notice(
                f"{E('WARN')} **Some rules could not be created:**\n" + "\n".join(problems),
                f"Fix the issue, then run {ctx.prefix}automod sync"))

    @automod.command(name="disable")
    @commands.guild_only()
    @commands.cooldown(1, 8, commands.BucketType.guild)
    async def automod_disable(self, ctx):
        if not await self._gate(ctx):
            return
        msg = await self._confirm(
            ctx, f"{E('WARN')}  Disable AutoMod?",
            f"All 10 native rules in **{ctx.guild.name}** will be switched off.\n"
            f"Your settings, whitelist and word list are kept.")
        if not msg:
            return
        await self.store.set_enabled(ctx.guild.id, False)
        await self.sync_guild(ctx.guild, reason=f"AutoMod disabled by {ctx.author}")
        await msg.edit(view=notice(
            f"{E('CHECK')} **AutoMod disabled** for **{ctx.guild.name}**.\n"
            f"> Status: {E('DISABLED')}\n> Re-enable with `{ctx.prefix}automod enable`"))

    @automod.command(name="manage", aliases=["filters", "toggle"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def automod_manage(self, ctx):
        if await self._gate(ctx):
            await ctx.send(view=await self._main_view(ctx))

    @automod.command(name="settings", aliases=["config", "panel"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def automod_settings(self, ctx):
        if await self._gate(ctx):
            cfgs = await self.store.get_cfgs(ctx.guild.id)
            await ctx.send(view=AutoModSettingsView(self, ctx.guild, cfgs, ctx.author.id))

    @automod.command(name="rules")
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def automod_rules(self, ctx):
        await ctx.send(view=panel_view(
            self.bot, f"{E('INFO')}  AutoMod Rules", build_details_text(),
            "10 native Discord AutoMod rules"))

    @automod.command(name="sync", aliases=["repair", "fix"])
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.guild)
    async def automod_sync(self, ctx):
        if not await self._gate(ctx):
            return
        msg = await ctx.send(view=notice(f"{E('GEARS')} Syncing AutoMod rules\u2026"))
        results = await self.sync_guild(ctx.guild, reason=f"AutoMod sync by {ctx.author}")
        created = sum(v == "created" for v in results.values())
        problems = self._failures(results)
        if problems:
            text = f"{E('WARN')} **Sync finished with problems:**\n" + "\n".join(problems)
        else:
            text = (f"{E('CHECK')} **AutoMod synced.** {created} missing rule(s) re-created, "
                    f"all others refreshed.")
        await msg.edit(view=notice(text))

    @automod.command(name="reset")
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def automod_reset(self, ctx):
        if not await self._gate(ctx, need_enabled=False):
            return
        msg = await self._confirm(
            ctx, f"{E('WARN')}  Reset AutoMod?",
            "This **deletes all 10 native rules** and erases settings, whitelist, "
            "word list and log channel.")
        if not msg:
            return
        await self.delete_rules(ctx.guild, f"AutoMod reset by {ctx.author}")
        await self.store.wipe_guild(ctx.guild.id)
        await msg.edit(view=notice(f"{E('CHECK')} AutoMod reset for **{ctx.guild.name}**."))

    @automod.command(name="logging", aliases=["log", "logs"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def automod_logging(self, ctx, channel: discord.TextChannel = None):
        if not await self._gate(ctx):
            return
        if channel is not None:
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.view_channel and perms.send_messages and perms.embed_links):
                return await ctx.send(view=notice(
                    f"{E('CROSS')} I need **View Channel, Send Messages** and **Embed Links** "
                    f"in {channel.mention}."))
        await self.store.set_log_channel(ctx.guild.id, channel.id if channel else None)
        await self.sync_guild(ctx.guild, reason=f"AutoMod log channel set by {ctx.author}")
        await ctx.send(view=notice(
            f"{E('CHECK')} AutoMod alerts will be sent to {channel.mention}." if channel
            else f"{E('CHECK')} AutoMod log channel **reset**."))

    # ---- whitelist (native exempt roles / channels) ----

    @automod.group(name="whitelist", aliases=["wl", "ignore"], invoke_without_command=True)
    @commands.guild_only()
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def whitelist(self, ctx):
        if not await self._gate(ctx, need_enabled=False):
            return
        p = ctx.prefix
        await ctx.send(view=panel_view(
            self.bot, f"{E('SHIELD')}  AutoMod Whitelist",
            "Whitelisted channels & roles are exempt from all 10 rules.\n"
            "Admins and members with Manage Server are always exempt (Discord default).\n\n"
            f"**Add Channel:** `{p}automod wl channel #ch`\n"
            f"**Add Role:** `{p}automod wl role @role`\n"
            f"**View:** `{p}automod wl show`\n**Reset:** `{p}automod wl reset`",
            "Whitelist management"))

    async def _wl_add(self, ctx, kind: str, target, limit: int):
        if not await self._gate(ctx):
            return
        ch, rl = await self.store.get_ignored(ctx.guild.id)
        current = ch if kind == "channel" else rl
        if target.id in current:
            return await ctx.send(view=notice(f"{E('DISABLED')} {target.mention} is already whitelisted."))
        if len(current) >= limit:
            return await ctx.send(view=notice(
                f"{E('CROSS')} Discord allows at most {limit} exempt {kind}s per rule."))
        await self.store.add_ignored(ctx.guild.id, kind, target.id)
        await self.sync_guild(ctx.guild, reason=f"AutoMod whitelist updated by {ctx.author}")
        await ctx.send(view=notice(f"{E('CHECK')} {target.mention} added to the whitelist."))

    @whitelist.command(name="channel")
    @commands.guild_only()
    async def wl_channel(self, ctx, channel: discord.abc.GuildChannel):
        await self._wl_add(ctx, "channel", channel, MAX_EXEMPT_CHANNELS)

    @whitelist.command(name="role")
    @commands.guild_only()
    async def wl_role(self, ctx, role: discord.Role):
        await self._wl_add(ctx, "role", role, MAX_EXEMPT_ROLES)

    @whitelist.command(name="show", aliases=["list", "view"])
    @commands.guild_only()
    async def wl_show(self, ctx):
        if not await self._gate(ctx):
            return
        ch, rl = await self.store.get_ignored(ctx.guild.id)
        ch_text = "\n".join(f"{E('ARROW')} <#{c}>" for c in ch) or "*None*"
        rl_text = "\n".join(f"{E('ARROW')} <@&{r}>" for r in rl) or "*None*"
        await ctx.send(view=panel_view(
            self.bot, f"{E('SHIELD')}  AutoMod Whitelist \u2014 {ctx.guild.name}",
            f"**Channels:**\n{ch_text}\n\n**Roles:**\n{rl_text}",
            f"{len(ch)} channels \u2022 {len(rl)} roles"))

    @whitelist.command(name="reset", aliases=["clear"])
    @commands.guild_only()
    async def wl_reset(self, ctx):
        if not await self._gate(ctx):
            return
        msg = await self._confirm(ctx, f"{E('WARN')}  Clear Whitelist?",
                                  "Remove all whitelisted channels and roles?")
        if not msg:
            return
        await self.store.clear_ignored(ctx.guild.id)
        await self.sync_guild(ctx.guild, reason=f"AutoMod whitelist cleared by {ctx.author}")
        await msg.edit(view=notice(f"{E('CHECK')} Whitelist cleared."))

    # ---- blocked words (feeds the Blocked Words + Profile Filter rules) ----

    @automod.group(name="blacklist", aliases=["bl", "words"], invoke_without_command=True)
    @commands.guild_only()
    @commands.cooldown(1, 4, commands.BucketType.user)
    async def blacklist(self, ctx):
        if not await self._gate(ctx, need_enabled=False):
            return
        p = ctx.prefix
        await ctx.send(view=panel_view(
            self.bot, f"{E('SHIELD')}  AutoMod Blocked Words",
            "Words here feed the **Blocked Words** and **Profile Filter** rules.\n"
            "Separate several with commas. Use `*` for wildcards (`*spam*`, `bad*`).\n\n"
            f"**Add:** `{p}automod bl add <word, word>`\n"
            f"**Remove:** `{p}automod bl remove <word>`\n**List:** `{p}automod bl list`",
            "Blocked word management"))

    @blacklist.command(name="add")
    @commands.guild_only()
    async def bl_add(self, ctx, *, words: str):
        if not await self._gate(ctx):
            return
        parsed = [w for w in (clean_word(x) for x in words.split(",")) if w]
        if not parsed:
            return await ctx.send(view=notice(
                f"{E('CROSS')} Give at least one word (max {MAX_KEYWORD_LEN} characters each)."))
        if len(await self.store.get_words(ctx.guild.id)) + len(parsed) > MAX_KEYWORDS:
            return await ctx.send(view=notice(
                f"{E('CROSS')} Discord allows at most {MAX_KEYWORDS} blocked words."))
        added = await self.store.add_words(ctx.guild.id, parsed)
        res = await self.sync_guild(ctx.guild, only={"words", "profile"},
                                    reason=f"AutoMod words updated by {ctx.author}")
        problems = self._failures(res)
        await ctx.send(view=notice(
            f"{E('CHECK')} Added **{added}** word(s) to the blocked list."
            + ("\n" + "\n".join(problems) if problems else "")))

    @blacklist.command(name="remove", aliases=["del", "rm"])
    @commands.guild_only()
    async def bl_remove(self, ctx, *, word: str):
        if not await self._gate(ctx):
            return
        w = clean_word(word)
        words = await self.store.get_words(ctx.guild.id)
        if not w or w not in words:
            return await ctx.send(view=notice(f"{E('CROSS')} `{word}` is not on the list."))
        if len(words) <= 1:
            return await ctx.send(view=notice(
                f"{E('CROSS')} Discord needs at least one blocked word. "
                f"Add another before removing this one."))
        await self.store.remove_word(ctx.guild.id, w)
        await self.sync_guild(ctx.guild, only={"words", "profile"},
                              reason=f"AutoMod words updated by {ctx.author}")
        await ctx.send(view=notice(f"{E('CHECK')} Removed `{w}` from the blocked list."))

    @blacklist.command(name="list", aliases=["show", "view"])
    @commands.guild_only()
    async def bl_list(self, ctx):
        if not await self._gate(ctx):
            return
        words = await self.store.get_words(ctx.guild.id)
        body = ", ".join(f"`{w}`" for w in words) if words else "*No blocked words.*"
        if len(body) > 3500:
            body = body[:3500].rsplit(",", 1)[0] + " \u2026"
        await ctx.send(view=panel_view(
            self.bot, f"{E('SHIELD')}  Blocked Words \u2014 {ctx.guild.name}", body,
            f"{len(words)} word(s)"))

    # ---------------- bot-side punishments ----------------

    async def _key_for(self, guild: discord.Guild, rule_id: int) -> Optional[str]:
        keys = self._rule_keys.get(guild.id)
        if keys is not None and rule_id in keys:
            return keys[rule_id]
        try:
            await self._managed_rules(guild)
        except discord.HTTPException:
            return None
        keys = self._rule_keys.setdefault(guild.id, {})
        keys.setdefault(rule_id, None)
        return keys[rule_id]

    @commands.Cog.listener()
    async def on_automod_action(self, execution: discord.AutoModAction):
        """Discord already blocked the content. Here we only add Kick / Ban, and
        Mute for rule types that can't time out natively (spam, preset, profile)."""
        if execution.action.type not in (
            discord.AutoModRuleActionType.block_message,
            discord.AutoModRuleActionType.block_member_interactions,
        ):
            return
        guild = execution.guild
        if guild is None or not self.store.db:
            return
        key = await self._key_for(guild, execution.rule_id)
        if key is None:
            return
        spec = SPECS[key]
        cfg = (await self.store.get_cfgs(guild.id))[key]
        if cfg.punishment == "Delete":
            return
        if cfg.punishment == "Mute" and spec.kind in NATIVE_TIMEOUT_KINDS:
            return  # already applied natively by Discord

        member = guild.get_member(execution.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(execution.user_id)
            except discord.HTTPException:
                return
        if (member.id == guild.owner_id or member.id in OWNER_IDS
                or member.guild_permissions.administrator
                or member.top_role >= guild.me.top_role):
            return

        reason = f"{BOT_NAME} AutoMod: {spec.title}"
        try:
            if cfg.punishment == "Mute":
                minutes = max(1, min(cfg.mute, MAX_TIMEOUT_MINUTES))
                await member.timeout(timedelta(minutes=minutes), reason=reason)
                taken = f"Muted for {minutes}m"
            elif cfg.punishment == "Kick":
                await member.kick(reason=reason)
                taken = "Kicked"
            else:
                await guild.ban(member, reason=reason, delete_message_seconds=0)
                taken = "Banned"
        except discord.HTTPException:
            return
        await self._send_log(guild, member, spec, taken, execution)

    async def _send_log(self, guild, member, spec: RuleSpec, taken: str, execution):
        log_id = await self.store.get_log_channel(guild.id)
        channel = guild.get_channel(log_id) if log_id else None
        if channel is None:
            return
        keyword = getattr(execution, "matched_keyword", None)
        matched = f"\n**Matched:** `{keyword}`" if keyword else ""
        body = (
            f"**User:** {member.mention} (`{member.id}`)\n"
            f"**Rule:** {spec.title}\n**Action:** {taken}{matched}\n"
            f"**Time:** <t:{int(datetime.now(timezone.utc).timestamp())}:F>"
        )
        section = Section(
            TextDisplay(f"# {E('SHIELD')}  AutoMod \u2014 {spec.title}\n{body}"),
            accessory=Thumbnail(media=discord.UnfurledMediaItem(url=member.display_avatar.url),
                                description="Offender"),
        )
        v = LayoutView(timeout=None)
        v.add_item(Container(section, Separator(),
                             TextDisplay(f"-# User ID: {member.id} \u2022 AutoMod Log"),
                             accent_color=ACCENT_COLOR))
        try:
            await channel.send(view=v)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        self._rule_keys.pop(guild.id, None)
        self._type_counts.pop(guild.id, None)
        self._covered.pop(guild.id, None)
        self._locks.pop(guild.id, None)
        if self.store.db:
            await self.store.wipe_guild(guild.id)


async def setup(bot: commands.Bot):
    await bot.add_cog(AutoMod(bot))
