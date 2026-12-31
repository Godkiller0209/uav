import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PyQt5.QtCore import QObject, pyqtSignal

from drone.drone_client import DroneClient
from swarm.mission_coordinator import MissionCoordinator
from swarm.route_partition import partition_polygonal_spiral, waypoint_ready_fleet_vehicles
from swarm.tracking_executor import TrackingExecutor
from tests.test_mission_coordinator import ready_vehicle
from trajectory_planning.coverage.polygonal_spiral import create_inward_polygonal_spiral
from trajectory_planning.tracking_route import tracking_route_segments
from trajectory_tracking.models.tracking_data import NEDPoint


class TrackingWorker(QObject):
    group_tracking_state_changed = pyqtSignal(str, object)
    group_tracking_result = pyqtSignal(str, str, bool, str)

    def __init__(self):
        super().__init__()
        self.request_group_tracking = Mock()


def spiral():
    vertices = [
        {"lat": 21.0, "lon": 105.0}, {"lat": 21.0, "lon": 105.001},
        {"lat": 21.001, "lon": 105.001}, {"lat": 21.001, "lon": 105.0},
    ]
    return create_inward_polygonal_spiral(
        vertices, 12, vertices[0], orientation="auto", smoothing_radius_m=2,
    )


class TrackingExecutorTests(unittest.TestCase):
    args = ("area", "v1", 0)

    def setUp(self):
        self.coordinator = MissionCoordinator()
        self.workers = {f"uav-{n}": TrackingWorker() for n in (1, 2, 3)}
        self.snapshots = {
            f"uav-{n}": ready_vehicle(
                n, marker_color=color, armed=True, in_air=True,
                flight_mode="HOLD", source_type="PX4_SITL",
            )
            for n, color in enumerate(("#06B6D4", "#F59E0B", "#A855F7"), 1)
        }
        self.executor = TrackingExecutor(
            self.coordinator,
            SimpleNamespace(vehicle_ids=lambda: tuple(self.workers),
                            snapshot_for=self.snapshots.__getitem__, client_for=self.workers.__getitem__),
            lambda vehicle: (3.0 + int(vehicle[-1]), 2.5, 0.3,
                             {"uav-1": "rtl", "uav-2": "land", "uav-3": "hold"}[vehicle]),
            lambda: False,
        )
        self.partition = partition_polygonal_spiral(
            spiral(), waypoint_ready_fleet_vehicles(list(self.snapshots.values()))
        )
        self.partition.update(route_id="area:polygonal_spiral", route_version="v1",
                              area_id="area", area_name="Khu vực thử", frame={})
        self.coordinator.stage_partition(self.partition)
        for state in self.snapshots.values():
            self.coordinator.update_vehicle(state)

    def test_sends_each_worker_its_analytic_group_and_settings(self):
        self.executor.start(*self.args)
        for group in self.partition["partitions"]:
            vehicle = group["vehicle_id"]
            token, action, route, settings = self.workers[vehicle].request_group_tracking.call_args.args
            self.assertEqual((token, action), (self.executor.run.run_id, "start"))
            altitude, speed, gain, end_action = self.executor.settings_for(vehicle)
            self.assertEqual(settings, (speed, gain, altitude, end_action))
            decoded = json.loads(route)
            self.assertEqual(len(decoded), len(group["segments"]))
            for item, segment in zip(decoded, group["segments"]):
                self.assertEqual(item["start"]["lat"], segment["start"]["lat"])
                if item["kind"] == "circular_arc":
                    self.assertEqual(item["arc"]["theta_sweep_rad"], segment["geometry"]["theta_sweep_rad"])
        self.assertTrue(any(s["type"] == "circular_arc"
                            for g in self.partition["partitions"] for s in g["segments"]))

    def test_blocks_ground_armed_uav_or_wrong_plan_before_any_send(self):
        self.snapshots["uav-2"]["in_air"] = False
        for args in (self.args, ("area", "old", 0)):
            with self.assertRaises(ValueError):
                self.executor.start(*args)
        self.assertFalse(any(w.request_group_tracking.called for w in self.workers.values()))

    def test_accepts_disarmed_fleet_on_ground_after_rth(self):
        for state in self.snapshots.values():
            state.update(armed=False, in_air=False, flight_mode="MISSION")
            self.coordinator.update_vehicle(state)
        self.assertTrue(self.executor.view()["can_start"])
        self.executor.start(*self.args)
        self.assertTrue(all(w.request_group_tracking.called for w in self.workers.values()))

    def test_start_recovers_from_old_preflight_warning_only_after_px4_pass(self):
        state = self.snapshots["uav-2"]
        state.update(px4_status_severity="CRITICAL",
                     px4_status_text="Preflight Fail: Yaw estimate error")
        for preflight, pending, expected in (
            (True, False, True), (True, True, False), (False, False, False), (None, False, False),
        ):
            state.update(px4_preflight_ok=preflight, px4_preflight_warning_pending=pending)
            self.coordinator.update_vehicle(state)
            self.assertIs(self.executor.view()["can_start"], expected)
        state.update(px4_preflight_ok=True, px4_status_text="Failsafe activated")
        self.coordinator.update_vehicle(state)
        self.assertFalse(self.executor.view()["can_start"])

    def test_scoped_progress_pause_completion_and_disconnect(self):
        self.executor.start(*self.args)
        token = self.executor.run.run_id
        def sample(vehicle, state, progress=0, run=token):
            self.executor._event(vehicle, run, {"state": state, "message": "PX4",
                                                "route_progress": progress, "cross_track_error_m": 0.4})
        sample("uav-1", "ACTIVE", 0.4, run="old")
        self.assertEqual(self.executor.jobs["uav-1"].progress, 0)
        for vehicle in self.workers:
            sample(vehicle, "ACTIVE", 0.3)
            self.executor._result(vehicle, token, "start", True, "PX4")
        self.executor.control("uav-1", "pause")
        sample("uav-1", "PAUSED")
        self.executor._result("uav-1", token, "pause", True, "PX4")
        self.assertEqual(self.executor.jobs["uav-1"].phase, "PAUSED")
        self.assertEqual(self.executor.jobs["uav-2"].phase, "RUNNING")
        self.executor.control("uav-1", "resume")
        sample("uav-1", "ACTIVE", 0.2)
        self.executor._result("uav-1", token, "resume", True, "PX4")
        self.assertEqual(self.executor.jobs["uav-1"].progress, 0.3)
        sample("uav-2", "COMPLETED", 1)
        sample("uav-2", "RETURNING")
        self.snapshots["uav-3"]["telemetry_stale"] = True
        self.coordinator.update_vehicle(self.snapshots["uav-3"])
        self.executor.update_vehicle("uav-3")
        sample("uav-3", "ACTIVE", 0.8)
        self.assertEqual(self.executor.jobs["uav-3"].progress, 0.3)
        self.assertEqual(self.coordinator.snapshot()["counts"],
                         {"IN_PROGRESS": 1, "COMPLETED": 1, "UNKNOWN": 1})

    def test_rth_is_interruption_and_waits_for_landing(self):
        self.executor.start(*self.args)
        token = self.executor.run.run_id
        for vehicle in self.workers:
            self.executor._event(vehicle, token, {"state": "ACTIVE", "message": "PX4"})
            self.executor._result(vehicle, token, "start", True, "PX4")
            self.executor.control(vehicle, "rth")
            self.executor._event(vehicle, token, {"state": "RETURNING", "message": "PX4"})
            self.executor._result(vehicle, token, "rth", True, "PX4")
        self.assertEqual(self.coordinator.snapshot()["counts"], {"INTERRUPTED": 3})
        self.assertTrue(self.executor.locked())
        for vehicle, state in self.snapshots.items():
            state.update(armed=False, in_air=False)
            self.executor.update_vehicle(vehicle)
        self.assertFalse(self.executor.locked())
        self.snapshots["uav-1"].update(armed=True, in_air=True)
        self.assertFalse(self.executor.locked())


class TrackingWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_waits_for_new_sys_status_then_accepts_old_yaw_message(self):
        worker = DroneClient()
        worker._connected = True
        worker._group_tracking_token = "run"
        worker._require_live_telemetry = AsyncMock()
        worker._publish_latest = Mock()
        worker._latest.update(
            armed=True, in_air=True, flight_mode="HOLD", health_local_ok=True,
            health_global_ok=True, health_home_ok=True, px4_status_severity="CRITICAL",
            px4_status_text="Preflight Fail: Yaw estimate error",
        )
        status = SimpleNamespace(system_id=1, component_id=1,
                                 fields_json=json.dumps({"onboard_control_sensors_health": 1 << 28}))
        worker._apply_preflight_message(status, 1)
        worker._latest["px4_preflight_warning_pending"] = True
        with self.assertRaisesRegex(RuntimeError, "xác nhận lại preflight"):
            await worker._check_group_tracking_health()
        worker._apply_preflight_message(status, 1)
        await worker._check_group_tracking_health()
        await worker._check_offboard_safety()
        worker._latest["px4_status_text"] = "Critical battery"
        with self.assertRaisesRegex(RuntimeError, "Critical battery"):
            await worker._check_offboard_safety()

    async def test_start_configures_altitude_then_arms_and_waits_before_offboard(self):
        worker = DroneClient()
        worker._drone = object()
        worker._offboard_service = SimpleNamespace(active=False, faulted=False)
        worker._require_offboard_multicopter = AsyncMock()
        worker._require_live_telemetry = AsyncMock()
        worker._current_preflight = Mock(return_value=True)
        worker._latest.update(
            lat=21.0, lon=105.0, position_north_m=0.0, position_east_m=0.0,
            armed=False, in_air=False, flight_mode="HOLD", health_local_ok=True,
            health_global_ok=True, health_home_ok=True, relative_altitude_m=0.0,
            ground_speed_m_s=0.0,
        )
        async def read_state():
            return dict(armed=worker._latest["armed"], in_air=worker._latest["in_air"],
                        flight_mode=worker._latest["flight_mode"])

        worker._read_safety_state = AsyncMock(side_effect=read_state)
        worker._require_mission_multicopter = AsyncMock()
        worker._telemetry = SimpleNamespace(health_all_ok=AsyncMock(return_value=True))
        order = []

        async def configure(altitude):
            self.assertEqual(altitude, 7.0)
            self.assertFalse(worker._latest["armed"])
            order.append("configure")

        async def arm():
            order.append("arm")
            worker._latest["armed"] = True

        async def takeoff():
            self.assertTrue(worker._latest["armed"])
            order.append("takeoff")
            worker._latest.update(in_air=True, flight_mode="TAKEOFF")

        async def wait_for_state(*_):
            pass

        worker._action = SimpleNamespace(
            set_takeoff_altitude=AsyncMock(side_effect=configure), arm=AsyncMock(side_effect=arm),
            takeoff=AsyncMock(side_effect=takeoff),
        )
        worker._wait_for_state = AsyncMock(side_effect=wait_for_state)
        real_health = worker._check_group_tracking_health

        async def health():
            await real_health()
            if worker._latest["flight_mode"] == "TAKEOFF":
                order.append("settling")
                worker._latest.update(relative_altitude_m=7.0, ground_speed_m_s=0.1, flight_mode="HOLD")

        worker._check_group_tracking_health = health
        worker._activate_line_tracking_session = AsyncMock(side_effect=lambda: order.append("offboard"))
        route = [{"kind": "boundary_scan", "start": {"lat": 21.0, "lon": 105.0},
                  "end": {"lat": 21.001, "lon": 105.0}}]
        with patch("mavsdk.asyncio.plugins.param.ParamAsync", return_value=SimpleNamespace(
            get_param_int=AsyncMock(return_value=0),
        )), patch("drone.drone_client.GROUP_TRACKING_STABLE_TIME_S", 0.0):
            await worker._start_route_tracking_impl(json.dumps(route), 2.5, 0.3, 7.0,
                                                   group_token="run")
        self.assertEqual(order, ["configure", "arm", "takeoff", "settling", "offboard"])

    async def test_rejected_post_takeoff_mode_or_unstable_altitude_prevents_start(self):
        worker = DroneClient()
        worker._check_group_launch_safety = AsyncMock()
        worker._arm_impl = AsyncMock()
        with patch("mavsdk.asyncio.plugins.param.ParamAsync", return_value=SimpleNamespace(
            get_param_int=AsyncMock(return_value=1),
        )):
            with self.assertRaisesRegex(RuntimeError, "COM_TAKEOFF_ACT"):
                await worker._launch_group_tracking(7.0)
        worker._arm_impl.assert_not_awaited()
        worker._latest.update(armed=True, in_air=True, flight_mode="HOLD",
                              relative_altitude_m=4.0, ground_speed_m_s=0.1)
        worker._check_group_tracking_health = AsyncMock()
        with patch("drone.drone_client.GROUP_TRACKING_CLIMB_TIMEOUT_S", 0):
            with self.assertRaisesRegex(RuntimeError, "chưa mở Offboard"):
                await worker._wait_for_group_tracking_hover(7.0)

    async def test_tracking_loop_passes_from_line_to_arc_and_completes(self):
        worker = DroneClient()
        worker._group_tracking_token = "run"
        worker._line_tracking_status = "ACTIVE"
        worker._check_offboard_safety = AsyncMock(return_value="OFFBOARD")
        worker._offboard_service = SimpleNamespace(update_horizontal_velocity=AsyncMock())
        worker._request_route_completion_rtl = AsyncMock()
        line_end = NEDPoint(10, 0)
        arc_end = NEDPoint(12, 2)
        first = {"segment_start": NEDPoint(0, 0), "segment_end": line_end,
                 "segment_kind": "boundary_scan", "segment_number": 1, "segment_length_m": 10,
                 "segment_end_tangent": NEDPoint(1, 0)}
        second = {"segment_start": line_end, "segment_end": arc_end,
                  "segment_kind": "circular_arc", "segment_number": 2,
                  "segment_length_m": math.pi, "segment_start_tangent": NEDPoint(1, 0),
                  "arc_center": NEDPoint(10, 2), "arc_radius_m": 2,
                  "arc_theta_start_rad": math.pi, "arc_theta_sweep_rad": -math.pi / 2}
        worker._line_tracking_session = {
            **first, "segments": [first, second], "segment_count": 2,
            "active_segment_index": 0, "route_tracking": True, "route_segment_count": 2,
            "reference_speed_m_s": 2.5, "cross_track_gain_per_m": 0.3,
        }
        worker._require_tracking_position = Mock(side_effect=[line_end, line_end, arc_end, arc_end])
        worker._publish_line_tracking_sample = Mock()
        await worker._line_tracking_loop()
        self.assertEqual(worker._line_tracking_session["segment_number"], 2)
        self.assertEqual(worker._publish_line_tracking_sample.call_args.args[0], "COMPLETED")
        worker._request_route_completion_rtl.assert_awaited_once()

    async def test_group_rth_stops_setpoints_and_publishes_tagged_return(self):
        worker = DroneClient()
        worker._group_tracking_token = "run"
        worker._line_tracking_session = {"route_tracking": True}
        worker._offboard_service = SimpleNamespace(active=True, faulted=False, stop=AsyncMock())
        worker._telemetry = SimpleNamespace(in_air=AsyncMock(return_value=True))
        worker._read_safety_state = AsyncMock()
        worker._action = SimpleNamespace(return_to_launch=AsyncMock())
        states = []
        worker.group_tracking_state_changed.connect(lambda token, state: states.append((token, state["state"])))

        await worker._rtl_impl()

        worker._offboard_service.stop.assert_awaited_once()
        worker._action.return_to_launch.assert_awaited_once()
        self.assertEqual(states, [("run", "STOPPING"), ("run", "RETURNING")])
        self.assertIsNone(worker._line_tracking_session)
        self.assertIsNone(worker._group_tracking_token)

    async def test_completion_can_hold_or_land_after_stopping_offboard(self):
        for end_action, final_state in (("hold", "HOLDING"), ("land", "LANDING")):
            with self.subTest(end_action=end_action):
                worker = DroneClient()
                worker._group_tracking_token = "run"
                worker._line_tracking_session = {"route_tracking": True}
                worker._offboard_service = SimpleNamespace(
                    active=True, faulted=False, stop=AsyncMock(),
                )
                async def stop_offboard(_reason):
                    worker._offboard_service.active = False

                worker._offboard_service.stop.side_effect = stop_offboard
                worker._telemetry = SimpleNamespace(in_air=AsyncMock(return_value=True))
                worker._require_live_telemetry = AsyncMock()
                worker._action = SimpleNamespace(land=AsyncMock(), return_to_launch=AsyncMock())
                states = []
                worker.group_tracking_state_changed.connect(
                    lambda token, sample: states.append((token, sample["state"]))
                )
                await worker._complete_tracking_end_action(end_action)
                worker._offboard_service.stop.assert_awaited_once()
                worker._action.return_to_launch.assert_not_awaited()
                self.assertEqual(worker._action.land.await_count, int(end_action == "land"))
                self.assertEqual(states, [("run", "STOPPING"), ("run", final_state)])

    async def test_short_group_does_not_capture_endpoint_at_start(self):
        worker = DroneClient()
        worker._group_tracking_token = "run"
        self.assertEqual(worker._tracking_capture_radius({"segment_length_m": 0.4}), 0.1)
        self.assertEqual(worker._tracking_capture_radius({"segment_length_m": 20.0}), 1.5)

    async def test_real_converter_accepts_each_group_in_its_own_ned(self):
        trajectory = spiral()
        snapshots = [
            ready_vehicle(n, marker_color=color)
            for n, color in enumerate(("#06B6D4", "#F59E0B", "#A855F7"), 1)
        ]
        parts = partition_polygonal_spiral(trajectory, waypoint_ready_fleet_vehicles(snapshots))
        sessions = []
        for group in parts["partitions"]:
            vehicle_index = group["group_index"]
            worker = DroneClient()
            worker._offboard_service = SimpleNamespace(active=False, faulted=False)
            worker._require_offboard_multicopter = AsyncMock()
            worker._check_offboard_safety = AsyncMock()
            worker._require_live_telemetry = AsyncMock()
            worker._check_group_offboard_entry = AsyncMock()
            worker._activate_line_tracking_session = AsyncMock()
            worker._current_preflight = Mock(return_value=True)
            worker._latest.update(group["start"])
            worker._latest.update(position_north_m=10 * vehicle_index,
                                  position_east_m=20 * vehicle_index, flight_mode="HOLD")
            payload = tracking_route_segments(group["segments"], "area")
            await worker._start_route_tracking_impl(
                json.dumps(payload), 2.5, 0.3, 6.0, group_token="run",
            )
            session = worker._line_tracking_session
            sessions.append(session)
            self.assertAlmostEqual(session["segment_start"].north_m, 10 * vehicle_index)
            self.assertAlmostEqual(session["segment_start"].east_m, 20 * vehicle_index)
            self.assertTrue(math.isclose(session["route_length_m"], group["path_length_m"], rel_tol=0.01))
            self.assertEqual(session["route_segment_count"], len(group["segments"]))
        self.assertEqual(len({id(session["segments"]) for session in sessions}), 3)


if __name__ == "__main__":
    unittest.main()
