import json
import math
import unittest

from trajectory_planning.coordinate_transform import (
    GeodeticPoint,
    LocalNED,
    local_ned_to_geodetic,
)
from GUI.tracking_test_bridge import TrackingTestBridge


class TrackingTestBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = TrackingTestBridge()
        self.origin = GeodeticPoint(21.0285, 105.8542, 0.0)
        self.bridge.set_map_origin(
            self.origin.latitude_deg, self.origin.longitude_deg
        )

    def test_map_click_projects_gps_to_local_ned_north_east(self):
        gps = local_ned_to_geodetic(LocalNED(12.0, -7.0, 0.0), self.origin)

        result = json.loads(self.bridge.project_gps_to_ned(
            gps.latitude_deg, gps.longitude_deg
        ))

        self.assertAlmostEqual(result["north_m"], 12.0, places=6)
        self.assertAlmostEqual(result["east_m"], -7.0, places=6)

    def test_describe_line_returns_equation_and_map_geometry(self):
        response = json.loads(self.bridge.describe_line(json.dumps({
            "segment_start": {"north_m": 1.0, "east_m": 2.0},
            "segment_end": {"north_m": 5.0, "east_m": 8.0},
        })))

        self.assertTrue(response["is_valid"])
        self.assertAlmostEqual(response["length_m"], math.sqrt(52.0))
        self.assertEqual(len(response["line_map_points"]), 21)
        self.assertIn("normal_north", response["line_equation"])

    def test_example_runs_and_returns_map_points_and_vector_layers(self):
        example = json.loads(self.bridge.load_example())
        result = json.loads(self.bridge.run_algorithm(
            json.dumps(example["input"]), 5.0
        ))

        self.assertEqual(set(example["map_points"]), {
            "uav_position", "segment_start", "segment_end"
        })
        self.assertTrue(result["result"]["is_valid"])
        self.assertEqual(result["result"]["velocity_down_m_s"], 0.0)
        self.assertEqual(len(result["map_geometry"]["vectors"]), 3)
        self.assertEqual(
            result["map_geometry"]["velocity_display_scale_m_per_m_s"], 5.0
        )

    def test_invalid_scale_and_malformed_request_return_structured_errors(self):
        example = json.loads(self.bridge.load_example())
        invalid_scale = json.loads(self.bridge.run_algorithm(
            json.dumps(example["input"]), 0.0
        ))
        malformed = json.loads(self.bridge.describe_line("{}"))

        self.assertFalse(invalid_scale["result"]["is_valid"])
        self.assertIn("scale", invalid_scale["result"]["error_message"])
        self.assertFalse(malformed["is_valid"])


if __name__ == "__main__":
    unittest.main()
