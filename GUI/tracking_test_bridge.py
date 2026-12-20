"""QWebChannel bridge for setup and SITL-only line tracking.

Offline NCTEF remains available. Live tracking uses the existing UavPage
DroneClient worker and its SITL/telemetry safety gates.
"""

import json
import math

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot

from drone.offboard_service import MAX_HORIZONTAL_SPEED_M_S
from trajectory_planning.coordinate_transform import (
    GeodeticPoint,
    LocalNED,
    geodetic_to_local_ned,
    local_ned_to_geodetic,
)
from trajectory_tracking.geometry.line_geometry import (
    build_line_geometry,
    build_cartesian_line_equation,
)
from trajectory_tracking.models.tracking_data import NEDPoint
from trajectory_tracking.services.tracking_service import TrackingService


class TrackingTestBridge(QObject):
    """Convert offline map inputs and invoke the standalone tracking service."""

    vehicle_state_changed = pyqtSignal(str)
    connection_state_changed = pyqtSignal(bool, str)
    offboard_state_changed = pyqtSignal(str, str)
    offboard_action_finished = pyqtSignal(str, bool, str)
    line_tracking_state_changed = pyqtSignal(str)
    takeoff_altitude_changed = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._map_origin = None
        self._cartesian_origin_ned = None
        self._tracking_service = TrackingService()
        self._drone_client = None
        self._uav_page = None
        self._takeoff_altitude_m = 3.0
        self._line_tracking_state = {
            "state": "IDLE",
            "message": "Thiết lập đoạn AB trước khi bắt đầu bám.",
        }
        self._vehicle_state = {
            "connected": False,
            "telemetry_stale": True,
            "source_type": "UNKNOWN",
        }
        self._offboard_state = (
            "IDLE", "Offboard đã dừng; chưa gửi lệnh nào."
        )

    def set_drone_client(self, drone_client):
        """Attach the already-running MAVSDK worker owned by UavPage."""
        if self._drone_client is drone_client:
            return
        if self._drone_client is not None:
            self._drone_client.offboard_state_changed.disconnect(
                self._on_offboard_state_changed
            )
            self._drone_client.line_tracking_state_changed.disconnect(
                self._on_line_tracking_state_changed
            )
            self._drone_client.operation_finished.disconnect(
                self._on_operation_finished
            )
        self._drone_client = drone_client
        if drone_client is not None:
            drone_client.offboard_state_changed.connect(
                self._on_offboard_state_changed
            )
            drone_client.line_tracking_state_changed.connect(
                self._on_line_tracking_state_changed
            )
            drone_client.operation_finished.connect(
                self._on_operation_finished
            )

    def set_uav_page(self, uav_page):
        if self._uav_page is not None:
            self._uav_page.connection_state_changed.disconnect(
                self._on_connection_state_changed
            )
        self._uav_page = uav_page
        if uav_page is not None:
            uav_page.connection_state_changed.connect(
                self._on_connection_state_changed
            )
        self.set_drone_client(uav_page.drone_client if uav_page else None)

    def update_takeoff_altitude(self, altitude_m):
        self._takeoff_altitude_m = float(altitude_m)
        self.takeoff_altitude_changed.emit(self._takeoff_altitude_m)

    def update_vehicle_state(self, snapshot):
        self._vehicle_state = dict(snapshot or {})
        self.vehicle_state_changed.emit(json.dumps(
            self._vehicle_state, allow_nan=False
        ))

    @pyqtSlot(result=str)
    def get_vehicle_state(self):
        return json.dumps(self._vehicle_state, allow_nan=False)

    @pyqtSlot(result=str)
    def get_offboard_state(self):
        state, message = self._offboard_state
        return json.dumps({"state": state, "message": message})

    @pyqtSlot(result=str)
    def get_line_tracking_state(self):
        return json.dumps(self._line_tracking_state, allow_nan=False)

    @pyqtSlot(result=float)
    def get_takeoff_altitude(self):
        return self._takeoff_altitude_m

    @pyqtSlot(str, result=str)
    def request_connect(self, connection_uri):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        return self._uav_page.connect_from_tracking(connection_uri)

    @pyqtSlot(result=str)
    def request_disconnect(self):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        return self._uav_page.disconnect_from_tracking()

    @pyqtSlot(bool, result=str)
    def confirm_sitl_control(self, confirmed):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        return self._uav_page.confirm_sitl_control_from_tracking(confirmed)

    @pyqtSlot(str, result=str)
    def request_start_line_tracking(self, tracking_request_json):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        try:
            request = json.loads(tracking_request_json)
            point_a = GeodeticPoint(
                request["a"]["latitude_deg"],
                request["a"]["longitude_deg"],
                0.0,
            )
            point_b = GeodeticPoint(
                request["b"]["latitude_deg"],
                request["b"]["longitude_deg"],
                0.0,
            )
            reference_speed = float(request["reference_speed_m_s"])
            cross_track_gain = float(request["cross_track_gain_per_m"])
            if (not math.isfinite(reference_speed)
                    or not 0.0 < reference_speed <= MAX_HORIZONTAL_SPEED_M_S):
                raise ValueError("Tốc độ bám phải lớn hơn 0 và không quá 5.0 m/s.")
            if not math.isfinite(cross_track_gain) or cross_track_gain < 0.0:
                raise ValueError("k_e phải là số hữu hạn không âm.")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            return f"Thiết lập bám đường không hợp lệ: {error}"

        self._drone_client.start_line_tracking(
            point_a.latitude_deg,
            point_a.longitude_deg,
            point_b.latitude_deg,
            point_b.longitude_deg,
            reference_speed,
            cross_track_gain,
            self._takeoff_altitude_m,
        )
        return "Đã gửi yêu cầu bám đường vào MAVSDK worker hiện tại."

    @pyqtSlot(result=str)
    def request_pause_line_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.pause_line_tracking()
        return "Đã gửi yêu cầu Pause/Hold bám đường."

    @pyqtSlot(result=str)
    def request_resume_line_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.resume_line_tracking()
        return "Đã gửi yêu cầu tiếp tục bám đường."

    @pyqtSlot(result=str)
    def request_stop_line_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.stop_line_tracking()
        return "Đã gửi yêu cầu Stop/Hold bám đường."

    @pyqtSlot(float, float, result=str)
    def request_offboard_start(self, north_m_s, east_m_s):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        if not self._vehicle_state.get("connected"):
            return "Chưa kết nối UAV; hãy kết nối PX4 SITL ở trang UAV."
        self._drone_client.start_offboard_velocity(north_m_s, east_m_s)
        return "Đã gửi yêu cầu Start Offboard vào MAVSDK worker."

    @pyqtSlot(result=str)
    def request_offboard_stop(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.stop_offboard_velocity()
        return "Đã gửi yêu cầu Stop Offboard vào MAVSDK worker."

    def _on_offboard_state_changed(self, state, message):
        self._offboard_state = (str(state), str(message))
        self.offboard_state_changed.emit(*self._offboard_state)

    def _on_line_tracking_state_changed(self, state_json):
        try:
            self._line_tracking_state = json.loads(state_json)
        except (TypeError, ValueError, json.JSONDecodeError):
            self._line_tracking_state = {
                "state": "ERROR",
                "message": "Không đọc được trạng thái bám đường.",
            }
        self.line_tracking_state_changed.emit(json.dumps(
            self._line_tracking_state, allow_nan=False
        ))

    def _on_connection_state_changed(self, connected, message):
        self.connection_state_changed.emit(bool(connected), str(message))

    def _on_operation_finished(self, name, succeeded, message):
        if str(name).startswith(("Offboard", "Line tracking")):
            self.offboard_action_finished.emit(
                str(name), bool(succeeded), str(message)
            )

    @pyqtSlot(float, float)
    def set_map_origin(self, latitude_deg, longitude_deg):
        """Set the web map's fixed GPS origin for horizontal test coordinates."""
        self._map_origin = GeodeticPoint(
            latitude_deg, longitude_deg, altitude_amsl_m=0.0
        )

    @pyqtSlot(float, float, result=str)
    def set_cartesian_origin_gps(self, latitude_deg, longitude_deg):
        """Select a clicked GPS point as the Cartesian frame origin O."""
        try:
            point = GeodeticPoint(
                latitude_deg, longitude_deg, altitude_amsl_m=0.0
            )
            local = geodetic_to_local_ned(point, self._require_map_origin())
            self._cartesian_origin_ned = NEDPoint(
                north_m=local.north_m,
                east_m=local.east_m,
            )
            return json.dumps({
                "north_m": local.north_m,
                "east_m": local.east_m,
            }, allow_nan=False)
        except (TypeError, ValueError) as error:
            return json.dumps({"error": str(error)})

    @pyqtSlot()
    def clear_cartesian_origin(self):
        """Clear the user-selected Cartesian origin."""
        self._cartesian_origin_ned = None

    @pyqtSlot(float, float, result=str)
    def ned_to_cartesian(self, north_m, east_m):
        """Convert fixed-map-origin NED coordinates into the selected EN frame."""
        try:
            point = NEDPoint(north_m=north_m, east_m=east_m)
            origin = self._require_cartesian_origin()
            return json.dumps({
                "x_m": point.east_m - origin.east_m,
                "y_m": point.north_m - origin.north_m,
            }, allow_nan=False)
        except (TypeError, ValueError) as error:
            return json.dumps({"error": str(error)})

    @pyqtSlot(float, float, result=str)
    def project_gps_to_ned(self, latitude_deg, longitude_deg):
        """Project a clicked map coordinate to local horizontal NED metres."""
        try:
            point = GeodeticPoint(
                latitude_deg, longitude_deg, altitude_amsl_m=0.0
            )
            local = geodetic_to_local_ned(point, self._require_map_origin())
            return json.dumps({
                "north_m": local.north_m,
                "east_m": local.east_m,
            })
        except (TypeError, ValueError) as error:
            return json.dumps({"error": str(error)})

    @pyqtSlot(str, result=str)
    def describe_line(self, line_input_json):
        """Return AB geometry and its equation in the selected Cartesian frame."""
        try:
            value = json.loads(line_input_json)
            start = NEDPoint.from_mapping(value.get("segment_start"), "A")
            end = NEDPoint.from_mapping(value.get("segment_end"), "B")
            line = build_line_geometry(start, end)
            cartesian_equation = None
            if self._cartesian_origin_ned is not None:
                cartesian_equation = build_cartesian_line_equation(
                    start, end, self._cartesian_origin_ned
                )
            points = [
                self._local_point_to_map(
                    NEDPoint(
                        line.start.north_m + fraction * line.delta_north_m,
                        line.start.east_m + fraction * line.delta_east_m,
                    )
                )
                for fraction in _linspace(0.0, 1.0, 21)
            ]
            return json.dumps({
                "is_valid": True,
                "length_m": line.length_m,
                "path_heading_rad": line.heading_rad,
                "path_tangent": _point_dict(line.tangent),
                "path_normal": _point_dict(line.normal),
                "line_equation": line.equation.to_dict(),
                "cartesian_equation_origin": (
                    "selected_map_point" if cartesian_equation is not None else None
                ),
                "cartesian_equation": cartesian_equation,
                "line_map_points": points,
            }, allow_nan=False)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            return json.dumps({"is_valid": False, "error_message": str(error)})

    @pyqtSlot(str, float, result=str)
    def run_algorithm(self, input_json, velocity_display_scale):
        """Run NCTEF and return its result plus map-only visualization data."""
        try:
            input_data = json.loads(input_json)
            result = self._tracking_service.execute(input_data)
            response = {"result": result.to_dict(), "map_geometry": None}
            if result.is_valid:
                if (not math.isfinite(velocity_display_scale)
                        or velocity_display_scale <= 0.0):
                    raise ValueError("Vector display scale must be positive.")
                response["map_geometry"] = self._make_map_geometry(
                    input_data, result.to_dict(), velocity_display_scale
                )
            return json.dumps(response, allow_nan=False)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            return json.dumps({
                "result": {
                    "is_valid": False,
                    "error_message": str(error),
                },
                "map_geometry": None,
            })

    @pyqtSlot(result=str)
    def load_example(self):
        """Return the documented example input and its offline map positions."""
        try:
            points = {
                "uav_position": NEDPoint(0.0, 0.0),
                "segment_start": NEDPoint(-2.0, 2.0),
                "segment_end": NEDPoint(2.0, 4.0),
            }
            mapped = {
                name: self._local_point_to_map(point)
                for name, point in points.items()
            }
            return json.dumps({
                "input": {
                    **{name: _point_dict(point) for name, point in points.items()},
                    "reference_speed_m_s": 0.5,
                    "cross_track_gain_per_m": 0.3,
                },
                "map_points": mapped,
            }, allow_nan=False)
        except (TypeError, ValueError) as error:
            return json.dumps({"error": str(error)})

    def _make_map_geometry(self, input_data, output, velocity_display_scale):
        start = NEDPoint.from_mapping(input_data["segment_start"], "A")
        end = NEDPoint.from_mapping(input_data["segment_end"], "B")
        uav = NEDPoint.from_mapping(input_data["uav_position"], "UAV")
        tangent = NEDPoint.from_mapping(output["path_tangent"], "tangent")
        normal = NEDPoint.from_mapping(output["path_normal"], "normal")
        g = NEDPoint.from_mapping(output["projection_point_g"], "G")
        length = float(output["segment_length_m"])
        along = float(output["projection_parameter_s"]) * length
        margin = max(10.0, 0.25 * length)
        line_start_along = min(0.0, length, along) - margin
        line_end_along = max(0.0, length, along) + margin
        line_points = [
            self._local_point_to_map(NEDPoint(
                start.north_m + value * tangent.north_m,
                start.east_m + value * tangent.east_m,
            ))
            for value in _linspace(line_start_along, line_end_along, 41)
        ]

        geometry_scale_m = 10.0
        desired_velocity = NEDPoint(
            float(output["velocity_north_m_s"]),
            float(output["velocity_east_m_s"]),
        )

        vectors = [
            self._map_vector(
                "t", "Unit tangent", g, tangent, geometry_scale_m,
                "#1976d2", "solid",
            ),
            self._map_vector(
                "n", "Unit normal", g, normal, geometry_scale_m,
                "#2e7d32", "solid",
            ),
            self._map_vector(
                "V_d", "Desired velocity", uav, desired_velocity,
                velocity_display_scale, "#8e24aa", "solid",
            ),
        ]

        return {
            "points": {
                "uav": self._local_point_to_map(uav),
                "a": self._local_point_to_map(start),
                "b": self._local_point_to_map(end),
                "g": self._local_point_to_map(g),
            },
            "reference_line": line_points,
            "segment_ab": [
                self._local_point_to_map(start),
                self._local_point_to_map(end),
            ],
            "pg": [
                self._local_point_to_map(uav),
                self._local_point_to_map(g),
            ],
            "vectors": vectors,
            "geometry_display_length_m": geometry_scale_m,
            "velocity_display_scale_m_per_m_s": velocity_display_scale,
        }

    def _map_vector(self, label, description, start, vector, scale, color, style):
        end = NEDPoint(
            start.north_m + scale * vector.north_m,
            start.east_m + scale * vector.east_m,
        )
        bearing = math.degrees(math.atan2(vector.east_m, vector.north_m))
        return {
            "label": label,
            "description": description,
            "start": self._local_point_to_map(start),
            "end": self._local_point_to_map(end),
            "bearing_deg": bearing,
            "color": color,
            "style": style,
        }

    def _local_point_to_map(self, point):
        ned = LocalNED(point.north_m, point.east_m, 0.0)
        geo = local_ned_to_geodetic(ned, self._require_map_origin())
        return {"lat": geo.latitude_deg, "lon": geo.longitude_deg}

    def _require_map_origin(self):
        if self._map_origin is None:
            raise ValueError("Bản đồ chưa cung cấp gốc GPS để đổi Local NED.")
        return self._map_origin

    def _require_cartesian_origin(self):
        if self._cartesian_origin_ned is None:
            raise ValueError("Chưa chọn gốc tọa độ O trên bản đồ.")
        return self._cartesian_origin_ned


def _point_dict(point):
    return {"north_m": point.north_m, "east_m": point.east_m}


def _linspace(start, end, count):
    if count <= 1:
        return [start]
    step = (end - start) / (count - 1)
    return [start + index * step for index in range(count)]
