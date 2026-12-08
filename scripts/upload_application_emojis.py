"""Upload the Zorwyn black-theme emoji pack to this Discord application's emoji library.

Safe to rerun: validates cached IDs against Discord, reuses exact-name matches,
records successful uploads incrementally, and never trusts stale cache entries.
"""
from __future__ import annotations
import asyncio, base64, json, os
from pathlib import Path
import aiohttp
from dotenv import load_dotenv

load_dotenv()
ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = ROOT / "emojis.json"
UPLOADED = ROOT / "emojis.uploaded.json"
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
CLIENT_ID = os.getenv("CLIENT_ID", "").strip()
API = "https://discord.com/api/v10"


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_json(path: Path, value: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


async def api_json(session, method: str, url: str, **kwargs):
    for attempt in range(6):
        async with session.request(method, url, **kwargs) as response:
            payload = await response.json(content_type=None)
            if response.status == 429 and attempt < 5:
                retry_after = (payload.get("retry_after") if isinstance(payload, dict) else None)
                try: delay = float(retry_after or response.headers.get("Retry-After") or 2.0)
                except (TypeError, ValueError): delay = 2.0
                delay = max(0.5, min(delay, 60.0))
                print(f"[Zorwyn emojis] Rate limited; retrying in {delay:.1f}s.")
            elif response.status in (500, 502, 503, 504) and attempt < 3:
                delay = min(2 ** attempt, 12)
                print(f"[Zorwyn emojis] Discord returned {response.status}; retrying in {delay}s.")
            elif response.status >= 400:
                message = payload.get("message", str(payload)) if isinstance(payload, dict) else str(payload)
                raise RuntimeError(f"Discord API {response.status}: {message}")
            else:
                return payload
        await asyncio.sleep(delay)
    raise RuntimeError("Discord API request exhausted its retry budget.")


async def upload(session, name: str, image_path: Path):
    raw = image_path.read_bytes()
    if len(raw) > 256 * 1024:
        raise ValueError(f"{image_path.name} exceeds 256 KiB ({len(raw)} bytes)")
    mime = {".png": "image/png", ".gif": "image/gif"}.get(image_path.suffix.lower(), "image/jpeg")
    data_uri = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    return await api_json(session, "POST", f"{API}/applications/{CLIENT_ID}/emojis",
                          json={"name": name, "image": data_uri})


async def run():
    if not TOKEN or not CLIENT_ID:
        print("[Zorwyn emojis] Set DISCORD_TOKEN and CLIENT_ID in .env before uploading.")
        return {"ok": False, "verified": False}
    definitions = read_json(DEFINITIONS)
    cache = read_json(UPLOADED)
    headers = {"Authorization": f"Bot {TOKEN}", "User-Agent": "Zorwyn/1.0 emoji manager"}
    timeout = aiohttp.ClientTimeout(total=45, connect=15)
    async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
        try:
            payload = await api_json(session, "GET", f"{API}/applications/{CLIENT_ID}/emojis")
        except Exception as exc:
            print(f"[Zorwyn emojis] Cannot verify application emoji library: {exc}")
            return {"ok": False, "verified": False}
        existing = {item["name"]: item for item in payload.get("items", [])}
        live_by_id = {str(item["id"]): item for item in existing.values()}
        live_ids = set(live_by_id)

        # Remove stale cache entries and refresh renamed emojis only after a successful fetch.
        for key, record in list(cache.items()):
            live_item = live_by_id.get(str(record.get("id", ""))) if isinstance(record, dict) else None
            if live_item is None:
                cache.pop(key, None)
            else:
                cache[key] = {"name": live_item["name"], "id": str(live_item["id"]), "animated": bool(live_item.get("animated", False))}

        uploaded = skipped = failed = 0
        # Name-based cache also ensures aliases share a single application emoji.
        by_name = {name: item for name, item in existing.items()}
        # Upload nav icons first so help panels can use them as soon as possible.
        priority = {"FIRST", "PREV", "NEXT", "LAST", "DELETE"}
        ordered = sorted(definitions.items(),
                         key=lambda item: 0 if item[0] in priority else 1)
        for key, definition in ordered:
            if key.startswith("_") or not isinstance(definition, dict):
                continue
            if definition.get("disabled"):
                cache.pop(key, None)
                continue
            name = str(definition.get("name") or key.lower())
            path = ROOT / str(definition.get("file") or "")
            if not path.is_file():
                print(f"[Zorwyn emojis] Missing asset for {key}: {path}")
                failed += 1
                continue
            cached = cache.get(key)
            # A cached ID is only valid while the emoji still carries the name this key now expects.
            # (When the art/name of a key changes, e.g. a new icon pack, the new emoji gets uploaded.)
            if (isinstance(cached, dict) and str(cached.get("id", "")) in live_ids
                    and live_by_id[str(cached["id"])]["name"] == name):
                skipped += 1
                continue
            found = by_name.get(name)
            if found:
                cache[key] = {"name": found["name"], "id": str(found["id"]), "animated": bool(found.get("animated"))}
                skipped += 1
                continue
            try:
                created = await upload(session, name, path)
                record = {"name": created["name"], "id": str(created["id"]), "animated": bool(created.get("animated"))}
                cache[key] = record
                by_name[name] = created
                live_ids.add(str(created["id"]))
                uploaded += 1
                save_json(UPLOADED, cache)
                await asyncio.sleep(0.8)
            except Exception as exc:
                print(f"[Zorwyn emojis] {key} ({name}) failed: {exc}")
                failed += 1
        # Delete old-pack application emojis (ku_*/fr_*/hx_*/bk_*) that the registry no longer uses.
        wanted = {str(d.get("name")) for d in definitions.values() if isinstance(d, dict) and not d.get("disabled")}
        pruned = 0
        for name, item in existing.items():
            if name in wanted or not name.startswith(("ku_", "fr_", "hx_", "bk_", "hw_")):
                continue
            try:
                async with session.delete(f"{API}/applications/{CLIENT_ID}/emojis/{item['id']}") as resp:
                    if resp.status in (200, 204, 404):
                        pruned += 1
                await asyncio.sleep(0.5)
            except Exception as exc:
                print(f"[Zorwyn emojis] Could not delete old emoji {name}: {exc}")
        if pruned:
            print(f"[Zorwyn emojis] Removed {pruned} old-pack emojis from the application.")
        # Remove mappings for keys no longer in the registry.
        valid_keys = {k for k in definitions if not k.startswith("_")}
        cache = {k: v for k, v in cache.items() if k in valid_keys}
        save_json(UPLOADED, cache)
    print(f"[Zorwyn emojis] Uploaded={uploaded} reused/verified={skipped} failed={failed} cached={len(cache)}")
    return {"ok": failed == 0, "verified": True, "uploaded": uploaded, "reused": skipped, "failed": failed, "cached": len(cache)}

if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("[Zorwyn emojis] Cancelled.")
