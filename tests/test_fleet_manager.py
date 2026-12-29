import unittest

from PyQt5.QtCore import QObject, pyqtSignal

from drone.fleet_manager import (
    DEFAULT_FLEET_CONFIG,
    FleetManager,
    FleetVehicleConfig,
    validate_fleet_config,
)


class FakeDroneClient(QObject):
    connection_changed = pyqtSignal(bool, str)
    telemetry_updated = pyqtSignal(dict)
    log_message = pyqtSignal(str)

    def __init__(self, _parent=None):
        super().__init__()
        self.connect_calls = []
        self.disconnect_calls = 0
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def connect_drone(self, uri):
        self.connect_calls.append(uri)

    def disconnect_drone(self):
        self.disconnect_calls += 1

    def stop_worker(self):
        self.stopped = True


class FleetManagerTests(unittest.TestCase):
    def setUp(self):
        self.clients = []

        def make_client(parent):
            client = FakeDroneClient(parent)
            self.clients.append(client)
            return client

        self.manager = FleetManager(client_factory=make_client)

    def tearDown(self):
        self.manager.shutdown()

    def test_default_config_has_independent_ports_and_system_ids(self):
        self.assertEqual(len(DEFAULT_FLEET_CONFIG), 3)
        self.assertEqual(
            [config.expected_system_id for config in DEFAULT_FLEET_CONFIG],
            [1, 2, 3],
        )
        self.assertEqual(
            [config.connection_uri.rsplit(":", 1)[-1]
             for config in DEFAULT_FLEET_CONFIG],
            ["14540", "14541", "14542"],
        )
        self.assertEqual(len(self.clients), 3)
        self.assertTrue(all(client.started for client in self.clients))

    def test_duplicate_vehicle_id_uri_and_system_id_are_rejected(self):
        first = FleetVehicleConfig("a", "A", "udp://:1", 1, "#112233")
        duplicate_id = FleetVehicleConfig("a", "B", "udp://:2", 2, "#223344")
        duplicate_uri = FleetVehicleConfig("b", "B", "udp://:1", 2, "#223344")
        duplicate_system = FleetVehicleConfig("b", "B", "udp://:2", 1, "#223344")
        duplicate_label = FleetVehicleConfig("b", "A", "udp://:2", 2, "#223344")
        duplicate_color = FleetVehicleConfig("b", "B", "udp://:2", 2, "#112233")

        with self.assertRaises(ValueError):
            validate_fleet_config((first, duplicate_id))
        with self.assertRaises(ValueError):
            validate_fleet_config((first, duplicate_uri))
        with self.assertRaises(ValueError):
            validate_fleet_config((first, duplicate_system))
        with self.assertRaises(ValueError):
            validate_fleet_config((first, duplicate_label))
        with self.assertRaises(ValueError):
            validate_fleet_config((first, duplicate_color))
        with self.assertRaises(ValueError):
            FleetVehicleConfig("c", "C", "udp://:3", 256, "#334455")

    def test_connect_and_telemetry_are_routed_to_the_correct_vehicle(self):
        states = []
        self.manager.vehicle_state_changed.connect(
            lambda vehicle_id, state: states.append((vehicle_id, state))
        )
        self.assertTrue(self.manager.connect_vehicle("uav-2"))
        self.assertEqual(self.clients[0].connect_calls, [])
        self.assertEqual(
            self.clients[1].connect_calls, ["udpin://0.0.0.0:14541"]
        )

        self.clients[1].connection_changed.emit(True, "Connected")
        self.clients[1].telemetry_updated.emit({
            "connected": True,
            "system_id": 2,
            "lat": 21.0,
            "lon": 105.0,
            "telemetry_stale": False,
            "in_air": False,
        })

        state = self.manager.snapshot_for("uav-2")
        self.assertEqual(state["identity_status"], "OK")
        self.assertEqual(state["lat"], 21.0)
        self.assertEqual(self.manager.snapshot_for("uav-1").get("lat"), None)
        self.assertTrue(all(vehicle_id == "uav-2" for vehicle_id, _ in states))

    def test_wrong_system_id_is_visible_and_cannot_be_reconnected(self):
        self.manager.connect_vehicle("uav-1")
        client = self.clients[0]
        client.connection_changed.emit(True, "Connected")
        client.telemetry_updated.emit({
            "connected": True,
            "system_id": 3,
            "telemetry_stale": False,
        })

        state = self.manager.snapshot_for("uav-1")
        self.assertEqual(state["identity_status"], "MISMATCH")
        self.assertEqual(state["connection_status"], "IDENTITY_MISMATCH")
        self.assertFalse(self.manager.connect_vehicle("uav-1"))
        self.assertTrue(self.manager.disconnect_vehicle("uav-1"))
        self.assertEqual(client.disconnect_calls, 1)

    def test_stale_telemetry_is_kept_separate_per_vehicle(self):
        for vehicle_id, index, system_id in (
            ("uav-1", 0, 1), ("uav-2", 1, 2)
        ):
            self.manager.connect_vehicle(vehicle_id)
            self.clients[index].connection_changed.emit(True, "Connected")
            self.clients[index].telemetry_updated.emit({
                "connected": True,
                "system_id": system_id,
                "telemetry_stale": vehicle_id == "uav-2",
            })

        first = self.manager.snapshot_for("uav-1")
        second = self.manager.snapshot_for("uav-2")
        self.assertFalse(first["telemetry_stale"])
        self.assertTrue(second["telemetry_stale"])
        self.assertTrue(first["connected"] and second["connected"])

    def test_disconnect_of_one_vehicle_does_not_change_other_vehicle(self):
        self.manager.connect_vehicle("uav-1")
        self.manager.connect_vehicle("uav-3")
        self.clients[0].connection_changed.emit(True, "Connected")
        self.clients[2].connection_changed.emit(True, "Connected")
        self.clients[0].telemetry_updated.emit({
            "connected": True, "system_id": 1, "telemetry_stale": False,
        })
        self.clients[2].telemetry_updated.emit({
            "connected": True, "system_id": 3, "telemetry_stale": False,
        })

        self.assertTrue(self.manager.disconnect_vehicle("uav-1"))
        self.clients[0].connection_changed.emit(False, "Đã ngắt kết nối.")

        self.assertFalse(self.manager.snapshot_for("uav-1")["connected"])
        self.assertTrue(self.manager.snapshot_for("uav-3")["connected"])
        self.assertEqual(self.manager.snapshot_for("uav-3")["system_id"], 3)
        self.assertTrue(self.manager.connect_vehicle("uav-1"))
        self.clients[0].connection_changed.emit(True, "Connected again")
        self.clients[0].telemetry_updated.emit({
            "connected": True,
            "system_id": 1,
            "telemetry_stale": False,
        })
        self.assertEqual(
            self.manager.snapshot_for("uav-1")["identity_status"], "OK"
        )
        self.assertTrue(self.manager.snapshot_for("uav-3")["connected"])

    def test_shutdown_stops_all_clients(self):
        self.manager.shutdown()
        self.assertTrue(all(client.stopped for client in self.clients))

    def test_shared_primary_client_avoids_duplicate_udp_listener(self):
        primary = FakeDroneClient()
        created = []

        def make_client(parent):
            client = FakeDroneClient(parent)
            created.append(client)
            return client

        manager = FleetManager(
            client_factory=make_client,
            shared_clients={"uav-1": primary},
        )
        try:
            self.assertTrue(manager.connect_vehicle("uav-1"))
            self.assertEqual(primary.connect_calls, ["udpin://0.0.0.0:14540"])
            self.assertEqual(len(created), 2)
            self.assertTrue(all(client.started for client in created))
            self.assertFalse(primary.started)
        finally:
            manager.shutdown()
        self.assertFalse(primary.stopped)
        self.assertTrue(all(client.stopped for client in created))


if __name__ == "__main__":
    unittest.main()
