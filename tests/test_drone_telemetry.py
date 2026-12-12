import math
from types import SimpleNamespace
import time
from threading import Event
import unittest

from drone.drone_client import DroneClient, TELEMETRY_STALE_TIMEOUT_S
from drone.vehicle_state import VehicleState


async def _one(value):
    yield value


class _MockTelemetry:
    def subscribe_position(self):
        return _one(SimpleNamespace(
            latitude_deg=21.0,
            longitude_deg=105.0,
            relative_altitude_m=3.0,
            absolute_altitude_m=13.0,
        ))

    def subscribe_position_velocity_ned(self):
        return _one(SimpleNamespace(
            position=SimpleNamespace(north_m=1.0, east_m=2.0, down_m=-3.0),
            velocity=SimpleNamespace(
                north_m_s=0.5, east_m_s=1.0, down_m_s=-0.2
            ),
        ))

    def subscribe_battery(self):
        return _one(SimpleNamespace(remaining_percent=87.0))

    def subscribe_armed(self):
        return _one(False)

    def subscribe_in_air(self):
        return _one(False)

    def subscribe_flight_mode(self):
        return _one(SimpleNamespace(name="STANDBY"))

    def subscribe_gps_info(self):
        return _one(SimpleNamespace(
            fix_type=SimpleNamespace(name="FIX_3"), num_satellites=12
        ))

    def subscribe_health(self):
        return _one(SimpleNamespace(
            is_global_position_ok=True,
            is_home_position_ok=True,
            is_local_position_ok=True,
        ))

    def subscribe_heading(self):
        return _one(SimpleNamespace(heading_deg=90.0))

    def subscribe_home(self):
        return _one(SimpleNamespace(
            latitude_deg=21.0,
            longitude_deg=105.0,
            absolute_altitude_m=10.0,
        ))


class VehicleStateTests(unittest.TestCase):
    def test_state_has_stable_fields_and_sanitizes_non_finite_values(self):
        snapshot = VehicleState.from_mapping({
            "connected": True,
            "velocity_north_m_s": math.nan,
            "unknown_internal_key": "ignored",
        }).to_dict()

        self.assertTrue(snapshot["connected"])
        self.assertIsNone(snapshot["velocity_north_m_s"])
        self.assertNotIn("unknown_internal_key", snapshot)
        self.assertTrue(snapshot["telemetry_stale"])
        self.assertIn("timestamp_utc", snapshot)


class DroneTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.client = DroneClient()

    def test_combined_ned_sample_preserves_axes_and_has_timestamp(self):
        self.client._connected = True
        self.client._connected_at_monotonic = 100.0
        self.client._last_navigation_at = 100.0
        self.client._last_navigation_timestamp_utc = "2026-12-12T10:00:00.000Z"
        sample = SimpleNamespace(
            position=SimpleNamespace(north_m=11.0, east_m=22.0, down_m=-3.0),
            velocity=SimpleNamespace(
                north_m_s=1.0, east_m_s=2.0, down_m_s=-2.0
            ),
        )

        self.client._apply_position_velocity_ned(sample)
        state = self.client._build_vehicle_state_snapshot(now_monotonic=101.0)

        self.assertEqual(state["position_north_m"], 11.0)
        self.assertEqual(state["position_east_m"], 22.0)
        self.assertEqual(state["position_down_m"], -3.0)
        self.assertEqual(state["velocity_north_m_s"], 1.0)
        self.assertEqual(state["velocity_east_m_s"], 2.0)
        self.assertEqual(state["velocity_down_m_s"], -2.0)
        self.assertAlmostEqual(state["ground_speed_m_s"], 3.0)
        self.assertEqual(state["timestamp_utc"], "2026-12-12T10:00:00.000Z")
        self.assertEqual(state["telemetry_age_s"], 1.0)
        self.assertFalse(state["telemetry_stale"])

    def test_state_is_stale_until_first_sample_and_after_timeout(self):
        self.client._connected = True
        self.client._connected_at_monotonic = 10.0

        before_first_sample = self.client._build_vehicle_state_snapshot(
            now_monotonic=10.0
        )
        self.assertTrue(before_first_sample["telemetry_stale"])
        self.assertIsNone(before_first_sample["timestamp_utc"])

        self.client._last_navigation_at = 10.0
        self.client._last_navigation_timestamp_utc = "2026-12-12T10:00:00.000Z"
        timed_out = self.client._build_vehicle_state_snapshot(
            now_monotonic=10.0 + TELEMETRY_STALE_TIMEOUT_S + 0.1
        )
        self.assertTrue(timed_out["telemetry_stale"])
        self.assertGreater(timed_out["telemetry_age_s"], TELEMETRY_STALE_TIMEOUT_S)

    def test_disconnected_snapshot_is_stale_and_retains_last_sample(self):
        self.client._connected = False
        self.client._latest["lat"] = 21.0
        self.client._last_navigation_at = 10.0
        self.client._last_navigation_timestamp_utc = "2026-12-12T10:00:00.000Z"

        state = self.client._build_vehicle_state_snapshot(now_monotonic=11.0)

        self.assertFalse(state["connected"])
        self.assertTrue(state["telemetry_stale"])
        self.assertEqual(state["lat"], 21.0)


class DroneTelemetryAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_monitor_subscribes_and_publishes_ned_and_gps(self):
        client = DroneClient()
        client._connected = True
        client._connected_at_monotonic = 10.0
        client._telemetry = _MockTelemetry()
        snapshots = []
        client.telemetry_updated.connect(snapshots.append)

        await client._monitor_telemetry()

        self.assertTrue(snapshots)
        self.assertEqual(snapshots[-1]["lat"], 21.0)
        self.assertEqual(snapshots[-1]["position_north_m"], 1.0)
        self.assertEqual(snapshots[-1]["velocity_east_m_s"], 1.0)
        self.assertEqual(snapshots[-1]["battery_percent"], 87.0)
        self.assertIsNotNone(snapshots[-1]["timestamp_utc"])
        self.assertFalse(snapshots[-1]["telemetry_stale"])

    async def test_disconnect_cleans_mavsdk_and_publishes_stale_state(self):
        class MockMavsdk:
            destroyed = False

            def destroy(self):
                self.destroyed = True

        client = DroneClient()
        client._connected = True
        client._latest.update({"lat": 21.0})
        client._last_navigation_at = 10.0
        client._last_navigation_timestamp_utc = "2026-12-12T10:00:00.000Z"
        client._mavsdk = MockMavsdk()
        mavsdk = client._mavsdk
        snapshots = []
        client.telemetry_updated.connect(snapshots.append)

        await client._mark_disconnected("mock disconnect")

        self.assertTrue(mavsdk.destroyed)
        self.assertIsNone(client._mavsdk)
        self.assertFalse(snapshots[-1]["connected"])
        self.assertTrue(snapshots[-1]["telemetry_stale"])
        self.assertEqual(snapshots[-1]["lat"], 21.0)


class DroneClientThreadTests(unittest.TestCase):
    def test_worker_drains_cross_thread_callbacks_and_stops(self):
        client = DroneClient()
        callback_ran = Event()
        client.start()
        try:
            deadline = time.monotonic() + 2.0
            while client._loop is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(client._loop)

            client._loop.call_soon_threadsafe(callback_ran.set)

            self.assertTrue(callback_ran.wait(1.0))
        finally:
            client.stop_worker()

        self.assertFalse(client.isRunning())

    def test_worker_can_stop_before_event_loop_is_published(self):
        client = DroneClient()
        client.start()
        client.stop_worker()
        self.assertFalse(client.isRunning())


if __name__ == "__main__":
    unittest.main()
