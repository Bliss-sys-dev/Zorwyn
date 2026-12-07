"""
Container Builder (premium) - build and send Components V2 containers from inside Discord.

An original implementation for this bot. You pick components from a menu, fill them in with
pop-up forms, see a live preview, and send the result to a channel. Requires the server to have
premium (or the user to be the bot developer).
"""
from __future__ import annotations

import copy
from typing import Optional

import discord
from discord import ui
from discord.ext import commands

from vision.emojis import E
from utils.config import OWNER_IDS
from utils.custom_emoji import emojify

ACCENT = discord.Colour(0x000000)
MAX_WEIGHT = 20      # Discord allows 40 components per message, the control panel uses about 18
MAX_TEXT = 3200      # Discord allows 4000 characters of text per message, the panel uses some
SNIP = 38

COLORS = {
    "none": ("No accent", None), "violet": ("Violet", 0x8B5CF6), "blue": ("Blue", 0x3B82F6),
    "green": ("Green", 0x22C55E), "yellow": ("Yellow", 0xEAB308), "orange": ("Orange", 0xF97316),
    "red": ("Red", 0xEF4444), "pink": ("Pink", 0xEC4899), "black": ("Black", 0x000000),
}


# ---------------------------------------------------------------- state helpers
def _weight(item: dict) -> int:
    kind = item["type"]
    if kind == "section":
        return 3
    if kind == "gallery":
        return 1 + len(item["urls"])
    if kind == "buttons":
        return 1 + len(item["items"])
    return 1


def _text_len(item: dict) -> int:
    return len(item.get("content", ""))


def check_limits(items: list[dict]) -> Optional[str]:
    if sum(_weight(i) for i in items) > MAX_WEIGHT:
        return "The container is full. Remove something before adding more."
    if sum(_text_len(i) for i in items) > MAX_TEXT:
        return f"Too much text. A message can hold about {MAX_TEXT} characters here."
    return None


def _is_url(value: str) -> bool:
    return value.startswith(("https://", "http://")) and " " not in value and len(value) <= 1000


def _describe(item: dict) -> tuple[str, str]:
    kind = item["type"]
    if kind == "text":
        return "Text", item["content"]
    if kind == "section":
        return "Section", item["content"]
    if kind == "sep":
        return "Separator", "large gap" if item.get("large") else "small gap"
    if kind == "gallery":
        return "Gallery", f"{len(item['urls'])} image(s)"
    return "Buttons", ", ".join(b["label"] for b in item["items"])


def build_container(items: list[dict], accent: Optional[int]) -> ui.Container:
    children: list = []
    for it in items:
        kind = it["type"]
        if kind == "text":
            children.append(ui.TextDisplay(it["content"]))
        elif kind == "sep":
            children.append(ui.Separator(
                visible=True,
                spacing=discord.SeparatorSpacing.large if it.get("large") else discord.SeparatorSpacing.small))
        elif kind == "section":
            children.append(ui.Section(ui.TextDisplay(it["content"]),
                                       accessory=ui.Thumbnail(media=discord.UnfurledMediaItem(url=it["thumb"]))))
        elif kind == "gallery":
            children.append(ui.MediaGallery(*[discord.MediaGalleryItem(media=u) for u in it["urls"]]))
        elif kind == "buttons":
            children.append(ui.ActionRow(*[
                ui.Button(label=b["label"], style=discord.ButtonStyle.link, url=b["url"]) for b in it["items"]]))
    if not children:
        children.append(ui.TextDisplay("*Your container is empty. Add a component below.*"))
    return ui.Container(*children, accent_color=discord.Colour(accent) if accent is not None else None)


def _plain_view(text: str) -> ui.LayoutView:
    v = ui.LayoutView(timeout=None)
    v.add_item(ui.Container(ui.TextDisplay(emojify(text)), accent_color=ACCENT))
    return v


async def premium_ok(bot: commands.Bot, guild: discord.Guild, user_id: int) -> bool:
    if user_id in OWNER_IDS:
        return True
    cog = bot.get_cog("Premium")
    return bool(cog and await cog.is_premium(guild.id))


def premium_required_view(prefix: str) -> ui.LayoutView:
    return _plain_view(
        f"{E['PREMIUM']} **Premium required**\n"
        "The Container Builder is a premium feature and this server is not premium.\n"
        f"If you have a premium slot, use `{prefix}activate` in this server. "
        f"Check `{prefix}premium` for details.")


