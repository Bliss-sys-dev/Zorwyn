"""
Music Panel - one control panel for the music player (works on top of cogs/music.py, which stays as it is).

`/music` (or `!music`) posts a panel in the channel:
  - Search button: type a song name, pick one of the results, it plays in your voice channel
    (the bot joins you automatically). Links and playlists work too.
  - Now playing card with pause/resume, skip, stop, loop, shuffle, volume and lyrics buttons.
  - "Up next" dropdown: pick a queued song to jump straight to it.

The panel updates itself when the song changes. While a panel is open in a server, the plain
"Now Playing" message of the Music cog is replaced by the panel (so you never get two cards).
"""
from __future__ import annotations

import logging as _logging
import asyncio
import re
from typing import Optional

import discord
import wavelink
from discord import ui
from discord.ext import commands

from cogs.music import (
    ACCENT, DEFAULT_SOURCE, MAX_PLAYLIST, LyricsPages, ZorwynPlayer,
    _esc, _fmt, _track_secs, _view, lavalink_online, now_playing_text,
)
from vision.emojis import partial

VOL_STEP = 10
PICK_COUNT = 8


# --------------------------------------------------------------------------- #
#  Search popup
# --------------------------------------------------------------------------- #
class SearchModal(ui.Modal, title="Search music"):
    query = ui.TextInput(
        label="Song name or link",
        placeholder="e.g. Tum Hi Ho, or a YouTube / Spotify link",
        max_length=200,
    )

    def __init__(self, cog: "MusicPanelCog"):
        super().__init__(timeout=300)
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.handle_query(interaction, str(self.query.value))


