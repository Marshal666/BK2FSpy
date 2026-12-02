import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from legacy_settings import legacy_rules


class LegacySettingsTests(unittest.TestCase):
    def test_config_order_includes_and_selected_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"OPENBK2_USER_DATA_DIR": ""}):
            root = Path(tmp)
            data, profiles, mod = root / "Data", root / "Profiles", root / "Mods" / "Example"
            for folder in (data, profiles / "Player One", profiles / "default_profile", mod / "Data"):
                folder.mkdir(parents=True)
            (profiles / "startup.cfg").write_text(r"exec .\profiles\CONSTS.CFG")
            (profiles / "consts.cfg").write_text(
                "setvar AI.Common.AreaDamageCoeff = 0.3 // trailing comment\n"
                "exec nested.cfg\n"
                "setvar AI.Common.ArmorForAreaDamage = 200"
            )
            (profiles / "nested.cfg").write_text("exec consts.cfg\nsetvar AI.Artillery.DispersionRatio.CannonMax = 3.5")
            (profiles / "global.cfg").write_text('setvar profile_name = "Player One"')
            (profiles / "Player One" / "user.cfg").write_text("setvar AI.Common.MaxFireRangeToShootByLine = 1440")
            (profiles / "default_profile" / "user.cfg").write_text("setvar AI.Common.MaxFireRangeToShootByLine = 1536")
            (mod / "mod_config.cfg").write_text(
                "setvar AI.Common.AreaDamageCoeff = 0.42\nsetvar AI.Common.ArmorForAreaDamage = 350"
            )
            (profiles / "autoexec.cfg").write_text("setvar AI.Common.ArmorForAreaDamage = 380")
            (profiles / "game.cfg").write_text("setvar AI.Common.ArmorForAreaDamage = 400")
            self.assertEqual(
                legacy_rules(data, mod / "Data"),
                {
                    "AreaDamageCoeff": 0.42,
                    "ArmorForAreaDamage": 400,
                    "CommonMaxFireRangeToShootByLine": 1440,
                    "ArtilleryDispersionRatioCannonMax": 3.5,
                },
            )

    def test_explicit_user_profile_root_and_variant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profiles = root / "user" / "Expansion" / "Profiles"
            profiles.mkdir(parents=True)
            (root / "install" / "Data").mkdir(parents=True)
            (root / "install" / "app_name.txt").write_text("Expansion")
            (profiles / "startup.cfg").write_text("setvar AI.Common.MaxFireRangeToShootByLine = 1440")
            with patch.dict(os.environ, {"OPENBK2_USER_DATA_DIR": str(root / "user")}):
                self.assertEqual(legacy_rules(root / "install" / "Data"), {"CommonMaxFireRangeToShootByLine": 1440})


if __name__ == "__main__":
    unittest.main()
