"""
Music - plays from a Lavalink v4 server (via wavelink 3.x) and shows synced lyrics.

Audio is decoded and streamed by Lavalink, so the bot itself uses almost no CPU and needs no
FFmpeg or yt-dlp. You need a running Lavalink v4 node (your own, or a hosted one) - see
`lavalink/application.yml` and DEPLOY.md.

Lyrics (utils/lyrics.py): `lyrics` shows the full text, `livelyrics` keeps one message in sync with
the song (the line being sung is highlighted). Lyrics come from the Lavalink `lavalyrics-plugin` when
your node has it, otherwise from LRCLIB (free, timestamped, no API key).

.env:
  LAVALINK_URI=http://127.0.0.1:2333     node address (http:// or https://)
  LAVALINK_URL=host:port                 alternative to LAVALINK_URI, as node panels show it
  LAVALINK_NAME=Altare SG                optional label used for the node identifier
  LAVALINK_PASSWORD=youshallnotpass      node password
  LAVALINK_NODES=                        optional, several nodes: "uri|password,uri|password"
  MUSIC_DEFAULT_SOURCE=ytsearch          ytsearch | ytmsearch | scsearch | spsearch ... (plain-text searches)
                                         LAVALINK_SOURCE also works
  MUSIC_DEFAULT_VOLUME=100               start volume (0-100)
  MUSIC_MAX_PLAYLIST=50                  max tracks taken from one playlist link
  MUSIC_IDLE_SECONDS=180                 leave the voice channel after this long with nothing playing
  LYRICS_SOURCE=auto                     auto | lavalink | lrclib
  LYRICS_OFFSET_MS=300                   show each lyric line this many ms early (hides edit latency)
"""
from __future__ import annotations

import logging as _logging
import asyncio
import os
import re
import time
from pathlib import Path
from typing import Optional

import aiohttp
import aiosqlite
import discord
from discord import ui
from discord.ext import commands

try:
    import wavelink
except ImportError as exc:  # shown in the console by main.py when the cog fails to load
    raise ImportError("wavelink is not installed. Add `wavelink>=3.4.1` to requirements.txt and restart.") from exc

import utils.config  # noqa: F401  (loads .env before the Lavalink settings below are read)
from vision.emojis import E, partial
from utils import lyrics as lyr
from utils.custom_emoji import emojify

MAX_PLAYLIST = int(os.getenv("MUSIC_MAX_PLAYLIST", "50") or 50)
IDLE_SECONDS = int(os.getenv("MUSIC_IDLE_SECONDS", "180") or 180)
DEFAULT_VOLUME = max(0, min(100, int(os.getenv("MUSIC_DEFAULT_VOLUME", "100") or 100)))
DEFAULT_SOURCE = (
    os.getenv("MUSIC_DEFAULT_SOURCE", "").strip()
    or os.getenv("LAVALINK_SOURCE", "").strip()
    or "ytsearch"
)
def _norm_uri(raw: str) -> str:
    raw = raw.strip().strip("\"'").rstrip("/")
    return raw if raw.startswith(("http://", "https://")) else "http://" + raw


def _env_uri() -> str:
    host = os.getenv("LAVALINK_HOST", "").strip()
    secure = os.getenv("LAVALINK_SECURE", "false").strip().lower() in ("1", "true", "yes")
    if host:   # host/port/secure style, as public node lists show them
        port = os.getenv("LAVALINK_PORT", "").strip()
        return f"{'https' if secure else 'http'}://{host}" + (f":{port}" if port else "")
    url = os.getenv("LAVALINK_URL", "").strip()   # most node panels print "host:port"
    if url:
        if url.startswith(("http://", "https://")):
            return url.rstrip("/")
        return f"{'https' if secure else 'http'}://{url.rstrip('/')}"
    return _norm_uri(os.getenv("LAVALINK_URI", "http://127.0.0.1:2333"))


LAVALINK_URI = _env_uri()
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD", "youshallnotpass").strip().strip("\"'")
NODE_NAME = re.sub(r"[^A-Za-z0-9_-]+", "-", os.getenv("LAVALINK_NAME", "").strip()).strip("-") or "vision"
LYRICS_SOURCE = lyr.SOURCE_MODE
LYRICS_OFFSET_MS = int(os.getenv("LYRICS_OFFSET_MS", "300") or 300)
DB_PATH = Path("db") / "music.db"
LIVE_MIN_EDIT_GAP = 1.1   # seconds between lyric message edits (Discord rate limits)
ACCENT = discord.Colour(0x000000)

_LOOP_TO_NAME = {wavelink.QueueMode.normal: "off", wavelink.QueueMode.loop: "track",
                 wavelink.QueueMode.loop_all: "queue"}
_NAME_TO_LOOP = {v: k for k, v in _LOOP_TO_NAME.items()}


# --------------------------------------------------------------------------- #
#  Small helpers
# --------------------------------------------------------------------------- #

def _node_list() -> list[tuple[str, str]]:
    raw = os.getenv("LAVALINK_NODES", "").strip()
    nodes = []
    for part in raw.split(","):
        uri, _, pw = part.strip().partition("|")
        if uri.strip():
            nodes.append((_norm_uri(uri), pw.strip() or LAVALINK_PASSWORD))
    return nodes or [(LAVALINK_URI, LAVALINK_PASSWORD)]


def lavalink_online() -> bool:
    try:
        return any(n.status is wavelink.NodeStatus.CONNECTED for n in wavelink.Pool.nodes.values())
    except Exception:
        return False


