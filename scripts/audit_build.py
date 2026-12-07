"""Static build audit for Zorwyn (no Discord token or network required)."""
from __future__ import annotations
import ast, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    main_tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    modules = []
    for node in ast.walk(main_tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "COGS" for t in node.targets):
            modules = ast.literal_eval(node.value); break
    if not modules: raise SystemExit("COGS list not found in main.py")
    missing_cogs = [name for name in modules if not (ROOT / (name.replace(".", "/") + ".py")).is_file()]
    missing_setup = []
    for name in modules:
        path = ROOT / (name.replace(".", "/") + ".py")
        if not path.is_file(): continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if not any(isinstance(node, ast.AsyncFunctionDef) and node.name == "setup" for node in tree.body):
            missing_setup.append(name)
    duplicates = sorted({name for name in modules if modules.count(name) > 1})
    forbidden = [name for name in modules if any(x in name for x in ("quests", "encryption", "games", "counting", "fastgreet"))]

    py_files = list(ROOT.rglob("*.py"))
    for path in py_files:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    definitions = json.loads((ROOT / "emojis.json").read_text(encoding="utf-8"))
    keys = {k: v for k, v in definitions.items() if not k.startswith("_")}
    missing_assets, oversized, invalid_names = [], [], []
    for key, item in keys.items():
        if not isinstance(item, dict) or not item.get("file"):
            missing_assets.append(key); continue
        asset = ROOT / item["file"]
        if not asset.is_file(): missing_assets.append(key)
        elif asset.stat().st_size > 256 * 1024: oversized.append(key)
        if not re.fullmatch(r"[a-z0-9_]{2,32}", str(item.get("name", ""))): invalid_names.append(key)
    unique_assets = {item.get("file") for item in keys.values() if isinstance(item, dict)}
    unique_names = {item.get("name") for item in keys.values() if isinstance(item, dict)}
    unknown_emoji_keys = []
    for path in list((ROOT / "cogs").glob("*.py")) + list((ROOT / "utils").glob("*.py")):
        try: tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError: continue
        aliases = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module == "utils":
                    aliases.update((item.asname or item.name) for item in node.names if item.name == "emojis")
                if node.module == "vision.emojis":
                    aliases.update((item.asname or item.name) for item in node.names if item.name == "E")
            elif isinstance(node, ast.Import):
                for item in node.names:
                    if item.name == "utils.emojis": aliases.add(item.asname or "emojis")
        for node in ast.walk(tree):
            key = None
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
                key = node.attr
            elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in aliases and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                key = node.slice.value
            if key and key not in keys and key not in {"reload", "get", "keys", "items", "values"}:
                unknown_emoji_keys.append(f"{path.relative_to(ROOT)}:{node.lineno}:{key}")
    hardcoded_emoji_ids = []
    for path in list((ROOT / "cogs").glob("*.py")) + list((ROOT / "utils").glob("*.py")):
        if re.search(r"<a?:[A-Za-z0-9_]+:\d{15,22}>", path.read_text(encoding="utf-8")):
            hardcoded_emoji_ids.append(str(path.relative_to(ROOT)))
    uploaded = json.loads((ROOT / "emojis.uploaded.json").read_text(encoding="utf-8")) if (ROOT / "emojis.uploaded.json").exists() else {}
    stale_cache_keys = sorted(set(uploaded) - set(keys))

    print(f"Python files parsed: {len(py_files)}")
    print(f"Registered Cogs: {len(modules)}")
    print(f"Missing Cogs: {missing_cogs or 'none'}")
    print(f"Cogs missing async setup(): {missing_setup or 'none'}")
    print(f"Duplicate COG registrations: {duplicates or 'none'}")
    print(f"Removed modules still registered: {forbidden or 'none'}")
    print(f"Emoji registry: {len(keys)} keys / {len(unique_assets)} assets / {len(unique_names)} unique upload names")
    print(f"Missing emoji assets: {missing_assets or 'none'}")
    print(f"Oversized emoji assets: {oversized or 'none'}")
    print(f"Invalid emoji names: {invalid_names or 'none'}")
    print(f"Unknown literal emoji keys: {unknown_emoji_keys or 'none'}")
    print(f"Stale upload-cache keys: {stale_cache_keys or 'none'}")
    print(f"Hardcoded custom emoji IDs: {hardcoded_emoji_ids or 'none'}")
    print(f"Application emoji upload count: {len(unique_names)} / 200")
    errors = (missing_cogs or missing_setup or duplicates or forbidden or missing_assets or oversized
              or invalid_names or unknown_emoji_keys or stale_cache_keys or hardcoded_emoji_ids or len(unique_names) > 200)
    if errors: return 1
    print("Static audit passed.")
    return 0

if __name__ == "__main__": raise SystemExit(main())
