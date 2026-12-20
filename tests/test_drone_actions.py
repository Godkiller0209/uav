import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from drone.drone_client import DroneClient, TELEMETRY_STALE_TIMEOUT_S


class _MockTelemetry:
    def __init__(self, *, armed=False, in_air=False, health_ok=True, home_ok=True):
        self.armed_value = armed
        self.in_air_value = in_air
        self.health_ok = health_ok
        self.home_ok = home_ok

    async def health(self):
        return SimpleNamespace(
            is_global_position_ok=self.health_ok,
            is_home_position_ok=self.home_ok,
            is_local_position_ok=self.health_ok,
        )

    async def gps_info(self):
        return SimpleNamespace(
            fix_type=SimpleNamespace(name="FIX_3"),
            num_satellites=12,
        )

    async def home(self):
        return SimpleNamespace(
            latitude_deg=21.0,
            longitude_deg=105.0,
            absolute_altitude_m=10.0,
        )

    async def position(self):
        return SimpleNamespace(
            latitude_deg=21.0,
            longitude_deg=105.0,
            relative_altitude_m=2.0,
        )

    async def armed(self):
        return self.armed_value

    async def in_air(self):
        return self.in_air_value

    async def health_all_ok(self):
        return self.health_ok and self.home_ok


class DroneActionSafetyTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self, *, armed=False, in_air=False, health_ok=True, home_ok=True):
        client = DroneClient()
        client._connected = True
        client._last_navigation_at = time.monotonic()
        client._telemetry = _MockTelemetry(
            armed=armed,
            in_air=in_air,
            health_ok=health_ok,
            home_ok=home_ok,
        )
        client._drone = SimpleNamespace(is_connected=AsyncMock(return_value=True))
        client._action = SimpleNamespace(
            arm=AsyncMock(),
            disarm=AsyncMock(),
            set_takeoff_altitude=AsyncMock(),
            takeoff=AsyncMock(),
            hold=AsyncMock(),
            return_to_launch=AsyncMock(),
            land=AsyncMock(),
        )
        client.set_sitl_control_authorized(True)
        return client

    async def test_operation_interlock_blocks_commands_without_sitl_confirmation(self):
        client = self.make_client()
        client.set_sitl_control_authorized(False)
        operation = AsyncMock(return_value="should not run")
        results = []
        client.operation_finished.connect(lambda *args: results.append(args))

        await client._run_operation("Arm", operation)

        operation.assert_not_awaited()
        self.assertEqual(results[-1][0:2], ("Arm", False))
        self.assertIn("PX4 SITL + Gazebo", results[-1][2])

    def test_position_source_is_unknown_until_operator_confirms_sitl(self):
        client = self.make_client()
        client.set_sitl_control_authorized(False)
        self.assertEqual(
            client._build_vehicle_state_snapshot()["source_type"], "UNKNOWN"
        )

        client.set_sitl_control_authorized(True)
        self.assertEqual(
            client._build_vehicle_state_snapshot()["source_type"], "PX4_SITL"
        )

    async def test_local_mission_plan_build_does_not_need_sitl_confirmation(self):
        client = self.make_client()
        client.set_sitl_control_authorized(False)
        operation = AsyncMock(return_value="plan ready")

        await client._run_operation("Create MissionPlan", operation, requires_sitl=False)

        operation.assert_awaited_once()

    async def test_safety_state_refuses_stale_navigation_telemetry(self):
        client = self.make_client()
        client._last_navigation_at = time.monotonic() - TELEMETRY_STALE_TIMEOUT_S - 0.1

        with self.assertRaisesRegex(RuntimeError, "stale"):
            await client._read_safety_state()

    async def test_takeoff_uses_supported_action_calls_and_confirms_airborne(self):
        client = self.make_client(armed=True)
        client._require_mission_multicopter = AsyncMock()
        client._wait_for_state = AsyncMock()

        result = await client._takeoff_impl(3.0)

        client._action.set_takeoff_altitude.assert_awaited_once_with(3.0)
        client._action.takeoff.assert_awaited_once()
        client._wait_for_state.assert_awaited_once_with("in_air", True, 30.0)
        self.assertIn("telemetry xác nhận", result)
        self.assertFalse(hasattr(client._action, "set_maximum_speed"))

    async def test_takeoff_refuses_unarmed_vehicle_and_out_of_range_altitude(self):
        client = self.make_client(armed=False)
        client._require_mission_multicopter = AsyncMock()

        with self.assertRaisesRegex(RuntimeError, "Arm UAV"):
            await client._takeoff_impl(3.0)
        client._action.takeoff.assert_not_awaited()

        client = self.make_client(armed=True)
        client._require_mission_multicopter = AsyncMock()
        with self.assertRaisesRegex(ValueError, "1–100 m"):
            await client._takeoff_impl(101.0)
        client._action.takeoff.assert_not_awaited()

    async def test_arm_requires_all_health_checks(self):
        client = self.make_client()
        client._telemetry.health_all_ok = AsyncMock(return_value=False)

        with self.assertRaisesRegex(RuntimeError, "health checks"):
            await client._arm_impl()
        client._action.arm.assert_not_awaited()

    async def test_disarm_is_blocked_in_air(self):
        client = self.make_client(armed=True, in_air=True)

        with self.assertRaisesRegex(RuntimeError, "Không cho phép Disarm"):
            await client._disarm_impl()
        client._action.disarm.assert_not_awaited()

    async def test_hold_and_land_require_airborne_state(self):
        client = self.make_client(armed=True, in_air=False)

        with self.assertRaisesRegex(RuntimeError, "Hold thủ công"):
            await client._hold_impl()
        with self.assertRaisesRegex(RuntimeError, "Land chỉ"):
            await client._land_impl()
        client._action.hold.assert_not_awaited()
        client._action.land.assert_not_awaited()

    async def test_rtl_requires_home_and_airborne_state(self):
        client = self.make_client(armed=True, in_air=False)

        with self.assertRaisesRegex(RuntimeError, "RTL chỉ"):
            await client._rtl_impl()
        client._action.return_to_launch.assert_not_awaited()

        client = self.make_client(armed=True, in_air=True, home_ok=False)
        with self.assertRaisesRegex(RuntimeError, "Home position"):
            await client._rtl_impl()
        client._action.return_to_launch.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
