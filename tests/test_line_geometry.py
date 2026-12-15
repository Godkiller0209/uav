import math
import unittest

from trajectory_tracking.geometry.line_geometry import build_line_geometry
from trajectory_tracking.models.tracking_data import NEDPoint


class LineGeometryTests(unittest.TestCase):
    def test_north_east_south_west_headings_follow_ned_convention(self):
        start = NEDPoint(0.0, 0.0)
        cases = (
            (NEDPoint(10.0, 0.0), 0.0),
            (NEDPoint(0.0, 10.0), math.pi / 2.0),
            (NEDPoint(-10.0, 0.0), -math.pi),
            (NEDPoint(0.0, -10.0), -math.pi / 2.0),
        )
        for end, expected_heading in cases:
            with self.subTest(end=end):
                line = build_line_geometry(start, end)
                self.assertAlmostEqual(line.heading_rad, expected_heading)

    def test_horizontal_vertical_and_diagonal_lines_have_general_equations(self):
        cases = (
            (NEDPoint(1.0, -4.0), NEDPoint(1.0, 8.0)),
            (NEDPoint(-5.0, 3.0), NEDPoint(7.0, 3.0)),
            (NEDPoint(-2.0, 1.0), NEDPoint(4.0, 9.0)),
        )
        for start, end in cases:
            with self.subTest(start=start, end=end):
                line = build_line_geometry(start, end)
                equation = line.equation
                for point in (start, end):
                    value = (
                        equation.normal_north * point.north_m
                        + equation.normal_east * point.east_m
                        + equation.constant_m
                    )
                    self.assertAlmostEqual(value, 0.0, places=10)
                self.assertAlmostEqual(
                    math.hypot(line.tangent.north_m, line.tangent.east_m),
                    1.0,
                )
                self.assertAlmostEqual(
                    math.hypot(line.normal.north_m, line.normal.east_m),
                    1.0,
                )
                self.assertAlmostEqual(
                    line.tangent.north_m * line.normal.north_m
                    + line.tangent.east_m * line.normal.east_m,
                    0.0,
                    places=12,
                )

    def test_projection_is_onto_the_infinite_line_not_clamped_segment(self):
        line = build_line_geometry(NEDPoint(0.0, 0.0), NEDPoint(0.0, 10.0))

        projection = line.project(NEDPoint(3.0, 15.0))

        self.assertEqual(projection.point_g, NEDPoint(0.0, 15.0))
        self.assertAlmostEqual(projection.parameter_s, 1.5)
        self.assertAlmostEqual(projection.cross_track_error_m, -3.0)
        self.assertAlmostEqual(projection.distance_m, 3.0)
        self.assertAlmostEqual(
            projection.distance_m, abs(projection.cross_track_error_m)
        )

    def test_signed_error_changes_sign_on_opposite_sides(self):
        line = build_line_geometry(NEDPoint(0.0, 0.0), NEDPoint(0.0, 10.0))

        north_side = line.project(NEDPoint(2.0, 4.0))
        south_side = line.project(NEDPoint(-2.0, 4.0))
        on_line = line.project(NEDPoint(0.0, 4.0))

        self.assertLess(north_side.cross_track_error_m, 0.0)
        self.assertGreater(south_side.cross_track_error_m, 0.0)
        self.assertAlmostEqual(on_line.cross_track_error_m, 0.0)
        self.assertAlmostEqual(on_line.distance_m, 0.0)

    def test_rejects_zero_or_too_short_segment(self):
        with self.assertRaisesRegex(ValueError, "zero-length"):
            build_line_geometry(NEDPoint(1.0, 2.0), NEDPoint(1.0, 2.0))
        with self.assertRaisesRegex(ValueError, "zero-length"):
            build_line_geometry(
                NEDPoint(0.0, 0.0), NEDPoint(1e-10, 0.0)
            )


if __name__ == "__main__":
    unittest.main()
