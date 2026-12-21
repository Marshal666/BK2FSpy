import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from game_data_loader import Catalog


class EnvironmentModifierTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name)
        (data / "Config").mkdir()
        (data / "Units").mkdir()
        records = {
            "GameRoot.xdb": '<GameRoot><Consts href="Config/Game.xdb"/></GameRoot>',
            "Config/Game.xdb": '<GameConsts><AI href="AI.xdb"/></GameConsts>',
            "Config/Props.xdb": "<AIPropertyConsts/>",
            "Config/AI.xdb": """<AIGameConsts><AIPropertyConsts href="Props.xdb"/><Common>
                <NightStatModifier href="Night.xdb"/><BadWeatherStatModifier href="Rain.xdb"/>
                </Common></AIGameConsts>""",
            "Config/Night.xdb": """<UnitStatsModifier>
                <SightRange><MultBonus>0.8</MultBonus></SightRange>
                <WeaponDispersion><MultBonus>1.5</MultBonus></WeaponDispersion>
                </UnitStatsModifier>""",
            "Config/Rain.xdb": """<UnitStatsModifier>
                <SightRange><MultBonus>0.9</MultBonus></SightRange>
                <WeaponDispersion><MultBonus>1.3</MultBonus></WeaponDispersion>
                </UnitStatsModifier>""",
            "Units/Ordinary.xdb": '<InfantryRPGStats><NighttimeModifier href=""/></InfantryRPGStats>',
            "Units/Scout.xdb": """<InfantryRPGStats><NighttimeModifier href="Neutral.xdb"/>
                </InfantryRPGStats>""",
            "Units/Vehicle.xdb": """<MechUnitRPGStats><BadWeatherModifier href="Custom.xdb"/>
                </MechUnitRPGStats>""",
            "Units/Neutral.xdb": "<UnitStatsModifier/>",
            "Units/Custom.xdb": """<UnitStatsModifier>
                <SightRange><MultBonus>0.5</MultBonus></SightRange></UnitStatsModifier>""",
        }
        for path, xml in records.items():
            (data / path).write_text(xml, encoding="utf-8")
        self.catalog = Catalog(data)
        self.addCleanup(self.catalog.close)

    def bonuses(self, unit_path, **conditions):
        unit = self.catalog.load_unit("Units/" + unit_path + ".xdb")
        return self.catalog.bonuses(unit, [], False, "", 1, **conditions)

    def test_global_sources_follow_independent_battle_conditions(self):
        self.assertEqual(self.bonuses("Ordinary"), {})
        self.assertEqual(self.bonuses("Ordinary", night=True)["SightRange"], (0, 0.8, 0))
        self.assertEqual(self.bonuses("Ordinary", bad_weather=True)["SightRange"], (0, 0.9, 0))
        both = self.bonuses("Ordinary", night=True, bad_weather=True)
        self.assertAlmostEqual(both["SightRange"][1], 0.72)
        self.assertAlmostEqual(both["WeaponDispersion"][1], 1.95)

    def test_neutral_night_override_preserves_global_weather(self):
        scout = self.catalog.load_unit("Units/Scout.xdb")
        self.assertEqual(scout.night_override, "units/neutral.xdb")
        self.assertEqual(scout.weather_override, "")
        self.assertEqual(self.bonuses("Scout", night=True), {})
        self.assertEqual(
            self.bonuses("Scout", night=True, bad_weather=True),
            {"SightRange": (0, 0.9, 0), "WeaponDispersion": (0, 1.3, 0)},
        )

    def test_custom_weather_replaces_the_whole_record_and_stacks_with_night(self):
        vehicle = self.catalog.load_unit("Units/Vehicle.xdb")
        self.assertEqual(vehicle.night_override, "")
        self.assertEqual(vehicle.weather_override, "units/custom.xdb")
        self.assertEqual(self.bonuses("Vehicle", bad_weather=True), {"SightRange": (0, 0.5, 0)})
        self.assertEqual(
            self.bonuses("Vehicle", night=True, bad_weather=True),
            {"SightRange": (0, 0.4, 0), "WeaponDispersion": (0, 1.5, 0)},
        )


if __name__ == "__main__":
    unittest.main()
