"""Wire the Kuroo emoji pack into Zorwyn's registry (emojis.json).

 * copies the Kuroo art to assets/emojis/ku_<icon>.(png|gif)  (+ svg sources in assets/emojis/svg)
 * points every emoji KEY at one icon (several keys may share an icon)
 * icons Kuroo does not have are drawn by scripts/make_kuroo_icons.py (same style)

After running, start the bot (or run scripts/upload_application_emojis.py): it uploads
every emoji that is not in the application yet and fills emojis.uploaded.json.
"""
from __future__ import annotations
import json, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets" / "emojis"
KUROO_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else None   # unzipped kuroo-emojis folder (optional)

# KEY -> icon name  (icon = file ku_<icon>.png / .gif)
MAP = {
    # status / feedback
    "SUCCESS": "check", "ERROR": "x", "DENIED": "octagonx", "WARNING": "trianglealert",
    "LOADING": "loadercircle", "LOADING_ALT": "loadercircle",
    "ONLINE": "status_green", "IDLE": "status_yellow", "OFFLINE": "status_grey",
    "ENABLED": "toggleright", "DISABLED": "toggleleft",
    # moderation
    "MODERATOR": "gavel", "MODERATION": "gavel", "TARGET": "crosshair", "REASON": "scrolltext",
    "DM": "mail", "CONFIRM": "checkcheck", "REMOVE": "userminus", "PROMPT": "messagecirclequestion",
    "KICK": "logout", "BAN": "ban", "BAN_ICO": "ban", "MUTE": "micoff", "UNMUTE": "mic",
    "SNIPE": "scansearch", "LOCK": "lock", "UNLOCK": "lockopen", "HIDE": "eyeoff", "UNHIDE": "eye",
    "SLOW": "turtle", "NUKE": "bomb", "BLOCK": "shieldx",
    # discord objects
    "CHANNEL": "hash", "ROLE": "tag", "ROLE_ADD": "userplus", "ROLE_REM": "userminus", "COLOUR": "palette",
    "COLOR": "palette", "CATEGORY": "folder", "TEXT": "messagesquaretext", "VOICE": "volume2", "STAGE": "podcast",
    "STICKER": "sticker", "EMOJI_ICO": "smile", "SERVER": "server", "HOST": "server", "USER": "user",
    "HUMAN": "user", "HUMANS": "user", "MEMBERS": "users", "USERS": "users", "BOTS": "bot", "BOT_ICON": "bot",
    "ROBOT": "bot", "ID": "idcard", "NAME": "contact", "AVATAR": "circleuser", "PROFILE": "circleuser",
    "BANNER": "image", "IMAGE": "image", "INVITE": "userplus", "INVITE_ICO": "send",
    # system
    "PING": "activity", "PONG": "radio", "SYSTEM": "server", "UPTIME": "hourglass", "MEMORY": "memorystick",
    "RAM": "memorystick", "CPU": "cpu", "LINK": "link", "LINK_ICO": "link", "INFO": "info",
    "SHARD_OK": "status_green", "SHARD_MID": "status_yellow", "SHARD_BAD": "status_red",
    "STATS": "chartcolumn", "ANALYTICS": "trendingup", "DB": "database", "SHUTDOWN": "power",
    "SETTINGS": "settings", "LOAD": "download", "UNLOAD": "upload", "RELOAD": "refreshcw",
    "TERMINAL": "squareterminal", "COMMAND": "command", "CODE": "code", "DEV": "codexml",
    "DEVELOPER": "codexml", "PYTHON": "python", "JAVA": "coffee", "DISCORD_ICO": "discord",
    "TRACE": "route", "TEST": "flaskconical", "LOG": "filetext", "PAGE": "filetext", "LIST": "list",
    "PLAN": "clipboardlist", "NOTES": "clipboardlist", "SEARCH": "search", "MOBILE": "smartphone",
    # navigation / arrows
    "ARROW": "chevronright", "NEXT": "chevronright", "PREV": "chevronleft", "FIRST": "chevronfirst",
    "LAST": "chevronlast", "BLK_ARROW": "chevronright", "GREY_ARROW": "chevronright", "BACK": "arrowleft",
    "CLOSE": "x", "DOT": "dot", "RIGHT_ARROW": "chevronright", "WHITE_ARROW": "chevronright",
    "WICK_ARROW": "chevronsright",
    # actions
    "DELETE": "trash2", "TRASH": "trash2", "ADD": "plus", "CHECK_ICO": "check", "APPLY": "badgecheck",
    "EDIT_ICO": "penline", "AUTHOR": "penline", "REPLY": "reply", "REACT": "smileplus",
    "LEAVE": "logout", "JOIN": "login", "JOINED": "login", "CREATED": "sunrise", "FILTER": "listfilter",
    "FONT": "type", "EFFECT": "sparkles", "PREVIEW": "eye", "MSG": "messagesquaretext",
    "SLOT": "layoutgrid", "ACTIVATE": "zap", "SUPPORT": "lifebuoy",
    # time
    "CALENDAR": "calendar", "CLOCK": "clock", "TIMER": "timer", "AFK": "moon", "BIRTHDAY": "cake",
    # people / badges / premium
    "BOOST": "rocket", "CROWN": "crown", "ZCROWN": "crown", "OWNER": "crown", "GLOBE": "globe",
    "GLOBAL": "globe", "SHIELD": "shield", "SECURITY": "shieldcheck", "AUTOMOD": "shieldalert",
    "PARTNERS": "handshake", "PARTNER": "handshake", "SPONSOR": "handcoins", "SPONSOR_BADGE": "handcoins",
    "SNAP": "camera", "GIFTBOX": "gift", "GIFT": "gift", "GIFT_NEW": "gift", "GREET": "handshake",
    "WAVE": "hand", "VIP": "gem", "PREMIUM": "gem", "REACTIONROLE": "smileplus", "TICKET": "ticket",
    "ROLEPLAY": "drama", "HEART": "heart", "ZHEART": "heart", "FRIENDS": "users", "FAMILY": "house",
    "EARLY": "sunrise", "BUGHUNTER": "bug", "STAFF": "usercheck", "TROPHY": "trophy", "STAR": "star",
    "TADAA": "partypopper", "TADA": "partypopper", "ZBAT": "bat", "HONEYPOT": "pot", "LEVEL": "circlearrowup",
    # music
    "PAUSE": "pause", "SKIP": "skipforward", "NEXT_TRACK": "skipforward", "BACKWARD": "skipback",
    "STOP": "square", "LOOP": "repeat", "SHUFFLE": "shuffle", "LYRICS": "micvocal", "LIVE": "radio",
    "YOUTUBE": "youtube", "PLAY": "play", "MUSIC": "music", "VOLUME": "volume2", "MUSIC_NOTE": "music2",
    "QUEUE": "listmusic", "AUTOPLAY": "infinity", "MYMUSIC": "disc3", "REWIND": "rewind", "FORWARD": "fastforward",
    # temp voice
    "VM_LOCK": "lock", "VM_UNLOCK": "lockopen", "VM_HIDE": "eyeoff", "VM_UNHIDE": "eye", "VM_RENAME": "penline",
    "VM_LIMIT": "users", "VM_MUTE": "micoff", "VM_UNMUTE": "mic", "VM_BITRATE": "audiowaveform",
    "VM_UNDEAFEN": "headphones", "VM_KICK": "logout", "VM_BAN": "ban", "VM_TRANSFER": "arrowleftright",
    "VM_CLAIM": "hand",
    # achievements
    "ACH_FIRST_QUEST": "flag", "ACH_QUESTS_25": "clipboardlist", "ACH_QUESTS_100": "trophy",
    "ACH_SWEEPS_7": "sparkles", "ACH_MSGS_100": "messagesquaretext", "ACH_MSGS_1000": "messagesquarereply",
    "ACH_MSGS_10000": "megaphone", "ACH_VOICE_10": "mic", "ACH_VOICE_100": "headphones",
    "ACH_LEVEL_10": "star", "ACH_LEVEL_25": "gem", "ACH_LEVEL_50": "crown", "ACH_PRESTIGE_1": "badgecheck",
    "ACH_PRESTIGE_5": "rocket", "ACH_STREAK_7": "zap", "ACH_STREAK_30": "flame", "ACH_REACT_500": "smileplus",
    "ACH_SONGS_50": "music", "ACH_PODIUM": "chartcolumn", "ACH_CHAMPION": "trophy",
    # help menu categories (HX_ = Zorwyn, HELP_ = Kuroo names)
    "HX_ANTINUKE": "shieldx", "HX_AUTOMOD": "shieldhalf", "HX_AUTOMATIONS": "workflow", "HX_AUTOROLE": "userroundcheck",
    "HX_EMBED": "paintbrush", "HX_EXTRAS": "sparkles", "HX_GENERAL": "house", "HX_GIVEAWAY": "gift",
    "HX_GREET": "hand", "HX_LEVELING": "chartcolumn", "HX_LOGGING": "filetext", "HX_MODERATION": "gavel",
    "HX_MUSIC": "music", "HX_NOPREFIX": "command", "HX_PREMIUM": "gem", "HX_REACTIONROLES": "smileplus",
    "HX_TICKET": "ticket", "HX_TRACKER": "activity", "HX_VERIFICATION": "badgecheck", "HX_VOICE": "volume2",
    "HX_BIRTHDAY": "cake", "HX_COUNTING": "hash", "HX_ENCRYPTION": "keyround", "HX_MINECRAFT": "box",
    "HX_STICKY": "pin", "HX_FASTGREET": "zap", "HX_AI": "sparkles", "HX_GAMES": "gamepad2",
    "HX_IMAGEFUN": "image", "HX_YOUTUBE": "youtube", "HX_PREFIX": "atsign", "HX_COMMANDS": "squareterminal",
    "HX_MODULES": "layoutgrid", "HX_HOME": "house", "HX_WARNINGS": "trianglealert", "HX_LEFTBAN": "logout",
    "HX_SUGGESTIONS": "lightbulb", "HX_STARBOARD": "star", "HX_POLLS": "chartcolumn", "HX_QUESTS": "route",
    "HX_INFO": "info", "HX_SERVERSTATS": "server", "HX_UPDATES": "megaphone",
    "HELP_SECURITY": "shieldcheck", "HELP_PERMIT": "keyround", "HELP_AUTOMOD": "shieldhalf",
    "HELP_MODERATION": "gavel", "HELP_GENERAL": "house", "HELP_VERIFICATION": "badgecheck", "HELP_UTILITY": "wrench",
    "HELP_AUTOMATIONS": "workflow", "HELP_AUTORESPONDERS": "messagesquarereply", "HELP_VANITY": "link",
    "HELP_GREETINGS": "hand", "HELP_MUSIC": "music", "HELP_FUN": "dices", "HELP_CUSTOMROLE": "tag",
    "HELP_VOICE": "volume2", "HELP_TICKETS": "ticket", "HELP_LOGGING": "filetext", "HELP_SETTINGS": "settings",
    "HELP_CUTE": "cat", "HELP_LINK": "link",
}


