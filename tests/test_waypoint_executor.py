import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PyQt5.QtCore import QObject, pyqtSignal

from drone.drone_client import DroneClient
from swarm.mission_coordinator import MissionCoordinator
from swarm.waypoint_executor import WaypointExecutor
from tests.test_mission_coordinator import partition, ready_vehicle


class Worker(QObject):
    group_mission_result = pyqtSignal(str, str, bool, str)
    group_mission_event = pyqtSignal(str, str, int, int, str)
    operation_finished = pyqtSignal(str, bool, str)

    def __init__(self):
        super().__init__()
        self.calls = []

    def request_group_mission(self, *args):
        self.calls.append(args)


class Fleet:
    def __init__(self):
        self.clients = {f"uav-{i}": Worker() for i in (1, 2)}
        self.snapshots = {
            f"uav-{i}": ready_vehicle(
                i, armed=False, in_air=False, source_type="PX4_SITL",
                gps_fix="FIX_3D", home_lat=21, home_lon=105,
            )
            for i in (1, 2)
        }

    def vehicle_ids(self):
        return tuple(self.clients)

    def client_for(self, vehicle):
        return self.clients[vehicle]

    def snapshot_for(self, vehicle):
        return self.snapshots[vehicle]


class GroupMissionStartTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.worker = DroneClient()
        self.worker._connected = True
        self.worker._uploaded_signature = "test"
        self.worker._latest.update(armed=False, in_air=False)
        self.commands = Mock()
        self.worker._mission = self.commands.mission
        self.worker._action = self.commands.action
        self.worker._mission.set_current_mission_item = AsyncMock()
        self.worker._mission.mission_progress = AsyncMock()
        self.worker._mission.start_mission = AsyncMock()
        self.worker._action.arm = AsyncMock()
        self.worker._require_live_telemetry = AsyncMock()
        self.worker._require_mission_multicopter = AsyncMock()
        self.worker._current_preflight = Mock(return_value=True)
        self.worker._wait_for_state = AsyncMock()
        health = SimpleNamespace(
            is_local_position_ok=True, is_home_position_ok=True, is_global_position_ok=True
        )
        self.worker._read_safety_state = AsyncMock(return_value={
            "health": health, "gps_fix": "FIX_3D", "in_air": False,
            "armed": False, "home": {"lat": 21.0, "lon": 105.0},
            "position": {"lat": 21.0, "lon": 105.0}, "flight_mode": "HOLD",
            "px4_status_text": "", "px4_status_severity": "",
        })
        self.worker._telemetry = SimpleNamespace(
            health_all_ok=AsyncMock(return_value=True),
            armed=AsyncMock(return_value=False),
            in_air=AsyncMock(return_value=False),
        )
        self.definition = {
            "waypoints": [
                {"lat": 21.0, "lon": 105.0, "relative_altitude_m": 5.0, "speed_m_s": 2.5},
                {"lat": 21.001, "lon": 105.0, "relative_altitude_m": 5.0, "speed_m_s": 2.5},
            ],
            "end_action": "rtl",
        }

    async def test_resets_old_cursor_before_arm_and_confirms_airborne(self):
        self.worker._mission.mission_progress.side_effect = [
            SimpleNamespace(current=1, total=2), SimpleNamespace(current=0, total=2),
        ]

        async def start_mission():
            self.assertFalse(self.worker._mission_running)
            self.worker._latest.update(flight_mode="MISSION", armed=True, in_air=True)

        self.worker._mission.start_mission.side_effect = start_mission
        result = await self.worker._start_mission_impl(self.definition, "test", group=True)
        self.assertEqual([call[0] for call in self.commands.mock_calls], [
            "mission.set_current_mission_item", "mission.mission_progress",
            "mission.mission_progress", "action.arm", "mission.start_mission",
        ])
        self.worker._mission.set_current_mission_item.assert_awaited_once_with(0)
        self.assertTrue(self.worker._mission_running)
        self.assertIn("đã cất cánh", result)

    async def test_does_not_arm_if_px4_still_reports_old_cursor(self):
        self.worker._mission.mission_progress.return_value = SimpleNamespace(current=1, total=2)
        with patch("drone.drone_client.GROUP_MISSION_FIRST_ITEM_TIMEOUT_S", 0):
            with self.assertRaisesRegex(RuntimeError, "chưa xác nhận waypoint đầu"):
                await self.worker._start_mission_impl(self.definition, "test", group=True)
        self.worker._action.arm.assert_not_awaited()
        self.worker._mission.start_mission.assert_not_awaited()

    async def test_rtl_before_takeoff_does_not_mark_mission_running(self):
        self.worker._mission.mission_progress.return_value = SimpleNamespace(current=0, total=2)

        async def start_mission():
            self.worker._latest.update(flight_mode="RETURN_TO_LAUNCH", armed=True, in_air=False)

        self.worker._mission.start_mission.side_effect = start_mission
        with self.assertRaisesRegex(RuntimeError, "RETURN_TO_LAUNCH"):
            await self.worker._start_mission_impl(self.definition, "test", group=True)
        self.assertFalse(self.worker._mission_running)

    async def test_waits_for_preflight_to_recover_before_arm(self):
        self.worker._mission.mission_progress.return_value = SimpleNamespace(current=0, total=2)
        self.worker._current_preflight.side_effect = [True, False, True]

        async def start_mission():
            self.worker._latest.update(flight_mode="MISSION", armed=True, in_air=True)

        self.worker._mission.start_mission.side_effect = start_mission
        await self.worker._start_mission_impl(self.definition, "test", group=True)
        self.assertEqual(self.worker._current_preflight.call_count, 3)
        self.worker._action.arm.assert_awaited_once()

    async def test_preflight_failure_or_missing_message_still_blocks_arm(self):
        self.worker._mission.mission_progress.return_value = SimpleNamespace(current=0, total=2)
        self.worker._latest["px4_status_text"] = "Preflight Fail: Yaw estimate error"
        for state, message in ((False, "Yaw estimate error"), (None, "bản tin preflight")):
            with self.subTest(state=state):
                self.worker._current_preflight.side_effect = [True, state]
                with patch("drone.drone_client.GROUP_MISSION_PREFLIGHT_WAIT_S", 0):
                    with self.assertRaisesRegex(RuntimeError, message):
                        await self.worker._start_mission_impl(self.definition, "test", group=True)
        self.worker._action.arm.assert_not_awaited()
        self.worker._mission.start_mission.assert_not_awaited()

    async def test_completed_group_releases_worker_during_rtl(self):
        self.worker._group_mission_token = "previous-run"
        self.worker._mission_end_action = "rtl"
        self.worker._wait_until_landed = AsyncMock()
        await self.worker._complete_mission()
        self.assertIsNone(self.worker._group_mission_token)
        self.worker._wait_until_landed.assert_not_awaited()

    async def test_group_rth_from_pause_calls_rtl_and_keeps_state_on_rejection(self):
        self.worker._assert_sitl_control_authorized = Mock()
        self.worker._telemetry.in_air.return_value = True
        self.worker._group_mission_token = "run"
        self.worker._mission_paused = True
        self.worker._action.return_to_launch = AsyncMock(side_effect=RuntimeError("PX4 từ chối"))
        self.worker._action.hold = AsyncMock()
        results = []
        self.worker.group_mission_result.connect(lambda *args: results.append(args))

        await self.worker._group_mission_command("run", "rth", None, None)
        self.assertFalse(results[-1][2])
        self.assertTrue(self.worker._mission_paused)
        self.assertEqual(self.worker._group_mission_token, "run")

        self.worker._action.return_to_launch.side_effect = None
        await self.worker._group_mission_command("run", "rth", None, None)
        self.assertTrue(results[-1][2])
        self.assertFalse(self.worker._mission_paused)
        self.assertFalse(self.worker._mission_running)
        self.assertIsNone(self.worker._group_mission_token)
        self.assertEqual(self.worker._action.return_to_launch.await_count, 2)
        self.worker._action.hold.assert_not_awaited()


