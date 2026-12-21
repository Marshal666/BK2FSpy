import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from game_data_loader import Catalog
from game_resources import GameResources
from unit_analysis import unit_metrics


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
			<AntiChemicalArmors><Item><Min>70</Min><Max>75</Max></Item><Item/></AntiChemicalArmors>
			<platforms><Item><guns><Item/><Item><Weapon href="../../Weapons/Main.xdb#xpointer(/WeaponRPGStats)"/>
			</Item></guns></Item></platforms></MechUnitRPGStats>""",
        )
        self.put(
            "Weapons/Main.xdb",
            """
			<WeaponRPGStats><shells><Item/><Item><CoverCrackRandom>0.625</CoverCrackRandom>
			<AABBCrackBase>1.5</AABBCrackBase><piercingType>Chemical</piercingType></Item></shells></WeaponRPGStats>""",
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
        self.assertEqual(first.stats["AccelerationTime"], 2)
        self.assertEqual(first.anti_chemical_armors, [[70, 75], [100, 120]])
        self.assertEqual(first.weapons[0].stats["piercingType"], "Kinetic")
        self.assertEqual(first.weapons[1].stats["piercingType"], "Chemical")
        self.assertEqual(first.weapons[0].stats["AABBCrackBase"], 0)
        self.assertEqual(first.weapons[1].stats["AABBCrackBase"], 1.5)
        self.assertEqual(first.weapons[1].stats["CoverCrackRandom"], 0.625)
        self.assertEqual(first.weapons[1].stats["AreaCrackingBase"], 0.5)
        first.armors[0][0] = 9
        first.anti_chemical_armors[0][0] = 90
        first.weapons[0].stats["DamagePower"] = 1
        self.assertEqual(second.armors[0][0], 2)
        self.assertEqual(second.anti_chemical_armors[0][0], 70)
        self.assertEqual(second.weapons[0].stats["DamagePower"], 50)

    def test_sight_and_movement_use_modified_engine_values(self):
        self.put(
            "Tank.xdb",
            """<MechUnitRPGStats><Sight>25</Sight><Speed>36</Speed><RotateSpeed>45</RotateSpeed>
            <AccelerationTime>4</AccelerationTime></MechUnitRPGStats>""",
        )
        self.put(
            "Plane.xdb",
            "<MechUnitRPGStats><DBtype>DB_RPG_TYPE_AVIA_FIGHTER</DBtype><Speed>200</Speed></MechUnitRPGStats>",
        )
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        unit = catalog.load_unit("Tank.xdb")
        self.assertEqual(unit.anti_chemical_armors, [])
        self.assertEqual(unit_metrics(unit, {}, catalog.rules)["Acceleration"], "2.5 m/s²")
        # Add 9 km/h and 45 degrees per second, expressed in the engine's per-ms units.
        bonuses = {"SightRange": (0, 0.8, 0), "Speed": (0.08, 2, 0), "RotateSpeed": (8.192, 1, 0)}
        values = unit_metrics(unit, bonuses, catalog.rules)
        self.assertEqual(values["Sight radius"], "20 m")
        self.assertEqual(values["Forward speed"], "90 km/h")
        self.assertEqual(values["Turn speed"], "90 deg/s")
        self.assertEqual(values["Acceleration"], "6.25 m/s²")
        for seconds in (0, -1):
            unit.stats["AccelerationTime"] = seconds
            self.assertEqual(unit_metrics(unit, {}, catalog.rules)["Acceleration"], "Instant")
        self.assertNotIn("Acceleration", unit_metrics(catalog.load_unit("Plane.xdb"), {}, catalog.rules))

    def test_rotation_hold_only_applies_to_a_movable_turret(self):
        def platform(speed, arc):
            return (
                f"<Item><HorizontalRotationSpeed>{speed}</HorizontalRotationSpeed>"
                f"<constraint><Max>{arc}</Max></constraint></Item>"
            )

        for name, turret in (
            ("Hull", ""),
            ("Fixed", platform(0, 1)),
            ("Tiny", platform(1, 1e-6)),
            ("Tank", platform(2, 1)),
        ):
            self.put(
                f"{name}.xdb",
                f"<MechUnitRPGStats><platforms>{platform(1, 1)}{turret}</platforms></MechUnitRPGStats>",
            )
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        for name in ("Hull", "Fixed", "Tiny"):
            self.assertFalse(catalog.load_unit(f"{name}.xdb").has_rotating_turret)
        tank = catalog.load_unit("Tank.xdb")
        self.assertEqual(unit_metrics(tank, {}, catalog.rules)["Turret order hold"], "0.5 s")
        catalog.rules["RotateTurretHoldTime"] = -50
        self.assertEqual(unit_metrics(tank, {}, catalog.rules)["Turret order hold"], "0 s")

    def test_cut_setup_times_removes_only_the_idle_delay(self):
        self.put("GameRoot.xdb", '<GameRoot><Consts href="Game.xdb"/></GameRoot>')
        self.put("Game.xdb", '<GameConsts><AI href="AI.xdb"/></GameConsts>')
        self.put(
            "AI.xdb",
            """<AIGameConsts><CutSetupTimes>true</CutSetupTimes>
            <RotateTurretHoldTime>750</RotateTurretHoldTime></AIGameConsts>""",
        )
        self.put(
            "Gun.xdb",
            """<MechUnitRPGStats><DBtype>DB_RPG_TYPE_ART_GUN</DBtype>
            <UninstallRotate>1.2349</UninstallRotate><UninstallTransport>3</UninstallTransport></MechUnitRPGStats>""",
        )
        catalog = Catalog(self.base)
        self.addCleanup(catalog.close)
        gun = catalog.load_unit("Gun.xdb")
        self.assertEqual(catalog.rules["RotateTurretHoldTime"], 750)
        setup = unit_metrics(gun, {}, catalog.rules)
        self.assertEqual(setup["Move/turn setup"], "1.234 s")
        self.assertEqual(setup["Towing setup"], "3 s")
        self.assertEqual(setup["Auto-deploy wait"], "None")
        catalog.rules["CutSetupTimes"] = False
        self.assertEqual(unit_metrics(gun, {}, catalog.rules), {**setup, "Auto-deploy wait": "1.5 to 2 s"})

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