def main():
    defs_path = ROOT / "emojis.json"
    old = json.loads(defs_path.read_text(encoding="utf-8"))
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "svg").mkdir(exist_ok=True)

    if KUROO_DIR:                                         # copy the Kuroo art in
        src = KUROO_DIR / "assets" / "emojis"
        for f in src.iterdir():
            if f.suffix in (".png", ".gif") and f.stem != "preview":
                shutil.copy2(f, ASSETS / f"ku_{f.stem}{f.suffix}")
        for f in (src / "svg").glob("*.svg"):
            shutil.copy2(f, ASSETS / "svg" / f.name)

    def file_for(icon: str) -> str:
        for ext in (".gif", ".png"):
            if (ASSETS / f"ku_{icon}{ext}").is_file():
                return f"assets/emojis/ku_{icon}{ext}"
        raise SystemExit(f"missing icon art: ku_{icon}")

    new = {"_comment": "Zorwyn emoji registry (Kuroo icon pack). KEY -> icon file. Several keys can share one icon. "
                       "emojis.uploaded.json is the verified runtime cache of uploaded application emoji IDs."}
    for key, val in old.items():
        if key.startswith("_"):
            continue
        icon = MAP.get(key)
        if icon is None:
            raise SystemExit(f"no icon mapped for existing key {key}")
        fb = val.get("fallback", "▫️") if isinstance(val, dict) else "▫️"
        new[key] = {"file": file_for(icon), "name": f"ku_{icon}", "fallback": fb}
    for key, icon in MAP.items():                         # keys only the Kuroo bot had
        if key not in new:
            new[key] = {"file": file_for(icon), "name": f"ku_{icon}", "fallback": "▫️"}
    defs_path.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    icons = {v["name"] for k, v in new.items() if not k.startswith("_")}
    print(f"{len(new)-1} keys -> {len(icons)} unique icons")


if __name__ == "__main__":
    main()
