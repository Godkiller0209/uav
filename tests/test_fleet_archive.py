import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flight_logging.flight_database import FlightDatabase
from flight_logging.flight_logger import FlightLogger
from flight_logging.fleet_archive import FleetArchive
from flight_logging.fleet_metrics import _coverage, _waypoint_error, export_fleet_csv, fleet_metrics
from swarm.route_partition import _gps_distance_m
from tests import test_recovery


class FleetArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = FlightDatabase(Path(self.temp.name) / "flights.db")
        self.db.initialize()
        self.legacy_flight = self.db.create_flight(50, 3, algorithm="waypoints")
        self.db.finish_flight(self.legacy_flight, "COMPLETED", 30)
        self.writer = FlightLogger(self.db)
        self.addCleanup(self.writer.close)
        self.seconds = 0
        base = datetime(2027, 1, 1, tzinfo=timezone.utc)
        self.stamp = lambda: (base + timedelta(seconds=self.seconds)).isoformat()
        clock = patch("flight_logging.fleet_archive.utc_now_iso", side_effect=self.stamp)
        clock.start()
        self.addCleanup(clock.stop)
        self.archive = FleetArchive(self.writer, clock=lambda: self.seconds)

    def _publish(self, vehicle, **overrides):
        state = {
            "connected": True, "connection_status": "CONNECTED", "identity_status": "OK",
            "telemetry_stale": False, "system_id": 1, "source_type": "PX4_SITL",
            "in_air": True, "armed": True, "flight_mode": "MISSION",
            "lat": 21.0001, "lon": 105.0, "timestamp_utc": self.stamp(),
            "gps_timestamp_utc": self.stamp(), **overrides,
        }
        self.archive.update_vehicle(vehicle, state)

    def test_waypoint_rth_recovery_keeps_one_team_run_and_two_versions(self):
        rig = test_recovery.RecoveryTests()
        rig.setUp()
        rig.ledger.flight_archive = self.archive
        rig.test_waypoint_rth_holds_others_uploads_then_starts_new_version()
        self.archive.finish("INTERRUPTED", "fixture")
        self.assertTrue(self.writer.flush())
        run, = self.writer.fleet_database.list_runs()
        archived = self.writer.fleet_database.read_run(run["run_id"])
        self.assertEqual(run["scenario_id"], "recovery")
        self.assertEqual(run["fleet_size"], 3)
        assignments = [rec for rec in archived["records"] if rec["kind"] == "assignment"]
        self.assertEqual(len(assignments), 5)
        self.assertEqual({rec["vehicle_id"] for rec in assignments}, {"uav-1", "uav-2", "uav-3"})
        self.assertEqual(len({rec["plan_version"] for rec in assignments}), 2)
        self.assertEqual(len({rec["execution_id"] for rec in assignments}), 2)
        self.assertIn("HOLDING", {rec["data"]["stage"] for rec in archived["records"]
                                  if rec["kind"] == "recovery"})
        self.assertTrue(any(rec["kind"] == "command_result" and "upload" in rec["data"]["action"]
                            for rec in archived["records"]))
        self.assertEqual(self.db.list_flights()[0]["flight_id"], self.legacy_flight)
        self.assertIsNotNone(fleet_metrics(archived)["recovery"][0]["total_s"])

    def test_distance_and_energy_skip_gap_and_missing_pin_is_null(self):
        rig = test_recovery.RecoveryTests()
        rig.setUp()
        rig.ledger.flight_archive = self.archive
        rig.start_waypoints()
        vehicle = "uav-1"
        first = {"lat": 21.0001, "lon": 105.0}
        second = {"lat": 21.0002, "lon": 105.0}
        for t, point in enumerate((first, second)):
            self.seconds = t
            self._publish(vehicle, **point, battery_voltage_v=12, battery_current_a=3,
                          battery_timestamp_utc=self.stamp())
        self.seconds = 2
        self._publish(vehicle, connected=False)
        self.seconds = 4
        self._publish(vehicle, lat=21.0006)
        self.seconds = 5
        self._publish(vehicle, lat=21.0007)
        run_id = self.archive.run_id
        self.archive.finish("INTERRUPTED", "fixture")
        self.assertTrue(self.writer.flush())
        archived = self.writer.fleet_database.read_run(run_id)
        metrics = fleet_metrics(archived)
        uav = metrics["vehicles"][vehicle]
        self.assertAlmostEqual(uav["distance_m"], 2 * _gps_distance_m(first, second))
        self.assertAlmostEqual(uav["energy_wh"], 0.01)
        self.assertEqual(uav["missing_intervals"], 1)
        self.assertIsNone(uav["battery_start_percent"])
        self.assertIsNone(metrics["vehicles"]["uav-2"]["distance_m"])
        path = Path(self.temp.name) / "export.csv"
        export_fleet_csv(path, archived, metrics)
        with path.open(encoding="utf-8-sig", newline="") as output:
            rows = list(csv.DictReader(output))
        self.assertTrue(all(row["run_id"] == run_id for row in rows))
        self.assertTrue(any(row["quality"] == "DISCONNECTED" for row in rows))
        self.assertEqual(rows[-1]["kind"], "metrics")

    def test_spiral_completion_unions_confirmed_length_across_recovery(self):
        rig = test_recovery.RecoveryTests()
        rig.setUp()
        rig.ledger.flight_archive = self.archive
        rig.test_tracking_disconnect_preserves_unknown_and_starts_after_all_prepare()
        run_id = self.archive.run_id
        for vehicle in ("uav-1", "uav-3"):
            rig.tracking._event(vehicle, rig.tracking.run.run_id,
                                {"state": "COMPLETED", "message": "PX4 test"})
        self.archive.finish("COMPLETED", "fixture")
        self.assertTrue(self.writer.flush())
        archive = self.writer.fleet_database.read_run(run_id)
        metrics = fleet_metrics(archive)
        self.assertAlmostEqual(metrics["completion_percent"], 100.0)
        self.assertEqual(archive["summary"]["method"], "polygonal_spiral")
        self.assertIsNone(metrics["coverage_estimate"])
        self.assertIsNone(metrics["mavlink_wire_bytes"])

    def test_database_recovers_unfinished_fleet_session(self):
        rig = test_recovery.RecoveryTests()
        rig.setUp()
        rig.ledger.flight_archive = self.archive
        rig.start_waypoints()
        self.writer.close()
        reopened = FlightLogger(self.db)
        self.addCleanup(reopened.close)
        run, = reopened.fleet_database.list_runs()
        self.assertEqual(run["status"], "INTERRUPTED")
        self.assertIsNotNone(run["ended_at_utc"])

    def test_coverage_overlap_and_waypoint_cte_are_separate_from_completion(self):
        area = [{"lat": lat, "lon": lon} for lat, lon in (
            (21.0, 105.0), (21.0, 105.00004), (21.00004, 105.00004), (21.00004, 105.0),
        )]
        center = {"lat": 21.00002, "lon": 105.00002}
        frame = {"camera_footprint_side_m": 8, "area_coordinates": area}
        coverage = _coverage(frame, {"uav-a": [center], "uav-b": [center]})
        self.assertEqual(coverage["covered_percent"], 100)
        self.assertEqual(coverage["overlap_percent"], 100)
        coverage = _coverage(frame, {"uav-a": [center]})
        self.assertEqual(coverage["overlap_percent"], 0)
        route = {"points": [area[0], area[1]]}
        error = _waypoint_error({**center, "reached_waypoint_count": 1}, route)
        self.assertAlmostEqual(error, _gps_distance_m(area[0], {"lat": center["lat"], "lon": 105.0}))
        self.assertIsNone(_waypoint_error({**center, "reached_waypoint_count": 0}, route))
