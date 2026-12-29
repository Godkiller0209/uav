"""Manage independent read-only telemetry clients for a UAV fleet."""

from dataclasses import dataclass
import re

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot

from .drone_client import DroneClient


@dataclass(frozen=True)
class FleetVehicleConfig:
    vehicle_id: str
    label: str
    connection_uri: str
    expected_system_id: int
    marker_color: str

    def __post_init__(self):
        if not isinstance(self.vehicle_id, str) or not self.vehicle_id.strip():
            raise ValueError("Vehicle ID không được để trống.")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("Nhãn UAV không được để trống.")
        if not isinstance(self.connection_uri, str) or not self.connection_uri.strip():
            raise ValueError("Connection URI không được để trống.")
        if (
            isinstance(self.expected_system_id, bool)
            or not isinstance(self.expected_system_id, int)
            or not 1 <= self.expected_system_id <= 255
        ):
            raise ValueError("System ID dự kiến phải trong khoảng 1–255.")
        if (
            not isinstance(self.marker_color, str)
            or re.fullmatch(r"#[0-9a-fA-F]{6}", self.marker_color) is None
        ):
            raise ValueError("Màu marker phải ở dạng hex #RRGGBB.")


DEFAULT_FLEET_CONFIG = (
    FleetVehicleConfig(
        "uav-1", "UAV 1", "udpin://0.0.0.0:14540", 1, "#06B6D4"
    ),
    FleetVehicleConfig(
        "uav-2", "UAV 2", "udpin://0.0.0.0:14541", 2, "#F59E0B"
    ),
    FleetVehicleConfig(
        "uav-3", "UAV 3", "udpin://0.0.0.0:14542", 3, "#A855F7"
    ),
)


def validate_fleet_config(configs):
    """Return an immutable config tuple after rejecting ambiguous identities."""
    if not isinstance(configs, (tuple, list)) or not configs:
        raise ValueError("Cấu hình đội UAV phải có ít nhất một vehicle.")
    normalized = tuple(configs)
    if any(not isinstance(item, FleetVehicleConfig) for item in normalized):
        raise ValueError("Mỗi cấu hình phải là FleetVehicleConfig.")

    vehicle_ids = [item.vehicle_id for item in normalized]
    if len(set(vehicle_ids)) != len(vehicle_ids):
        raise ValueError("Vehicle ID bị trùng trong cấu hình đội.")
    uris = [item.connection_uri.strip().casefold() for item in normalized]
    if len(set(uris)) != len(uris):
        raise ValueError("Connection URI bị trùng trong cấu hình đội.")
    system_ids = [item.expected_system_id for item in normalized]
    if len(set(system_ids)) != len(system_ids):
        raise ValueError("System ID dự kiến bị trùng trong cấu hình đội.")
    labels = [item.label.strip().casefold() for item in normalized]
    if len(set(labels)) != len(labels):
        raise ValueError("Nhãn UAV bị trùng trong cấu hình đội.")
    marker_colors = [item.marker_color.casefold() for item in normalized]
    if len(set(marker_colors)) != len(marker_colors):
        raise ValueError("Màu marker bị trùng trong cấu hình đội.")
    return normalized


class _ClientRelay(QObject):
    """Move each worker signal onto the GUI thread with its fleet identity."""

    telemetry = pyqtSignal(str, object)
    connection = pyqtSignal(str, bool, str)
    log = pyqtSignal(str, str)

    def __init__(self, vehicle_id, parent=None):
        super().__init__(parent)
        self.vehicle_id = vehicle_id

    @pyqtSlot(dict)
    def receive_telemetry(self, snapshot):
        self.telemetry.emit(self.vehicle_id, dict(snapshot or {}))

    @pyqtSlot(bool, str)
    def receive_connection(self, connected, message):
        self.connection.emit(self.vehicle_id, bool(connected), str(message))

    @pyqtSlot(str)
    def receive_log(self, message):
        self.log.emit(self.vehicle_id, str(message))


