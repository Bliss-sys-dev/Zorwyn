"""Dependency-light tests for Zorwyn's emoji registry cache lifecycle."""
from __future__ import annotations
import asyncio, importlib, json, sys, tempfile, types, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if "discord" not in sys.modules:
    fake = types.ModuleType("discord")
    class PartialEmoji:
        def __init__(self, name, id=None, animated=False): self.name, self.id, self.animated = name, id, animated
        def __str__(self): return f"<{self.name}:{self.id}>" if self.id else self.name
    fake.PartialEmoji = PartialEmoji
    sys.modules["discord"] = fake

class EmojiRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.defs = self.root / "emojis.json"
        self.cache = self.root / "emojis.uploaded.json"
        self.defs.write_text(json.dumps({
            "_comment": "test",
            "SUCCESS": {"file": "assets/success.png", "name": "fr_success", "fallback": "⬛"},
            "ERROR": {"file": "assets/error.png", "name": "fr_error", "fallback": "▫️"},
        }), encoding="utf-8")
        self.cache.write_text(json.dumps({"SUCCESS": {"name": "fr_success", "id": "12345678901234567", "animated": False}}), encoding="utf-8")
        self.mod = importlib.import_module("vision.emojis")
        self.mod.DEFINITIONS_PATH = self.defs
        self.mod.UPLOADED_PATH = self.cache
        self.registry = self.mod.EmojiRegistry()
        self.mod.E = self.registry

    def tearDown(self): self.temp.cleanup()

    def test_fallback_for_unlinked_key(self):
        self.assertEqual(self.registry["ERROR"], "▫️")

    def test_partial_uses_semantic_unicode_fallback(self):
        self.registry.reload(use_uploaded=False)
        partial = self.mod.partial("SUCCESS")
        self.assertEqual(partial.name, "⬛")
        self.assertIsNone(partial.id)

    def test_uploaded_record_resolves_to_tag(self):
        self.assertEqual(self.registry["SUCCESS"], "<:fr_success:12345678901234567>")

    def test_reconcile_prunes_deleted_application_emoji(self):
        class Bot:
            async def fetch_application_emojis(self): return []
        result = asyncio.run(self.registry.reconcile(Bot()))
        self.assertTrue(result["ok"])
        self.assertEqual(result["removed"], ["SUCCESS"])
        self.assertEqual(self.registry["SUCCESS"], "⬛")

    def test_reconcile_refreshes_renamed_application_emoji(self):
        class Remote:
            id = 12345678901234567
            name = "zorwyn_success"
            animated = True
        class Bot:
            async def fetch_application_emojis(self): return [Remote()]
        result = asyncio.run(self.registry.reconcile(Bot()))
        self.assertEqual(result["updated"], ["SUCCESS"])
        self.assertEqual(self.registry["SUCCESS"], "<a:zorwyn_success:12345678901234567>")

    def test_reconcile_does_not_mutate_cache_when_fetch_fails(self):
        class Bot:
            async def fetch_application_emojis(self): raise RuntimeError("offline")
        result = asyncio.run(self.registry.reconcile(Bot()))
        self.assertFalse(result["ok"])
        self.assertIn("SUCCESS", json.loads(self.cache.read_text(encoding="utf-8")))

    def test_legacy_module_attribute_compatibility(self):
        import utils.emojis as legacy
        self.assertTrue(legacy.SUCCESS)
        with self.assertRaises(AttributeError):
            _ = legacy.NOT_A_REAL_KEY

    def test_enable_key_clears_disabled_flag(self):
        defs = json.loads(self.defs.read_text(encoding="utf-8"))
        defs["SUCCESS"]["disabled"] = True
        self.defs.write_text(json.dumps(defs), encoding="utf-8")
        self.registry.reload()
        self.assertEqual(self.registry["SUCCESS"], "⬛")
        self.registry.enable_key("SUCCESS")
        self.assertNotIn("disabled", json.loads(self.defs.read_text(encoding="utf-8"))["SUCCESS"])

    def test_clear_uploaded_key_unlinks_only_selected_alias(self):
        self.cache.write_text(json.dumps({
            "SUCCESS": {"name": "fr_success", "id": "12345678901234567"},
            "ERROR": {"name": "fr_error", "id": "12345678901234568"},
        }), encoding="utf-8")
        self.assertTrue(self.registry.clear_uploaded_key("SUCCESS"))
        remaining = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertNotIn("SUCCESS", remaining)
        self.assertIn("ERROR", remaining)
        self.assertTrue(json.loads(self.defs.read_text(encoding="utf-8"))["SUCCESS"]["disabled"])
        self.assertEqual(self.registry["SUCCESS"], "⬛")

    def test_clear_uploaded_id_removes_all_alias_references(self):
        self.cache.write_text(json.dumps({
            "SUCCESS": {"name": "fr_success", "id": "12345678901234567"},
            "ERROR": {"name": "fr_success", "id": "12345678901234567"},
        }), encoding="utf-8")
        removed = self.registry.clear_uploaded_id("12345678901234567")
        self.assertEqual(set(removed), {"SUCCESS", "ERROR"})
        self.assertEqual(self.registry["SUCCESS"], "⬛")
        self.assertEqual(self.registry["ERROR"], "▫️")
        defs = json.loads(self.defs.read_text(encoding="utf-8"))
        self.assertTrue(defs["SUCCESS"]["disabled"])
        self.assertTrue(defs["ERROR"]["disabled"])

if __name__ == "__main__": unittest.main(verbosity=2)