class WaypointExecutorTests(unittest.TestCase):
    args = ("area", "v1", 10.0)

    def setUp(self):
        self.coordinator = MissionCoordinator()
        self.fleet = Fleet()
        self.settings = {"uav-1": (12, 2.5, "rtl"), "uav-2": (18, 3, "land")}
        source = partition()
        source["frame"]["camera_footprint_side_m"] = 10
        source["partitions"][1]["points"][0]["lat"] = 21.001
        self.coordinator.stage_partition(source)
        for snapshot in self.fleet.snapshots.values():
            self.coordinator.update_vehicle(snapshot)
        self.executor = WaypointExecutor(self.coordinator, self.fleet, self.settings.__getitem__)

    def result(self, vehicle, ok=True):
        worker = self.fleet.client_for(vehicle)
        token, action, *_ = worker.calls[-1]
        worker.group_mission_result.emit(token, action, ok, "PX4 thử nghiệm")

    def upload(self):
        self.executor.upload(*self.args)
        for name in self.fleet.vehicle_ids():
            self.result(name)

    def test_upload_uses_group_and_config_per_vehicle(self):
        self.executor.upload(*self.args)
        first = self.fleet.client_for("uav-1").calls[0][2]
        second = self.fleet.client_for("uav-2").calls[0][2]
        self.assertEqual(first["waypoints"][0]["relative_altitude_m"], 12)
        self.assertEqual(second["waypoints"][0]["relative_altitude_m"], 18)
        self.assertEqual(second["waypoints"][0]["lat"], 21.001)
        self.assertEqual(second["end_action"], "land")
        self.assertEqual(self.coordinator.snapshot()["counts"], {"ASSIGNED": 2})

    def test_start_blocked_after_partial_upload_or_config_change(self):
        self.executor.upload(*self.args)
        self.result("uav-1")
        self.result("uav-2", False)
        with self.assertRaises(ValueError):
            self.executor.start(*self.args)
        self.assertTrue(all(len(w.calls) == 1 for w in self.fleet.clients.values()))
        self.upload()
        self.settings["uav-2"] = (19, 3, "land")
        with self.assertRaises(ValueError):
            self.executor.start(*self.args)

    def test_upload_and_start_new_plan_after_rtl_in_same_session(self):
        self.upload()
        self.executor.start(*self.args)
        first_run = self.executor.run.run_id
        for vehicle, mode in (("uav-1", "MISSION"), ("uav-2", "RETURN_TO_LAUNCH")):
            self.result(vehicle)
            self.fleet.snapshots[vehicle].update(armed=True, in_air=True)
            self.fleet.client_for(vehicle).group_mission_event.emit(
                first_run, "completed", 0, 0, "PX4 xác nhận đã hoàn thành tuyến"
            )
            self.fleet.snapshots[vehicle]["flight_mode"] = mode
        self.assertTrue(self.executor.locked())
        for vehicle in self.fleet.vehicle_ids():
            self.fleet.snapshots[vehicle].update(armed=False, in_air=False)
            self.coordinator.update_vehicle(self.fleet.snapshots[vehicle])
            self.executor.update_vehicle(vehicle)
        self.assertFalse(self.executor.locked())
        source = partition(version="v2")
        source["frame"]["camera_footprint_side_m"] = 10
        self.coordinator.stage_partition(source)
        self.assertTrue(self.executor.view()["can_upload"])
        args = ("area", "v2", 10.0)
        self.executor.upload(*args)
        for vehicle in self.fleet.vehicle_ids():
            self.result(vehicle)
        self.assertTrue(self.executor.view()["can_start"])
        self.executor.start(*args)
        self.assertNotEqual(self.executor.run.run_id, first_run)
        for worker in self.fleet.clients.values():
            self.assertEqual(worker.calls[-1][:2], (self.executor.run.run_id, "start"))
            self.assertEqual(worker.calls[-1][2]["source_route"]["route_version"], "v2")
        self.assertEqual(self.coordinator.snapshot(first_run)["counts"], {"COMPLETED": 2})

    def test_disarmed_offboard_or_termination_still_blocks_new_upload(self):
        for mode in ("OFFBOARD", "TERMINATION"):
            self.fleet.snapshots["uav-1"]["flight_mode"] = mode
            self.assertFalse(self.executor.view()["can_upload"])
            with self.assertRaisesRegex(ValueError, mode):
                self.executor.upload(*self.args)

    def test_stale_version_footprint_and_missing_sitl_stop_before_upload(self):
        for args in (("other", "v1", 10), ("area", "older", 10), ("area", "v1", 20)):
            with self.assertRaises(ValueError):
                self.executor.upload(*args)
        self.fleet.snapshots["uav-1"]["source_type"] = "UNKNOWN"
        with self.assertRaises(ValueError):
            self.executor.upload(*self.args)
        self.assertFalse(any(w.calls for w in self.fleet.clients.values()))

    def test_progress_pause_resume_rth_and_completion(self):
        self.upload()
        self.executor.start(*self.args)
        run = self.executor.run.run_id
        for name in self.fleet.vehicle_ids():
            self.result(name)
        first = self.fleet.client_for("uav-1")
        first.group_mission_event.emit("old-run", "completed", 0, 0, "Old")
        first.group_mission_event.emit(run, "progress", 1, 2, "")
        self.assertEqual(self.coordinator.snapshot()["counts"], {"IN_PROGRESS": 2})
        self.executor.control("uav-1", "pause")
        self.result("uav-1")
        self.assertEqual(self.executor.jobs["uav-1"].phase, "PAUSED")
        self.executor.control("uav-1", "resume")
        self.result("uav-1")
        with self.assertRaisesRegex(ValueError, "xác nhận UAV đang bay"):
            self.executor.control("uav-1", "rth")
        self.fleet.snapshots["uav-1"].update(in_air=True, armed=True)
        self.executor.control("uav-1", "rth")
        self.assertEqual(first.calls[-1], (run, "rth"))
        self.assertEqual(self.executor.jobs["uav-1"].phase, "RUNNING")
        self.result("uav-1")
        self.assertTrue(self.executor.locked())
        self.assertEqual(self.executor.jobs["uav-1"].phase, "INTERRUPTED")
        first.group_mission_event.emit(run, "progress", 2, 2, "")
        self.assertEqual(self.executor.jobs["uav-1"].current, 1)
        self.assertEqual(self.executor.jobs["uav-2"].phase, "RUNNING")
        self.fleet.client_for("uav-2").group_mission_event.emit(
            run, "completed", 0, 0, "PX4 xác nhận Mission đã hoàn tất"
        )
        self.assertEqual(self.coordinator.snapshot()["counts"], {
            "INTERRUPTED": 1, "COMPLETED": 1,
        })
        self.fleet.snapshots["uav-1"].update(in_air=False, armed=False)
        self.assertFalse(self.executor.locked())

    def test_connection_loss_does_not_complete_group(self):
        self.upload()
        self.executor.start(*self.args)
        for name in self.fleet.vehicle_ids():
            self.result(name)
        state = self.fleet.snapshots["uav-1"]
        state["connected"] = False
        self.coordinator.update_vehicle(state)
        self.executor.update_vehicle("uav-1")
        self.assertEqual(self.executor.jobs["uav-1"].phase, "UNKNOWN")
        self.assertEqual(self.coordinator.snapshot()["counts"], {
            "UNKNOWN": 1, "IN_PROGRESS": 1,
        })
        self.assertTrue(self.executor.locked())
