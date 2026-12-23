import copy
import unittest

from trajectory_planning.coverage.polygonal_spiral import (
    create_inward_polygonal_spiral,
)
from trajectory_planning.trajectory_adapter import adapt_polygonal_spiral


class PolygonalSpiralAdapterTests(unittest.TestCase):
    def setUp(self):
        self.area_id = "area-test"
        self.start_position = {"lat": 21.0, "lon": 105.0}
        coordinates = [
            {"lat": 21.0, "lon": 105.0},
            {"lat": 21.0, "lon": 105.001},
            {"lat": 21.001, "lon": 105.001},
            {"lat": 21.001, "lon": 105.0},
        ]
        self.trajectory = create_inward_polygonal_spiral(
            coordinates, 8.0, self.start_position
        )
        self.trajectory.update({
            "area_id": self.area_id,
            "area_name": "Test Area",
            "uav_position": self.start_position,
            "start_source": "manual",
        })

    def test_adapts_ordered_lines_to_horizontal_ned_and_keeps_equations(self):
        adapted = adapt_polygonal_spiral(
            self.trajectory, expected_area_id=self.area_id
        )

        self.assertEqual(adapted.area_id, self.area_id)
        self.assertEqual(adapted.horizontal_frame, "NED")
        self.assertIn("unspecified", adapted.vertical_reference)
        self.assertEqual(len(adapted.segments), len(self.trajectory["segments"]))
        self.assertEqual(adapted.segments[-1].kind, "terminal_transition")
        self.assertEqual(
            self.trajectory["segments"][-1]["type"], "terminal_transition"
        )

        source_segment = self.trajectory["segments"][0]
        adapted_segment = adapted.segments[0]
        relative_start = source_segment["uav_relative_geometry"]["start_xy_m"]
        self.assertAlmostEqual(adapted_segment.start_ned_m.north_m, relative_start[1])
        self.assertAlmostEqual(adapted_segment.start_ned_m.east_m, relative_start[0])
        self.assertEqual(adapted_segment.start_ned_m.down_m, 0.0)
        self.assertEqual(
            adapted_segment.equation.form,
            source_segment["uav_relative_geometry"]["equation"]["form"],
        )

    def test_rejects_a_different_selected_area(self):
        with self.assertRaisesRegex(ValueError, "không khớp khu vực"):
            adapt_polygonal_spiral(self.trajectory, expected_area_id="other-area")

    def test_rejects_line_equation_that_does_not_pass_through_segment(self):
        corrupted = copy.deepcopy(self.trajectory)
        equation = corrupted["segments"][0]["uav_relative_geometry"]["equation"]
        if equation["form"] == "vertical":
            equation["c_m"] += 5.0
        else:
            equation["b_m"] += 5.0

        with self.assertRaisesRegex(ValueError, "Phương trình"):
            adapt_polygonal_spiral(corrupted)

    def test_rejects_non_finite_endpoint(self):
        corrupted = copy.deepcopy(self.trajectory)
        corrupted["segments"][0]["start"]["x_m"] = float("nan")

        with self.assertRaisesRegex(ValueError, "số hữu hạn"):
            adapt_polygonal_spiral(corrupted)

    def test_rejects_declared_discontinuity(self):
        corrupted = copy.deepcopy(self.trajectory)
        corrupted["discontinuity_count"] = 1

        with self.assertRaisesRegex(ValueError, "điểm đứt"):
            adapt_polygonal_spiral(corrupted)

    def test_rejects_gap_between_consecutive_segments(self):
        corrupted = copy.deepcopy(self.trajectory)
        relative_start = corrupted["segments"][1][
            "uav_relative_geometry"
        ]["start_xy_m"]
        relative_start[0] += 1.0

        with self.assertRaisesRegex(ValueError, "bị đứt giữa segment"):
            adapt_polygonal_spiral(corrupted)

    def test_rejects_empty_segments(self):
        corrupted = copy.deepcopy(self.trajectory)
        corrupted["segments"] = []

        with self.assertRaisesRegex(ValueError, "không có segment"):
            adapt_polygonal_spiral(corrupted)


if __name__ == "__main__":
    unittest.main()
