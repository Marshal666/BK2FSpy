import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from game_data_loader import Catalog
from game_resources import GameResources


class GameDataTests(unittest.TestCase):
    def setUp(self):
        profile = patch.dict(os.environ, {"OPENBK2_USER_DATA_DIR": ""})
        profile.start()
        self.addCleanup(profile.stop)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name, "Data")
        self.base.mkdir()
        self.mod = Path(tmp.name, "Mod")
        self.mod.mkdir()

    def put(self, path, xml):
        target = self.base / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(xml, encoding="utf-8")

    def test_pak_loose_tie_and_mod_precedence(self):
        with ZipFile(self.base / "STATS.PAK", "w") as archive:
            archive.writestr(ZipInfo("Records/Tank.XDB", (2020, 1, 1, 0, 0, 0)), b"packed")
        self.put("records/TANK.xdb", "loose")
        loose = self.base / "records/TANK.xdb"
        os.utime(loose, (1577836801, 1577836801))
        with self.subTest("same two-second tick stays packed"):
            data = GameResources(self.base)
            try:
                self.assertEqual(data.read("RECORDS\\tank.xdb"), b"packed")
            finally:
                data.close()
        os.utime(loose, (1577836802, 1577836802))
        data = GameResources(self.base)
        try:
            self.assertEqual(data.read("records/tank.xdb"), b"loose")
        finally:
            data.close()
        with ZipFile(self.mod / "Patch.pak", "w") as archive:
            archive.writestr(ZipInfo("Records/Tank.XDB", (1985, 1, 1, 0, 0, 0)), b"mod")
        data = GameResources(self.base, self.mod)
        try:
            self.assertEqual(data.read("records/tank.xdb"), b"mod")
        finally:
            data.close()

    def test_loadout_defaults_and_independent_edits(self):
        self.put(
            "Units/Test/MechUnitRPGStats.xdb",
            """
			<MechUnitRPGStats><KeyName>Fixture</KeyName><CoverStrengthMin>1.125</CoverStrengthMin>
			<AABBHalfSize><x>8</x><y>12</y></AABBHalfSize><armors><Item><Min>2</Min><Max>4</Max></Item></armors>
			<platforms><Item><guns><Item/><Item><Weapon href="../../Weapons/Main.xdb#xpointer(/WeaponRPGStats)"/>
			</Item></guns></Item></platforms></MechUnitRPGStats>""",
        )
        self.put(
            "Weapons/Main.xdb",
            """
			<WeaponRPGStats><shells><Item/><Item><CoverCrackRandom>0.625</CoverCrackRandom>
			<AABBCrackBase>1.5</AABBCrackBase></Item></shells></WeaponRPGStats>""",
        )
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        self.assertEqual(catalog.rules["AreaDamageCoeff"], 0.2)
        self.assertEqual(catalog.rules["ArmorForAreaDamage"], 10)
        first = catalog.load_unit(catalog.unit_paths[0])
        second = catalog.load_unit("/Units/Test/MechUnitRPGStats.xdb")
        self.assertEqual(first.stats["AABBStrengthMax"], 1.0)
        self.assertEqual(first.stats["CoverStrengthMin"], 1.125)
        self.assertEqual(first.stats["AABBHalfSizeY"], 12)
        self.assertEqual(first.weapons[0].stats["AABBCrackBase"], 0)
        self.assertEqual(first.weapons[1].stats["AABBCrackBase"], 1.5)
        self.assertEqual(first.weapons[1].stats["CoverCrackRandom"], 0.625)
        self.assertEqual(first.weapons[1].stats["AreaCrackingBase"], 0.5)
        first.armors[0][0] = 9
        first.weapons[0].stats["DamagePower"] = 1
        self.assertEqual(second.armors[0][0], 2)
        self.assertEqual(second.weapons[0].stats["DamagePower"], 50)

    def test_ai_rules_and_single_experience_source(self):
        self.put("GameRoot.xdb", '<GameRoot><Consts href="Config/Root.xdb"/></GameRoot>')
        self.put("Config/Root.xdb", '<GameConsts><AI href="AI.xdb"/></GameConsts>')
        self.put(
            "Config/AI.xdb",
            """
			<AIGameConsts><AIPropertyConsts href="Props.xdb"/><AreaDamageSystem>ResistanceBased</AreaDamageSystem>
			<AreaDamageFalloff><b>-0.5</b></AreaDamageFalloff>
			<Common><expLevels><Item href="Experience.xdb"/></expLevels></Common></AIGameConsts>""",
        )
        self.put(
            "Config/Props.xdb",
            "<AIPropertyConsts><CommonAreaDamageCoeff>0.4</CommonAreaDamageCoeff></AIPropertyConsts>",
        )
        self.put(
            "Config/Experience.xdb",
            """
			<AIExpLevel><DBType>RT_TANKS</DBType><levels><Item><StatsBonus href="First.xdb"/></Item>
			<Item><StatsBonus href="Second.xdb"/></Item></levels></AIExpLevel>""",
        )
        self.put("Config/First.xdb", "<UnitStatsModifier><Cover><MultBonus>0.5</MultBonus></Cover></UnitStatsModifier>")
        self.put(
            "Config/Second.xdb", "<UnitStatsModifier><Cover><MultBonus>0.25</MultBonus></Cover></UnitStatsModifier>"
        )
        self.put("Soldier.xdb", "<InfantryRPGStats/>")
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        self.assertEqual(catalog.rules["AreaDamageSystem"], "ResistanceBased")
        self.assertEqual(catalog.rules["AreaDamageFalloff"], {"a": -1.0, "b": -0.5, "c": 1.0})
        self.assertEqual(catalog.rules["AreaDamageCoeff"], 0.4)
        unit = catalog.load_unit("soldier.xdb")
        self.assertTrue(unit.stats["Infantry"])
        unit.abilities["ability"] = {"Cover": (0.25, 2.0, 1)}
        self.assertEqual(catalog.bonuses(unit, {"ability"}, False, "RT_TANKS", 2)["Cover"], (0.25, 0.5, 1))

    def test_entrenchment_uses_vehicle_size_or_selected_foxhole(self):
        self.put("GameRoot.xdb", '<GameRoot><Consts href="Game.xdb"/></GameRoot>')
        self.put("Game.xdb", '<GameConsts><AI href="AI.xdb"/></GameConsts>')
        self.put(
            "AI.xdb",
            """
            <AIGameConsts><TankPits><digTankPits><Item href="Large.xdb"/><Item href="Small.xdb"/></digTankPits></TankPits>
            <FoxHoles><Item href="Small.xdb"/><Item href="Large.xdb"/></FoxHoles></AIGameConsts>""",
        )
        for pit, length, cover in (("Large", 80, 0.5), ("Small", 30, 0.75)):
            self.put(
                f"{pit}.xdb",
                f"<MechUnitRPGStats><AABBHalfSize><y>{length}</y></AABBHalfSize>"
                f'<InnerUnitBonus href="{pit}Bonus.xdb"/></MechUnitRPGStats>',
            )
            self.put(
                f"{pit}Bonus.xdb",
                f"<UnitStatsModifier><Cover><MultBonus>{cover}</MultBonus></Cover></UnitStatsModifier>",
            )
        self.put("Soldier.xdb", "<InfantryRPGStats/>")
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        vehicle = catalog.load_unit("Small.xdb")
        self.assertEqual(catalog.bonuses(vehicle, [], True, "", 1)["Cover"][1], 0.75)
        soldier = catalog.load_unit("Soldier.xdb")
        self.assertEqual(catalog.bonuses(soldier, [], True, "", 1, "large.xdb")["Cover"][1], 0.5)


if __name__ == "__main__":
    unittest.main()
