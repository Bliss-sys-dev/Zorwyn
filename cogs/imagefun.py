# ╔══════════════════════════════════════════════════════════════════╗
# ║                                                                  ║
# ║   ░█▀▀░█▀█░█▀▄░█▀▀░█░█   ░█▀▄░█▀▀░█░█░█▀▀                     ║
# ║   ░█░░░█░█░█░█░█▀▀░▄▀▄   ░█░█░█▀▀░▀▄▀░▀▀█                     ║
# ║   ░▀▀▀░▀▀▀░▀▀░░▀▀▀░▀░▀   ░▀▀░░▀▀▀░░▀░░▀▀▀                     ║
# ║                                                                  ║
# ║            © 2026 CodeX Devs — All Rights Reserved              ║
# ║                                                                  ║
# ║   discord  ──  https://discord.gg/codexdev                      ║
# ║   youtube  ──  https://youtube.com/@CodeXDevs                   ║
# ║   github   ──  https://github.com/RayExo                        ║
# ║                                                                  ║
# ╚══════════════════════════════════════════════════════════════════╝

import logging as _logging
from discord.ext import commands
from discord.ui import LayoutView, MediaGallery, TextDisplay
import aiohttp
import os
import random
from utils.cv2ui import CV2, build_container

PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "").strip()

class ImageCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def fetch_pexels_image(self, query):
        if not PEXELS_API_KEY:
            return None
        headers = {"Authorization": PEXELS_API_KEY}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.get(
                    "https://api.pexels.com/v1/search",
                    params={"query": query, "per_page": 50},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    if data.get("photos"):
                        image = random.choice(data["photos"])
                        return image["src"]["large2x"]
        except Exception:
            _logging.getLogger(__name__).debug("Ignored error", exc_info=True)
        return None

    async def fetch_waifu_image(self, category="waifu"):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.get(
                    f"https://api.waifu.pics/sfw/{category}",
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    return data.get("url")
        except Exception:
            return None

    async def fetch_nekos_image(self, category="husbando"):
        """Keyless fallback (nekos.best): husbando / waifu / hug / kiss / cuddle ..."""
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.get(
                    f"https://nekos.best/api/v2/{category}",
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    results = data.get("results") or []
                    return results[0].get("url") if results else None
        except Exception:
            return None

    async def send_image_view(self, ctx, title, url):
        if url:
            view = LayoutView(timeout=None)
            gallery = MediaGallery()
            gallery.add_item(media=url)
            view.add_item(build_container(TextDisplay(f"**{title}**"), gallery))
            await ctx.send(view=view)
        else:
            await ctx.send(view=CV2("❌ Error", f"No image found for {title.lower()}."))

    @commands.command(name="boy")
    async def boy_image(self, ctx):
        url = await self.fetch_pexels_image("handsome boy") \
            or await self.fetch_nekos_image("husbando")
        await self.send_image_view(ctx, "👦 Boy Pic", url)

    @commands.command(name="girl")
    async def girl_image(self, ctx):
        url = (
            await self.fetch_pexels_image("beautiful girl")
            or await self.fetch_waifu_image("waifu")
            or await self.fetch_nekos_image("waifu")
        )
        await self.send_image_view(ctx, "👧 Girl Pic", url)

    @commands.command(name="couple")
    async def couple_image(self, ctx):
        url = await self.fetch_pexels_image("romantic couple") \
            or await self.fetch_nekos_image(random.choice(["hug", "cuddle", "kiss", "pat"])) \
            or await self.fetch_waifu_image(random.choice(["hug", "cuddle", "kiss", "pat"]))
        await self.send_image_view(ctx, "💑 Couple Pic", url)

    @commands.command(name="anime")
    async def anime_image(self, ctx):
        url = await self.fetch_waifu_image("waifu") or await self.fetch_nekos_image("waifu")
        await self.send_image_view(ctx, "🧚 Anime Waifu", url)

async def setup(bot):
    await bot.add_cog(ImageCommands(bot))