class FleetManager(QObject):
    """Own one DroneClient per configured vehicle; M2 exposes telemetry only."""

    vehicle_state_changed = pyqtSignal(str, object)
    fleet_state_changed = pyqtSignal(object)
    connection_changed = pyqtSignal(str, bool, str)
    log_message = pyqtSignal(str, str)

    def __init__(
        self, configs=None, client_factory=None, shared_clients=None, parent=None
    ):
        super().__init__(parent)
        self.configs = validate_fleet_config(
            DEFAULT_FLEET_CONFIG if configs is None else configs
        )
        shared_clients = dict(shared_clients or {})
        configured_ids = {config.vehicle_id for config in self.configs}
        unexpected_shared_ids = set(shared_clients) - configured_ids
        if unexpected_shared_ids:
            raise ValueError(
                "Có shared client không thuộc cấu hình Fleet: "
                + ", ".join(sorted(unexpected_shared_ids))
            )
        self._clients = {}
        self._owned_clients = []
        self._relays = {}
        self._shutdown = False
        self._states = {}
        self._connection_status = {}
        self._connection_messages = {}
        self._disconnect_requested = set()

        for config in self.configs:
            vehicle_id = config.vehicle_id
            self._states[vehicle_id] = self._new_snapshot(config)
            self._connection_status[vehicle_id] = "DISCONNECTED"
            self._connection_messages[vehicle_id] = "Chưa kết nối UAV."
            client = shared_clients.get(vehicle_id)
            if client is None:
                client = (
                    client_factory(self) if client_factory is not None
                    else DroneClient(
                        self, vehicle_label=config.label,
                        expected_system_id=config.expected_system_id,
                    )
                )
                self._owned_clients.append(client)
            relay = _ClientRelay(vehicle_id, self)
            client.telemetry_updated.connect(relay.receive_telemetry)
            client.connection_changed.connect(relay.receive_connection)
            client.log_message.connect(relay.receive_log)
            relay.telemetry.connect(self._on_telemetry)
            relay.connection.connect(self._on_connection)
            relay.log.connect(self.log_message)
            self._clients[vehicle_id] = client
            self._relays[vehicle_id] = relay

        # Starting the workers creates their existing asyncio loops only. No
        # MAVSDK connections are opened until the user presses Connect.
        for client in self._owned_clients:
            client.start()

    @staticmethod
    def _new_snapshot(config):
        return {
            "vehicle_id": config.vehicle_id,
            "label": config.label,
            "connection_uri": config.connection_uri,
            "expected_system_id": config.expected_system_id,
            "marker_color": config.marker_color,
            "connected": False,
            "system_id": None,
            "telemetry_stale": True,
            "telemetry_age_s": None,
            "identity_status": "WAITING",
            "connection_status": "DISCONNECTED",
            "connection_message": "Chưa kết nối UAV.",
        }

    def vehicle_ids(self):
        return tuple(config.vehicle_id for config in self.configs)

    def config_for(self, vehicle_id):
        for config in self.configs:
            if config.vehicle_id == vehicle_id:
                return config
        raise KeyError(f"Không có UAV với ID '{vehicle_id}'.")

    def snapshot_for(self, vehicle_id):
        if vehicle_id not in self._states:
            raise KeyError(f"Không có UAV với ID '{vehicle_id}'.")
        return dict(self._states[vehicle_id])

    def client_for(self, vehicle_id):
        """Return the existing worker for a configured vehicle."""
        return self._clients[vehicle_id]

    def fleet_snapshot(self):
        return [self.snapshot_for(vehicle_id) for vehicle_id in self.vehicle_ids()]

    def connected_airborne_labels(self, exclude_vehicle_ids=()):
        excluded = set(exclude_vehicle_ids)
        return tuple(
            (
                state["label"]
                if state.get("connected") is True
                else f"{state['label']} (lần cuối ghi nhận đang bay)"
            )
            for state in self._states.values()
            if (
                state.get("in_air") is True
                and state.get("vehicle_id") not in excluded
            )
        )

    def connect_vehicle(self, vehicle_id):
        if self._shutdown:
            return False
        if vehicle_id not in self._clients:
            raise KeyError(f"Không có UAV với ID '{vehicle_id}'.")
        status = self._connection_status[vehicle_id]
        if status in {
            "CONNECTING", "CONNECTED", "DISCONNECTING", "IDENTITY_MISMATCH"
        }:
            return False

        config = self.config_for(vehicle_id)
        self._disconnect_requested.discard(vehicle_id)
        self._set_connection_status(
            vehicle_id, "CONNECTING", f"Đang kết nối tới {config.connection_uri}…"
        )
        try:
            self._clients[vehicle_id].connect_drone(config.connection_uri)
        except Exception as error:
            self._set_connection_status(
                vehicle_id, "ERROR", f"Không gửi được yêu cầu kết nối: {error}"
            )
            return False
        return True

    def disconnect_vehicle(self, vehicle_id):
        if self._shutdown:
            return False
        if vehicle_id not in self._clients:
            raise KeyError(f"Không có UAV với ID '{vehicle_id}'.")
        status = self._connection_status[vehicle_id]
        if status == "DISCONNECTED":
            return False
        if status == "ERROR" and self._states[vehicle_id].get("connected") is not True:
            return False

        self._disconnect_requested.add(vehicle_id)
        self._set_connection_status(
            vehicle_id, "DISCONNECTING", "Đang ngắt kết nối theo yêu cầu."
        )
        try:
            self._clients[vehicle_id].disconnect_drone()
        except Exception as error:
            self._set_connection_status(
                vehicle_id, "ERROR", f"Không gửi được yêu cầu ngắt kết nối: {error}"
            )
            return False
        return True

    def _set_connection_status(self, vehicle_id, status, message):
        self._connection_status[vehicle_id] = status
        self._connection_messages[vehicle_id] = str(message)
        snapshot = dict(self._states[vehicle_id])
        snapshot["connection_status"] = status
        snapshot["connection_message"] = str(message)
        self._states[vehicle_id] = snapshot
        self._emit_vehicle_state(vehicle_id)
        self.connection_changed.emit(
            vehicle_id, snapshot.get("connected") is True, str(message)
        )

    @pyqtSlot(str, bool, str)
    def _on_connection(self, vehicle_id, connected, message):
        if vehicle_id not in self._states:
            return
        message = str(message)
        if message.startswith("Đang kết nối"):
            status = "CONNECTING"
        elif connected:
            status = "CONNECTED"
            self._disconnect_requested.discard(vehicle_id)
        elif vehicle_id in self._disconnect_requested:
            status = "DISCONNECTED"
            self._disconnect_requested.discard(vehicle_id)
        elif self._connection_status[vehicle_id] in {"CONNECTED", "IDENTITY_MISMATCH"}:
            status = "ERROR"
        else:
            status = "ERROR" if "kết nối" in message.lower() else "DISCONNECTED"

        self._connection_status[vehicle_id] = status
        self._connection_messages[vehicle_id] = message
        self._states[vehicle_id]["connected"] = bool(connected)
        self._states[vehicle_id]["connection_status"] = status
        self._states[vehicle_id]["connection_message"] = message
        self._emit_vehicle_state(vehicle_id)
        self.connection_changed.emit(vehicle_id, bool(connected), message)

    @pyqtSlot(str, object)
    def _on_telemetry(self, vehicle_id, telemetry):
        if vehicle_id not in self._states:
            return
        config = self.config_for(vehicle_id)
        snapshot = dict(self._states[vehicle_id])
        snapshot.update(telemetry)
        snapshot.update({
            "vehicle_id": config.vehicle_id,
            "label": config.label,
            "connection_uri": config.connection_uri,
            "expected_system_id": config.expected_system_id,
            "marker_color": config.marker_color,
        })

        actual_system_id = snapshot.get("system_id")
        if actual_system_id is None:
            identity_status = "WAITING"
        elif actual_system_id == config.expected_system_id:
            identity_status = "OK"
        else:
            identity_status = "MISMATCH"

        snapshot["identity_status"] = identity_status
        reported_connected = snapshot.get("connected") is True
        current_status = self._connection_status[vehicle_id]
        if reported_connected and current_status in {"DISCONNECTED", "ERROR"}:
            current_status = "CONNECTED"
            self._connection_status[vehicle_id] = current_status
            self._connection_messages[vehicle_id] = (
                "Đã kết nối autopilot; đang nhận telemetry."
            )
        elif (
            not reported_connected
            and current_status in {"CONNECTED", "IDENTITY_MISMATCH"}
        ):
            current_status = "DISCONNECTED"
            self._connection_status[vehicle_id] = current_status
            self._connection_messages[vehicle_id] = "Telemetry đã ngắt kết nối."
        if identity_status == "MISMATCH":
            status = "IDENTITY_MISMATCH"
            message = (
                f"System ID sai: cấu hình {config.expected_system_id}, "
                f"autopilot trả về {actual_system_id}."
            )
            self._connection_status[vehicle_id] = status
            self._connection_messages[vehicle_id] = message
            snapshot["connection_status"] = status
            snapshot["connection_message"] = message
        else:
            snapshot["connection_status"] = self._connection_status[vehicle_id]
            snapshot["connection_message"] = self._connection_messages[vehicle_id]

        self._states[vehicle_id] = snapshot
        self._emit_vehicle_state(vehicle_id)

    def _emit_vehicle_state(self, vehicle_id):
        snapshot = dict(self._states[vehicle_id])
        self.vehicle_state_changed.emit(vehicle_id, snapshot)
        self.fleet_state_changed.emit(self.fleet_snapshot())

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        errors = []
        for client in self._owned_clients:
            try:
                client.stop_worker()
            except Exception as error:
                errors.append(str(error))
        if errors:
            self.log_message.emit(
                "fleet", "Lỗi khi dừng một hoặc nhiều worker: " + "; ".join(errors)
            )

