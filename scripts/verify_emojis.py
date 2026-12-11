"""Verify Zorwyn's local emoji pack and, when credentials exist, remote application IDs."""
from __future__ import annotations
import asyncio, json, os, re
from pathlib import Path
import aiohttp
from dotenv import load_dotenv

load_dotenv()
ROOT = Path(__file__).resolve().parents[1]
DEFS = ROOT / "emojis.json"
CACHE = ROOT / "emojis.uploaded.json"
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
CLIENT_ID = os.getenv("CLIENT_ID", "").strip()

async def main():
    definitions = json.loads(DEFS.read_text(encoding="utf-8"))
    cached = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    keys = {k: v for k, v in definitions.items() if not k.startswith("_")}
    active_keys = {k: v for k, v in keys.items() if not (isinstance(v, dict) and v.get("disabled"))}
    missing_assets = []
    oversized = []
    invalid_names = []
    for key, item in keys.items():
        if not isinstance(item, dict) or not item.get("file"):
            missing_assets.append((key, "not a file definition")); continue
        path = ROOT / item["file"]
        if not path.is_file(): missing_assets.append((key, item["file"]))
        elif path.stat().st_size > 256 * 1024: oversized.append((key, path.stat().st_size))
        if not re.fullmatch(r"[a-z0-9_]{2,32}", str(item.get("name", ""))): invalid_names.append(key)
    print(f"Zorwyn emoji registry: {len(keys)} keys / {len({v.get('file') for v in keys.values() if isinstance(v, dict)})} unique assets")
    print(f"Missing assets: {len(missing_assets)} | Oversized: {len(oversized)} | Invalid names: {len(invalid_names)}")
    if missing_assets: print("Missing:", missing_assets[:20])
    if oversized: print("Oversized:", oversized[:20])
    if invalid_names: print("Invalid names:", invalid_names[:20])
    # Without a cache entry a key silently degrades to its Unicode fallback, which looks
    # like the icon is in use when it is not. Say so loudly, before the remote check.
    not_uploaded = [k for k in active_keys if not isinstance(cached.get(k), dict) or not cached[k].get("id")]
    if not_uploaded:
        print(f"Not uploaded yet ({len(not_uploaded)} keys, using Unicode fallback until the bot starts):")
        print("  " + ", ".join(sorted(not_uploaded)[:30]))
    if not (TOKEN and CLIENT_ID):
        print("Remote Discord check skipped: DISCORD_TOKEN / CLIENT_ID not configured in .env")
        return 1 if (missing_assets or oversized or invalid_names) else 0
    headers = {"Authorization": f"Bot {TOKEN}", "User-Agent": "Zorwyn/1.0 emoji verifier"}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.get(f"https://discord.com/api/v10/applications/{CLIENT_ID}/emojis") as response:
            if response.status != 200:
                print(f"Discord API check failed: HTTP {response.status}: {await response.text()}")
                return 1
            payload = await response.json()
    live = {str(item["id"]): item for item in payload.get("items", [])}
    stale = [key for key, value in cached.items() if not isinstance(value, dict) or str(value.get("id")) not in live]
    missing = [key for key in active_keys if key not in cached or not isinstance(cached.get(key), dict) or str(cached[key].get("id")) not in live]
    print(f"Remote application emojis: {len(live)} | Cached keys: {len(cached)} | Stale keys: {len(stale)} | Missing links: {len(missing)}")
    if stale: print("Stale:", stale[:30])
    if missing: print("Missing:", missing[:30])
    return 1 if (missing_assets or oversized or invalid_names or stale) else 0

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