def _fmt(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _parse_time(raw: str) -> Optional[int]:
    """'90', '1:30' or '1:02:03' -> seconds."""
    try:
        parts = [int(p) for p in raw.strip().split(":")]
    except ValueError:
        return None
    if not 1 <= len(parts) <= 3 or any(p < 0 for p in parts):
        return None
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text or "")


def _view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(emojify(text)), accent_color=ACCENT))
    return v


def _safe_line(text: str) -> str:
    """A lyric line that cannot turn into a heading / list / quote in Discord markdown."""
    text = _esc(text.strip())
    return ("\u200b" + text) if text[:1] in "#->" else text


def _track_secs(track: wavelink.Playable) -> int:
    return int((track.length or 0) // 1000)


def _requester(track: wavelink.Playable) -> int:
    return int(getattr(track.extras, "requester", 0) or 0)


def _track_key(track: wavelink.Playable) -> str:
    return f"{track.source}:{track.identifier}"


class ZorwynPlayer(wavelink.Player):
    """wavelink player that remembers where to talk and the wanted volume."""

    def __init__(self, client, channel, **kwargs):
        super().__init__(client, channel, **kwargs)
        self.home: Optional[discord.abc.Messageable] = None
        self.vol_target: int = DEFAULT_VOLUME
        self.lock = asyncio.Lock()
        self.autoplay = wavelink.AutoPlayMode.partial   # plays our queue, never adds "recommended" songs
        self.inactive_timeout = IDLE_SECONDS

    @property
    def loop_name(self) -> str:
        return _LOOP_TO_NAME.get(self.queue.mode, "off")

    def set_loop(self, name: str) -> None:
        self.queue.mode = _NAME_TO_LOOP[name]


# --------------------------------------------------------------------------- #
#  Now playing message
# --------------------------------------------------------------------------- #

def _bar(pos: float, total: int, width: int = 16) -> str:
    if total <= 0:
        return "\U0001f534 LIVE"
    filled = min(width - 1, int(width * pos / total))
    return "\u25ac" * filled + "\u25cf" + "\u25ac" * (width - filled - 1)


def now_playing_text(player: ZorwynPlayer, track: wavelink.Playable) -> str:
    pos = player.position / 1000
    total = _track_secs(track)
    state = "Paused" if player.paused else "Now Playing"
    dur = "LIVE" if track.is_stream else _fmt(total)
    title = _esc(track.title)
    head = f"**[{title}]({track.uri})**" if track.uri else f"**{title}**"
    return emojify(
        f"### {E['MUSIC']} {state}\n"
        f"{head}\n"
        f"-# {_esc(track.author or 'Unknown artist')}\n"
        f"{_bar(pos, 0 if track.is_stream else total)}\n"
        f"`{_fmt(pos)} / {dur}`  \u2022  Requested by <@{_requester(track)}>\n"
        f"-# Loop: {player.loop_name}  \u2022  Volume: {player.vol_target}%  \u2022  Up next: {len(player.queue)}"
    )


class LyricsPages(ui.LayoutView):
    """Full lyrics, paged with buttons (also used as an ephemeral reply)."""

    def __init__(self, lyrics: lyr.Lyrics):
        super().__init__(timeout=300)
        self.lyrics = lyrics
        self.pages = lyr.paginate(lyrics.text())
        self.page = 0
        self._build()

    def _build(self):
        self.clear_items()
        l = self.lyrics
        sync = "synced lyrics available, use the live lyrics button" if l.synced else "text only"
        body = (f"### \U0001f3a4 {_esc(l.title)}\n-# {_esc(l.artist)} \u2022 {l.source} \u2022 {sync}\n"
                f"{_safe_page(self.pages[self.page])}\n-# Page {self.page + 1}/{len(self.pages)}")
        items = [ui.TextDisplay(emojify(body))]
        if len(self.pages) > 1:
            prev = ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=self.page == 0)
            nxt = ui.Button(label="Next", style=discord.ButtonStyle.secondary,
                            disabled=self.page >= len(self.pages) - 1)
            prev.callback, nxt.callback = self._prev, self._next
            items += [ui.Separator(), ui.ActionRow(prev, nxt)]
        self.add_item(ui.Container(*items, accent_color=ACCENT))

    async def _prev(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self._build()
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction):
        self.page = min(len(self.pages) - 1, self.page + 1)
        self._build()
        await interaction.response.edit_message(view=self)


def _safe_page(text: str) -> str:
    return "\n".join(_safe_line(line) if line.strip() else "" for line in text.splitlines())