# ---------------------------------------------------------------- modals
class _BaseModal(ui.Modal):
    def __init__(self, builder: "BuilderView", index: Optional[int] = None):
        super().__init__()
        self.builder = builder
        self.index = index  # None = add new, number = edit that item

    async def finish(self, interaction: discord.Interaction, item: dict):
        await self.builder.apply(interaction, item, self.index)


class TextModal(_BaseModal, title="Text"):
    def __init__(self, builder, index=None, default: str = ""):
        super().__init__(builder, index)
        self.content = ui.TextInput(label="Text (markdown works)", style=discord.TextStyle.paragraph,
                                    max_length=2000, placeholder="# Heading\nSome **bold** text...",
                                    default=default or None)
        self.add_item(self.content)

    async def on_submit(self, interaction: discord.Interaction):
        await self.finish(interaction, {"type": "text", "content": self.content.value.strip()})


class SectionModal(_BaseModal, title="Section with thumbnail"):
    def __init__(self, builder, index=None, item: Optional[dict] = None):
        super().__init__(builder, index)
        self.content = ui.TextInput(label="Text", style=discord.TextStyle.paragraph, max_length=1500,
                                    default=item["content"] if item else None)
        self.thumb = ui.TextInput(label="Thumbnail image URL (https://...)", max_length=1000,
                                  default=item["thumb"] if item else None)
        self.add_item(self.content)
        self.add_item(self.thumb)

    async def on_submit(self, interaction: discord.Interaction):
        thumb = self.thumb.value.strip()
        if not _is_url(thumb):
            return await self.builder.reject(interaction, "The thumbnail must be a link starting with https://")
        await self.finish(interaction, {"type": "section", "content": self.content.value.strip(), "thumb": thumb})


class GalleryModal(_BaseModal, title="Media gallery"):
    def __init__(self, builder, index=None, item: Optional[dict] = None):
        super().__init__(builder, index)
        self.urls = ui.TextInput(label="Image URLs, one per line (max 6)", style=discord.TextStyle.paragraph,
                                 max_length=2000, default="\n".join(item["urls"]) if item else None)
        self.add_item(self.urls)

    async def on_submit(self, interaction: discord.Interaction):
        urls = [u.strip() for u in self.urls.value.splitlines() if u.strip()]
        if not urls or len(urls) > 6 or not all(_is_url(u) for u in urls):
            return await self.builder.reject(interaction, "Give 1 to 6 image links, one per line, starting with https://")
        await self.finish(interaction, {"type": "gallery", "urls": urls})


class ButtonsModal(_BaseModal, title="Link buttons"):
    def __init__(self, builder, index=None, item: Optional[dict] = None):
        super().__init__(builder, index)
        self.lines = ui.TextInput(
            label="One per line: Label | https://link (max 5)", style=discord.TextStyle.paragraph, max_length=1500,
            placeholder="Website | https://example.com\nDocs | https://example.com/docs",
            default="\n".join(f"{b['label']} | {b['url']}" for b in item["items"]) if item else None)
        self.add_item(self.lines)

    async def on_submit(self, interaction: discord.Interaction):
        buttons = []
        for line in self.lines.value.splitlines():
            if not line.strip():
                continue
            label, sep, url = line.partition("|")
            label, url = label.strip(), url.strip()
            if not sep or not label or len(label) > 80 or not _is_url(url):
                return await self.builder.reject(interaction, f"Bad line: `{line[:60]}`. Use `Label | https://link`.")
            buttons.append({"label": label, "url": url})
        if not 1 <= len(buttons) <= 5:
            return await self.builder.reject(interaction, "Give between 1 and 5 buttons.")
        await self.finish(interaction, {"type": "buttons", "items": buttons})


