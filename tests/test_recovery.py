from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from PyQt5.QtCore import QObject, pyqtSignal

from drone.drone_client import DroneClient
from swarm.mission_coordinator import MissionCoordinator, TaskStatus
from swarm.recovery_coordinator import RecoveryCoordinator
from swarm.recovery_plan import build_recovery_partition
from swarm.route_partition import (
    _gps_distance_m, fresh_fleet_vehicles, partition_polygonal_spiral, partition_waypoints,
)
from swarm.tracking_executor import TrackingExecutor
from swarm.waypoint_executor import WaypointExecutor
from tests.test_mission_coordinator import ready_vehicle
from tests.test_tracking_executor import spiral
from trajectory_planning.tracking_route import tracking_route_segments


class Worker(QObject):
    group_mission_result = pyqtSignal(str, str, bool, str)
    group_mission_event = pyqtSignal(str, str, int, int, str)
    operation_finished = pyqtSignal(str, bool, str)
    group_tracking_state_changed = pyqtSignal(str, object)
    group_tracking_result = pyqtSignal(str, str, bool, str)

    def __init__(self):
        super().__init__()
        self.request_group_mission = Mock()
        self.request_group_tracking = Mock()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.ledger = MissionCoordinator()
        self.workers = {f"uav-{i}": Worker() for i in (1, 2, 3)}
        self.states = {f"uav-{i}": ready_vehicle(
            i, marker_color=color, source_type="PX4_SITL", gps_fix="FIX_3D",
            home_lat=21.0, home_lon=105.0, flight_mode="HOLD",
        ) for i, color in enumerate(("#06B6D4", "#F59E0B", "#A855F7"), 1)}
        self.fleet = SimpleNamespace(vehicle_ids=lambda: self.workers,
                                     snapshot_for=self.states.__getitem__, client_for=self.workers.__getitem__)
        self.waypoint = WaypointExecutor(self.ledger, self.fleet, lambda _: (6, 2.5, "rtl"))
        self.tracking = TrackingExecutor(
            self.ledger, self.fleet, lambda _: (6, 2.5, 0.3, "rtl"), self.waypoint.locked,
        )
        self.recovery = RecoveryCoordinator(self.ledger, self.fleet, self.waypoint, self.tracking)
        self.partitions = []
        self.recovery.partition_ready.connect(self.partitions.append)
        for vehicle in self.workers:
            self.update(vehicle)

    def update(self, vehicle, **values):
        state = self.states[vehicle]
        state.update(values)
        self.ledger.update_vehicle(state)
        self.waypoint.update_vehicle(vehicle)
        self.tracking.update_vehicle(vehicle)

    def stage(self, method):
        vehicles = fresh_fleet_vehicles(list(self.states.values()))
        frame = {"camera_footprint_side_m": 10.0}
        if method == "waypoints":
            partition = partition_waypoints([
                {"lat": 21.0 + n * 0.0001, "lon": 105.0, "id": f"W{n}"} for n in range(13)
            ], vehicles)
        else:
            route = spiral()
            frame["local_frame_origin"] = route["local_frame_origin"]
            partition = partition_polygonal_spiral(route, vehicles)
        partition.update(route_id=method, route_version="v1", area_id="area", area_name="Test", frame=frame)
        self.ledger.stage_partition(partition)

    def waypoint_reply(self, vehicle, ok=True):
        token, action, *_ = self.workers[vehicle].request_group_mission.call_args.args
        self.waypoint._result(vehicle, token, action, ok, "PX4 test")

    def tracking_reply(self, vehicle, state=None, ok=True):
        token, action, *_ = self.workers[vehicle].request_group_tracking.call_args.args
        if state:
            self.tracking._event(vehicle, token, {"state": state, "message": "PX4 test"})
        self.tracking._result(vehicle, token, action, ok, "PX4 test")

    def start_waypoints(self):
        self.stage("waypoints")
        self.waypoint.upload("area", "v1", 10)
        for vehicle in self.workers:
            self.waypoint_reply(vehicle)
        self.waypoint.start("area", "v1", 10)
        for vehicle in self.workers:
            self.update(vehicle, armed=True, in_air=True, flight_mode="MISSION")
            self.waypoint_reply(vehicle)
        return self.waypoint.run.run_id

    def start_tracking(self):
        self.stage("polygonal_spiral")
        self.tracking.start("area", "v1", 0)
        for vehicle in self.workers:
            self.update(vehicle, armed=True, in_air=True, flight_mode="OFFBOARD")
            self.tracking_reply(vehicle, "ACTIVE")
        return self.tracking.run.run_id

    def test_waypoint_rth_holds_others_uploads_then_starts_new_version(self):
        old_run = self.start_waypoints()
        job = self.waypoint.jobs["uav-2"]
        self.waypoint._event("uav-2", old_run, "progress", 2, job.total, "")
        survivor = self.waypoint.jobs["uav-1"]
        self.waypoint._event("uav-1", old_run, "progress", 3, survivor.total, "")
        self.assertEqual(self.waypoint.view()["surveyed_waypoints"], [1, 2, 3, 5, 6])
        self.waypoint.control("uav-2", "rth")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "IDLE")
        self.waypoint_reply("uav-2")
        self.recovery.tick()
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "HOLDING")
        for vehicle in ("uav-1", "uav-3"):
            self.assertEqual(self.workers[vehicle].request_group_mission.call_args.args[1], "recovery_hold")
        self.update("uav-1", flight_mode="HOLD")
        self.waypoint_reply("uav-1")
        self.recovery.tick()
        self.assertFalse(self.partitions)
        self.update("uav-3", flight_mode="HOLD")
        self.waypoint_reply("uav-3")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "UPLOADING")
        self.assertEqual(self.partitions[0]["excluded"], ["uav-2"])
        self.assertEqual(self.waypoint.view()["surveyed_waypoints"], [1, 2, 3, 5, 6])
        left, right = self.partitions[0]["partitions"]
        self.assertEqual([p["original_waypoint_index"] for p in left["points"] + right["points"][1:]],
                         [3, 4, *range(6, 14)])
        for group in (left, right):
            vehicle = group["vehicle_id"]
            _, action, definition, _ = self.workers[vehicle].request_group_mission.call_args.args
            self.assertEqual(action, "upload_recovery")
            self.assertEqual([p["original_waypoint_index"] for p in definition["waypoints"]],
                             [p["original_waypoint_index"] for p in group["points"]])
        old = self.ledger.snapshot(old_run)["plan"].tasks[job.task_id]
        self.assertIs(old.status, TaskStatus.INTERRUPTED)
        self.assertEqual(old.restart_index, 1)

        self.waypoint_reply("uav-1")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "UPLOADING")
        self.waypoint_reply("uav-3")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "STARTING")
        self.assertNotEqual(self.waypoint.run.run_id, old_run)
        for vehicle in ("uav-1", "uav-3"):
            self.assertEqual(self.workers[vehicle].request_group_mission.call_args.args[1], "start_recovery")
            self.waypoint_reply(vehicle)
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "DONE")
        self.assertEqual(self.workers["uav-2"].request_group_mission.call_args.args[1], "rth")
        vehicle = right["vehicle_id"]
        new_run = self.waypoint.run.run_id
        total = self.waypoint.jobs[vehicle].total
        self.waypoint._event(vehicle, new_run, "progress", total, total, "")
        final_number = right["points"][-1]["original_waypoint_index"]
        self.assertNotIn(final_number, self.waypoint.view()["surveyed_waypoints"])
        self.waypoint._event(vehicle, new_run, "completed", 0, 0, "PX4 xác nhận")
        surveyed = self.waypoint.view()["surveyed_waypoints"]
        self.assertIn(final_number, surveyed)
        self.assertTrue({1, 2, 3, 5, 6}.issubset(surveyed))
        self.assertEqual(self.ledger.surveyed_waypoints("waypoints", "another-version"), [])

    def test_tracking_disconnect_preserves_unknown_and_starts_after_all_prepare(self):
        old_run = self.start_tracking()
        surveyed_job = self.tracking.jobs["uav-2"]
        self.tracking._event("uav-2", old_run, {
            "state": "ACTIVE", "message": "PX4 test", "route_segment_index": 1,
            "route_progress": 0.1, "confirmed_segment_fraction": 0.35,
        })
        self.tracking._event("uav-2", old_run, {
            "state": "ACTIVE", "message": "PX4 test", "route_segment_index": 1,
            "route_progress": 0.2, "confirmed_segment_fraction": None,
        })
        self.update("uav-2", connected=False, telemetry_stale=True)
        self.recovery.tick()
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "HOLDING")
        for vehicle in ("uav-1", "uav-3"):
            self.update(vehicle, flight_mode="HOLD")
            self.tracking_reply(vehicle)
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "PREPARING")
        task = self.ledger.snapshot(old_run)["plan"].tasks[surveyed_job.task_id]
        self.assertEqual(task.confirmed_segment_fraction, 0.35)
        self.tracking_reply("uav-1")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "PREPARING")
        self.tracking_reply("uav-3")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "STARTING")
        for vehicle in ("uav-1", "uav-3"):
            self.assertEqual(self.workers[vehicle].request_group_tracking.call_args.args[1], "start_recovery")
            self.tracking_reply(vehicle, "ACTIVE")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "DONE")
        self.assertEqual(self.ledger.snapshot(old_run)["counts"], {"UNKNOWN": 1, "INTERRUPTED": 2})

    def test_hold_rejection_never_uploads_new_plan(self):
        self.start_waypoints()
        self.update("uav-2", connected=False, telemetry_stale=True)
        self.recovery.tick()
        self.recovery.tick()
        self.waypoint_reply("uav-1", ok=False)
        self.update("uav-3", flight_mode="HOLD")
        self.waypoint_reply("uav-3")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "FAILED")
        self.assertFalse(self.partitions)
        self.assertIn("uav-1", self.recovery.message)

    def test_failed_upload_never_starts_survivors(self):
        self.start_waypoints()
        self.update("uav-2", connected=False, telemetry_stale=True)
        self.recovery.tick()
        self.recovery.tick()
        for vehicle in ("uav-1", "uav-3"):
            self.update(vehicle, flight_mode="HOLD")
            self.waypoint_reply(vehicle)
        self.recovery.tick()
        self.waypoint_reply("uav-1", ok=False)
        self.waypoint_reply("uav-3")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "FAILED")
        self.assertTrue(all(self.workers[v].request_group_mission.call_args.args[1] == "upload_recovery"
                            for v in ("uav-1", "uav-3")))

    def test_partial_new_start_reholds_vehicle_that_started(self):
        self.start_tracking()
        self.update("uav-2", connected=False, telemetry_stale=True)
        self.recovery.tick()
        self.recovery.tick()
        for vehicle in ("uav-1", "uav-3"):
            self.update(vehicle, flight_mode="HOLD")
            self.tracking_reply(vehicle)
        self.recovery.tick()
        for vehicle in ("uav-1", "uav-3"):
            self.tracking_reply(vehicle)
        self.recovery.tick()
        self.update("uav-1", flight_mode="OFFBOARD")
        self.tracking_reply("uav-1", "ACTIVE")
        self.tracking_reply("uav-3", ok=False)
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "CONTAINING")
        self.recovery.tick()
        self.assertEqual(self.workers["uav-1"].request_group_tracking.call_args.args[1], "recovery_hold")
        self.update("uav-1", flight_mode="HOLD")
        self.tracking_reply("uav-1")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "FAILED")

    def test_normal_rtl_completion_does_not_trigger_recovery(self):
        run = self.start_waypoints()
        self.update("uav-2", flight_mode="RETURN_TO_LAUNCH")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "IDLE")
        self.waypoint._event("uav-2", run, "completed", 0, 0, "PX4 xác nhận")
        self.recovery.tick()
        self.assertEqual(self.recovery.stage, "IDLE")
        self.assertFalse(self.partitions)

    def test_waypoint_replan_counts_gaps_and_keeps_original_order_and_ids(self):
        self.stage("waypoints")
        plan = self.ledger.snapshot()["plan"]
        first, finished, last = plan.tasks.values()
        first.reached_waypoint_count = 3
        finished.status = TaskStatus.COMPLETED
        plan.tasks = {task.task_id: task for task in (last, finished, first)}
        vehicles = fresh_fleet_vehicles([
            {**self.states["uav-1"], "lat": last.route["points"][0]["lat"]},
            {**self.states["uav-3"], "lat": first.route["points"][2]["lat"]},
        ])
        result = build_recovery_partition(plan, vehicles, {"uav-2"}, "test")
        left, right = result["partitions"]
        self.assertEqual(left["points"][-1], right["points"][0])
        points = left["points"] + right["points"][1:]
        self.assertEqual([point["id"] for point in points],
                         ["W2", "W3", "W9", "W10", "W11", "W12"])
        self.assertEqual([point["original_waypoint_index"] for point in points],
                         [3, 4, 10, 11, 12, 13])
        self.assertEqual((left["vehicle_id"], right["vehicle_id"]), ("uav-3", "uav-1"))
        self.assertEqual(result["boundary_waypoint_ids"], ["W9"])
        self.assertAlmostEqual(result["total_path_length_m"],
                               _gps_distance_m(points[0], points[-1]), places=6)
        self.assertAlmostEqual(left["path_length_m"] + right["path_length_m"],
                               result["total_path_length_m"], places=6)

    def test_second_waypoint_replan_keeps_original_numbering_without_explicit_ids(self):
        self.stage("waypoints")
        plan = self.ledger.snapshot()["plan"]
        first, middle, _ = plan.tasks.values()
        for task in plan.tasks.values():
            for point in task.route["points"]:
                del point["id"]
        first.reached_waypoint_count = 2
        middle.status = TaskStatus.COMPLETED
        vehicles = fresh_fleet_vehicles([self.states["uav-1"]])
        first_replan = build_recovery_partition(plan, vehicles, {"uav-2"}, "test")
        self.ledger.stage_partition(first_replan)
        replan = self.ledger.snapshot()["plan"]
        task = next(iter(replan.tasks.values()))
        task.reached_waypoint_count = 2
        second = build_recovery_partition(replan, vehicles, {"uav-2"}, "test again",
                                          surveyed_waypoints=[1, 2, 5, 6, 7, 8, 9])
        group = second["partitions"][0]
        self.assertEqual(second["original_route_version"], "v1")
        self.assertEqual(second["previous_version"], first_replan["route_version"])
        self.assertEqual([p["original_waypoint_index"] for p in group["points"]],
                         [3, 4, 10, 11, 12, 13])
        self.assertEqual((group["start_waypoint_id"], group["end_waypoint_id"]), ("W3", "W13"))

    def test_waypoint_replan_keeps_inherited_anchor_until_its_target_is_surveyed(self):
        self.stage("waypoints")
        plan = self.ledger.snapshot()["plan"]
        first, _, _ = plan.tasks.values()
        first.reached_waypoint_count = 2
        vehicles = fresh_fleet_vehicles([self.states["uav-1"]])
        first_replan = build_recovery_partition(plan, vehicles, set(), "test")
        self.ledger.stage_partition(first_replan)
        replan = self.ledger.snapshot()["plan"]
        second = build_recovery_partition(replan, vehicles, set(), "test again",
                                          surveyed_waypoints=[1, 2])
        self.assertEqual(second["partitions"][0]["points"][0]["original_waypoint_index"], 2)
        third = build_recovery_partition(replan, vehicles, set(), "target confirmed",
                                         surveyed_waypoints=[1, 2, 3])
        self.assertEqual(third["partitions"][0]["points"][0]["original_waypoint_index"], 4)

    def test_single_waypoint_recovery_uploads_without_adding_surveyed_point(self):
        old_run = self.start_waypoints()
        self.waypoint.control("uav-2", "rth")
        self.waypoint_reply("uav-2")
        self.recovery.tick()
        self.recovery.tick()
        for vehicle in ("uav-1", "uav-3"):
            self.update(vehicle, flight_mode="HOLD")
            self.waypoint_reply(vehicle)
        with unittest.mock.patch.object(self.ledger, "surveyed_waypoints", return_value=list(range(1, 13))):
            self.recovery.tick()
        self.assertEqual(self.recovery.stage, "UPLOADING")
        group, = self.partitions[0]["partitions"]
        vehicle = group["vehicle_id"]
        _, action, definition, _ = self.workers[vehicle].request_group_mission.call_args.args
        self.assertEqual(action, "upload_recovery")
        self.assertEqual([point["original_waypoint_index"] for point in definition["waypoints"]], [13])
        self.waypoint_reply(vehicle)
        self.recovery.tick()
        self.update(vehicle, flight_mode="MISSION")
        self.waypoint_reply(vehicle)
        run = self.waypoint.run.run_id
        self.assertNotEqual(run, old_run)
        self.waypoint._event(vehicle, run, "progress", 1, 1, "")
        self.assertNotIn(13, self.waypoint.view()["surveyed_waypoints"])
        self.waypoint._event(vehicle, run, "completed", 0, 0, "PX4 xác nhận")
        self.assertIn(13, self.waypoint.view()["surveyed_waypoints"])

    def test_waypoint_replan_assigns_short_suffix_to_closest_survivor(self):
        self.stage("waypoints")
        plan = self.ledger.snapshot()["plan"]
        first, middle, last = plan.tasks.values()
        first.status = middle.status = TaskStatus.COMPLETED
        last.reached_waypoint_count = len(last.route["points"]) - 1
        vehicles = fresh_fleet_vehicles([
            self.states["uav-1"],
            {**self.states["uav-3"], "lat": last.route["points"][-2]["lat"]},
        ])
        result = build_recovery_partition(plan, vehicles, {"uav-2"}, "test")
        self.assertEqual([part["vehicle_id"] for part in result["partitions"]], ["uav-3"])
        self.assertEqual(result["positive_edge_count"], 1)
        self.assertEqual(result["total_approach_distance_m"], 0.0)
        self.assertEqual(result["unassigned_labels"], ["UAV 1"])

    def test_continuous_recovery_preserves_arcs_and_ned_parser_accepts_parts(self):
        self.stage("polygonal_spiral")
        plan = self.ledger.snapshot()["plan"]
        tasks = list(plan.tasks.values())
        tasks[1].status = TaskStatus.COMPLETED
        expected_arcs = [s["geometry"] for t in (tasks[0], tasks[2]) for s in t.route["segments"]
                         if s["type"] == "circular_arc"]
        result = build_recovery_partition(plan, fresh_fleet_vehicles([self.states["uav-1"]]), set(), "test")
        group = result["partitions"][0]
        worker = DroneClient()
        worker._latest.update(lat=21.0, lon=105.0, position_north_m=4.0, position_east_m=7.0)
        raw = tracking_route_segments(group["segments"], "area")
        tracked, _, search_length, _ = worker._build_tracking_route(raw, airborne_replan=True)
        self.assertAlmostEqual(search_length, group["path_length_m"], delta=group["path_length_m"] * 0.01)
        self.assertTrue(any(s["segment_kind"] == "recovery_transit" for s in tracked))
        segments = group["segments"]
        bridge = next(i for i, segment in enumerate(segments) if segment["type"] == "recovery_transit")
        self.assertEqual(segments[bridge]["start"], segments[bridge - 1]["end"])
        self.assertEqual(segments[bridge]["end"], segments[bridge + 1]["start"])
        self.assertGreater(group["flight_length_m"], group["path_length_m"])
        self.assertAlmostEqual(group["flight_length_m"], group["path_length_m"] + group["transit_length_m"])
        self.assertEqual(DroneClient._route_progress({
            "route_length_m": 50.0, "segment_number": 2, "segment_length_m": 25.0,
            "segment_kind": "recovery_transit",
            "segments": [{"segment_number": 1, "segment_kind": "boundary_scan",
                          "segment_length_m": 10.0}],
        }, 20.0), 0.2)
        self.assertCountEqual([s["geometry"] for s in group["segments"] if s["type"] == "circular_arc"],
                              expected_arcs)

    def test_continuous_replan_keeps_source_order_clips_line_and_restarts_arc(self):
        self.stage("polygonal_spiral")
        plan = self.ledger.snapshot()["plan"]
        first, middle, last = plan.tasks.values()
        first_line = first.route["segments"][0]
        first.confirmed_segment_fraction = 0.4
        middle.status = TaskStatus.COMPLETED
        arc_index = next(i for i, segment in enumerate(last.route["segments"])
                         if segment["type"] == "circular_arc")
        last.restart_index = arc_index
        last.confirmed_segment_fraction = 0.75
        plan.tasks = {task.task_id: task for task in (last, middle, first)}
        vehicles = fresh_fleet_vehicles([self.states["uav-1"], self.states["uav-3"]])
        result = build_recovery_partition(plan, vehicles, {"uav-2"}, "test")
        left, right = result["partitions"]
        segments = [*left["segments"], *right["segments"]]
        self.assertAlmostEqual(segments[0]["start"]["x_m"],
                               0.6 * first_line["start"]["x_m"] + 0.4 * first_line["end"]["x_m"])
        self.assertAlmostEqual(segments[0]["start"]["y_m"],
                               0.6 * first_line["start"]["y_m"] + 0.4 * first_line["end"]["y_m"])
        self.assertEqual(left["segments"][-1]["end"], right["segments"][0]["start"])
        self.assertEqual([segment["geometry"] for segment in segments if segment["type"] == "circular_arc"],
                         [segment["geometry"]
                          for segment in first.route["segments"] + last.route["segments"][arc_index:]
                          if segment["type"] == "circular_arc"])
        self.assertAlmostEqual(result["total_search_length_m"],
                               first.route["path_length_m"] - 0.4 * first_line["length_m"]
                               + sum(segment["length_m"] for segment in last.route["segments"][arc_index:]))
        self.assertGreater(result["total_path_length_m"], result["total_search_length_m"])
        self.assertEqual(result["original_route_version"], plan.version)

    def test_continuous_replan_drops_connector_at_boundary_between_vehicles(self):
        self.stage("polygonal_spiral")
        plan = self.ledger.snapshot()["plan"]
        first, middle, last = plan.tasks.values()
        middle.status = TaskStatus.COMPLETED
        first.route["segments"] = [next(s for s in reversed(first.route["segments"])
                                        if s["type"] == "circular_arc")]
        last.route["segments"] = [next(s for s in last.route["segments"]
                                       if s["type"] == "circular_arc")]
        left_segment = first.route["segments"][0]
        right_segment = last.route["segments"][0]
        self.assertGreater(_gps_distance_m(left_segment["end"], right_segment["start"]), 0)
        vehicles = fresh_fleet_vehicles([self.states["uav-1"], self.states["uav-3"]])
        result = build_recovery_partition(plan, vehicles, {"uav-2"}, "test")
        left, right = result["partitions"]
        self.assertEqual(left["segments"], [left_segment])
        self.assertEqual(right["segments"], [right_segment])
        self.assertEqual(left["transit_length_m"], 0)
        self.assertEqual(right["transit_length_m"], 0)


class RecoveryWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_waypoint_start_in_hold_never_arms(self):
        worker = DroneClient()
        worker._connected = True
        worker._uploaded_signature = "test"
        worker._current_preflight = Mock(return_value=True)
        worker._require_live_telemetry = AsyncMock()
        worker._require_mission_multicopter = AsyncMock()
        worker._read_safety_state = AsyncMock(return_value={
            "health": SimpleNamespace(is_local_position_ok=True, is_global_position_ok=True, is_home_position_ok=True),
            "flight_mode": "HOLD", "armed": True, "in_air": True, "gps_fix": "FIX_3D",
            "home": {"lat": 21, "lon": 105}, "position": {"lat": 21, "lon": 105},
            "px4_status_text": "", "px4_status_severity": "",
        })
        worker._telemetry = SimpleNamespace(health_all_ok=AsyncMock(return_value=True))
        worker._check_recovery_hold = AsyncMock()
        worker._reset_group_mission_to_first_item = AsyncMock()
        worker._confirm_group_mission_takeoff = AsyncMock()
        worker._mission = SimpleNamespace(start_mission=AsyncMock())
        worker._action = SimpleNamespace(arm=AsyncMock())
        definition = {"end_action": "rtl", "waypoints": [
            {"lat": 21 + i * 0.001, "lon": 105, "relative_altitude_m": 6, "speed_m_s": 2.5}
            for i in range(2)
        ]}
        await worker._start_mission_impl(definition, "test", group=True, airborne_replan=True)
        worker._action.arm.assert_not_awaited()
        worker._reset_group_mission_to_first_item.assert_awaited_once_with(2)
        worker._mission.start_mission.assert_awaited_once()
