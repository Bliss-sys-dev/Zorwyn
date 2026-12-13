import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _ids(raw: str) -> frozenset[int]:
    return frozenset(int(x) for x in raw.replace(";", ",").split(",") if x.strip().isdigit())


def _int(raw: str) -> int:
    return int(raw) if raw.strip().isdigit() else 0


BOT_NAME = os.getenv("BOT_NAME", "Zorwyn").strip() or "Zorwyn"
# Discord only shows the purple "Streaming" status when the URL is a Twitch/YouTube link.
STREAM_URL = os.getenv("STREAM_URL", "https://www.twitch.tv/").strip() or "https://www.twitch.tv/"
DEFAULT_PREFIX = os.getenv("BOT_PREFIX", "&")

# One developer only. Change it with DEVELOPER_ID in .env. OWNER_IDS is ignored on purpose.
DEVELOPER_ID = _int(os.getenv("DEVELOPER_ID", ""))

# Additional developers can be added / removed from Discord (`dev adddev` / `dev removedev`).
# OWNER_IDS is ONE shared mutable set: every module that imports it sees changes immediately.
# DEVELOPER_ID (the primary developer) can never be removed. Extras are saved in db/developers.json.
_DEV_FILE = Path("db") / "developers.json"
OWNER_IDS: set[int] = {DEVELOPER_ID} if DEVELOPER_ID else set()


def _load_extra_developers() -> None:
    try:
        OWNER_IDS.update(int(x) for x in json.loads(_DEV_FILE.read_text("utf-8")).get("extra", []))
    except (OSError, ValueError, AttributeError):
        pass


def _save_extra_developers() -> None:
    _DEV_FILE.parent.mkdir(exist_ok=True)
    _DEV_FILE.write_text(json.dumps({"extra": sorted(OWNER_IDS - {DEVELOPER_ID})}, indent=2), "utf-8")


def add_developer(user_id: int) -> bool:
    """True if added, False if they already were a developer."""
    if user_id in OWNER_IDS:
        return False
    OWNER_IDS.add(user_id)
    _save_extra_developers()
    return True


def remove_developer(user_id: int) -> bool:
    """True if removed, False if not an extra developer (the primary developer can't be removed)."""
    if user_id == DEVELOPER_ID or user_id not in OWNER_IDS:
        return False
    OWNER_IDS.discard(user_id)
    _save_extra_developers()
    return True


_load_extra_developers()
# Team member shown in the stats team list (Staff). Override with TEAM_IDS in .env (comma separated).
TEAM_IDS = _ids(os.getenv("TEAM_IDS", ""))
CLIENT_ID = os.getenv("CLIENT_ID", "").strip()

_support = (os.getenv("SUPPORT_SERVER") or "").strip()
if not _support or "YOUR_INVITE" in _support:
    _support = "https://discord.gg/Nw8UtAaakJ"
SUPPORT_SERVER = _support
# Server whose partners are shown on the `stats` Partners page. Empty = found from SUPPORT_SERVER invite.
HOME_GUILD_ID = _int(os.getenv("HOME_GUILD_ID", "")) or 0
DASHBOARD_URL = (os.getenv("PUBLIC_URL") or "http://127.0.0.1:8080").strip().rstrip("/")
WEBSITE = (os.getenv("WEBSITE") or "").strip() or "https://zorwyn-bot.netlify.app/"
STATUS_PAGE = (os.getenv("STATUS_PAGE") or "").strip() or "https://zorwyn.onrender.com/"

INVITE_URL = os.getenv("INVITE_URL") or (
    f"https://discord.com/oauth2/authorize?client_id={CLIENT_ID or '1579597705838207282'}"
    "&permissions=8&integration_type=0&scope=bot+applications.commands"
)

NOPREFIX_LOG_CHANNEL_ID = _int(os.getenv("NOPREFIX_LOG_CHANNEL_ID", ""))
NOPREFIX_CLAIM_CHANNEL_ID = _int(os.getenv("NOPREFIX_CLAIM_CHANNEL_ID", ""))

WEBHOOK_COMMANDS = os.getenv("WEBHOOK_COMMANDS", "")
WEBHOOK_GUILD_JOIN = os.getenv("WEBHOOK_GUILD_JOIN", "")
WEBHOOK_GUILD_LEAVE = os.getenv("WEBHOOK_GUILD_LEAVE", "")
WEBHOOK_ERRORS = os.getenv("WEBHOOK_ERRORS", "")
WEBHOOK_READY = os.getenv("WEBHOOK_READY", "")

# "streaming" (purple status, needs STREAM_URL) or "listening"
BOT_STATUS_TYPE = os.getenv("BOT_STATUS_TYPE", "streaming").strip().lower()

# Bot display-name style, applied on start and whenever the bot joins a server.
NAMEPLATE_ENABLED = os.getenv("NAMEPLATE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
NAMEPLATE_FONT = os.getenv("NAMEPLATE_FONT", "sakura").strip().lower()
NAMEPLATE_EFFECT = os.getenv("NAMEPLATE_EFFECT", "gradient").strip().lower()
NAMEPLATE_COLORS = [c.strip() for c in os.getenv("NAMEPLATE_COLORS", "#8B5CF6,#D8B4FE").split(",") if c.strip()]