# ---------------------------------------------------------------- the builder
class BuilderView(ui.LayoutView):
    def __init__(self, cog: "ContainerBuilder", ctx: commands.Context):
        super().__init__(timeout=600)
        self.cog, self.ctx = cog, ctx
        self.author_id = ctx.author.id
        self.items: list[dict] = []
        self.accent: Optional[int] = 0x8B5CF6
        self.sel: Optional[int] = None
        self.message: Optional[discord.Message] = None
        self.rebuild()

    # ----- layout -----
    def rebuild(self):
        self.clear_items()
        self.add_item(build_container(self.items, self.accent))

        add = ui.Select(placeholder="Add a component...", options=[
            discord.SelectOption(label="Text", value="text", description="Markdown text"),
            discord.SelectOption(label="Separator", value="sep", description="A thin dividing line"),
            discord.SelectOption(label="Large separator", value="sep_large", description="A divider with a bigger gap"),
            discord.SelectOption(label="Section + thumbnail", value="section", description="Text with a small image"),
            discord.SelectOption(label="Media gallery", value="gallery", description="Up to 6 images"),
            discord.SelectOption(label="Link buttons", value="buttons", description="Up to 5 link buttons"),
        ])
        add.callback = self.on_add

        if self.items:
            opts = []
            for i, it in enumerate(self.items):
                name, snippet = _describe(it)
                snippet = " ".join(snippet.split())
                opts.append(discord.SelectOption(
                    label=f"{i + 1}. {name}: {snippet}"[:100] if snippet else f"{i + 1}. {name}",
                    value=str(i), default=(i == self.sel)))
            pick = ui.Select(placeholder="Choose a component to edit...", options=opts[:25])
        else:
            pick = ui.Select(placeholder="No components yet", disabled=True,
                             options=[discord.SelectOption(label="Nothing to choose", value="-")])
        pick.callback = self.on_pick

        has = self.sel is not None and self.sel < len(self.items)

        def btn(label, cb, style=discord.ButtonStyle.secondary, disabled=False, emoji=None):
            b = ui.Button(label=label, style=style, disabled=disabled)
            if emoji:
                b.emoji = emoji
            b.callback = cb
            return b

        edit_ok = has and self.items[self.sel]["type"] not in ("sep",)
        manage = ui.ActionRow(
            btn("Edit", self.on_edit, disabled=not edit_ok),
            btn("Up", self.on_up, disabled=not (has and self.sel > 0)),
            btn("Down", self.on_down, disabled=not (has and self.sel < len(self.items) - 1)),
            btn("Remove", self.on_remove, discord.ButtonStyle.danger, disabled=not has),
            btn("Clear all", self.on_clear, discord.ButtonStyle.danger, disabled=not self.items),
        )

        color = ui.Select(placeholder="Accent color", options=[
            discord.SelectOption(label=name, value=key, default=(value == self.accent))
            for key, (name, value) in COLORS.items()])
        color.callback = self.on_color

        send = ui.ActionRow(
            btn("Send here", self.on_send_here, discord.ButtonStyle.success, disabled=not self.items),
            btn("Send to channel", self.on_send_to, discord.ButtonStyle.primary, disabled=not self.items),
            btn("Close", self.on_close, discord.ButtonStyle.danger),
        )
        self.add_item(ui.Container(
            ui.TextDisplay(f"### {E['SETTINGS']} Container Builder"),
            ui.ActionRow(add), ui.ActionRow(pick), manage, ui.ActionRow(color), send,
            accent_color=ACCENT))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Only the person who started this builder can use it.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.message:
            self.clear_items()
            self.add_item(build_container(self.items, self.accent))
            self.add_item(ui.Container(ui.TextDisplay(emojify("\u23f0 The builder timed out.")), accent_color=ACCENT))
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    # ----- shared plumbing -----
    async def reject(self, interaction: discord.Interaction, text: str):
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(view=_plain_view(f"\u274c {text}"), ephemeral=True)

    async def apply(self, interaction: discord.Interaction, item: dict, index: Optional[int]):
        candidate = copy.deepcopy(self.items)
        if index is None:
            candidate.append(item)
        elif index < len(candidate):
            candidate[index] = item
        error = check_limits(candidate)
        if error:
            return await self.reject(interaction, error)
        await self._commit(interaction, candidate, sel=(len(candidate) - 1 if index is None else index))

    async def _commit(self, interaction: discord.Interaction, items: list[dict], sel: Optional[int] = None,
                      accent: Optional[int] = -1):
        old_items, old_sel, old_accent = self.items, self.sel, self.accent
        self.items, self.sel = items, sel
        if accent != -1:
            self.accent = accent
        self.rebuild()
        try:
            await interaction.response.edit_message(view=self)
        except discord.HTTPException as exc:
            self.items, self.sel, self.accent = old_items, old_sel, old_accent
            self.rebuild()
            await self.reject(interaction, f"Discord rejected that (usually a bad image link): {str(exc)[:120]}")

    # ----- callbacks -----
    async def on_add(self, interaction: discord.Interaction):
        kind = interaction.data["values"][0]
        if kind in ("sep", "sep_large"):
            candidate = copy.deepcopy(self.items) + [{"type": "sep", "large": kind == "sep_large"}]
            error = check_limits(candidate)
            if error:
                return await self.reject(interaction, error)
            return await self._commit(interaction, candidate, sel=len(candidate) - 1)
        modal = {"text": TextModal, "section": SectionModal, "gallery": GalleryModal, "buttons": ButtonsModal}[kind]
        await interaction.response.send_modal(modal(self))

    async def on_pick(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        self.sel = int(value) if value.isdigit() else None
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_edit(self, interaction: discord.Interaction):
        if self.sel is None or self.sel >= len(self.items):
            return await self.reject(interaction, "Choose a component first.")
        item = self.items[self.sel]
        kind = item["type"]
        if kind == "text":
            modal = TextModal(self, self.sel, item["content"])
        elif kind == "section":
            modal = SectionModal(self, self.sel, item)
        elif kind == "gallery":
            modal = GalleryModal(self, self.sel, item)
        elif kind == "buttons":
            modal = ButtonsModal(self, self.sel, item)
        else:
            return await self.reject(interaction, "Separators have nothing to edit. Remove and add a different one.")
        await interaction.response.send_modal(modal)

    async def _move(self, interaction: discord.Interaction, step: int):
        items, i = copy.deepcopy(self.items), self.sel
        if i is None or not 0 <= i + step < len(items):
            return await interaction.response.defer()
        items[i], items[i + step] = items[i + step], items[i]
        await self._commit(interaction, items, sel=i + step)

    async def on_up(self, interaction: discord.Interaction):
        await self._move(interaction, -1)

    async def on_down(self, interaction: discord.Interaction):
        await self._move(interaction, 1)

    async def on_remove(self, interaction: discord.Interaction):
        if self.sel is None:
            return await interaction.response.defer()
        items = copy.deepcopy(self.items)
        del items[self.sel]
        await self._commit(interaction, items, sel=None)

    async def on_clear(self, interaction: discord.Interaction):
        await self._commit(interaction, [], sel=None)

    async def on_color(self, interaction: discord.Interaction):
        await self._commit(interaction, self.items, sel=self.sel, accent=COLORS[interaction.data["values"][0]][1])

    async def on_close(self, interaction: discord.Interaction):
        self.stop()
        self.clear_items()
        self.add_item(build_container(self.items, self.accent))
        await interaction.response.edit_message(view=self)

    # ----- sending -----
    async def _deliver(self, interaction: discord.Interaction, channel: discord.abc.Messageable) -> Optional[str]:
        """Sends the container. Returns an error text or None."""
        if not await premium_ok(self.cog.bot, interaction.guild, interaction.user.id):
            return "This server's premium has ended, so the builder can't send."
        if not self.items:
            return "Add at least one component first."
        guild = interaction.guild
        if isinstance(channel, discord.abc.GuildChannel):
            if not channel.permissions_for(interaction.user).send_messages:
                return f"You can't send messages in {channel.mention}."
            if not channel.permissions_for(guild.me).send_messages:
                return f"I can't send messages in {channel.mention}."
        view = ui.LayoutView(timeout=None)
        view.add_item(build_container(self.items, self.accent))
        try:
            await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as exc:
            return f"Discord rejected the message: {str(exc)[:140]}"
        return None

    async def on_send_here(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        error = await self._deliver(interaction, interaction.channel)
        await interaction.followup.send(view=_plain_view(f"\u274c {error}" if error else "\u2705 Sent."), ephemeral=True)

    async def on_send_to(self, interaction: discord.Interaction):
        parent = self

        class Picker(ui.LayoutView):
            def __init__(self):
                super().__init__(timeout=120)
                sel = ui.ChannelSelect(placeholder="Choose a channel to send to",
                                       channel_types=[discord.ChannelType.text, discord.ChannelType.news])
                sel.callback = self.chosen
                self.add_item(ui.Container(ui.TextDisplay("Where should this container go?"), ui.ActionRow(sel),
                                           accent_color=ACCENT))

            async def chosen(self, inter: discord.Interaction):
                channel = inter.guild.get_channel(int(inter.data["values"][0]))
                await inter.response.defer(ephemeral=True)
                error = await parent._deliver(inter, channel) if channel else "I can't see that channel."
                await inter.followup.send(
                    view=_plain_view(f"\u274c {error}" if error else f"\u2705 Sent to {channel.mention}."), ephemeral=True)

        await interaction.response.send_message(view=Picker(), ephemeral=True)


# ---------------------------------------------------------------- cog
class ContainerBuilder(commands.Cog):
    """Premium: build Components V2 containers interactively."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="containerbuilder", aliases=["cbuilder", "buildcontainer", "containers"])
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def containerbuilder(self, ctx: commands.Context):
        """Open the premium container builder."""
        if not await premium_ok(self.bot, ctx.guild, ctx.author.id):
            return await ctx.send(view=premium_required_view(ctx.prefix))
        view = BuilderView(self, ctx)
        view.message = await ctx.send(view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(ContainerBuilder(bot))
