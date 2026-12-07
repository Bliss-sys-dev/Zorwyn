"""
Lyrics lookup with timestamps (synced lyrics).

Sources, in order (LYRICS_SOURCE=auto):
  1. Lavalink `lavalyrics-plugin` (only when your Lavalink server has it)   -> player.node REST
  2. LRCLIB (https://lrclib.net, free, no API key)                          -> synced .lrc lyrics

LYRICS_SOURCE=lavalink or lrclib forces a single source.

Everything here is plain async code with no Discord imports, so it can be tested on its own.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional

import aiohttp

LRCLIB = "https://lrclib.net/api"
SOURCE_MODE = os.getenv("LYRICS_SOURCE", "auto").strip().lower() or "auto"
HEADERS = {"User-Agent": "Zorwyn/1.0 (lyrics lookup)"}
TIMEOUT = aiohttp.ClientTimeout(total=8)


@dataclass
class Lyrics:
    title: str
    artist: str
    source: str                                   # "LRCLIB", "Lavalink", ...
    lines: list[tuple[int, str]] = field(default_factory=list)   # (milliseconds, text), sorted
    plain: str = ""

    @property
    def synced(self) -> bool:
        return len(self.lines) > 1

    def text(self) -> str:
        """Lyrics without timestamps."""
        if self.plain:
            return self.plain
        return "\n".join(t for _, t in self.lines)

    def index_at(self, position_ms: int) -> int:
        """Index of the line being sung at `position_ms`, -1 before the first line."""
        lo, hi = 0, len(self.lines)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.lines[mid][0] <= position_ms:
                lo = mid + 1
            else:
                hi = mid
        return lo - 1


# --------------------------------------------------------------------------- #
#  Parsing / cleanup
# --------------------------------------------------------------------------- #

_STAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(raw: str) -> list[tuple[int, str]]:
    """'[01:02.50] words' -> [(62500, 'words')]. Handles several stamps on one line."""
    out: list[tuple[int, str]] = []
    for line in (raw or "").splitlines():
        stamps = list(_STAMP.finditer(line))
        if not stamps:
            continue
        words = line[stamps[-1].end():].strip()
        for m in stamps:
            mins, secs, frac = m.groups()
            ms = int(mins) * 60_000 + int(secs) * 1000 + (int(frac.ljust(3, "0")[:3]) if frac else 0)
            out.append((ms, words))
    out.sort(key=lambda x: x[0])
    return out


_NOISE_BRACKETS = re.compile(
    r"\s*[\(\[\{][^\)\]\}]*?(official|lyric|lyrics|video|audio|visuali[sz]er|\bhd\b|\bhq\b|4k|\bmv\b|m/v|"
    r"remaster|explicit|clip|full version|music video)[^\)\]\}]*?[\)\]\}]", re.I)
_FEAT = re.compile(r"\s*[\(\[]?\s*(feat\.?|ft\.?|featuring)\s[^\)\]]*[\)\]]?", re.I)


def guess_artist_title(title: str, author: str = "") -> tuple[str, str]:
    """Turn a YouTube-style title into (artist, track) for lyric lookups."""
    t = _NOISE_BRACKETS.sub("", title or "")
    t = _FEAT.sub("", t)
    t = re.sub(r"\s*\|.*$", "", t).strip(" -\u2013\u2014\"'")
    artist = re.sub(r"\s*-\s*Topic$", "", author or "", flags=re.I)
    artist = re.sub(r"(vevo|official)$", "", artist, flags=re.I).strip()
    for sep in (" - ", " \u2013 ", " \u2014 ", " ~ "):
        if sep in t:
            a, s = t.split(sep, 1)
            return a.strip(), s.strip()
    return artist, t


# --------------------------------------------------------------------------- #
#  LRCLIB
# --------------------------------------------------------------------------- #

def _from_lrclib(data: dict, fallback_title: str, fallback_artist: str) -> Optional[Lyrics]:
    if not isinstance(data, dict):
        return None
    synced = parse_lrc(data.get("syncedLyrics") or "")
    plain = (data.get("plainLyrics") or "").strip()
    if not synced and not plain:
        return None
    return Lyrics(
        title=data.get("trackName") or fallback_title,
        artist=data.get("artistName") or fallback_artist,
        source="LRCLIB",
        lines=synced,
        plain=plain if not synced else "",
    )


async def _lrclib_get(session: aiohttp.ClientSession, artist: str, track: str, duration_s: int) -> Optional[Lyrics]:
    params = {"track_name": track, "artist_name": artist}
    if duration_s:
        params["duration"] = str(duration_s)
    async with session.get(f"{LRCLIB}/get", params=params, headers=HEADERS, timeout=TIMEOUT) as r:
        if r.status != 200:
            return None
        return _from_lrclib(await r.json(content_type=None), track, artist)


async def _lrclib_search(session: aiohttp.ClientSession, query: str, duration_s: int) -> Optional[Lyrics]:
    async with session.get(f"{LRCLIB}/search", params={"q": query}, headers=HEADERS, timeout=TIMEOUT) as r:
        if r.status != 200:
            return None
        results = await r.json(content_type=None)
    if not isinstance(results, list) or not results:
        return None

    def score(item: dict) -> tuple:
        has_sync = bool(item.get("syncedLyrics"))
        diff = abs(int(item.get("duration") or 0) - duration_s) if duration_s else 0
        close = diff <= 4 if duration_s else True
        return (close, has_sync, -diff)

    best = max((r for r in results if isinstance(r, dict)), key=score, default=None)
    return _from_lrclib(best, query, "") if best else None


async def lrclib_lookup(session: aiohttp.ClientSession, title: str, author: str, duration_s: int) -> Optional[Lyrics]:
    artist, track = guess_artist_title(title, author)
    if not track:
        return None
    found: Optional[Lyrics] = None
    try:
        found = await _lrclib_get(session, artist, track, duration_s)
        if not found or not found.synced:
            alt = await _lrclib_search(session, f"{artist} {track}".strip(), duration_s)
            if alt and (not found or alt.synced):
                found = alt
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return found
    return found


async def lrclib_search_query(session: aiohttp.ClientSession, query: str) -> Optional[Lyrics]:
    """Free-text lookup for `lyrics <song name>`."""
    artist, track = guess_artist_title(query)
    try:
        if artist and track:
            hit = await _lrclib_get(session, artist, track, 0)
            if hit:
                return hit
        return await _lrclib_search(session, query, 0)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return None


# --------------------------------------------------------------------------- #
#  Lavalink LavaLyrics plugin
# --------------------------------------------------------------------------- #

_plugin_missing: set[str] = set()   # node identifiers that answered 404 (plugin not installed)


async def lavalink_lookup(player, title: str, author: str) -> Optional[Lyrics]:
    """Asks the Lavalink node for the lyrics of the track the player is playing right now."""
    node = getattr(player, "node", None)
    if node is None or node.identifier in _plugin_missing or not getattr(node, "session_id", None):
        return None
    try:
        data = await node.send(
            "GET", path=f"v4/sessions/{node.session_id}/players/{player.guild.id}/lyrics",
            params={"skipTrackSource": "false"})
    except Exception as exc:  # LavalinkException, network errors...
        if getattr(exc, "status", None) == 404:
            _plugin_missing.add(node.identifier)
        return None
    if not isinstance(data, dict):
        return None
    lines = [(int(x.get("timestamp") or 0), str(x.get("line") or "").strip())
             for x in (data.get("lines") or []) if isinstance(x, dict)]
    lines.sort(key=lambda x: x[0])
    text = (data.get("text") or "").strip()
    if not lines and not text:
        return None
    artist, track = guess_artist_title(title, author)
    return Lyrics(title=track or title, artist=artist, source=data.get("provider") or "Lavalink",
                  lines=lines, plain=text if not lines else "")


# --------------------------------------------------------------------------- #
#  Public entry point + small cache
# --------------------------------------------------------------------------- #

_cache: "OrderedDict[str, tuple[float, Optional[Lyrics]]]" = OrderedDict()
_CACHE_MAX = 200
_MISS_TTL = 600


def _cache_get(key: str):
    item = _cache.get(key)
    if not item:
        return False, None
    stamp, value = item
    if value is None and time.time() - stamp > _MISS_TTL:
        _cache.pop(key, None)
        return False, None
    _cache.move_to_end(key)
    return True, value


def _cache_put(key: str, value: Optional[Lyrics]):
    _cache[key] = (time.time(), value)
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


async def get_lyrics(session: aiohttp.ClientSession, *, key: str, title: str, author: str,
                     duration_s: int, player=None) -> Optional[Lyrics]:
    """Best lyrics for a track: synced if any source has them, else plain, else None."""
    hit, value = _cache_get(key)
    if hit:
        return value

    best: Optional[Lyrics] = None
    if SOURCE_MODE in ("auto", "lavalink") and player is not None:
        best = await lavalink_lookup(player, title, author)
    if (best is None or not best.synced) and SOURCE_MODE in ("auto", "lrclib"):
        alt = await lrclib_lookup(session, title, author, duration_s)
        if alt and (best is None or alt.synced):
            best = alt
    _cache_put(key, best)
    return best


def paginate(text: str, limit: int = 1800) -> list[str]:
    """Split lyrics into pages on line boundaries."""
    pages, cur = [], ""
    for line in text.splitlines():
        if len(cur) + len(line) + 1 > limit and cur:
            pages.append(cur.rstrip())
            cur = ""
        cur += line + "\n"
    if cur.strip():
        pages.append(cur.rstrip())
    return pages or ["(empty)"]
