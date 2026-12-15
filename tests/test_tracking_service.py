import unittest

from trajectory_tracking.services.tracking_service import TrackingService


class TrackingServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = TrackingService()

    def valid_request(self):
        return {
            "uav_position": {"north_m": 1.0, "east_m": 2.0},
            "segment_start": {"north_m": 0.0, "east_m": 0.0},
            "segment_end": {"north_m": 0.0, "east_m": 10.0},
            "reference_speed_m_s": 3.0,
            "cross_track_gain_per_m": 0.3,
        }

    def test_mapping_returns_json_serializable_structured_result(self):
        import json

        output = self.service.execute(self.valid_request())
        encoded = json.dumps(output.to_dict(), allow_nan=False)
        decoded = json.loads(encoded)

        self.assertTrue(decoded["is_valid"])
        self.assertEqual(decoded["velocity_down_m_s"], 0.0)
        self.assertEqual(decoded["projection_point_g"]["north_m"], 0.0)

    def test_zero_length_segment_returns_invalid_result(self):
        request = self.valid_request()
        request["segment_end"] = dict(request["segment_start"])

        output = self.service.execute(request)

        self.assertFalse(output.is_valid)
        self.assertIn("zero-length", output.error_message)

    def test_missing_fields_and_non_finite_input_return_invalid(self):
        missing = self.service.execute({})
        non_finite_request = self.valid_request()
        non_finite_request["uav_position"]["north_m"] = float("nan")
        non_finite = self.service.execute(non_finite_request)

        self.assertFalse(missing.is_valid)
        self.assertFalse(non_finite.is_valid)
        self.assertIn("finite", non_finite.error_message)


if __name__ == "__main__":
    unittest.main()