class NowPlayingView(ui.LayoutView):
    def __init__(self, cog: "Music", player: ZorwynPlayer, track: wavelink.Playable):
        super().__init__(timeout=None)
        self.cog = cog
        self.player = player
        self.track = track
        text = ui.TextDisplay(now_playing_text(player, track))
        art = track.artwork or ""
        head = (ui.Section(text, accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=art)))
                if art.startswith("http") else text)

        def btn(label, cb, style=discord.ButtonStyle.secondary, emoji=None):
            b = ui.Button(label=label, style=style, emoji=partial(emoji) if emoji else None)
            b.callback = cb
            return b

        row = ui.ActionRow(
            btn("Pause/Resume", self.on_toggle, emoji="PAUSE"),
            btn("Skip", self.on_skip, emoji="SKIP"),
            btn("Loop", self.on_loop, emoji="LOOP"),
            btn("Shuffle", self.on_shuffle, emoji="SHUFFLE"),
            btn("Stop", self.on_stop, discord.ButtonStyle.danger, emoji="STOP"),
        )
        live_on = player.guild.id in cog.live
        row2 = ui.ActionRow(
            btn("Lyrics", self.on_lyrics),
            btn("Live lyrics: on" if live_on else "Live lyrics", self.on_live,
                discord.ButtonStyle.success if live_on else discord.ButtonStyle.secondary),
        )
        self.add_item(ui.Container(head, ui.Separator(), row, row2, accent_color=ACCENT))

    async def _guard(self, interaction: discord.Interaction) -> bool:
        vc = self.player
        user_vc = getattr(interaction.user.voice, "channel", None) if isinstance(interaction.user, discord.Member) else None
        if not vc.connected or user_vc != vc.channel:
            await interaction.response.send_message("Join my voice channel to use the controls.", ephemeral=True)
            return False
        return True

    async def on_toggle(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await self.player.pause(not self.player.paused)
        await interaction.response.edit_message(view=NowPlayingView(self.cog, self.player, self.track))

    async def on_skip(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        await self.player.skip(force=True)

    async def on_loop(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        order = ["off", "track", "queue"]
        self.player.set_loop(order[(order.index(self.player.loop_name) + 1) % 3])
        await interaction.response.edit_message(view=NowPlayingView(self.cog, self.player, self.track))

    async def on_shuffle(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        self.player.queue.shuffle()
        await interaction.response.edit_message(view=NowPlayingView(self.cog, self.player, self.track))

    async def on_stop(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        await self.cog.stop_player(self.player.guild)

    async def on_lyrics(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        found = await self.cog.lyrics_for(self.player, self.track)
        if not found:
            return await interaction.followup.send("No lyrics found for this song.", ephemeral=True)
        await interaction.followup.send(view=LyricsPages(found), ephemeral=True)

    async def on_live(self, interaction: discord.Interaction):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        await self.cog.toggle_live(self.player, interaction.channel)
        try:
            await interaction.edit_original_response(view=NowPlayingView(self.cog, self.player, self.track))
        except discord.HTTPException:
            pass


# --------------------------------------------------------------------------- #
#  Live (synced) lyrics
# --------------------------------------------------------------------------- #

class LiveLyrics:
    """One message per server that is edited as the song moves from line to line."""

    def __init__(self, cog: "Music", player: ZorwynPlayer, channel: discord.abc.Messageable):
        self.cog = cog
        self.player = player
        self.channel = channel
        self.message: Optional[discord.Message] = None
        self.task: Optional[asyncio.Task] = None
        self.stopped = False

    async def start(self, track: wavelink.Playable):
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = asyncio.create_task(self._run(track))

    async def stop(self, delete: bool = True):
        self.stopped = True
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        if delete and self.message:
            try:
                await self.message.delete()
            except discord.HTTPException:
                pass
        self.message = None

    async def _set(self, text: str):
        view = _view(text)
        if self.message is None:
            self.message = await self.channel.send(view=view)
            return
        try:
            await self.message.edit(view=view)
        except discord.NotFound:   # someone deleted it: stop quietly
            self.message = None
            self.stopped = True
        except discord.HTTPException:
            pass

    @staticmethod
    def _render(l: lyr.Lyrics, track: wavelink.Playable, idx: int) -> str:
        def line(i: int) -> Optional[str]:
            if 0 <= i < len(l.lines):
                return _safe_line(l.lines[i][1]) or "\u266a"
            return None

        out = [f"### \U0001f3a4 {_esc(l.title or track.title)}",
               f"-# {_esc(l.artist or track.author or '')} \u2022 synced by {l.source}"]
        for i in (idx - 2, idx - 1):
            s = line(i)
            if s:
                out.append(f"-# {s}")
        out.append(f"## \u25b6 {line(idx) or chr(0x266a)}")
        for i in (idx + 1, idx + 2, idx + 3):
            s = line(i)
            if s:
                out.append(s)
        return "\n".join(out)

    async def _run(self, track: wavelink.Playable):
        try:
            found = await self.cog.lyrics_for(self.player, track)
            if self.stopped:
                return
            if not found or not found.synced:
                extra = "\nUse the `lyrics` command to read the plain text." if found else ""
                await self._set(f"### \U0001f3a4 {_esc(track.title)}\nNo synced lyrics found for this song.{extra}")
                return
            last, last_edit = -2, 0.0
            while not self.stopped:
                p = self.player
                cur = p.current
                if not p.connected or cur is None or cur.identifier != track.identifier:
                    return
                if not p.paused:
                    idx = found.index_at(p.position + LYRICS_OFFSET_MS)
                    now = time.monotonic()
                    if idx != last and now - last_edit >= LIVE_MIN_EDIT_GAP:
                        await self._set(self._render(found, track, idx))
                        last, last_edit = idx, now
                await asyncio.sleep(0.35)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[music] live lyrics error in {self.player.guild.id}: {exc}")


# --------------------------------------------------------------------------- #
#  The cog
# --------------------------------------------------------------------------- #

class Music(commands.Cog):
    """Voice music player (Lavalink v4) with synced lyrics."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.session: Optional[aiohttp.ClientSession] = None
        self.np_messages: dict[int, discord.Message] = {}
        self.live: dict[int, LiveLyrics] = {}
        self.alone: dict[int, asyncio.Task] = {}
        self._connect_task: Optional[asyncio.Task] = None
        self.db: Optional[aiosqlite.Connection] = None
        self.keep: dict[int, tuple[int, int]] = {}   # 24/7: guild_id -> (voice channel id, text channel id)
        self._closing = False
        self._restored = False

    # ---- lifecycle ----
    async def cog_load(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        DB_PATH.parent.mkdir(exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS music_247 (
                guild_id INTEGER PRIMARY KEY, channel_id INTEGER NOT NULL, text_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS music_plays (
                id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                title TEXT NOT NULL, author TEXT, seconds INTEGER NOT NULL DEFAULT 0, played_at INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_music_plays_guild ON music_plays (guild_id, played_at);
        """)
        await self.db.commit()
        async with self.db.execute("SELECT guild_id, channel_id, text_id FROM music_247") as cur:
            self.keep = {g: (c, t) async for g, c, t in cur}
        self._connect_task = asyncio.create_task(self._connect_nodes())

    async def cog_unload(self):
        self._closing = True
        if self._connect_task and not self._connect_task.done():
            self._connect_task.cancel()
            try:
                await self._connect_task
            except (asyncio.CancelledError, Exception):
                pass
        for guild in list(self.bot.guilds):
            if isinstance(guild.voice_client, ZorwynPlayer):
                await self.destroy(guild)
        # wavelink's Pool.close() calls Node.close(), which does NOT close the
        # node's aiohttp session. Capture the nodes first and close any session
        # that isn't the one this cog owns.
        nodes = list(wavelink.Pool.nodes.values())
        try:
            await wavelink.Pool.close()
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        for node in nodes:
            sess = getattr(node, "_session", None)
            if sess is not None and not sess.closed and sess is not self.session:
                try:
                    await sess.close()
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        if self.session:
            await self.session.close()
        if self.db:
            await self.db.close()

    async def _connect_nodes(self):
        """Connects to Lavalink in the background so a missing server never blocks the bot's start."""
        await self.bot.wait_until_ready()
        attempt = 0
        while not self.bot.is_closed():
            if lavalink_online():
                return
            attempt += 1
            for old in list(wavelink.Pool.nodes.values()):   # drop dead nodes from the last try
                try:
                    await old.close(eject=True)
                except Exception:
                    _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
                # Node.close() leaves the node's own aiohttp session open.
                sess = getattr(old, "_session", None)
                if sess is not None and not sess.closed and sess is not self.session:
                    try:
                        await sess.close()
                    except Exception:
                        _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            print(f"[music] Connecting to Lavalink at {', '.join(u for u, _ in _node_list())} (attempt {attempt})")
            # Reuse the cog's session so a node never owns a session we can't close.
            nodes = [wavelink.Node(identifier=f"{NODE_NAME}-{attempt}-{i}", uri=uri, password=pw,
                                   inactive_player_timeout=IDLE_SECONDS, session=self.session)
                     for i, (uri, pw) in enumerate(_node_list())]
            try:
                await wavelink.Pool.connect(nodes=nodes, client=self.bot, cache_capacity=None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[music] Lavalink connection failed: {type(exc).__name__}: {exc}")
            if lavalink_online():
                print(f"[music] Lavalink connected ({', '.join(u for u, _ in _node_list())})")
                return
            print(f"[music] Lavalink not reachable at {', '.join(u for u, _ in _node_list())}, retrying in 30s")
            await asyncio.sleep(30)

    @commands.Cog.listener()
    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
        print(f"[music] Lavalink node '{payload.node.identifier}' ready (resumed={payload.resumed})")
        if not self._restored:
            self._restored = True
            asyncio.create_task(self._restore_247())

    # ---- 24/7 mode ----
    def _apply_247(self, player: ZorwynPlayer):
        player.inactive_timeout = None if player.guild.id in self.keep else IDLE_SECONDS

    async def _restore_247(self):
        """After a restart, rejoin every 24/7 channel."""
        await self.bot.wait_until_ready()
        for gid, (vid, tid) in list(self.keep.items()):
            await self._rejoin(gid, vid, tid)

    async def _rejoin(self, gid: int, vid: int, tid: int):
        guild = self.bot.get_guild(gid)
        channel = guild.get_channel(vid) if guild else None
        if not channel or guild.voice_client:
            return
        try:
            vc = await channel.connect(cls=ZorwynPlayer, self_deaf=True)
            vc.home = guild.get_channel(tid) or channel
            self._apply_247(vc)
        except Exception as exc:
            print(f"[music] 24/7 rejoin failed in {gid}: {exc}")

    async def disable_247(self, guild: discord.Guild):
        if self.keep.pop(guild.id, None) is not None and self.db:
            await self.db.execute("DELETE FROM music_247 WHERE guild_id=?", (guild.id,))
            await self.db.commit()
        vc = guild.voice_client
        if isinstance(vc, ZorwynPlayer):
            self._apply_247(vc)

    async def _record_play(self, player: ZorwynPlayer, track: wavelink.Playable):
        if not self.db:
            return
        secs = 0 if track.is_stream else _track_secs(track)
        await self.db.execute(
            "INSERT INTO music_plays (guild_id, user_id, title, author, seconds, played_at) VALUES (?,?,?,?,?,?)",
            (player.guild.id, _requester(track), track.title[:200], (track.author or "")[:100], secs, int(time.time())))
        await self.db.commit()

    # ---- lyrics ----
    async def lyrics_for(self, player: Optional[ZorwynPlayer], track: wavelink.Playable) -> Optional[lyr.Lyrics]:
        use_player = player if (player and player.current is not None
                                and player.current.identifier == track.identifier) else None
        try:
            return await lyr.get_lyrics(self.session, key=_track_key(track), title=track.title,
                                        author=track.author or "", duration_s=_track_secs(track), player=use_player)
        except Exception as exc:
            print(f"[music] lyrics lookup failed: {exc}")
            return None

    async def toggle_live(self, player: ZorwynPlayer, channel) -> bool:
        """Turns live lyrics on/off for this server. Returns True when now on."""
        gid = player.guild.id
        current = self.live.pop(gid, None)
        if current:
            await current.stop()
            return False
        if not player.current:
            return False
        live = self.live[gid] = LiveLyrics(self, player, channel)
        await live.start(player.current)
        return True

    # ---- plumbing ----
    async def _announce(self, player: ZorwynPlayer, track: wavelink.Playable):
        if not player.home:
            return
        await self._drop_np(player.guild.id)
        try:
            self.np_messages[player.guild.id] = await player.home.send(view=NowPlayingView(self, player, track))
        except discord.HTTPException:
            pass

    async def _drop_np(self, guild_id: int):
        msg = self.np_messages.pop(guild_id, None)
        if msg:
            try:
                await msg.delete()
            except discord.HTTPException:
                pass

    async def _say(self, player: Optional[ZorwynPlayer], text: str):
        if player and player.home:
            try:
                await player.home.send(view=_view(text))
            except discord.HTTPException:
                pass

    async def _drop_state(self, guild_id: int):
        await self._drop_np(guild_id)
        live = self.live.pop(guild_id, None)
        if live:
            await live.stop()
        task = self.alone.pop(guild_id, None)
        if task:
            task.cancel()

    async def stop_player(self, guild: discord.Guild):
        vc = guild.voice_client
        if isinstance(vc, ZorwynPlayer):
            vc.set_loop("off")
            vc.queue.clear()
            if vc.playing:
                await vc.skip(force=True)
        await self._drop_np(guild.id)
        live = self.live.pop(guild.id, None)
        if live:
            await live.stop()

    async def destroy(self, guild: discord.Guild):
        await self._drop_state(guild.id)
        vc = guild.voice_client
        if vc:
            try:
                if isinstance(vc, ZorwynPlayer):
                    vc.queue.clear()
                await vc.disconnect()
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)

    async def _voice_ctx(self, ctx: commands.Context, join: bool = True) -> Optional[ZorwynPlayer]:
        """Checks the author is in a voice channel and (optionally) joins it."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send(view=_view("\u274c Join a voice channel first."))
            return None
        channel = ctx.author.voice.channel
        vc = ctx.guild.voice_client
        if vc is not None and not isinstance(vc, ZorwynPlayer):   # a leftover non-Lavalink connection
            try:
                await vc.disconnect(force=True)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            vc = None
        if vc and vc.channel != channel:
            if vc.playing:
                await ctx.send(view=_view(f"\u274c I'm already playing in {vc.channel.mention}."))
                return None
            await vc.move_to(channel)
        elif not vc:
            if not join:
                await ctx.send(view=_view("\u274c I'm not in a voice channel."))
                return None
            if not lavalink_online():
                await ctx.send(view=_view("\u274c The music server (Lavalink) is not connected right now. Try again shortly."))
                return None
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.connect and perms.speak):
                await ctx.send(view=_view("\u274c I need **Connect** and **Speak** in that channel."))
                return None
            try:
                vc = await channel.connect(cls=ZorwynPlayer, self_deaf=True)
            except Exception as exc:
                await ctx.send(view=_view(f"\u274c Couldn't join the voice channel: {str(exc)[:120]}"))
                return None
        vc.home = ctx.channel
        self._apply_247(vc)
        return vc

    async def _same_channel(self, ctx) -> Optional[ZorwynPlayer]:
        return await self._voice_ctx(ctx, join=False)

    # ---- commands ----
    @commands.command(name="play", aliases=["p"])
    @commands.guild_only()
    @commands.cooldown(2, 5, commands.BucketType.user)
    async def play(self, ctx: commands.Context, *, query: str = ""):
        """Play a song (name or link) or add it to the queue."""
        if not query:
            vc = ctx.guild.voice_client
            if isinstance(vc, ZorwynPlayer) and vc.paused:
                return await self.resume(ctx)
            return await ctx.send(view=_view(f"Usage: `{ctx.prefix}play <song name or link>`"))
        if not lavalink_online():
            return await ctx.send(view=_view("\u274c The music server (Lavalink) is not connected right now."))
        player = await self._voice_ctx(ctx)
        if not player:
            return
        query = query.strip().strip("<>")
        prefixed = bool(re.match(r"^\w+search:", query))
        async with ctx.typing():
            try:
                result = await wavelink.Playable.search(query, source=None if prefixed else DEFAULT_SOURCE)
            except Exception as exc:
                msg = getattr(exc, "error", None) or str(exc)
                return await ctx.send(view=_view(f"\u274c Couldn't load that: {str(msg)[:200]}"))
        if not result:
            return await ctx.send(view=_view("\u274c Nothing found."))

        if isinstance(result, wavelink.Playlist):
            tracks = list(result.tracks)[:MAX_PLAYLIST]
            label = f"**{len(tracks)}** tracks from **{_esc(result.name)}**"
        else:
            tracks = [result[0]]
            label = f"**{_esc(tracks[0].title)}**"
        for t in tracks:
            t.extras = {"requester": ctx.author.id}

        async with player.lock:
            busy = player.playing
            player.queue.put(tracks)
            if not busy:
                first = player.queue.get()
                try:
                    await player.play(first, volume=player.vol_target)
                except Exception as exc:
                    return await ctx.send(view=_view(f"\u274c Couldn't start playback: {str(exc)[:150]}"))
        if busy:
            where = f"position {len(player.queue)}" if len(tracks) == 1 else f"{len(player.queue)} in queue"
            await ctx.send(view=_view(f"\u2705 Queued {label} \u2022 {where}"))
        elif len(tracks) > 1:
            await ctx.send(view=_view(f"\u2705 Added {label}."))

    @commands.command(name="join", aliases=["connect", "summon"])
    @commands.guild_only()
    async def join(self, ctx):
        """Make the bot join your voice channel."""
        if await self._voice_ctx(ctx):
            await ctx.send(view=_view(f"\u2705 Joined {ctx.author.voice.channel.mention}."))

    @commands.command(name="leave", aliases=["disconnect", "dc"])
    @commands.guild_only()
    async def leave(self, ctx):
        """Leave the voice channel and clear the queue."""
        if await self._same_channel(ctx):
            await self.disable_247(ctx.guild)
            await self.destroy(ctx.guild)
            await ctx.send(view=_view("\U0001f44b Disconnected."))

    @commands.command(name="pause")
    @commands.guild_only()
    async def pause(self, ctx):
        """Pause playback."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if not player.playing or player.paused:
            return await ctx.send(view=_view("\u274c Nothing is playing."))
        await player.pause(True)
        await ctx.send(view=_view("\u23f8\ufe0f Paused."))

    @commands.command(name="resume", aliases=["unpause"])
    @commands.guild_only()
    async def resume(self, ctx):
        """Resume playback."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if not player.paused:
            return await ctx.send(view=_view("\u274c Nothing is paused."))
        await player.pause(False)
        await ctx.send(view=_view("\u25b6\ufe0f Resumed."))

    @commands.command(name="skip", aliases=["s", "next"])
    @commands.guild_only()
    async def skip(self, ctx):
        """Skip the current song."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if not player.playing:
            return await ctx.send(view=_view("\u274c Nothing is playing."))
        await player.skip(force=True)
        await ctx.send(view=_view("\u23ed\ufe0f Skipped."))

    @commands.command(name="skipto", aliases=["jump"])
    @commands.guild_only()
    async def skipto(self, ctx, position: int):
        """Skip to a position in the queue."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if not 1 <= position <= len(player.queue):
            return await ctx.send(view=_view(f"\u274c Pick a position from 1 to {len(player.queue)}."))
        for _ in range(position - 1):
            player.queue.delete(0)
        await player.skip(force=True)
        await ctx.send(view=_view(f"\u23ed\ufe0f Skipped to position {position}."))

    @commands.command(name="stop")
    @commands.guild_only()
    async def stop(self, ctx):
        """Stop playback and clear the queue."""
        if await self._same_channel(ctx):
            await self.stop_player(ctx.guild)
            await ctx.send(view=_view("\u23f9\ufe0f Stopped and cleared the queue."))

    @commands.command(name="queue", aliases=["q"])
    @commands.guild_only()
    async def queue(self, ctx, page: int = 1):
        """Show the queue."""
        player = ctx.guild.voice_client
        if not isinstance(player, ZorwynPlayer) or (not player.current and not len(player.queue)):
            return await ctx.send(view=_view("The queue is empty."))
        upcoming = list(player.queue)
        per = 10
        pages = max(1, -(-len(upcoming) // per))
        page = min(max(1, page), pages)
        lines = []
        if player.current:
            lines.append(f"{E['PLAY']} **Now:** {_esc(player.current.title)} `{_fmt(_track_secs(player.current))}`")
        start = (page - 1) * per
        for i, t in enumerate(upcoming[start:start + per], start + 1):
            lines.append(f"`{i}.` {_esc(t.title)[:70]} `{_fmt(_track_secs(t))}`")
        total = sum(_track_secs(t) for t in upcoming)
        await ctx.send(view=_view(
            f"### {E['QUEUE']} Queue\n" + "\n".join(lines)
            + f"\n-# Page {page}/{pages} \u2022 {len(upcoming)} queued \u2022 {_fmt(total)} total \u2022 Loop: {player.loop_name}"))

    @commands.command(name="nowplaying", aliases=["now", "playing", "current"])
    @commands.guild_only()
    async def nowplaying(self, ctx):
        """Show the current song."""
        player = ctx.guild.voice_client
        if not isinstance(player, ZorwynPlayer) or not player.current:
            return await ctx.send(view=_view("\u274c Nothing is playing."))
        player.home = ctx.channel
        await self._announce(player, player.current)

    @commands.command(name="volume", aliases=["vol"])
    @commands.guild_only()
    async def volume(self, ctx, level: Optional[int] = None):
        """Set the volume (0-100)."""
        vc = ctx.guild.voice_client
        if level is None:
            cur = vc.vol_target if isinstance(vc, ZorwynPlayer) else DEFAULT_VOLUME
            return await ctx.send(view=_view(f"\U0001f50a Volume is **{cur}%**."))
        player = await self._same_channel(ctx)
        if not player:
            return
        level = max(0, min(100, level))
        player.vol_target = level
        await player.set_volume(level)   # Lavalink applies it instantly, no restart
        await ctx.send(view=_view(f"\U0001f50a Volume set to **{level}%**."))

    @commands.command(name="loop", aliases=["repeat"])
    @commands.guild_only()
    async def loop(self, ctx, mode: Optional[str] = None):
        """Loop: off, track or queue (no argument cycles)."""
        player = await self._same_channel(ctx)
        if not player:
            return
        order = ["off", "track", "queue"]
        if mode is None:
            name = order[(order.index(player.loop_name) + 1) % 3]
        else:
            name = {"song": "track", "one": "track", "current": "track", "all": "queue",
                    "none": "off"}.get(mode.lower(), mode.lower())
            if name not in order:
                return await ctx.send(view=_view("Use `off`, `track` or `queue`."))
        player.set_loop(name)
        await ctx.send(view=_view(f"\U0001f501 Loop: **{name}**."))

    @commands.command(name="shuffle", aliases=["mix"])
    @commands.guild_only()
    async def shuffle(self, ctx):
        """Shuffle the queue."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if len(player.queue) < 2:
            return await ctx.send(view=_view("\u274c Need at least 2 queued songs."))
        player.queue.shuffle()
        await ctx.send(view=_view("\U0001f500 Queue shuffled."))

    @commands.command(name="removesong", aliases=["rmsong", "qremove"])
    @commands.guild_only()
    async def removesong(self, ctx, position: int):
        """Remove a song from the queue by position."""
        player = await self._same_channel(ctx)
        if not player:
            return
        if not 1 <= position <= len(player.queue):
            return await ctx.send(view=_view(f"\u274c Pick a position from 1 to {len(player.queue)}."))
        t = list(player.queue)[position - 1]
        player.queue.delete(position - 1)
        await ctx.send(view=_view(f"\U0001f5d1\ufe0f Removed **{_esc(t.title)}**."))

    @commands.command(name="clearqueue", aliases=["qclear", "cq"])
    @commands.guild_only()
    async def clearqueue(self, ctx):
        """Clear the queue (keeps the current song)."""
        player = await self._same_channel(ctx)
        if not player:
            return
        n = len(player.queue)
        player.queue.clear()
        await ctx.send(view=_view(f"\U0001f9f9 Cleared **{n}** song(s)."))

    @commands.command(name="seek")
    @commands.guild_only()
    async def seek(self, ctx, *, position: str):
        """Jump to a time in the current song, e.g. 90 or 1:30."""
        player = await self._same_channel(ctx)
        if not player:
            return
        t = player.current
        if not t:
            return await ctx.send(view=_view("\u274c Nothing is playing."))
        if t.is_stream or not t.is_seekable:
            return await ctx.send(view=_view("\u274c This track can't be seeked."))
        secs = _parse_time(position)
        if secs is None:
            return await ctx.send(view=_view("\u274c Use seconds or `mm:ss`, e.g. `90` or `1:30`."))
        if secs >= _track_secs(t):
            return await ctx.send(view=_view(f"\u274c That song is only {_fmt(_track_secs(t))} long."))
        await player.seek(secs * 1000)
        await ctx.send(view=_view(f"\u23e9 Jumped to `{_fmt(secs)}`."))

    @commands.command(name="247", aliases=["24/7", "stay"])
    @commands.guild_only()
    @commands.has_permissions(manage_guild=True)
    async def twentyfour_seven(self, ctx):
        """Stay in your voice channel 24/7 (toggle). Needs Manage Server."""
        gid = ctx.guild.id
        if gid in self.keep:
            await self.disable_247(ctx.guild)
            vc = ctx.guild.voice_client
            if isinstance(vc, ZorwynPlayer) and not vc.playing:
                await self.destroy(ctx.guild)
            return await ctx.send(view=_view("\U0001f319 24/7 mode **off**. I'll leave when idle again."))
        player = await self._voice_ctx(ctx)
        if not player:
            return
        self.keep[gid] = (player.channel.id, ctx.channel.id)
        await self.db.execute("INSERT OR REPLACE INTO music_247 (guild_id, channel_id, text_id) VALUES (?,?,?)",
                              (gid, player.channel.id, ctx.channel.id))
        await self.db.commit()
        self._apply_247(player)
        await ctx.send(view=_view(f"\U0001f319 24/7 mode **on**. I'll stay in {player.channel.mention} and rejoin after restarts.\n"
                                  f"-# Use `{ctx.prefix}247` again or `{ctx.prefix}leave` to turn it off."))

    @commands.command(name="musicstats", aliases=["mstats", "mstat"])
    @commands.guild_only()
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def musicstats(self, ctx):
        """Music stats for this server plus the Lavalink node."""
        async def rows(sql, args=()):
            async with self.db.execute(sql, args) as cur:
                return await cur.fetchall()

        gid = ctx.guild.id
        total, secs, listeners = (await rows(
            "SELECT COUNT(*), COALESCE(SUM(seconds),0), COUNT(DISTINCT user_id) FROM music_plays WHERE guild_id=?", (gid,)))[0]
        week = (await rows("SELECT COUNT(*) FROM music_plays WHERE guild_id=? AND played_at>?",
                           (gid, int(time.time()) - 7 * 86400)))[0][0]
        top_songs = await rows("SELECT title, author, COUNT(*) c FROM music_plays WHERE guild_id=? "
                               "GROUP BY title, author ORDER BY c DESC LIMIT 5", (gid,))
        top_users = await rows("SELECT user_id, COUNT(*) c FROM music_plays WHERE guild_id=? AND user_id!=0 "
                               "GROUP BY user_id ORDER BY c DESC LIMIT 5", (gid,))
        all_plays = (await rows("SELECT COUNT(*) FROM music_plays"))[0][0]
        active = sum(1 for g in self.bot.guilds if isinstance(g.voice_client, ZorwynPlayer) and g.voice_client.playing)

        out = [f"### {E['MUSIC']} Music stats",
               f"**{total}** songs played \u2022 **{_fmt(secs)}** of music \u2022 **{listeners}** requesters \u2022 **{week}** in the last 7 days"]
        if top_songs:
            out.append("**Top songs**\n" + "\n".join(
                f"`{i}.` {_esc(t)[:55]} \u2022 {_esc(a)[:25]} \u2022 {c}x" for i, (t, a, c) in enumerate(top_songs, 1)))
        if top_users:
            out.append("**Top requesters**\n" + "\n".join(
                f"`{i}.` <@{u}> \u2022 {c} songs" for i, (u, c) in enumerate(top_users, 1)))
        if not total:
            out.append("No songs played here yet.")
        out.append(f"**This bot**\n{all_plays} songs played in total \u2022 {active} server(s) playing now \u2022 {len(self.keep)} in 24/7 mode")

        node_line = "Lavalink: **offline**"
        try:
            node = next(n for n in wavelink.Pool.nodes.values() if n.status is wavelink.NodeStatus.CONNECTED)
            st = await node.fetch_stats()
            up = int(getattr(st, "uptime", 0) // 1000)
            mem = getattr(st, "memory", None)
            cpu = getattr(st, "cpu", None)
            node_line = (f"Lavalink: **online** \u2022 {getattr(st, 'playing_players', 0)}/{getattr(st, 'players', 0)} playing"
                         f" \u2022 uptime {up // 86400}d {up % 86400 // 3600}h"
                         + (f" \u2022 RAM {getattr(mem, 'used', 0) // 1048576} MB" if mem else "")
                         + (f" \u2022 CPU {getattr(cpu, 'lavalink_load', 0) * 100:.1f}%" if cpu else ""))
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        out.append(f"**Node**\n{node_line}\n-# {_esc(LAVALINK_URI)}")
        await ctx.send(view=_view("\n".join(out)))

    # ---- lyrics commands ----
    @commands.command(name="lyrics", aliases=["ly"])
    @commands.guild_only()
    @commands.cooldown(2, 8, commands.BucketType.user)
    async def lyrics(self, ctx, *, query: str = ""):
        """Show the lyrics of the current song, or search by name."""
        async with ctx.typing():
            if query:
                found = await lyr.lrclib_search_query(self.session, query)
            else:
                player = ctx.guild.voice_client
                if not isinstance(player, ZorwynPlayer) or not player.current:
                    return await ctx.send(view=_view(
                        f"\u274c Nothing is playing. Use `{ctx.prefix}lyrics <song name>` to search."))
                found = await self.lyrics_for(player, player.current)
        if not found:
            return await ctx.send(view=_view("\u274c No lyrics found for that song."))
        await ctx.send(view=LyricsPages(found))

    @commands.command(name="livelyrics", aliases=["ll", "synclyrics", "karaoke"])
    @commands.guild_only()
    async def livelyrics(self, ctx, mode: Optional[str] = None):
        """Synced lyrics that follow the song. Run again to turn off."""
        player = await self._same_channel(ctx)
        if not player:
            return
        on = ctx.guild.id in self.live
        if mode and mode.lower() in ("off", "stop", "disable"):
            if on:
                await self.toggle_live(player, ctx.channel)
            return await ctx.send(view=_view("\U0001f3a4 Live lyrics turned **off**."))
        if on and not mode:
            await self.toggle_live(player, ctx.channel)
            return await ctx.send(view=_view("\U0001f3a4 Live lyrics turned **off**."))
        if not player.current:
            return await ctx.send(view=_view("\u274c Nothing is playing."))
        if on:
            await self.toggle_live(player, ctx.channel)   # restart in this channel
        await self.toggle_live(player, ctx.channel)

    # ---- Lavalink events ----
    @commands.Cog.listener()
    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
        player = payload.player
        if not isinstance(player, ZorwynPlayer):
            return
        await self._announce(player, payload.track)
        try:
            await self._record_play(player, payload.track)
        except Exception as exc:
            print(f"[music] stats write failed: {exc}")
        live = self.live.get(player.guild.id)
        if live:
            await live.start(payload.track)

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
        player = payload.player
        if not isinstance(player, ZorwynPlayer):
            return
        await asyncio.sleep(1.0)   # give autoplay a moment to start the next song
        if not player.connected or player.playing:
            return
        gid = player.guild.id
        await self._drop_np(gid)
        live = self.live.pop(gid, None)
        if live:
            await live.stop()

    @commands.Cog.listener()
    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload):
        player = payload.player
        if isinstance(player, ZorwynPlayer):
            reason = (payload.exception or {}).get("message", "unknown error")
            await self._say(player, f"\u274c Couldn't play **{_esc(payload.track.title)}**: {str(reason)[:150]}")

    @commands.Cog.listener()
    async def on_wavelink_track_stuck(self, payload: wavelink.TrackStuckEventPayload):
        player = payload.player
        if isinstance(player, ZorwynPlayer):
            await self._say(player, f"\u26a0\ufe0f **{_esc(payload.track.title)}** got stuck, skipping.")
            await player.skip(force=True)

    @commands.Cog.listener()
    async def on_wavelink_inactive_player(self, player: wavelink.Player):
        if isinstance(player, ZorwynPlayer) and player.guild.id not in self.keep:
            await self.destroy(player.guild)

    # ---- housekeeping ----
    async def _leave_if_alone(self, guild_id: int, seconds: int):
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            return
        guild = self.bot.get_guild(guild_id)
        vc = guild.voice_client if guild else None
        if (isinstance(vc, ZorwynPlayer) and guild_id not in self.keep and vc.channel
                and not [m for m in vc.channel.members if not m.bot]):
            await self.destroy(guild)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        guild = member.guild
        if member.id == self.bot.user.id:
            if before.channel and not after.channel:   # kicked / disconnected
                await self._drop_state(guild.id)
                if guild.id in self.keep and not self._closing:   # 24/7: come back
                    vid, tid = self.keep[guild.id]
                    await asyncio.sleep(5)
                    if guild.id in self.keep and not self._closing:
                        await self._rejoin(guild.id, vid, tid)
            return
        vc = guild.voice_client
        if not isinstance(vc, ZorwynPlayer) or not vc.channel:
            return
        if before.channel == vc.channel and not [m for m in vc.channel.members if not m.bot]:
            old = self.alone.pop(guild.id, None)
            if old:
                old.cancel()
            self.alone[guild.id] = asyncio.create_task(self._leave_if_alone(guild.id, 60))
        elif after.channel == vc.channel and not member.bot:
            task = self.alone.pop(guild.id, None)
            if task:
                task.cancel()


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
