import math
import unittest

from shot_geometry import ShotGeometry, bearing_code, dispersion_ratio


class ShotGeometryTests(unittest.TestCase):
    def test_geometric_bearing_uses_the_engine_direction_encoding(self):
        # A vector one unit left and three forward maps to one fourth of a quadrant.
        degrees = math.degrees(math.atan2(1, 3))
        self.assertEqual(bearing_code(degrees), 4096)
        self.assertEqual(bearing_code(-degrees), 65536 - 4096)
        self.assertEqual(bearing_code(405), 8192)

    def test_centered_square_uses_uniform_radius_and_engine_bearings(self):
        # Each first-quadrant ray exits a unit square at 1/max(|x|, |y|).
        # Reflection symmetry accounts for the other three quadrants.
        distances = (math.hypot(i, 16384 - i) / max(i, 16384 - i) for i in range(16384))
        expected = math.fsum(distances) / 16384 / 4
        shot = ShotGeometry((1, 1), (0, 0), 0, 4)
        self.assertAlmostEqual(shot.direct(), expected)
        self.assertAlmostEqual(shot.direct(0.5), expected / 2)

    def test_offset_is_applied_once_and_visual_hit_consumes_shot(self):
        shot = ShotGeometry((1, 3), (0, 2), 0, 0)
        self.assertEqual(shot.direct(), 1)
        self.assertEqual(shot.direct(0.5), 0)
        self.assertEqual(shot.splash(100, 0.5), 0)
        self.assertEqual(shot.fallback(100), 0)

    def test_full_footprint_still_required_for_enlarged_combat_box(self):
        shot = ShotGeometry((1, 1), (1.5, 0), 0, 0)
        self.assertEqual(shot.direct(2), 0)
        self.assertEqual(shot.splash(0, 2), 1)

    def test_direct_uses_open_faces_and_area_uses_closed_faces(self):
        on_face = ShotGeometry((1, 2), (1, 0), 0, 0)
        self.assertEqual(on_face.direct(), 0)
        self.assertEqual(on_face.splash(0), 1)
        # Two engine bearings run along the face for their entire length.
        along_face = ShotGeometry((1, 2), (1, 0), 0, 0.1)
        self.assertAlmostEqual(along_face.direct(), 32767 / 65536)

    def test_corner_distance_is_euclidean(self):
        shot = ShotGeometry((1, 1), (4, 5), 0, 0)
        self.assertEqual(shot.splash(4.99), 0)
        self.assertEqual(shot.splash(5), 1)
        self.assertEqual(shot.splash(5, 0.5), 0)

    def test_collapsed_footprint_uses_engine_point_tolerance(self):
        shot = ShotGeometry((2, 1), (0, 0), 0, 4)
        self.assertAlmostEqual(shot.direct(0), math.sqrt(0.001) / 4)

    def test_collapsed_splash_box_tolerance_can_protrude_past_visual_box(self):
        shot = ShotGeometry((0.005, 1), (0.02, 0), 0, 0)
        self.assertEqual(shot.direct(), 0)
        self.assertEqual(shot.splash(0.01, 0), 1)
        self.assertEqual(shot.splash(0, 0, center_limit=0), 1)
        # This impact falls beyond the true distance CDF and uses x=1.
        self.assertEqual(shot.splash_moments(0.01, 0), (0, 0, 0))
        boundary = ShotGeometry((0.005, 1), (math.sqrt(0.001), 0), 0, 0)
        self.assertEqual(boundary.splash(0.01, 0), 0)
        self.assertEqual(boundary.splash(math.sqrt(0.001), 0), 1)

    def test_fallback_overlap_is_joint_with_splash(self):
        shot = ShotGeometry((1, 1), (0, 0), 0, 10)
        self.assertAlmostEqual(shot.fallback(4), 0.4 - shot.direct())
        self.assertAlmostEqual(shot.splash(6, 0.5, center_limit=4), shot.fallback(4))
        self.assertAlmostEqual(shot.splash(1, 0.5, center_limit=4), shot.splash(1, 0.5))
        self.assertEqual(shot.splash(0), 0)

    def test_distance_moments_for_uniform_radial_roll(self):
        shot = ShotGeometry((0, 0), (0, 0), 5000, 10)
        # The full visual point captures radii below the engine's tolerance.
        inner = math.sqrt(0.001)
        p, first, second = shot.splash_moments(4)
        self.assertAlmostEqual(p, (4 - inner) / 10)
        self.assertAlmostEqual(first, (4**2 - inner**2) / 20)
        self.assertAlmostEqual(second, (4**3 - inner**3) / 30)

    def test_point_impact_has_constant_distance_moments(self):
        shot = ShotGeometry((1, 1), (4, 5), 0, 0)
        self.assertEqual(shot.splash_moments(5), (1.0, 5.0, 25.0))
        self.assertEqual(shot.splash_moments(4), (0.0, 0.0, 0.0))
        self.assertEqual(shot.splash_moments(5, first=False), (1.0, 0.0, 25.0))

    def test_stretch_follows_line_of_fire(self):
        forward = ShotGeometry((1, 8), (0, 0), 0, 2, ratio=3)
        sideways = ShotGeometry((1, 8), (0, 0), 16384, 2, ratio=3)
        reversed_facing = ShotGeometry((1, 8), (0, 0), 32768, 2, ratio=3)
        self.assertGreater(forward.direct(), sideways.direct())
        self.assertAlmostEqual(forward.direct(), reversed_facing.direct())

    def test_trajectory_ratio_uses_both_range_endpoints(self):
        self.assertEqual(dispersion_ratio("TRAJECTORY_CANNON", 100, 100, 300), 4)
        self.assertEqual(dispersion_ratio("TRAJECTORY_CANNON", 200, 100, 300), 2.5)
        self.assertEqual(dispersion_ratio("TRAJECTORY_CANNON", 300, 100, 300), 1)
        self.assertEqual(dispersion_ratio("TRAJECTORY_LINE", 200, 100, 300), 1)
        self.assertEqual(dispersion_ratio("TRAJECTORY_LINE", 100, 100, 100), 1)


if __name__ == "__main__":
    unittest.main()
