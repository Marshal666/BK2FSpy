import math
import unittest
from types import SimpleNamespace

from probability_calculation import (
    DamageBand,
    applied_damage,
    crack_probability,
    damage_rolls,
    modified,
    piercing_probability,
    shots_and_bursts,
)
from unit_comparer import compare, firing_range, uses_chemical_armor


class ProbabilityTests(unittest.TestCase):
    def test_crack_boundaries_and_partial_overlap(self):
        self.assertEqual(crack_probability(1.0, 0, 1.00000001, 1.00000001), 1)
        self.assertEqual(crack_probability(1, -2, 1, 0), 1)
        self.assertEqual(crack_probability(0, 0, 1, 1), 0)
        self.assertEqual(crack_probability(0.5, 0.5, 0, 1), 0.5)
        self.assertEqual(crack_probability(3, 0, 2, 6), 0.25)
        self.assertEqual(crack_probability(2, 2, 2, 6), 0.125)
        self.assertEqual(crack_probability(2, 2, 2, 2), 0.5)

    def test_integer_piercing_matches_enumeration(self):
        # Include reversed armor endpoints, modified negative rolls and C++ truncation.
        for modifier in ((0, 1, 0), (3, 1, 0), (0.25, 1.5, 0), (-1, -0.5, 0), (0, 1, 1)):
            for lo, hi in ((0, 3), (2, 1), (-2, 1), (-10, 4), (0, 0), (3, 3)):
                for pierce, variation in ((2, 0), (0, 3), (-3, 1), (10, 12)):
                    rolls = [
                        int(modified(max(0, n), modifier)) for n in range(pierce - variation, pierce + variation + 1)
                    ]
                    armors = range(lo, max(lo, hi) + 1)
                    expected = sum(p >= a for p in rolls for a in armors) / (len(rolls) * len(armors))
                    with self.subTest(modifier=modifier, armor=(lo, hi), piercing=(pierce, variation)):
                        self.assertEqual(piercing_probability(lo, hi, pierce, variation, modifier), expected)

    def test_clamp_before_modifiers_and_splash_before_durability(self):
        bands = applied_damage(damage_rolls(0, 2, (1, 2, 0)), 1.0, 0.5, (-1, 4, 0))
        self.assertCountEqual(bands, [DamageBand(0.5, 0, 0), DamageBand(0.5, 0, 8)])
        self.assertEqual(sum(b.at_least(4) for b in bands), 0.25)
        self.assertEqual(sum(b.at_least(8) for b in bands), 0)

    def test_binary32_piercing_before_integer_truncation(self):
        self.assertLess(100 * 0.58, 58)
        self.assertEqual(piercing_probability(58, 58, 100, 0, (0, 0.58, 0)), 1.0)

    def test_expected_shots_and_completed_bursts(self):
        self.assertEqual(shots_and_bursts([DamageBand(1, 49.9, 50)], 100, 2), (3, 2))
        self.assertEqual(shots_and_bursts([DamageBand(1, 25, 25)], 100, 3), (4, 2))
        shots, bursts = shots_and_bursts([DamageBand(0.5, 100, 100)], 100, 2)
        self.assertEqual(shots, 2)
        self.assertAlmostEqual(bursts, 4 / 3)
        self.assertEqual(shots_and_bursts([], 100, 3), (math.inf, math.inf))
        # For U[0,HP], the expected number of draws until their sum exceeds HP is e.
        shots, _ = shots_and_bursts([DamageBand(1, 0, 100), DamageBand(0, -1000, -100)], 100, 4)
        self.assertAlmostEqual(shots, math.e, delta=0.01)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.shell = dict(
            RangeMax=30,
            Dispersion=0,
            Piercing=30,
            PiercingRandom=0,
            DamagePower=25,
            DamageRandom=0,
            AmmoPerBurst=3,
            AimingTime=1.5,
            RelaxTime=2,
            FireRate=600,
            trajectory="TRAJECTORY_LINE",
        )
        self.attacker = SimpleNamespace(weapons=[SimpleNamespace(stats=self.shell)], stats={})
        self.stats = dict(AABBHalfSizeX=5, AABBHalfSizeY=10, SmallAABBCoeff=1, MaxHP=100)
        self.defender = SimpleNamespace(stats=self.stats, armors=[[10, 10] for _ in range(6)])

    def compare(self, rules=None, attacker=None, defender=None, angle=0, side="Auto"):
        return compare(self.attacker, 0, self.defender, 10, angle, side, attacker or {}, defender or {}, rules or {})

    def test_integer_armor_and_burst_timing(self):
        self.defender.armors[0] = [30.9, 30.99]
        outcome = self.compare()
        self.assertEqual(outcome["Penetration given combat-box hit (%)"], 100)
        self.assertEqual(outcome["Estimated shots to kill"], 4)
        self.assertAlmostEqual(outcome["Estimated firing time to kill (s)"], 3.7)
        self.assertAlmostEqual(self.compare({"AttackerEntrenched": True})["Estimated firing time to kill (s)"], 5.2)

    def test_selected_shell_piercing_type_and_partial_side_fallback(self):
        self.defender.anti_chemical_armors = [[30.999999, 31.9], [0, 0]]
        self.defender.armors[1] = [31, 31]
        # Front chemical armor truncates to [30, 31]. An authored zero left side
        # is a real override, and the unprovided back side uses the kinetic range.
        cases = ((0, 30, 50), (90, 0, 100), (180, 10, 100))
        for piercing_type in ("Chemical", 1, "1"):
            self.attacker.weapons = [
                SimpleNamespace(stats=self.shell),
                SimpleNamespace(stats=dict(self.shell, piercingType=piercing_type)),
            ]
            for angle, minimum, expected in cases:
                with self.subTest(piercing_type=piercing_type, angle=angle):
                    result = compare(self.attacker, 1, self.defender, 10, angle, "Auto", {}, {}, {})
                    side = {0: "Front", 90: "Left", 180: "Back"}[angle]
                    self.assertEqual(result[f"{side} armor minimum"], minimum)
                    self.assertEqual(result["Direct damage roll per projectile (%)"], expected)
        for piercing_type in (None, "Kinetic", 0):
            with self.subTest(piercing_type=piercing_type):
                if piercing_type is not None:
                    self.shell["piercingType"] = piercing_type
                self.assertEqual(self.compare(angle=90)["Direct damage roll per projectile (%)"], 0)
        self.assertTrue(uses_chemical_armor(self.defender, "Left", "Chemical"))
        self.assertFalse(uses_chemical_armor(self.defender, "Back", "Chemical"))

    def test_chemical_top_bottom_empty_profile_and_infantry(self):
        self.defender.anti_chemical_armors = [[31, 31] for _ in range(5)]
        self.shell.update(trajectory="TRAJECTORY_HOWITZER", Area2=1, piercingType="Chemical")
        self.assertEqual(self.compare()["Top armor minimum"], 31)
        self.assertEqual(self.compare()["Direct damage roll per projectile (%)"], 0)
        self.assertEqual(self.compare(side="Bottom")["Direct damage roll per projectile (%)"], 100)
        self.defender.anti_chemical_armors.clear()
        self.assertEqual(self.compare()["Direct damage roll per projectile (%)"], 100)
        self.defender.anti_chemical_armors = [[1000, 1000] for _ in range(6)]
        self.stats["Infantry"] = True
        self.assertFalse(uses_chemical_armor(self.defender, "Top", "Chemical"))
        self.assertEqual(self.compare()["Top armor minimum"], 0)
        self.assertEqual(self.compare()["Direct damage roll per projectile (%)"], 100)

    def test_chemical_shell_splash_uses_kinetic_armor_only_in_legacy(self):
        self.stats["AABBCenterX"] = 37
        self.shell.update(
            Area=2, Area2=2, DamagePower=100, piercingType="Chemical", AreaCrackingBase=1, AreaCrackingRandom=0
        )
        for regular, chemical, expected in ((300, 500, 100), (301, 0, 0)):
            with self.subTest(regular=regular, chemical=chemical):
                self.defender.armors[0] = [regular, regular]
                self.defender.anti_chemical_armors = [[chemical, chemical]]
                result = self.compare()
                self.assertEqual(result["Front armor minimum"], chemical)
                self.assertEqual(result["Splash damage roll per projectile (%)"], expected)
                self.assertEqual(result["Mean damage per projectile"], expected * 0.3)
                self.assertEqual(
                    self.compare({"AreaDamageSystem": "ResistanceBased"})["Splash damage roll per projectile (%)"], 100
                )

    def test_direct_rejection_never_retries_as_splash(self):
        self.stats.update(AABBCenterX=4, SmallAABBCoeff=0.1)
        self.shell.update(Area=10, Area2=20)
        outcome = self.compare()
        self.assertEqual(outcome["Visual footprint hit (%)"], 100)
        self.assertEqual(outcome["No damage roll per projectile (%)"], 100)
        self.assertEqual(outcome["Estimated shots to kill"], math.inf)
        self.stats.update(AABBStrengthMin=0, AABBStrengthMax=1)
        self.shell.update(AABBCrackBase=0.5, CoverCrackBase=1)
        outcome = self.compare(defender={"Cover": (0, 0, 0)})
        self.assertEqual(outcome["AABB crack (%)"], 50)
        self.assertEqual(outcome["Direct damage roll per projectile (%)"], 50)
        self.assertEqual(outcome["Estimated shots to kill"], 8)

    def test_cover_bypass_and_modifier_order(self):
        self.stats.update(CoverStrengthMin=0, CoverStrengthMax=1)
        self.shell.update(CoverCrackBase=0.5)
        outcome = self.compare(defender={"Cover": (0.2, 0.5, 0)})
        self.assertEqual(outcome["Pass cover given hit (%)"], 80)
        self.assertTrue(math.isclose(outcome["Reflected direct impact (%)"], 20))

    def test_auto_side_and_bottom_bypass(self):
        for angle, side in ((45, "Front"), (46, "Left"), (180, "Back"), (315, "Right"), (316, "Front")):
            self.assertIn(side + " armor minimum", self.compare(angle=angle))
        self.stats.update(AABBCenterX=4, SmallAABBCoeff=0.1)
        self.assertEqual(self.compare(side="Bottom")["Combat footprint hit (%)"], 100)
        self.assertEqual(self.compare({"IgnoreAABBCoeff": True})["Combat footprint hit (%)"], 100)
        self.shell.update(trajectory="TRAJECTORY_HOWITZER", Area2=1)
        self.assertIn("Top armor minimum", self.compare())

    def test_legacy_and_resistance_splash(self):
        self.stats["AABBCenterX"] = 37
        self.shell.update(Area=2, Area2=0.25, DamagePower=100)
        self.defender.armors[0] = [10, 11]
        outcome = self.compare({"AreaDamageCoeff": 0.2, "ArmorForAreaDamage": 10}, defender={"Durability": (-3, 2, 0)})
        self.assertEqual(outcome["Splash damage roll per projectile (%)"], 50)
        self.assertEqual(outcome["Mean damage per projectile"], 17)
        self.assertEqual(self.compare({"ArmorForAreaDamage": 9})["Splash damage roll per projectile (%)"], 0)
        self.shell.update(AreaCrackingBase=1, AreaCrackingRandom=0)
        outcome = self.compare({"AreaDamageSystem": "ResistanceBased"})
        self.assertEqual(outcome["Splash damage roll per projectile (%)"], 100)
        self.assertEqual(outcome["Mean damage per projectile"], 75)
        self.stats["MaxHP"] = 75
        self.assertEqual(self.compare({"AreaDamageSystem": "ResistanceBased"})["One-shot per projectile (%)"], 100)

    def test_legacy_defaults_use_300_armor_and_30_percent_shell_damage(self):
        self.stats["AABBCenterX"] = 37
        self.shell.update(Area=2, Area2=2, DamagePower=100, Piercing=0)
        self.defender.armors[0] = [300, 300]
        outcome = self.compare()
        self.assertEqual(outcome["Splash damage roll per projectile (%)"], 100)
        self.assertEqual(outcome["Mean damage per projectile"], 30)
        self.defender.armors[0] = [301, 301]
        self.shell["Piercing"] = 10000
        self.assertEqual(self.compare()["Splash damage roll per projectile (%)"], 0)

    def test_exact_mean_of_a_quadratic_profile_across_random_impacts(self):
        self.stats.update(AABBHalfSizeX=0, AABBHalfSizeY=0)
        self.shell.update(
            Area=1, Area2=1, DamagePower=100, Dispersion=1.875, Piercing=0, AreaCrackingBase=1, AreaCrackingRandom=0
        )
        profile = {"a": -0.75, "b": -0.125, "c": 0.95}
        outcome = self.compare({"AreaDamageSystem": "ResistanceBased", "AreaDamageFalloff": profile})
        # The point-sized unit's visual footprint excludes the first sqrt(.001) units.
        # For this circular shot distribution, impact distance is uniform from 0 to 20.
        inner, outer, radius = math.sqrt(0.001), 20.0, 32.0
        probability = (outer - inner) / outer
        first = (outer**2 - inner**2) / (2 * outer * radius)
        second = (outer**3 - inner**3) / (3 * outer * radius**2)
        expected = 100 * (profile["a"] * second + profile["b"] * first + profile["c"] * probability)
        self.assertAlmostEqual(outcome["Mean damage per projectile"], expected)

    def test_collapsed_splash_box_uses_edge_falloff_beyond_authored_radius(self):
        self.stats.update(AABBHalfSizeX=0.001, AABBHalfSizeY=0.001, AABBCenterX=0.02, SmallAABBCoeff=0)
        self.shell.update(
            Area=0.01 / 32, Area2=1, DamagePower=100, Dispersion=0.0001, AreaCrackingBase=1, AreaCrackingRandom=0
        )
        outcome = self.compare(
            {"AreaDamageSystem": "ResistanceBased", "AreaDamageFalloff": {"a": -0.5, "b": 0, "c": 1}}
        )
        self.assertEqual(outcome["Splash damage roll per projectile (%)"], 100)
        self.assertEqual(outcome["Mean damage per projectile"], 50)

    def test_infantry_area2_fallback_and_new_mode(self):
        self.stats.update(Infantry=True, AABBCenterX=15)
        self.shell.update(Area=0.1, Area2=1, CoverCrackBase=0, AreaCrackingBase=1, AreaCrackingRandom=0)
        covered = {"Cover": (0, 1, 1)}
        self.assertEqual(self.compare(defender=covered)["Splash damage roll per projectile (%)"], 100)
        self.assertEqual(
            self.compare({"InfantryProne": True}, defender=covered)["Splash damage roll per projectile (%)"], 0
        )
        self.assertEqual(
            self.compare({"AreaDamageSystem": "ResistanceBased"}, defender=covered)[
                "Splash damage roll per projectile (%)"
            ],
            0,
        )
        self.assertEqual(
            self.compare({"AreaDamageSystem": "ResistanceBased"})["Splash damage roll per projectile (%)"], 100
        )

    def test_track_targeting_and_survival(self):
        self.stats.update(DBtype="DB_RPG_TYPE_ARM_LIGHT", AABBCenterX=4, SmallAABBCoeff=0.1)
        outcome = self.compare({"TrackTargeting": True}, defender={"Cover": (0, 0, 0)})
        self.assertEqual(outcome["Direct damage roll per projectile (%)"], 100)
        self.assertEqual(outcome["Break track per projectile (%)"], 100)
        self.assertEqual(outcome["Mean damage per projectile"], 12.5)
        self.stats["MaxHP"] = 12.5
        self.assertEqual(self.compare({"TrackTargeting": True})["Break track per projectile (%)"], 0)

    def test_bomb_height_special_trajectories_and_no_burst(self):
        self.shell.update(trajectory="TRAJECTORY_BOMB", Dispersion=3)
        outcome = self.compare({"BombReleaseHeight": 5})
        self.assertEqual(outcome["Dispersion radius (m)"], 0.5)
        self.assertIn("Top armor minimum", outcome)
        self.assertNotIn("One-shot per projectile (%)", self.compare())
        self.shell.update(trajectory="TRAJECTORY_SAM")
        self.assertIn("Bottom armor minimum", self.compare())
        self.shell.update(DamageType="DAMAGE_FOG")
        self.assertEqual(self.compare()["One-shot per projectile (%)"], 0)
        self.shell.update(trajectory="TRAJECTORY_LINE", DamageType="DAMAGE_HEALTH", AmmoPerBurst=0)
        self.assertIn("One-shot per projectile (%)", self.compare())
        self.assertNotIn("Estimated shots to kill", self.compare())

    def test_ground_range_cap_and_modified_dispersion(self):
        self.shell.update(RangeMax=100, Dispersion=1)
        self.assertEqual(firing_range(self.attacker, self.shell, {"CommonMaxFireRangeToShootByLine": 1440}), (0, 45))
        self.defender.stats["DBtype"] = "DB_RPG_TYPE_AVIA_FIGHTER"
        self.assertEqual(firing_range(self.attacker, self.shell, {}, self.defender), (0, 100))
        del self.defender.stats["DBtype"]
        self.assertEqual(self.compare(attacker={"WeaponDispersion": (32, 1, 0)})["Dispersion radius (m)"], 0.2)
        with self.assertRaises(ValueError):
            self.compare({"CommonMaxFireRangeToShootByLine": 12})


if __name__ == "__main__":
    unittest.main()
