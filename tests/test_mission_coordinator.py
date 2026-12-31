from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
import unittest

from swarm.mission_coordinator import EventKind, ExecutorEvent, MissionCoordinator, TaskStatus


def ready_vehicle(index, **changes):
    return {
        "vehicle_id": f"uav-{index}", "label": f"UAV {index}",
        "connected": True, "connection_status": "CONNECTED",
        "telemetry_stale": False, "identity_status": "OK",
        "lat": 21.0, "lon": 105.0, "health_global_ok": True,
        "health_local_ok": True, "health_home_ok": True,
        "px4_preflight_ok": True, "armed": False, "in_air": False, **changes,
    }


def partition(version="v1", method="waypoints"):
    return {
        "route_id": f"area:{method}", "route_version": version, "algorithm": method,
        "area_id": "area", "area_name": "Khu vực thử", "frame": {"x_axis": "east"},
        "partitions": [{
            "group_index": i, "vehicle_id": f"uav-{i}", "label": f"UAV {i}",
            "path_length_m": 20.0, "straight_length_m": 15.0,
            "start_waypoint_id": f"W{i}", "end_waypoint_id": f"W{i + 1}",
            "approach_distance_m": 5.0,
            "points": [{"lat": 21.0, "lon": 105.0}, {"lat": 21.0, "lon": 105.001}],
            "segments": [{"type": "circular_arc", "geometry": {"radius_m": 5}}],
        } for i in (1, 2)],
    }


class MissionCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.coordinator = MissionCoordinator()
        self.coordinator.stage_partition(partition())
        for index in (1, 2):
            self.coordinator.update_vehicle(ready_vehicle(index))

    def start_run(self):
        self.coordinator.assign_current_plan()
        run = self.coordinator.begin_run()
        task_id = next(iter(run.assignments))
        return ExecutorEvent(run.run_id, task_id, "uav-1", 1, EventKind.STARTED)

    def event_task(self, event):
        return self.coordinator.snapshot(event.run_id)["plan"].tasks[event.task_id]

    def test_import_each_method_preserves_geometry_and_is_detached(self):
        for method in ("waypoints", "polygonal_spiral"):
            source = partition(method=method)
            self.coordinator.stage_partition(source)
            original = source["partitions"][0]["points"][0]["lat"]
            source["partitions"][0]["points"][0]["lat"] = 90
            staged = self.coordinator.snapshot()["plan"]
            first = next(iter(staged.tasks.values()))
            self.assertEqual(first.route["points"][0]["lat"], original)
            self.assertEqual(first.route["segments"], source["partitions"][0]["segments"])
            self.assertEqual(first.status, TaskStatus.PENDING)
            first.route["points"].clear()
            again = self.coordinator.snapshot()["plan"]
            self.assertEqual(len(next(iter(again.tasks.values())).route["points"]), 2)

    def test_atomic_assignment_and_start_readiness(self):
        self.coordinator.update_vehicle(ready_vehicle(2, px4_preflight_ok=False))
        with self.assertRaises(ValueError):
            self.coordinator.assign_current_plan()
        self.assertEqual(self.coordinator.snapshot()["counts"], {"PENDING": 2})
        self.coordinator.update_vehicle(ready_vehicle(2))
        self.coordinator.assign_current_plan()
        self.coordinator.update_vehicle(ready_vehicle(2, telemetry_stale=True))
        with self.assertRaises(ValueError):
            self.coordinator.begin_run()
        self.assertEqual(self.coordinator.snapshot()["counts"], {"ASSIGNED": 2})

    def test_progress_is_not_completion_and_wrong_events_are_rejected(self):
        event = self.start_run()
        self.coordinator.report(event)
        with self.assertRaises(ValueError):
            self.coordinator.report(replace(event, vehicle_id="uav-2"))
        with self.assertRaises(ValueError):
            self.coordinator.report(replace(event, run_id="wrong"))
        progress = replace(event, sequence=2, kind=EventKind.PROGRESS, progress=1.0)
        self.assertTrue(self.coordinator.report(progress))
        self.assertFalse(self.coordinator.report(event))
        self.assertEqual(self.event_task(event).status, TaskStatus.IN_PROGRESS)
        done = replace(event, sequence=3, kind=EventKind.COMPLETED)
        with self.assertRaises(ValueError):
            self.coordinator.report(done)
        self.coordinator.report(replace(done, evidence="Executor xác nhận điểm cuối"))
        self.assertEqual(self.coordinator.snapshot()["counts"], {
            "COMPLETED": 1, "ASSIGNED": 1,
        })

    def test_disconnect_is_unknown_and_explicit_stop_is_interrupted(self):
        event = self.start_run()
        self.coordinator.report(event)
        self.coordinator.report(replace(event, sequence=2, kind=EventKind.PROGRESS, progress=0.4))
        self.coordinator.update_vehicle(ready_vehicle(1, connected=False))
        self.assertEqual(self.event_task(event).status, TaskStatus.UNKNOWN)
        self.assertEqual(self.event_task(event).progress, 0.4)
        self.coordinator.update_vehicle(ready_vehicle(1))
        self.assertEqual(self.event_task(event).status, TaskStatus.UNKNOWN)
        self.coordinator.report(replace(
            event, sequence=3, kind=EventKind.INTERRUPTED, evidence="Executor xác nhận đã dừng",
        ))
        self.assertEqual(self.event_task(event).status, TaskStatus.INTERRUPTED)

    def test_new_plan_does_not_overwrite_old_run_or_reuse_busy_vehicle(self):
        event = self.start_run()
        self.coordinator.report(event)
        self.coordinator.stage_partition(partition(version="v2"))
        self.assertEqual(self.coordinator.snapshot()["counts"], {"PENDING": 2})
        self.assertFalse(self.coordinator.snapshot()["can_assign"])
        with self.assertRaises(ValueError):
            self.coordinator.stage_partition(partition())
        self.coordinator.report(replace(
            event, sequence=2, kind=EventKind.COMPLETED, evidence="Hoàn tất nhóm cũ",
        ))
        self.assertEqual(self.coordinator.snapshot()["counts"], {"PENDING": 2})
        self.assertEqual(self.event_task(event).status, TaskStatus.COMPLETED)
        self.coordinator.stage_partition(None)
        self.assertIsNone(self.coordinator.snapshot()["plan"])
        self.assertEqual(self.event_task(event).status, TaskStatus.COMPLETED)

    def test_concurrent_assignment_and_start_are_each_accepted_once(self):
        def compete(action):
            barrier = Barrier(2)
            def attempt():
                barrier.wait(timeout=2)
                try:
                    action()
                except ValueError:
                    return False
                return True
            with ThreadPoolExecutor(2) as pool:
                calls = [pool.submit(attempt) for _ in range(2)]
                self.assertEqual(sorted(call.result() for call in calls), [False, True])

        compete(self.coordinator.assign_current_plan)
        compete(self.coordinator.begin_run)

    def test_waypoint_start_requires_confirmed_ground_and_no_offboard(self):
        self.coordinator.assign_current_plan()
        for state in (
            {"flight_mode": "MISSION", "armed": True},
            {"flight_mode": "RTL", "in_air": True},
            {"flight_mode": "HOLD", "in_air": None},
            {"flight_mode": "OFFBOARD"},
            {"flight_mode": "TERMINATION"},
        ):
            with self.subTest(state=state):
                self.coordinator.update_vehicle(ready_vehicle(2, **state))
                with self.assertRaisesRegex(ValueError, "UAV 2"):
                    self.coordinator.begin_run()
    def test_invalid_or_empty_partition_never_yields_partial_assignments(self):
        invalid = partition(version="bad")
        invalid["partitions"][1]["vehicle_id"] = "uav-1"
        with self.assertRaises(ValueError):
            self.coordinator.stage_partition(invalid)
        self.assertEqual(self.coordinator.snapshot()["plan"].version, "v1")
        empty = partition(version="empty")
        empty.update(partitions=[], assignment_error="Không có UAV đủ điều kiện.")
        self.coordinator.stage_partition(empty)
        self.assertFalse(self.coordinator.snapshot()["can_assign"])
        self.assertEqual(self.coordinator.snapshot()["issues"], [empty["assignment_error"]])
