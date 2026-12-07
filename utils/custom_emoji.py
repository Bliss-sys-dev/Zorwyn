"""Replace selected Unicode symbols with Zorwyn's central emoji registry values."""
from __future__ import annotations
import re
from vision.emojis import E

_MAP = {
    "\u2705": "SUCCESS", "\u274c": "ERROR", "\u26a0": "WARNING",
    "\u23f8": "PAUSE", "\u25b6": "PLAY", "\u23ed": "SKIP", "\u23f9": "STOP", "\u23e9": "NEXT",
    "\U0001f50a": "VOLUME", "\U0001f501": "LOOP", "\U0001f500": "SHUFFLE",
    "\U0001f5d1": "TRASH", "\U0001f9f9": "TRASH", "\U0001f44b": "WAVE", "\U0001f3b5": "MUSIC",
    "\U0001f525": "STAR", "\u23f0": "TIMER", "\U0001f9ee": "STATS", "\U0001f3f7": "ROLE",
    "\U0001f512": "LOCK", "\U0001f513": "UNLOCK", "\U0001f576": "HIDE", "\U0001f441": "UNHIDE",
    "\U0001f534": "LIVE", "\u2b50": "LEVEL",
}
_RE = re.compile("(" + "|".join(re.escape(k) for k in sorted(_MAP, key=len, reverse=True)) + ")(?:\\ufe0f)?")

def emojify(text: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    return _RE.sub(lambda match: E.get(_MAP[match.group(1)], match.group(0)), text)
