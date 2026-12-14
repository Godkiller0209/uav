import math
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

from trajectory_planning.coordinate_transform import (
    EARTH_RADIUS_M,
    GeodeticPoint,
    LocalNED,
    OriginMode,
    enu_to_ned,
    geodetic_to_local_ned,
    local_ned_to_geodetic,
    ned_to_enu,
    ned_to_planner_xy,
    planner_xy_to_ned,
    resolve_origin,
)


class CoordinateTransformTests(unittest.TestCase):
    def setUp(self):
        self.origin = GeodeticPoint(21.0285, 105.8542, 10.0)

    def test_origin_converts_to_zero_ned(self):
        self.assertEqual(
            geodetic_to_local_ned(self.origin, self.origin),
            LocalNED(0.0, 0.0, 0.0),
        )

    def test_north_east_and_altitude_signs(self):
        latitude = self.origin.latitude_deg + math.degrees(20.0 / EARTH_RADIUS_M)
        longitude = self.origin.longitude_deg + math.degrees(
            10.0
            / (
                EARTH_RADIUS_M
                * math.cos(math.radians(self.origin.latitude_deg))
            )
        )
        point = GeodeticPoint(latitude, longitude, 13.0)

        position = geodetic_to_local_ned(point, self.origin)

        self.assertAlmostEqual(position.north_m, 20.0, places=6)
        self.assertAlmostEqual(position.east_m, 10.0, places=6)
        self.assertAlmostEqual(position.down_m, -3.0, places=9)

    def test_ned_round_trip_preserves_position_and_amsl_altitude(self):
        expected = LocalNED(125.0, -84.0, 6.5)

        gps = local_ned_to_geodetic(expected, self.origin)
        actual = geodetic_to_local_ned(gps, self.origin)

        self.assertAlmostEqual(actual.north_m, expected.north_m, places=6)
        self.assertAlmostEqual(actual.east_m, expected.east_m, places=6)
        self.assertAlmostEqual(actual.down_m, expected.down_m, places=9)
        self.assertAlmostEqual(gps.altitude_amsl_m, 3.5, places=9)

    def test_longitude_difference_wraps_across_antimeridian(self):
        origin = GeodeticPoint(0.0, 179.999, 0.0)
        point = GeodeticPoint(0.0, -179.999, 0.0)

        position = geodetic_to_local_ned(point, origin)

        self.assertGreater(position.east_m, 0.0)
        self.assertAlmostEqual(position.east_m, 222.39, delta=0.2)

    def test_enu_to_ned_inverts_up_and_reorders_axes(self):
        position = enu_to_ned(east_m=2.0, north_m=3.0, up_m=4.0)

        self.assertEqual(position, LocalNED(3.0, 2.0, -4.0))
        self.assertEqual(ned_to_enu(position), (2.0, 3.0, 4.0))

    def test_planner_xy_uses_east_north_while_ned_uses_north_east(self):
        position = planner_xy_to_ned(x_east_m=7.0, y_north_m=11.0)

        self.assertEqual(position, LocalNED(11.0, 7.0, 0.0))
        self.assertEqual(ned_to_planner_xy(position), (7.0, 11.0))

    def test_origin_modes_require_the_selected_source(self):
        start = GeodeticPoint(21.0, 105.0, 12.0)

        selected = resolve_origin(
            OriginMode.VEHICLE_START,
            vehicle_start=start,
            sim_home=self.origin,
        )

        self.assertEqual(selected, start)
        with self.assertRaisesRegex(ValueError, "SIM_HOME is unavailable"):
            resolve_origin(OriginMode.SIM_HOME)
        with self.assertRaisesRegex(ValueError, "Unknown origin mode"):
            resolve_origin("AUTO")

    def test_geodetic_values_must_be_finite_and_in_range(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            GeodeticPoint(math.nan, 105.0, 10.0)
        with self.assertRaisesRegex(ValueError, "Latitude"):
            GeodeticPoint(91.0, 105.0, 10.0)

    def test_projection_refuses_polar_origin(self):
        pole = GeodeticPoint(90.0, 0.0, 0.0)

        with self.assertRaisesRegex(ValueError, "poles"):
            geodetic_to_local_ned(pole, pole)


class HoGuomGazeboWorldTests(unittest.TestCase):
    def test_custom_world_declares_wgs84_enu_georeference(self):
        world_path = (
            Path(__file__).resolve().parents[1]
            / "simulation"
            / "worlds"
            / "uav_sar_ho_guom.sdf"
        )
        root = ET.parse(world_path).getroot()
        coordinates = root.find("./world/spherical_coordinates")

        self.assertIsNotNone(coordinates)
        self.assertEqual(coordinates.findtext("surface_model"), "EARTH_WGS84")
        self.assertEqual(coordinates.findtext("world_frame_orientation"), "ENU")
        self.assertAlmostEqual(float(coordinates.findtext("latitude_deg")), 21.0285)
        self.assertAlmostEqual(float(coordinates.findtext("longitude_deg")), 105.8542)
        self.assertAlmostEqual(float(coordinates.findtext("elevation")), 10.0)

    def test_custom_world_includes_px4_entity_and_sensor_systems(self):
        world_path = (
            Path(__file__).resolve().parents[1]
            / "simulation"
            / "worlds"
            / "uav_sar_ho_guom.sdf"
        )
        root = ET.parse(world_path).getroot()
        plugins = {
            plugin.get("name"): plugin.get("filename")
            for plugin in root.findall("./world/plugin")
        }

        for system_name in (
            "Physics",
            "UserCommands",
            "SceneBroadcaster",
            "Imu",
            "AirPressure",
            "NavSat",
            "Sensors",
        ):
            with self.subTest(system=system_name):
                self.assertIn(f"gz::sim::systems::{system_name}", plugins)
        self.assertEqual(
            plugins["gz::sim::systems::UserCommands"],
            "gz-sim-user-commands-system",
        )
        self.assertEqual(plugins["gz::sim::systems::NavSat"], "gz-sim-navsat-system")


if __name__ == "__main__":
    unittest.main()
