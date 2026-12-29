import math
import unittest

from swarm.route_partition import (
    EARTH_RADIUS_M,
    FleetVehicle,
    partition_waypoints,
    waypoint_ready_fleet_vehicles,
)


def point_at_east(metres, waypoint_id=None):
    latitude = 21.0
    longitude = 105.0 + metres / (
        EARTH_RADIUS_M * math.cos(math.radians(latitude))
    ) * 180.0 / math.pi
    point = {"lat": latitude, "lon": longitude}
    if waypoint_id is not None:
        point["id"] = waypoint_id
    return point


def vehicle(vehicle_id, east):
    point = point_at_east(east)
    return FleetVehicle(
        vehicle_id=vehicle_id,
        label=vehicle_id.upper(),
        marker_color="#06B6D4",
        lat=point["lat"],
        lon=point["lon"],
    )


class WaypointPartitionTests(unittest.TestCase):
    def test_three_groups_share_original_boundaries_and_assign_by_approach(self):
        waypoints = [point_at_east(index * 10, f"wp-{index}") for index in range(7)]
        original = [dict(point) for point in waypoints]
        result = partition_waypoints(
            waypoints,
            [vehicle("uav-2", 20), vehicle("uav-1", 40), vehicle("uav-3", 0)],
        )

        self.assertEqual(result["boundary_waypoint_indices"], [3, 5])
        self.assertEqual(
            [part["vehicle_id"] for part in result["partitions"]],
            ["uav-3", "uav-2", "uav-1"],
        )
        for part in result["partitions"]:
            self.assertAlmostEqual(part["path_length_m"], 20.0, places=7)
        self.assertEqual(
            [part["start_waypoint_id"] for part in result["partitions"]],
            ["wp-0", "wp-2", "wp-4"],
        )
        self.assertEqual(
            [part["end_waypoint_id"] for part in result["partitions"]],
            ["wp-2", "wp-4", "wp-6"],
        )
        self.assertEqual(result["partitions"][0]["points"][-1], waypoints[2])
        self.assertEqual(result["partitions"][1]["points"][0], waypoints[2])
        self.assertEqual(result["partitions"][1]["points"][-1], waypoints[4])
        self.assertEqual(result["partitions"][2]["points"][0], waypoints[4])
        edge_owners = [0] * (len(waypoints) - 1)
        for part in result["partitions"]:
            for edge_index in range(
                part["waypoint_start_index"] - 1,
                part["waypoint_end_index"] - 1,
            ):
                edge_owners[edge_index] += 1
        self.assertEqual(edge_owners, [1] * (len(waypoints) - 1))
        self.assertEqual(waypoints, original)
        self.assertAlmostEqual(
            sum(part["path_length_m"] for part in result["partitions"]),
            result["total_path_length_m"],
            places=8,
        )
        self.assertTrue(
            all(part["approach_distance_m"] < 1e-6 for part in result["partitions"])
        )

    def test_equal_objective_uses_leftmost_boundary(self):
        waypoints = [point_at_east(index * 10) for index in range(8)]
        result = partition_waypoints(waypoints, [vehicle("uav-1", 0), vehicle("uav-2", 70)])

        self.assertEqual(result["boundary_waypoint_indices"], [4])
        self.assertAlmostEqual(result["partitions"][0]["path_length_m"], 30.0, places=7)
        self.assertAlmostEqual(result["partitions"][1]["path_length_m"], 40.0, places=7)

    def test_assignment_uses_global_minimum_not_first_local_choice(self):
        waypoints = [
            point_at_east(0, "a"),
            point_at_east(10, "b"),
            point_at_east(20, "c"),
        ]
        result = partition_waypoints(
            waypoints, [vehicle("uav-1", 4.9), vehicle("uav-2", 0)]
        )

        self.assertEqual(
            [part["vehicle_id"] for part in result["partitions"]],
            ["uav-2", "uav-1"],
        )
        self.assertAlmostEqual(result["total_approach_distance_m"], 5.1, places=6)

    def test_assignment_tie_uses_vehicle_id_then_route_group_order(self):
        waypoints = [
            point_at_east(0, "a"),
            point_at_east(10, "b"),
            point_at_east(20, "c"),
        ]
        result = partition_waypoints(
            waypoints, [vehicle("uav-2", 5), vehicle("uav-1", 5)]
        )

        self.assertEqual(
            [part["vehicle_id"] for part in result["partitions"]],
            ["uav-1", "uav-2"],
        )

    def test_single_ready_vehicle_receives_the_whole_original_route(self):
        waypoints = [point_at_east(0, "a"), point_at_east(10, "b")]
        result = partition_waypoints(waypoints, [vehicle("uav-1", 3)])

        self.assertEqual(result["boundary_waypoint_indices"], [])
        self.assertEqual(result["partitions"][0]["points"], waypoints)
        self.assertAlmostEqual(result["partitions"][0]["path_length_m"], 10.0, places=7)

    def test_zero_eligible_uavs_returns_no_assignment(self):
        result = partition_waypoints(
            [point_at_east(0), point_at_east(10)], []
        )

        self.assertEqual(result["partitions"], [])
        self.assertIn("K = 0", result["assignment_error"])

    def test_fewer_positive_edges_than_uavs_is_all_or_nothing(self):
        result = partition_waypoints(
            [point_at_east(0), point_at_east(10), point_at_east(20)],
            [vehicle("uav-1", 0), vehicle("uav-2", 10), vehicle("uav-3", 20)],
        )

        self.assertEqual(result["partitions"], [])
        self.assertIn("2 cạnh dài dương", result["assignment_error"])

    def test_waypoint_readiness_excludes_unhealthy_or_error_states(self):
        base = {
            "connected": True,
            "connection_status": "CONNECTED",
            "telemetry_stale": False,
            "identity_status": "OK",
            "label": "UAV 1",
            "marker_color": "#06B6D4",
            "lat": 21.0,
            "lon": 105.0,
            "health_global_ok": True,
            "health_local_ok": True,
            "health_home_ok": True,
            "px4_preflight_ok": True,
            "px4_status_severity": "CRITICAL",
            "px4_status_text": "Preflight Fail: Yaw estimate error",
        }
        healthy = {**base, "vehicle_id": "uav-1"}
        unhealthy = {
            **base, "vehicle_id": "uav-2", "health_home_ok": False
        }
        error = {
            **base, "vehicle_id": "uav-3", "px4_preflight_ok": False,
            "px4_status_severity": "INFO",
        }
        unknown = {**base, "vehicle_id": "uav-4", "px4_preflight_ok": None}
        failsafe = {**base, "vehicle_id": "uav-5", "px4_status_text": "Failsafe activated"}

        eligible = waypoint_ready_fleet_vehicles([healthy, unhealthy, error, unknown, failsafe])

        self.assertEqual([item.vehicle_id for item in eligible], ["uav-1"])


if __name__ == "__main__":
    unittest.main()
