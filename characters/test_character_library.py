"""Metadata-only tests for the built-in/custom character library."""
import json
import tempfile
import unittest
from pathlib import Path

from characters.character_library import discover_characters


class CharacterLibraryTests(unittest.TestCase):
    def test_discovers_builtin_and_custom_without_loading_frames(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            builtins = root / "built_in"
            custom = root / "user_data"
            legacy = root / "characters"
            for folder in (builtins / "fox", custom / "my_pet", legacy / "tiny_cat"):
                (folder / "idle").mkdir(parents=True)
                (folder / "idle" / "frame_0.png").write_bytes(b"placeholder")
                (folder / "manifest.json").write_text(json.dumps({
                    "name": folder.parent.name + " " + folder.name,
                    "animations": {"idle": {"folder": "idle", "fps": 8}},
                    "states": {"idle": ["idle"]},
                }), encoding="utf-8")

            entries = discover_characters(builtins, custom, legacy_root=legacy)
            by_folder = {entry.path.name: entry for entry in entries}

            self.assertEqual(set(by_folder), {"fox", "my_pet", "tiny_cat"})
            self.assertTrue(by_folder["fox"].built_in)
            self.assertTrue(by_folder["tiny_cat"].built_in)
            self.assertFalse(by_folder["my_pet"].built_in)
            self.assertEqual(by_folder["my_pet"].animations, ("idle",))
            self.assertEqual(by_folder["my_pet"].frame_count, 1)

    def test_ignores_invalid_or_incomplete_manifests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            builtins = root / "built_in"
            custom = root / "custom"
            bad = builtins / "broken"
            bad.mkdir(parents=True)
            (bad / "manifest.json").write_text("not json", encoding="utf-8")
            empty = custom / "empty"
            empty.mkdir(parents=True)
            (empty / "manifest.json").write_text(
                json.dumps({"name": "Empty", "animations": {}}), encoding="utf-8"
            )
            self.assertEqual(discover_characters(builtins, custom), [])


if __name__ == "__main__":
    unittest.main()
