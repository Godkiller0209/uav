import math
import unittest

from trajectory_tracking.controllers.nonlinear_cross_track import (
    NonlinearCrossTrackController,
)
from trajectory_tracking.models.tracking_data import NEDPoint, TrackingInput


class NonlinearCrossTrackControllerTests(unittest.TestCase):
    def setUp(self):
        self.controller = NonlinearCrossTrackController()

    def calculate(self, position, speed=3.0, gain=0.3):
        return self.controller.compute(TrackingInput(
            uav_position=position,
            segment_start=NEDPoint(0.0, 0.0),
            segment_end=NEDPoint(0.0, 10.0),
            reference_speed_m_s=speed,
            cross_track_gain_per_m=gain,
        ))

    def test_on_path_keeps_reference_heading_and_speed(self):
        output = self.calculate(NEDPoint(0.0, 4.0))

        self.assertTrue(output.is_valid)
        self.assertAlmostEqual(output.cross_track_error_m, 0.0)
        self.assertAlmostEqual(output.correction_angle_rad, 0.0)
        self.assertAlmostEqual(output.path_heading_rad, math.pi / 2.0)
        self.assertAlmostEqual(output.desired_heading_rad, math.pi / 2.0)
        self.assertAlmostEqual(output.velocity_north_m_s, 0.0, places=12)
        self.assertAlmostEqual(output.velocity_east_m_s, 3.0)
        self.assertEqual(output.velocity_down_m_s, 0.0)
        self.assertAlmostEqual(output.velocity_magnitude_m_s, 3.0)

    def test_correction_points_toward_line_from_each_side(self):
        north_side = self.calculate(NEDPoint(2.0, 4.0))
        south_side = self.calculate(NEDPoint(-2.0, 4.0))

        self.assertLess(north_side.cross_track_error_m, 0.0)
        self.assertGreater(north_side.correction_angle_rad, 0.0)
        self.assertLess(north_side.velocity_north_m_s, 0.0)
        self.assertGreater(south_side.cross_track_error_m, 0.0)
        self.assertLess(south_side.correction_angle_rad, 0.0)
        self.assertGreater(south_side.velocity_north_m_s, 0.0)

    def test_gain_and_reference_speed_change_expected_outputs(self):
        position = NEDPoint(4.0, 4.0)
        low_gain = self.calculate(position, speed=2.0, gain=0.1)
        high_gain = self.calculate(position, speed=4.0, gain=0.8)

        self.assertGreater(
            abs(high_gain.correction_angle_rad),
            abs(low_gain.correction_angle_rad),
        )
        self.assertAlmostEqual(high_gain.velocity_magnitude_m_s, 4.0)
        self.assertAlmostEqual(low_gain.velocity_magnitude_m_s, 2.0)

    def test_velocity_decomposition_matches_desired_velocity(self):
        output = self.calculate(NEDPoint(3.5, 8.0), speed=4.2, gain=0.55)

        self.assertAlmostEqual(
            output.velocity_tangent_vector.north_m
            + output.velocity_normal_vector.north_m,
            output.velocity_north_m_s,
            places=12,
        )
        self.assertAlmostEqual(
            output.velocity_tangent_vector.east_m
            + output.velocity_normal_vector.east_m,
            output.velocity_east_m_s,
            places=12,
        )
        self.assertAlmostEqual(
            math.hypot(
                output.velocity_north_m_s,
                output.velocity_east_m_s,
            ),
            4.2,
        )
        self.assertAlmostEqual(
            output.velocity_tangent_m_s**2
            + output.velocity_normal_m_s**2,
            4.2**2,
        )
        self.assertEqual(output.velocity_down_m_s, 0.0)

    def test_documented_example_returns_finite_velocity(self):
        output = self.controller.compute(TrackingInput(
            uav_position=NEDPoint(0.0, 0.0),
            segment_start=NEDPoint(-2.0, 2.0),
            segment_end=NEDPoint(2.0, 4.0),
            reference_speed_m_s=3.0,
            cross_track_gain_per_m=0.3,
        ))

        self.assertTrue(output.is_valid)
        self.assertLess(output.cross_track_error_m, 0.0)
        self.assertAlmostEqual(output.velocity_magnitude_m_s, 3.0)
        for value in (
            output.velocity_north_m_s,
            output.velocity_east_m_s,
            output.velocity_down_m_s,
            output.desired_heading_rad,
        ):
            self.assertTrue(math.isfinite(value))

    def test_input_validates_finite_values_positive_speed_and_nonnegative_gain(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            NEDPoint(math.inf, 0.0)
        with self.assertRaisesRegex(ValueError, "greater than 0"):
            TrackingInput(
                NEDPoint(0, 0), NEDPoint(0, 0), NEDPoint(0, 1), 0, 0.1
            )
        with self.assertRaisesRegex(ValueError, "greater than or equal"):
            TrackingInput(
                NEDPoint(0, 0), NEDPoint(0, 0), NEDPoint(0, 1), 1, -0.1
            )


if __name__ == "__main__":
    unittest.main()
