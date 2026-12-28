"""Map-page mission bridge for validated Polygonal Spiral route tracking."""

import json
import math

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot

from drone.offboard_service import MAX_HORIZONTAL_SPEED_M_S
from trajectory_planning.coverage.polygonal_spiral_store import (
    TRAJECTORIES_FILE,
    load_area_trajectory,
)
from trajectory_planning.trajectory_adapter import adapt_polygonal_spiral


class MapMissionBridge(QObject):
    """Expose selected-area route and the existing UavPage worker to the map."""

    telemetry_changed = pyqtSignal(str)
    connection_changed = pyqtSignal(bool, str)
    tracking_state_changed = pyqtSignal(str)
    action_finished = pyqtSignal(str, bool, str)
    takeoff_altitude_changed = pyqtSignal(float)
    waypoint_workflow_changed = pyqtSignal(str)
    waypoint_progress_changed = pyqtSignal(int, int)
    waypoint_mission_state_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._uav_page = None
        self._drone_client = None
        self._telemetry = {"connected": False, "telemetry_stale": True}
        self._tracking_state = {
            "state": "IDLE",
            "message": "Chọn khu vực có tuyến Polygonal Spiral đã lưu.",
        }
        self._takeoff_altitude_m = 3.0

    def set_uav_page(self, uav_page):
        if self._uav_page is uav_page:
            return
        if self._uav_page is not None:
            self._uav_page.telemetry_updated.disconnect(self.update_vehicle_state)
            self._uav_page.connection_state_changed.disconnect(
                self._on_connection_changed
            )
            self._uav_page.takeoff_altitude.valueChanged.disconnect(
                self.update_takeoff_altitude
            )
            self._uav_page.sitl_control_checkbox.toggled.disconnect(
                self.update_control_authorization
            )
            self._uav_page.mission_workflow_changed.disconnect(
                self._on_waypoint_workflow_changed
            )
        if self._drone_client is not None:
            self._drone_client.line_tracking_state_changed.disconnect(
                self._on_tracking_state_changed
            )
            self._drone_client.operation_finished.disconnect(
                self._on_operation_finished
            )
            self._drone_client.mission_progress.disconnect(
                self.waypoint_progress_changed
            )
            self._drone_client.mission_state_changed.disconnect(
                self.waypoint_mission_state_changed
            )

        self._uav_page = uav_page
        self._drone_client = uav_page.drone_client if uav_page else None
        if uav_page is None:
            return

        uav_page.telemetry_updated.connect(self.update_vehicle_state)
        uav_page.connection_state_changed.connect(self._on_connection_changed)
        uav_page.takeoff_altitude.valueChanged.connect(
            self.update_takeoff_altitude
        )
        uav_page.sitl_control_checkbox.toggled.connect(
            self.update_control_authorization
        )
        uav_page.mission_workflow_changed.connect(
            self._on_waypoint_workflow_changed
        )
        self._drone_client.line_tracking_state_changed.connect(
            self._on_tracking_state_changed
        )
        self._drone_client.operation_finished.connect(
            self._on_operation_finished
        )
        self._drone_client.mission_progress.connect(
            self.waypoint_progress_changed
        )
        self._drone_client.mission_state_changed.connect(
            self.waypoint_mission_state_changed
        )
        self.update_vehicle_state(uav_page._telemetry_snapshot)
        self.update_control_authorization(uav_page._sitl_control_confirmed)
        self.update_takeoff_altitude(uav_page.tracking_takeoff_altitude_m())
        self._on_waypoint_workflow_changed(
            json.dumps(uav_page.mission_workflow_snapshot(), ensure_ascii=False)
        )

    def update_vehicle_state(self, snapshot):
        self._telemetry = dict(snapshot or {})
        self._telemetry["sitl_control_authorized"] = bool(
            self._uav_page and self._uav_page._sitl_control_confirmed
        )
        self.telemetry_changed.emit(json.dumps(self._telemetry, allow_nan=False))

    def update_control_authorization(self, authorized):
        self._telemetry["sitl_control_authorized"] = bool(authorized)
        self.telemetry_changed.emit(json.dumps(self._telemetry, allow_nan=False))

    def update_takeoff_altitude(self, altitude_m):
        self._takeoff_altitude_m = float(altitude_m)
        self.takeoff_altitude_changed.emit(self._takeoff_altitude_m)

    @pyqtSlot(result=str)
    def get_vehicle_state(self):
        return json.dumps(self._telemetry, allow_nan=False)

    @pyqtSlot(result=str)
    def get_tracking_state(self):
        return json.dumps(self._tracking_state, allow_nan=False)

    @pyqtSlot(result=str)
    def get_waypoint_workflow_state(self):
        if self._uav_page is None:
            return json.dumps({"status": "Trang UAV chưa sẵn sàng."})
        return json.dumps(
            self._uav_page.mission_workflow_snapshot(), ensure_ascii=False
        )

    @pyqtSlot(str, result=str)
    def clear_waypoint_mission_for_area(self, area_id):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        return self._uav_page.clear_loaded_mission_for_area(str(area_id))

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
    def load_route_for_area(self, area_id):
        try:
            trajectory, adapted = self._load_adapted_route(area_id)
            segments = []
            for raw, adapted_segment in zip(
                    trajectory["segments"], adapted.segments):
                segments.append({
                    "area_id": adapted.area_id,
                    "kind": adapted_segment.kind,
                    "index": adapted_segment.index,
                    "length_m": adapted_segment.length_m,
                    "equation": _equation_label(adapted_segment.equation),
                    "start": {
                        "lat": raw["start"]["lat"],
                        "lon": raw["start"]["lon"],
                    },
                    "end": {
                        "lat": raw["end"]["lat"],
                        "lon": raw["end"]["lon"],
                    },
                    "geometry": (
                        raw["geometry"]
                        if adapted_segment.kind == "circular_arc" else None
                    ),
                })
            return json.dumps({
                "is_valid": True,
                "area_id": adapted.area_id,
                "area_name": adapted.area_name,
                "local_frame_origin": trajectory["local_frame_origin"],
                "segment_count": len(segments),
                "path_length_m": sum(item["length_m"] for item in segments),
                "has_center_terminal": (
                    bool(adapted.segments)
                    and adapted.segments[-1].kind == "terminal_transition"
                ),
                "segments": segments,
            }, allow_nan=False)
        except (OSError, TypeError, ValueError, KeyError) as error:
            return json.dumps({"is_valid": False, "error": str(error)})

    @pyqtSlot(str, float, float, float, result=str)
    def request_start_route(self, area_id, reference_speed_m_s,
                            cross_track_gain_per_m, target_altitude_agl_m):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        try:
            speed = float(reference_speed_m_s)
            gain = float(cross_track_gain_per_m)
            target_altitude = float(target_altitude_agl_m)
            if (not math.isfinite(speed)
                    or not 0.0 < speed <= MAX_HORIZONTAL_SPEED_M_S):
                raise ValueError("V_ref phải lớn hơn 0 và không quá 5.0 m/s.")
            if not math.isfinite(gain) or gain < 0.0:
                raise ValueError("k_e phải là số hữu hạn không âm.")
            if (not math.isfinite(target_altitude)
                    or not 1.0 <= target_altitude <= 100.0):
                raise ValueError(
                    "Độ cao bám quỹ đạo phải nằm trong khoảng 1–100 m AGL."
                )
            trajectory, adapted = self._load_adapted_route(area_id)
            if (not adapted.segments
                    or adapted.segments[-1].kind != "terminal_transition"):
                raise ValueError(
                    "Tuyến đã lưu chưa có đoạn cuối vào trọng tâm polygon offset. "
                    "Hãy tạo lại Polygonal Spiral ở tab Khu vực rồi thử lại."
                )
            route_segments = []
            for raw, item in zip(trajectory["segments"], adapted.segments):
                route_item = {
                    "area_id": adapted.area_id,
                    "kind": item.kind,
                    "start": {
                        "lat": raw["start"]["lat"],
                        "lon": raw["start"]["lon"],
                    },
                    "end": {
                        "lat": raw["end"]["lat"],
                        "lon": raw["end"]["lon"],
                    },
                }
                if item.kind == "circular_arc":
                    geometry = raw["geometry"]
                    route_item["arc"] = {
                        "center": {
                            "lat": geometry["center"]["lat"],
                            "lon": geometry["center"]["lon"],
                        },
                        "radius_m": geometry["radius_m"],
                        "theta_start_rad": geometry["theta_start_rad"],
                        "theta_sweep_rad": geometry["theta_sweep_rad"],
                    }
                route_segments.append(route_item)
        except (OSError, TypeError, ValueError, KeyError) as error:
            return f"Không thể bắt đầu bám tuyến: {error}"

        self._drone_client.start_route_tracking(
            json.dumps(route_segments, allow_nan=False),
            speed,
            gain,
            target_altitude,
        )
        return (
            f"Đã gửi yêu cầu bám {len(route_segments)} đoạn của "
            f"{adapted.area_name} vào MAVSDK worker hiện tại."
        )

    @pyqtSlot(result=str)
    def request_pause_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.pause_line_tracking()
        return "Đã gửi yêu cầu Pause/Hold."

    @pyqtSlot(result=str)
    def request_resume_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.resume_line_tracking()
        return "Đã gửi yêu cầu Resume."

    @pyqtSlot(result=str)
    def request_stop_tracking(self):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        self._drone_client.stop_line_tracking()
        return "Đã gửi yêu cầu Stop/Hold."

    @pyqtSlot(str, result=str)
    def request_manual_action(self, action):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        button_names = {
            "arm": "arm_button",
            "disarm": "disarm_button",
            "takeoff": "takeoff_button",
            "hold": "hold_button",
            "rtl": "rtl_button",
            "land": "land_button",
        }
        button_name = button_names.get(action)
        button = getattr(self._uav_page, button_name, None)
        if button is None or not button.isEnabled():
            return "Lệnh đang bị khóa; kiểm tra kết nối, telemetry Fresh và xác nhận SITL."
        button.click()
        return "Mở yêu cầu điều khiển qua giao diện UAV và các xác nhận hiện có."

    @pyqtSlot(str, str, result=str)
    def request_waypoint_mission_step(self, step, area_id):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        area_id = str(area_id).strip()
        if not area_id:
            return "Hãy chọn khu vực cần chạy Mission Waypoints."
        if str(step) == "load":
            loaded = self._uav_page.load_mission_for_area(area_id)
            if not loaded:
                return self._uav_page.mission_status_label.text()
            return "Đã Load Mission Waypoints của khu vực đang chọn."
        if not self._uav_page.loaded_mission_matches_area(area_id):
            return (
                "Mission hiện tại không thuộc khu vực đang chọn. Hãy Generate "
                "Waypoints cho khu vực này rồi Load lại trước khi tiếp tục."
            )
        if str(step) == "start":
            return self._uav_page.start_loaded_mission_for_area(area_id)
        button_names = {
            "build": "build_actions_button",
            "plan": "create_plan_button",
            "validate": "validate_mission_button",
            "upload": "upload_mission_button",
        }
        button_name = button_names.get(str(step))
        button = getattr(self._uav_page, button_name, None)
        if button is None:
            return "Bước Mission Waypoints không được hỗ trợ."
        if not button.isEnabled():
            return "Bước đang bị khóa; hoàn thành bước trước và kiểm tra telemetry/SITL."
        button.click()
        return f"Đã gửi thao tác Mission Waypoints: {step}."

    @pyqtSlot(str, str, float, result=str)
    def request_waypoint_mission_step_for_footprint(
            self, step, area_id, camera_footprint_side_m):
        """Load/start only the route generated for the currently selected footprint."""
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        area_id = str(area_id).strip()
        if not area_id:
            return "Hãy chọn khu vực cần chạy Mission Waypoints."
        try:
            footprint = float(camera_footprint_side_m)
        except (TypeError, ValueError):
            return "Cạnh footprint camera hiện tại không hợp lệ."
        if not math.isfinite(footprint) or footprint <= 0:
            return "Cạnh footprint camera hiện tại không hợp lệ."

        if str(step) == "load":
            loaded = self._uav_page.load_mission_for_area(area_id, footprint)
            if not loaded:
                return self._uav_page.mission_status_label.text()
            return "Đã Load Mission Waypoints khớp footprint hiện tại."
        if str(step) == "start":
            return self._uav_page.start_loaded_mission_for_area(
                area_id, footprint
            )
        return self.request_waypoint_mission_step(step, area_id)

    @pyqtSlot(str, result=str)
    def request_waypoint_mission_control(self, action):
        if self._drone_client is None:
            return "Trang UAV chưa khởi tạo MAVSDK DroneClient."
        controls = {
            "pause": ("pause_mission", "Đã gửi yêu cầu Pause Mission."),
            "resume": ("resume_mission", "Đã gửi yêu cầu Resume Mission."),
            "stop": ("stop_mission", "Đã gửi yêu cầu Stop · Hold."),
        }
        selected = controls.get(str(action).strip().lower())
        if selected is None:
            return "Lệnh điều khiển Waypoints Mission không được hỗ trợ."
        method_name, response = selected
        method = getattr(self._drone_client, method_name, None)
        if not callable(method):
            return "DroneClient chưa hỗ trợ điều khiển Waypoints Mission."
        method()
        return response

    @pyqtSlot(float, float, float, str, result=str)
    def apply_waypoint_mission_settings(
            self, altitude_m, speed_m_s, start_distance_m, end_action):
        if self._uav_page is None:
            return "Trang UAV chưa sẵn sàng."
        try:
            self._uav_page.apply_map_mission_settings(
                altitude_m, speed_m_s, start_distance_m, end_action
            )
        except (TypeError, ValueError) as error:
            return f"Không áp dụng được cấu hình Mission: {error}"
        return "Đã áp dụng cấu hình Mission Waypoints."

    def _load_adapted_route(self, area_id):
        if not isinstance(area_id, str) or not area_id.strip():
            raise ValueError("Chưa chọn khu vực.")
        trajectory = load_area_trajectory(area_id, path=TRAJECTORIES_FILE)
        if trajectory is None:
            raise ValueError(
                "Khu vực chưa có tuyến Polygonal Spiral đã lưu; hãy tạo tuyến ở tab Khu vực."
            )
        adapted = adapt_polygonal_spiral(
            trajectory, expected_area_id=area_id
        )
        if len(adapted.segments) < 2:
            raise ValueError("Tuyến đã lưu phải có ít nhất hai đoạn thẳng.")
        return trajectory, adapted

    def _on_tracking_state_changed(self, state_json):
        try:
            self._tracking_state = json.loads(state_json)
        except (TypeError, ValueError, json.JSONDecodeError):
            self._tracking_state = {
                "state": "ERROR",
                "message": "Không đọc được trạng thái bám tuyến.",
            }
        self.tracking_state_changed.emit(json.dumps(
            self._tracking_state, allow_nan=False
        ))

    def _on_connection_changed(self, connected, message):
        self.connection_changed.emit(bool(connected), str(message))

    def _on_operation_finished(self, name, succeeded, message):
        if str(name).startswith((
                "Arm", "Disarm", "Takeoff", "Hold", "RTL", "Land",
                "Offboard", "Line tracking", "Pause Mission",
                "Resume Mission", "Stop Mission")):
            self.action_finished.emit(
                str(name), bool(succeeded), str(message)
            )

    def _on_waypoint_workflow_changed(self, state_json):
        self.waypoint_workflow_changed.emit(str(state_json))


def _equation_label(equation):
    if equation.form == "circular_arc":
        return (
            f"Cung tròn R={equation.radius_m:.2f} m, "
            f"Δθ={math.degrees(equation.theta_sweep_rad):.1f}°"
        )
    if equation.form == "vertical":
        return f"x = {equation.east_constant_m:.3f}"
    return f"y = {equation.slope:.3f}x + {equation.intercept_m:.3f}"
