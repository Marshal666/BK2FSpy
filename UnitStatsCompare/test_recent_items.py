import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from recent_items import history_path, load_recent_items, save_recent_items


class RecentFoldersTests(unittest.TestCase):
    def test_existing_histories_survive_the_dependency_upgrade(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for platform, folder in (
                ("win32", root / "FM_Production"),
                ("linux", root),
                ("darwin", root / "Library" / "Application Support"),
            ):
                with (
                    self.subTest(platform=platform),
                    patch("sys.platform", platform),
                    patch.object(Path, "home", return_value=root),
                    patch.dict(os.environ, {"LOCALAPPDATA": tmp, "XDG_DATA_HOME": tmp}),
                ):
                    # Seed the path independently of the new resolver, as the previous app did.
                    old_file = folder / "BK2_Stats_Compare" / "recent_items.json"
                    old_file.parent.mkdir(parents=True)
                    original = [["Stock", "/game/Data", ""]]
                    old_file.write_text(json.dumps(original), encoding="utf-8")
                    self.assertEqual(history_path(), old_file)
                    self.assertEqual(load_recent_items(), original)
                    updated = original + [["Mod", "/game/Data", "/mods/Test"]]
                    save_recent_items(updated)
                    self.assertEqual(json.loads(old_file.read_text(encoding="utf-8")), updated)
