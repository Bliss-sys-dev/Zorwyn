"""Staff - staff application forms. Members run `staff apply`, answer questions in DM,
and the application is posted to a review channel with Accept / Deny buttons."""
from __future__ import annotations

import asyncio

import discord
from discord.ext import commands

from utils import hx_store as store

NS = "staff"
DEFAULT_QUESTIONS = ["Why do you want to join the staff team?", "How old are you and what is your timezone?",
                     "Do you have any previous moderation experience?"]
WHITE = discord.Colour(0xFFFFFF)


class Staff(commands.Cog, name="Staff"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._busy: set[tuple[int, int]] = set()

    async def _cfg(self, guild_id: int) -> dict:
        cfg = await store.get(NS, f"cfg:{guild_id}", None) or {}
        cfg.setdefault("questions", list(DEFAULT_QUESTIONS))
        return cfg

    async def _save(self, guild_id: int, cfg: dict):
        await store.put(NS, f"cfg:{guild_id}", cfg)

    @commands.group(name="staff", invoke_without_command=True)
    @commands.guild_only()
    async def staff(self, ctx):
        p = ctx.clean_prefix
        await ctx.send(embed=discord.Embed(title="Staff applications", colour=WHITE, description=(
            f"`{p}staff apply` start an application\n"
            f"`{p}staff setup` / `channel` / `role` / `question add|remove` / `questions`\n"
            f"`{p}staff list` / `accept` / `deny` / `disable`")))

    @staff.command(name="setup")
    @commands.has_permissions(manage_guild=True)
    async def st_setup(self, ctx, channel: discord.TextChannel, role: discord.Role = None):
        cfg = await self._cfg(ctx.guild.id)
        cfg["channel"] = channel.id
        if role:
            cfg["role"] = role.id
        await self._save(ctx.guild.id, cfg)
        await ctx.send(f"Staff applications are on. Reviews go to {channel.mention}.")

    @staff.command(name="channel")
    @commands.has_permissions(manage_guild=True)
    async def st_channel(self, ctx, channel: discord.TextChannel):
        await self.st_setup(ctx, channel)

    @staff.command(name="role")
    @commands.has_permissions(manage_guild=True)
    async def st_role(self, ctx, role: discord.Role):
        cfg = await self._cfg(ctx.guild.id)
        cfg["role"] = role.id
        await self._save(ctx.guild.id, cfg)
        await ctx.send(f"Accepted applicants will receive {role.mention}.", allowed_mentions=discord.AllowedMentions.none())

    @staff.group(name="question", invoke_without_command=True)
    @commands.has_permissions(manage_guild=True)
    async def st_question(self, ctx):
        await ctx.send("Use `staff question add <text>` or `staff question remove <number>`.")

    @st_question.command(name="add")
    @commands.has_permissions(manage_guild=True)
    async def st_q_add(self, ctx, *, text: str):
        cfg = await self._cfg(ctx.guild.id)
        if len(cfg["questions"]) >= 10:
            return await ctx.send("Maximum 10 questions.")
        cfg["questions"].append(text[:300])
        await self._save(ctx.guild.id, cfg)
        await ctx.send(f"Added question #{len(cfg['questions'])}.")

    @st_question.command(name="remove")
    @commands.has_permissions(manage_guild=True)
    async def st_q_remove(self, ctx, number: int):
        cfg = await self._cfg(ctx.guild.id)
        if not 1 <= number <= len(cfg["questions"]):
            return await ctx.send("Invalid question number.")
        cfg["questions"].pop(number - 1)
        await self._save(ctx.guild.id, cfg)
        await ctx.send("Question removed.")

    @staff.command(name="questions")
    async def st_questions(self, ctx):
        cfg = await self._cfg(ctx.guild.id)
        await ctx.send(embed=discord.Embed(title="Application questions", colour=WHITE,
                       description="\n".join(f"**{i}.** {q}" for i, q in enumerate(cfg["questions"], 1))))

    @staff.command(name="apply")
    @commands.cooldown(1, 60, commands.BucketType.user)
    async def st_apply(self, ctx):
        cfg = await self._cfg(ctx.guild.id)
        ch = ctx.guild.get_channel(cfg.get("channel", 0))
        if ch is None:
            return await ctx.send("Staff applications are not set up. An admin must run `staff setup #channel`.")
        existing = await store.get(NS, f"app:{ctx.guild.id}:{ctx.author.id}")
        if existing and existing.get("status") == "pending":
            return await ctx.send("You already have a pending application.")
        key = (ctx.guild.id, ctx.author.id)
        if key in self._busy:
            return await ctx.send("You are already filling an application, check your DMs.")
        try:
            dm = await ctx.author.create_dm()
            await dm.send(f"**Staff application for {ctx.guild.name}**\nAnswer each question. You have 5 minutes per question.")
        except discord.HTTPException:
            return await ctx.send("I can't DM you. Please open your DMs and try again.")
        await ctx.send("Check your DMs to continue your application.")
        self._busy.add(key)
        answers = []
        try:
            for i, q in enumerate(cfg["questions"], 1):
                await dm.send(f"**Question {i}/{len(cfg['questions'])}**\n{q}")
                try:
                    m = await self.bot.wait_for(
                        "message", timeout=300,
                        check=lambda m: m.author.id == ctx.author.id and m.channel.id == dm.id)
                except asyncio.TimeoutError:
                    return await dm.send("Application cancelled (timed out).")
                answers.append(m.content[:900] or "(no text)")
        finally:
            self._busy.discard(key)
        await store.put(NS, f"app:{ctx.guild.id}:{ctx.author.id}", {"status": "pending", "answers": answers})
        e = discord.Embed(title="New staff application", colour=WHITE, timestamp=discord.utils.utcnow())
        e.set_author(name=str(ctx.author), icon_url=ctx.author.display_avatar.url)
        for q, a in zip(cfg["questions"], answers):
            e.add_field(name=q[:250], value=a, inline=False)
        e.set_footer(text=f"User ID: {ctx.author.id}")
        await ch.send(embed=e, view=ReviewView(ctx.author.id))
        await dm.send("Your application was submitted. Staff will review it soon.")

    async def _decide(self, guild: discord.Guild, user_id: int, accept: bool, reviewer: discord.abc.User) -> str:
        app = await store.get(NS, f"app:{guild.id}:{user_id}")
        if not app or app.get("status") != "pending":
            return "No pending application for that user."
        app["status"] = "accepted" if accept else "denied"
        await store.put(NS, f"app:{guild.id}:{user_id}", app)
        member = guild.get_member(user_id)
        if accept and member:
            cfg = await self._cfg(guild.id)
            role = guild.get_role(cfg.get("role", 0))
            if role:
                try:
                    await member.add_roles(role, reason=f"Staff application accepted by {reviewer}")
                except discord.HTTPException:
                    pass
        if member:
            try:
                await member.send(f"Your staff application in **{guild.name}** was **{'accepted' if accept else 'denied'}**.")
            except discord.HTTPException:
                pass
        return f"Application {'accepted' if accept else 'denied'}."

    @staff.command(name="accept")
    @commands.has_permissions(manage_guild=True)
    async def st_accept(self, ctx, member: discord.Member):
        await ctx.send(await self._decide(ctx.guild, member.id, True, ctx.author))

    @staff.command(name="deny")
    @commands.has_permissions(manage_guild=True)
    async def st_deny(self, ctx, member: discord.Member):
        await ctx.send(await self._decide(ctx.guild, member.id, False, ctx.author))

    @staff.command(name="list")
    @commands.has_permissions(manage_guild=True)
    async def st_list(self, ctx):
        rows = await store.items(NS, f"app:{ctx.guild.id}:")
        pend = [k.split(":")[-1] for k, v in rows if v.get("status") == "pending"]
        await ctx.send("Pending: " + (", ".join(f"<@{u}>" for u in pend) if pend else "none"),
                       allowed_mentions=discord.AllowedMentions.none())

    @staff.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    async def st_disable(self, ctx):
        await store.delete(NS, f"cfg:{ctx.guild.id}")
        await ctx.send("Staff applications disabled and reset.")

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        cid = str((interaction.data or {}).get("custom_id", ""))
        if not cid.startswith("hxstaff:") or not interaction.guild:
            return
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("You need Manage Server to review applications.", ephemeral=True)
        _, action, uid = cid.split(":")
        text = await self._decide(interaction.guild, int(uid), action == "accept", interaction.user)
        await interaction.response.edit_message(content=f"{text} (by {interaction.user.mention})", view=None)


class ReviewView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="Accept", style=discord.ButtonStyle.success, custom_id=f"hxstaff:accept:{user_id}"))
        self.add_item(discord.ui.Button(label="Deny", style=discord.ButtonStyle.danger, custom_id=f"hxstaff:deny:{user_id}"))


async def setup(bot):
    await bot.add_cog(Staff(bot))
