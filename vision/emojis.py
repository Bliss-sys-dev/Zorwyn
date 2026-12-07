"""Zorwyn's single source of truth for bot emojis.

Definitions live in emojis.json. Uploaded application emoji IDs live in
emojis.uploaded.json and are treated as a cache, never as unquestioned truth.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import discord

ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS_PATH = ROOT / "emojis.json"
UPLOADED_PATH = ROOT / "emojis.uploaded.json"
EMOJI_RE = re.compile(r"^<(a)?:([A-Za-z0-9_]{2,32}):(\d{15,22})>$")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[Zorwyn emojis] Could not read {path.name}: {exc}")
        return {}


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def emoji_tag(name: str, emoji_id: int | str, animated: bool = False) -> str:
    return f"<{ 'a' if animated else ''}:{name}:{int(emoji_id)}>"


def parse_tag(value: str) -> dict[str, Any] | None:
    match = EMOJI_RE.fullmatch(value or "")
    if not match:
        return None
    return {"animated": bool(match.group(1)), "name": match.group(2), "id": int(match.group(3))}


class EmojiRegistry:
    def __init__(self) -> None:
        self._map: dict[str, str] = {}
        self.reload()

    def reload(self, *, use_uploaded: bool = True) -> "EmojiRegistry":
        definitions = _read_json(DEFINITIONS_PATH)
        uploaded = _read_json(UPLOADED_PATH) if use_uploaded else {}
        result: dict[str, str] = {}
        for key, definition in definitions.items():
            if key.startswith("_"):
                continue
            if isinstance(definition, dict) and definition.get("disabled"):
                result[key] = str(definition.get("fallback") or "▫️")
                continue
            record = uploaded.get(key)
            if isinstance(record, dict) and record.get("id") and record.get("name"):
                try:
                    result[key] = emoji_tag(record["name"], record["id"], bool(record.get("animated")))
                    continue
                except (TypeError, ValueError):
                    pass
            if isinstance(definition, dict):
                result[key] = str(definition.get("fallback") or "▫️")
            elif isinstance(definition, str):
                # Plain Unicode definitions remain valid fallbacks; stale custom IDs never do.
                result[key] = definition if not parse_tag(definition) else "▫️"
            else:
                result[key] = "▫️"
        self._map = result
        return self

    def get(self, key: str, default: str = "▫️") -> str:
        return self._map.get(str(key).upper(), default)

    def __getitem__(self, key: str) -> str:
        return self.get(key)

    def __getattr__(self, key: str) -> str:
        if key.startswith("_"):
            raise AttributeError(key)
        return self.get(key)

    def __contains__(self, key: str) -> bool:
        return str(key).upper() in self._map

    def __iter__(self):
        return iter(self._map)

    def __len__(self) -> int:
        return len(self._map)

    def keys(self): return self._map.keys()
    def items(self): return self._map.items()
    def values(self): return self._map.values()
    def __repr__(self) -> str: return f"<EmojiRegistry keys={len(self._map)}>"

    def set_uploaded(self, key: str, emoji: Any) -> None:
        key = str(key).upper()
        definitions = _read_json(DEFINITIONS_PATH)
        if key not in definitions:
            raise KeyError(f"Unknown emoji key: {key}")
        uploaded = _read_json(UPLOADED_PATH)
        uploaded[key] = {"name": str(emoji.name), "id": int(emoji.id), "animated": bool(getattr(emoji, "animated", False))}
        if isinstance(definitions[key], dict):
            definitions[key].pop("disabled", None)
            _atomic_json(DEFINITIONS_PATH, definitions)
        _atomic_json(UPLOADED_PATH, uploaded)
        self.reload()

    def set_definition(self, key: str, file_path: str, name: str, fallback: str = "▫️") -> None:
        key = str(key).upper()
        definitions = _read_json(DEFINITIONS_PATH)
        if key not in definitions:
            raise KeyError(f"Unknown emoji key: {key}")
        definitions[key] = {"file": file_path, "name": name, "fallback": fallback}
        _atomic_json(DEFINITIONS_PATH, definitions)
        self.reload()

    def enable_key(self, key: str) -> None:
        key = str(key).upper()
        definitions = _read_json(DEFINITIONS_PATH)
        if key not in definitions:
            raise KeyError(f"Unknown emoji key: {key}")
        if isinstance(definitions[key], dict):
            definitions[key].pop("disabled", None)
            _atomic_json(DEFINITIONS_PATH, definitions)
        self.reload()

    def clear_uploaded_key(self, key: str) -> bool:
        key = str(key).upper()
        if key not in _read_json(DEFINITIONS_PATH):
            raise KeyError(f"Unknown emoji key: {key}")
        uploaded = _read_json(UPLOADED_PATH)
        existed = key in uploaded
        uploaded.pop(key, None)
        definitions = _read_json(DEFINITIONS_PATH)
        if isinstance(definitions.get(key), dict):
            definitions[key]["disabled"] = True
            _atomic_json(DEFINITIONS_PATH, definitions)
        if existed or key in definitions:
            _atomic_json(UPLOADED_PATH, uploaded)
            self.reload()
        return existed

    def clear_uploaded_id(self, emoji_id: int | str) -> list[str]:
        target = str(emoji_id)
        uploaded = _read_json(UPLOADED_PATH)
        removed = [key for key, value in uploaded.items()
                   if isinstance(value, dict) and str(value.get("id")) == target]
        for key in removed:
            uploaded.pop(key, None)
        if removed:
            definitions = _read_json(DEFINITIONS_PATH)
            for key in removed:
                if isinstance(definitions.get(key), dict):
                    definitions[key]["disabled"] = True
            _atomic_json(DEFINITIONS_PATH, definitions)
            _atomic_json(UPLOADED_PATH, uploaded)
            self.reload()
        return removed

    async def reconcile(self, bot: Any) -> dict[str, Any]:
        """Verify cached IDs against Discord; only prune after a successful fetch."""
        try:
            remote = await bot.fetch_application_emojis()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "removed": []}
        live = {str(item.id): item for item in remote}
        uploaded = _read_json(UPLOADED_PATH)
        removed, updated = [], []
        for key, record in list(uploaded.items()):
            item = live.get(str(record.get("id"))) if isinstance(record, dict) else None
            if item is None:
                removed.append(key)
                uploaded.pop(key, None)
                continue
            fresh = {"name": str(item.name), "id": str(item.id), "animated": bool(getattr(item, "animated", False))}
            if record != fresh:
                uploaded[key] = fresh
                updated.append(key)
        if removed or updated:
            _atomic_json(UPLOADED_PATH, uploaded)
        self.reload()
        return {"ok": True, "remote_count": len(live), "removed": removed, "updated": updated}


E = EmojiRegistry()
FALLBACK_EMOJI = discord.PartialEmoji(name="▫️")


def partial(key: str) -> discord.PartialEmoji:
    value = E.get(key)
    parsed = parse_tag(value)
    if parsed:
        return discord.PartialEmoji(name=parsed["name"], id=parsed["id"], animated=parsed["animated"])
    return discord.PartialEmoji(name=value or "▫️")