# --------------------------------------------------------------------------- #
#  The panel
# --------------------------------------------------------------------------- #
class MusicPanel(ui.LayoutView):
    def __init__(self, cog: "MusicPanelCog", guild: discord.Guild):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild = guild
        self._build()

    # -- layout --
    def _build(self):
        vc = self.guild.voice_client
        player = vc if isinstance(vc, ZorwynPlayer) else None
        track = player.current if player else None

        if track:
            text = ui.TextDisplay(now_playing_text(player, track))
            art = track.artwork or ""
            head = (ui.Section(text, accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=art)))
                    if art.startswith("http") else text)
        else:
            head = ui.TextDisplay(
                "### \U0001f3b5 Music Panel\n"
                "Nothing is playing right now.\n"
                "-# Join a voice channel, press **Search** and pick a song. I'll join you."
            )

        def btn(label, cb, style=discord.ButtonStyle.secondary, emoji=None, disabled=False):
            b = ui.Button(label=label, style=style, emoji=emoji, disabled=disabled)
            b.callback = cb
            return b

        paused = bool(player and player.paused)
        row1 = ui.ActionRow(
            btn("Search", self.on_search, discord.ButtonStyle.primary, "\U0001f50d"),
            btn("Resume" if paused else "Pause", self.on_toggle, emoji=partial("PLAY") if paused else partial("PAUSE"),
                disabled=track is None),
            btn("Skip", self.on_skip, emoji=partial("SKIP"), disabled=track is None),
            btn("Stop", self.on_stop, discord.ButtonStyle.danger, partial("STOP"), disabled=track is None),
        )
        loop_name = player.loop_name if player else "off"
        row2 = ui.ActionRow(
            btn(f"Loop: {loop_name}", self.on_loop, emoji=partial("LOOP"), disabled=player is None),
            btn("Shuffle", self.on_shuffle, emoji=partial("SHUFFLE"), disabled=player is None or len(player.queue) < 2),
            btn("Vol -", self.on_vol_down, emoji=partial("VOLUME_DOWN"), disabled=player is None),
            btn("Vol +", self.on_vol_up, emoji=partial("VOLUME"), disabled=player is None),
            btn("Lyrics", self.on_lyrics, emoji=partial("MUSIC"), disabled=track is None),
        )

        items = [head, ui.Separator(), row1, row2]

        upcoming = list(player.queue)[:25] if player else []
        if upcoming:
            options = [
                discord.SelectOption(
                    label=f"{i}. {t.title}"[:100],
                    description=f"{t.author or 'Unknown'} \u2022 {'LIVE' if t.is_stream else _fmt(_track_secs(t))}"[:100],
                    value=str(i - 1),
                )
                for i, t in enumerate(upcoming, 1)
            ]
            select = ui.Select(placeholder=f"Up next ({len(player.queue)} queued), pick one to jump to it",
                               options=options)
            select.callback = self.on_jump
            items += [ui.Separator(visible=False), ui.ActionRow(select)]

        self.add_item(ui.Container(*items, accent_color=ACCENT))

    async def _redraw(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=MusicPanel(self.cog, self.guild))

    # -- guard --
    async def _guard(self, interaction: discord.Interaction) -> Optional[ZorwynPlayer]:
        vc = interaction.guild.voice_client
        if not isinstance(vc, ZorwynPlayer) or not vc.connected:
            await interaction.response.send_message("I'm not in a voice channel. Use **Search** to start.", ephemeral=True)
            return None
        user_vc = getattr(getattr(interaction.user, "voice", None), "channel", None)
        if user_vc != vc.channel:
            await interaction.response.send_message("Join my voice channel to use the controls.", ephemeral=True)
            return None
        return vc

    # -- buttons --
    async def on_search(self, interaction: discord.Interaction):
        await interaction.response.send_modal(SearchModal(self.cog))

    async def on_toggle(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if player:
            await player.pause(not player.paused)
            await self._redraw(interaction)

    async def on_skip(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if player:
            await interaction.response.defer()
            await player.skip(force=True)   # the panel redraws itself on the next track event

    async def on_stop(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if player:
            await interaction.response.defer()
            await self.cog.music.stop_player(self.guild)
            await asyncio.sleep(1.0)
            await self.cog.refresh(self.guild.id)

    async def on_loop(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if player:
            order = ["off", "track", "queue"]
            player.set_loop(order[(order.index(player.loop_name) + 1) % 3])
            await self._redraw(interaction)

    async def on_shuffle(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if player:
            player.queue.shuffle()
            await self._redraw(interaction)

    async def _volume(self, interaction: discord.Interaction, delta: int):
        player = await self._guard(interaction)
        if player:
            player.vol_target = max(0, min(100, player.vol_target + delta))
            await player.set_volume(player.vol_target)
            await self._redraw(interaction)

    async def on_vol_down(self, interaction: discord.Interaction):
        await self._volume(interaction, -VOL_STEP)

    async def on_vol_up(self, interaction: discord.Interaction):
        await self._volume(interaction, VOL_STEP)

    async def on_lyrics(self, interaction: discord.Interaction):
        vc = interaction.guild.voice_client
        track = vc.current if isinstance(vc, ZorwynPlayer) else None
        if track is None:
            return await interaction.response.send_message("Nothing is playing.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        found = await self.cog.music.lyrics_for(vc, track)
        if not found:
            return await interaction.followup.send("No lyrics found for this song.", ephemeral=True)
        await interaction.followup.send(view=LyricsPages(found), ephemeral=True)

    async def on_jump(self, interaction: discord.Interaction):
        player = await self._guard(interaction)
        if not player:
            return
        position = int(interaction.data["values"][0]) + 1
        if not 1 <= position <= len(player.queue):
            return await self._redraw(interaction)   # queue changed meanwhile
        await interaction.response.defer()
        for _ in range(position - 1):
            player.queue.delete(0)
        await player.skip(force=True)


# --------------------------------------------------------------------------- #
#  Cog
# --------------------------------------------------------------------------- #
class MusicPanelCog(commands.Cog):
    """Search + control panel for the music player."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.panels: dict[int, discord.Message] = {}
        self._orig_announce = None

    @property
    def music(self):
        return self.bot.get_cog("Music")

    # -- keep the old "Now Playing" card from appearing next to a panel --
    def _hook(self):
        music = self.music
        if music is None or self._orig_announce is not None:
            return
        self._orig_announce = music._announce

        async def announce(player, track):
            if player.guild.id in self.panels:
                await self.refresh(player.guild.id)
            else:
                await self._orig_announce(player, track)

        music._announce = announce

    async def cog_unload(self):
        music = self.music
        if music is not None:
            music.__dict__.pop("_announce", None)   # back to the normal method
        self._orig_announce = None

    # -- panel updates --
    async def refresh(self, guild_id: int):
        msg = self.panels.get(guild_id)
        guild = self.bot.get_guild(guild_id)
        if not msg or not guild:
            return
        try:
            await msg.edit(view=MusicPanel(self, guild))
        except discord.NotFound:
            self.panels.pop(guild_id, None)
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
        if payload.player and payload.player.guild.id in self.panels:
            await self.refresh(payload.player.guild.id)

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
        if payload.player and payload.player.guild.id in self.panels:
            await asyncio.sleep(1.5)   # let the next song start first
            await self.refresh(payload.player.guild.id)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.id == self.bot.user.id and before.channel and not after.channel \
                and member.guild.id in self.panels:
            await asyncio.sleep(1.0)
            await self.refresh(member.guild.id)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        self.panels.pop(guild.id, None)

    # -- command --
    @commands.hybrid_command(name="music", aliases=["mp", "studio"], description="Open the music panel.")
    @commands.guild_only()
    @commands.cooldown(2, 10, commands.BucketType.guild)
    async def music_cmd(self, ctx: commands.Context):
        """Open the music panel: search songs and control playback with buttons."""
        self._hook()
        if self.music is None:
            return await ctx.send(view=_view("\u274c The music system isn't loaded."), ephemeral=True)
        if not lavalink_online():
            return await ctx.send(view=_view("\u274c The music server (Lavalink) is not connected right now."),
                                  ephemeral=True)

        old = self.panels.pop(ctx.guild.id, None)
        if old:
            try:
                await old.delete()
            except discord.HTTPException:
                pass
        vc = ctx.guild.voice_client
        if isinstance(vc, ZorwynPlayer):
            vc.home = ctx.channel

        # always post in the channel (slash replies expire after 15 minutes and could not be edited later)
        self.panels[ctx.guild.id] = await ctx.channel.send(view=MusicPanel(self, ctx.guild))
        if ctx.interaction:
            await ctx.send("Panel opened.", ephemeral=True)

    # -- search / play --
    async def ensure_player(self, interaction: discord.Interaction) -> Optional[ZorwynPlayer]:
        """Joins the user's voice channel when needed. Replies with the reason when it can't."""
        async def fail(text: str):
            await interaction.followup.send(view=_view(text), ephemeral=True)
            return None

        channel = getattr(getattr(interaction.user, "voice", None), "channel", None)
        if channel is None:
            return await fail("\u274c Join a voice channel first.")

        guild = interaction.guild
        vc = guild.voice_client
        if vc is not None and not isinstance(vc, ZorwynPlayer):   # leftover non-Lavalink connection
            try:
                await vc.disconnect(force=True)
            except Exception:
                _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
            vc = None
        if vc and vc.channel != channel:
            if vc.playing:
                return await fail(f"\u274c I'm already playing in {vc.channel.mention}.")
            await vc.move_to(channel)
        elif not vc:
            if not lavalink_online():
                return await fail("\u274c The music server (Lavalink) is not connected right now.")
            perms = channel.permissions_for(guild.me)
            if not (perms.connect and perms.speak):
                return await fail("\u274c I need **Connect** and **Speak** in that channel.")
            try:
                vc = await channel.connect(cls=ZorwynPlayer, self_deaf=True)
            except Exception as exc:
                return await fail(f"\u274c Couldn't join the voice channel: {str(exc)[:120]}")

        vc.home = interaction.channel
        if self.music:
            self.music._apply_247(vc)
        return vc

    async def enqueue(self, interaction: discord.Interaction, tracks: list) -> bool:
        player = await self.ensure_player(interaction)
        if not player:
            return False
        for t in tracks:
            t.extras = {"requester": interaction.user.id}
        async with player.lock:
            busy = player.playing
            player.queue.put(tracks)
            if not busy:
                first = player.queue.get()
                try:
                    await player.play(first, volume=player.vol_target)
                except Exception as exc:
                    await interaction.followup.send(
                        view=_view(f"\u274c Couldn't start playback: {str(exc)[:150]}"), ephemeral=True)
                    return False
        await self.refresh(interaction.guild.id)
        return True

    async def handle_query(self, interaction: discord.Interaction, query: str):
        """Called after the search popup was submitted (the interaction is already deferred)."""
        query = query.strip().strip("<>")
        if not query:
            return await interaction.followup.send(view=_view("\u274c Type a song name or link."), ephemeral=True)
        if not lavalink_online():
            return await interaction.followup.send(
                view=_view("\u274c The music server (Lavalink) is not connected right now."), ephemeral=True)

        is_link = query.startswith(("http://", "https://"))
        prefixed = bool(re.match(r"^\w+search:", query))
        try:
            result = await wavelink.Playable.search(query, source=None if (is_link or prefixed) else DEFAULT_SOURCE)
        except Exception as exc:
            msg = getattr(exc, "error", None) or str(exc)
            return await interaction.followup.send(view=_view(f"\u274c Couldn't load that: {str(msg)[:200]}"),
                                                   ephemeral=True)
        if not result:
            return await interaction.followup.send(view=_view("\u274c Nothing found."), ephemeral=True)

        # playlist -> queue it, link / prefixed search -> first result
        if isinstance(result, wavelink.Playlist):
            tracks = list(result.tracks)[:MAX_PLAYLIST]
            label = f"**{len(tracks)}** tracks from **{_esc(result.name)}**"
        elif is_link or prefixed:
            tracks = [result[0]]
            label = f"**{_esc(tracks[0].title)}**"
        else:
            return await self._show_results(interaction, query, list(result)[:PICK_COUNT])

        if await self.enqueue(interaction, tracks):
            await interaction.followup.send(view=_view(f"\u2705 Added {label}."), ephemeral=True)

    async def _show_results(self, interaction: discord.Interaction, query: str, results: list):
        lines = [
            f"`{i}.` **{_esc(t.title)[:60]}** \u2022 {_esc(t.author or 'Unknown')[:30]} "
            f"`{'LIVE' if t.is_stream else _fmt(_track_secs(t))}`"
            for i, t in enumerate(results, 1)
        ]
        options = [
            discord.SelectOption(
                label=f"{i}. {t.title}"[:100],
                description=f"{t.author or 'Unknown'} \u2022 {'LIVE' if t.is_stream else _fmt(_track_secs(t))}"[:100],
                value=str(i - 1),
            )
            for i, t in enumerate(results, 1)
        ]
        select = ui.Select(placeholder="Pick a song to play...", options=options)

        async def picked(inter: discord.Interaction):
            track = results[int(select.values[0])]
            await inter.response.defer()
            if await self.enqueue(inter, [track]):
                await inter.edit_original_response(view=_view(f"\u2705 Added **{_esc(track.title)}**."))

        select.callback = picked
        view = ui.LayoutView(timeout=120)
        view.add_item(ui.Container(
            ui.TextDisplay(f"### \U0001f50d Results for {_esc(query)[:80]}\n" + "\n".join(lines)),
            ui.Separator(visible=False),
            ui.ActionRow(select),
            accent_color=ACCENT,
        ))
        await interaction.followup.send(view=view, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(MusicPanelCog(bot))
