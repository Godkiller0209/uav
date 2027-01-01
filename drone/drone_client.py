"""Kết nối MAVSDK 4.x trong event loop riêng, không chặn vòng lặp Qt."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import json
import math
import time
from threading import Lock

from PyQt5.QtCore import QThread, pyqtSignal

from drone.flight_modes import TRACKING_GROUND_MODES, TRACKING_HOLD_MODES
from drone.offboard_service import (
    MAX_HORIZONTAL_SPEED_M_S,
    OFFBOARD_MODE_TIMEOUT_S,
    OffboardService,
    SDK_STOP_ATTEMPTS,
    SDK_STOP_TIMEOUT_S,
)
from drone.vehicle_state import PositionSource, VehicleState, tracking_px4_issue
from trajectory_planning.coordinate_transform import (
    GeodeticPoint,
    LocalNED,
    geodetic_to_local_ned,
    local_ned_to_geodetic,
)
from trajectory_tracking.geometry.line_geometry import build_line_geometry
from trajectory_tracking.models.tracking_data import (
    NEDPoint,
    TrackingInput,
    TrackingOutput,
)
from trajectory_tracking.services.tracking_service import TrackingService


DEFAULT_CONNECTION_URI = "udpin://0.0.0.0:14540"
SYSTEM_DISCOVERY_TIMEOUT_S = 15.0
TELEMETRY_STALE_TIMEOUT_S = 5.0
PX4_PREFLIGHT_TIMEOUT_S = 5.0
MAV_SYS_STATUS_PREARM_CHECK = 1 << 28
MAV_COMP_ID_AUTOPILOT1 = 1
REQUIRED_MAVSDK_VERSION = "4.0.6"
MAX_MANUAL_TAKEOFF_ALTITUDE_M = 100.0
GROUP_MISSION_FIRST_ITEM_TIMEOUT_S = 4.0
GROUP_MISSION_PREFLIGHT_WAIT_S = 4.0
GROUP_MISSION_TAKEOFF_TIMEOUT_S = 15.0
GROUP_TRACKING_CLIMB_TIMEOUT_S = 95.0
GROUP_TRACKING_START_TIMEOUT_S = 150.0
GROUP_TRACKING_STABLE_TIME_S = 0.6
GROUP_TRACKING_ALTITUDE_TOLERANCE_M = 0.6
GROUP_TRACKING_STABLE_SPEED_M_S = 0.4
MAX_MANUAL_OFFBOARD_SPEED_M_S = 1.0
LINE_TRACKING_RATE_HZ = 10.0
LINE_END_CAPTURE_RADIUS_M = 1.5
ROUTE_MAX_TURN_ANGLE_DEG = 150.0
FLIGHT_LOG_TOLERANCE_M = LINE_END_CAPTURE_RADIUS_M


class DroneClient(QThread):
    """Một client MAVSDK chạy trong QThread và sở hữu asyncio event loop."""

    ready = pyqtSignal()
    connection_changed = pyqtSignal(bool, str)
    telemetry_updated = pyqtSignal(dict)
    log_message = pyqtSignal(str)
    operation_finished = pyqtSignal(str, bool, str)
    mission_progress = pyqtSignal(int, int)
    group_mission_result = pyqtSignal(str, str, bool, str)
    group_mission_event = pyqtSignal(str, str, int, int, str)
    mission_state_changed = pyqtSignal(str)
    offboard_state_changed = pyqtSignal(str, str)
    line_tracking_state_changed = pyqtSignal(str)
    group_tracking_state_changed = pyqtSignal(str, object)
    group_tracking_result = pyqtSignal(str, str, bool, str)
    GUI_TELEMETRY_INTERVAL_S = 0.1

    def __init__(self, parent=None, *, vehicle_label="UAV 1", expected_system_id=None):
        super().__init__(parent)
        self.vehicle_label = vehicle_label
        self.expected_system_id = expected_system_id
        self._loop = None
        self._gui_telemetry_timer = None
        self._last_gui_telemetry_at = None
        self._stop_requested = False
        self._mavsdk = None
        self._drone = None
        self._action = None
        self._telemetry = None
        self._mission = None
        self._offboard_service = None
        self._velocity_ned_yaw_type = None
        self._position_ned_yaw_type = None
        self._tracking_service = TrackingService()
        self._line_tracking_task = None
        self._line_tracking_session = None
        self._line_tracking_status = "IDLE"
        self._connected = False
        self._connected_at_monotonic = None
        self._tasks = set()
        self._uploaded_signature = None
        self._group_uploaded_signature = None
        self._prepared_mission_plan = None
        self._prepared_signature = None
        self._group_mission_token = None
        self._group_mission_total = 0
        self._group_rth_pending = False
        self._group_tracking_token = None
        self._mission_running = False
        self._mission_paused = False
        self._last_mission_progress = None
        self._operation_busy = False
        self._latest = {"connected": False}
        self._last_navigation_at = None
        self._last_preflight_at = None
        self._last_navigation_timestamp_utc = None
        self._disconnect_reported = False
        self._control_state_lock = Lock()
        self._sitl_control_authorized = False
        self._position_source = PositionSource.UNKNOWN
        self._flight_logger = None
        self._active_flight_id = None
        self._flight_started_monotonic = None
        self._flight_status = None
        self._flight_last_sample_monotonic = None
        self._flight_last_progress = None
        self._flight_last_segment_index = None
        self._flight_algorithm = None
        self._waypoint_flight_origin = None
        self._waypoint_flight_path = []
        self._waypoint_flight_target_speeds = []
        self._waypoint_flight_progress_current = 0
        self._waypoint_flight_progress_total = 0

    def set_flight_logger(self, flight_logger):
        """Attach the queued flight logger before route tracking is started."""
        if self._active_flight_id is not None:
            raise RuntimeError("Không thể thay logger khi chuyến bay đang chạy.")
        self._flight_logger = flight_logger
        if flight_logger is not None:
            flight_logger.set_error_handler(
                lambda error: self.log_message.emit(
                    f"{self.vehicle_label}: FLIGHT LOG ERROR — {error}"
                )
            )

    def start(self, *args, **kwargs):
        self._stop_requested = False
        super().start(*args, **kwargs)

    def run(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self.ready.emit()

        # Cross-thread callbacks scheduled by run_coroutine_threadsafe() must
        # be serviced promptly even on Qt platforms where the selector's
        # socketpair wakeup is not delivered reliably from another thread.
        def check_stop_request():
            if self._stop_requested:
                loop.stop()
            else:
                loop.call_later(0.05, check_stop_request)

        loop.call_soon(check_stop_request)
        loop.run_forever()

        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(
                asyncio.gather(*pending, return_exceptions=True)
            )
        if self._gui_telemetry_timer is not None:
            self._gui_telemetry_timer.cancel()
            self._gui_telemetry_timer = None
        self._last_gui_telemetry_at = None
        loop.close()
        self._loop = None

    def connect_drone(self, connection_uri):
        self.set_sitl_control_authorized(False)
        self._submit(self._connect(connection_uri.strip()))

    def disconnect_drone(self):
        self._submit(self._disconnect())

    def arm(self):
        self._submit(self._arm())

    def disarm(self):
        self._submit(self._disarm())

    def takeoff(self, altitude_m):
        self._submit(self._takeoff(altitude_m))

    def set_sitl_control_authorized(self, authorized):
        """Set explicit operator confirmation that this connection is SITL."""
        authorized = bool(authorized)
        with self._control_state_lock:
            was_authorized = self._sitl_control_authorized
            self._sitl_control_authorized = authorized
            self._position_source = (
                PositionSource.PX4_SITL
                if authorized
                else PositionSource.UNKNOWN
            )
        if was_authorized and not authorized:
            loop = self._loop
            if loop is not None and self.isRunning():
                loop.call_soon_threadsafe(
                    self._schedule_offboard_safety_stop,
                    "Đã thu hồi xác nhận PX4 SITL.",
                )

    def _assert_sitl_control_authorized(self):
        with self._control_state_lock:
            authorized = self._sitl_control_authorized
        if not authorized:
            raise RuntimeError(
                "Lệnh bị khóa. Hãy xác nhận kết nối hiện tại là PX4 SITL + Gazebo, "
                "không phải UAV thật."
            )
        if (self.expected_system_id is not None
                and self._latest.get("system_id") != self.expected_system_id):
            raise RuntimeError(
                f"Lệnh bị khóa: System ID không khớp cấu hình {self.vehicle_label}."
            )

    async def _require_live_telemetry(self):
        self._assert_sitl_control_authorized()
        if not self._connected or self._telemetry is None or self._drone is None:
            raise RuntimeError("UAV chưa kết nối.")
        if not await self._maybe_await(self._drone.is_connected()):
            raise RuntimeError("Mất kết nối heartbeat với autopilot.")
        if (
            self._last_navigation_at is None
            or time.monotonic() - self._last_navigation_at
            > TELEMETRY_STALE_TIMEOUT_S
        ):
            raise RuntimeError(
                "Telemetry vị trí/vận tốc đã stale; lệnh điều khiển bị khóa."
            )

    def hold(self):
        self._submit(self._hold())

    def return_to_launch(self):
        self._submit(self._return_to_launch())

    def land(self):
        self._submit(self._land())

    def start_offboard_velocity(self, north_m_s, east_m_s):
        self._submit(self._start_offboard_velocity(north_m_s, east_m_s))

    def stop_offboard_velocity(self):
        self._submit(self._stop_offboard_velocity())

    def start_line_tracking(
        self,
        start_latitude_deg,
        start_longitude_deg,
        end_latitude_deg,
        end_longitude_deg,
        reference_speed_m_s,
        cross_track_gain_per_m,
        target_altitude_agl_m,
    ):
        self._submit(self._start_line_tracking(
            start_latitude_deg,
            start_longitude_deg,
            end_latitude_deg,
            end_longitude_deg,
            reference_speed_m_s,
            cross_track_gain_per_m,
            target_altitude_agl_m,
        ))

    def start_route_tracking(
        self,
        route_segments_json,
        reference_speed_m_s,
        cross_track_gain_per_m,
        target_altitude_agl_m,
    ):
        """Track a validated ordered list of GPS line segments."""
        self._submit(self._start_route_tracking(
            route_segments_json,
            reference_speed_m_s,
            cross_track_gain_per_m,
            target_altitude_agl_m,
        ))

    def pause_line_tracking(self):
        self._submit(self._pause_line_tracking())

    def resume_line_tracking(self):
        self._submit(self._resume_line_tracking())

    def stop_line_tracking(self):
        self._submit(self._stop_line_tracking())

    def request_group_tracking(self, token, action, route_json=None, settings=()):
        if self._loop is None or not self.isRunning():
            self.group_tracking_result.emit(token, action, False, "Worker MAVSDK chưa sẵn sàng.")
            return
        self._submit(self._group_tracking_command(token, action, route_json, settings))

    async def _group_tracking_command(self, token, action, route_json, settings):
        async def execute():
            owner = self._group_tracking_token
            if action == "prepare_recovery":
                await self._check_recovery_hold()
                await self._require_offboard_multicopter()
                if (owner is not None or self._line_tracking_session is not None
                        or self._line_tracking_task is not None or self._offboard_service is None
                        or self._offboard_service.active or self._offboard_service.faulted
                        or self._mission_running or self._mission_paused):
                    raise RuntimeError("UAV chưa giải phóng phiên điều khiển cũ.")
                self._build_tracking_route(json.loads(route_json), airborne_replan=True)
                return "Đã kiểm tra tuyến mới trong hệ NED của UAV."
            if action in {"start", "start_recovery"}:
                try:
                    if action == "start_recovery":
                        await self._check_recovery_hold()
                    return await self._start_route_tracking_impl(
                        route_json, *settings, group_token=token,
                        airborne_replan=action == "start_recovery",
                    )
                except (Exception, asyncio.CancelledError) as error:
                    if self._group_tracking_token == token:
                        self._publish_line_tracking_state("FAILED", str(error) or "Phiên khởi động bị hủy.")
                    raise
            if action == "close_unknown" and owner in (None, token):
                await self._require_live_telemetry()
                if (await self._telemetry.armed() or await self._telemetry.in_air()
                        or self._line_tracking_task is not None
                        or (owner is None and self._line_tracking_session is not None)
                        or (self._offboard_service and self._offboard_service.active)):
                    raise RuntimeError("Cần xác nhận UAV đã hạ cánh, Disarmed và Offboard đã dừng.")
                await self._end_line_tracking("Đóng lượt chưa rõ.", "STOPPED", True)
                return "Đã đóng lượt gián đoạn."
            if owner != token:
                raise RuntimeError("Lệnh không thuộc phiên bám trên UAV này.")
            if action == "recovery_hold":
                await self._check_recovery_hold_request({"OFFBOARD", "HOLD"})
                offboard_was_active = self._offboard_service.active or self._offboard_service.faulted
                await self._end_line_tracking(
                    "Giữ vị trí để tái phân công.", "STOPPING", True, release_group=False,
                )
                if not offboard_was_active and self._latest.get("flight_mode") == "OFFBOARD":
                    await self._action.hold()
                result = await self._confirm_recovery_hold()
                self._group_tracking_token = None
                return result
            if action == "pause":
                return await self._pause_line_tracking_impl()
            if action == "resume":
                return await self._resume_line_tracking_impl()
            if action == "rth":
                return await self._rtl_impl("Người dùng yêu cầu bỏ tuyến và quay về Home.")
            raise ValueError("Thao tác bám quỹ đạo không hợp lệ.")

        async def bounded():
            try:
                timeout = GROUP_TRACKING_START_TIMEOUT_S if action == "start" else 20.0
                return await asyncio.wait_for(execute(), timeout=timeout)
            except asyncio.TimeoutError as error:
                raise RuntimeError("Hết thời gian chờ PX4; kiểm tra trạng thái UAV.") from error

        success, message = await self._run_operation(
            f"Bám nhóm {action}", bounded, publish_result=False
        )
        self.group_tracking_result.emit(token, action, success, message)

    def upload_mission(self, mission_definition, signature):
        self._submit(self._upload_mission(mission_definition, signature))

    def create_mission_plan(self, mission_definition, signature):
        self._submit(
            self._create_mission_plan(mission_definition, signature)
        )

    def start_mission(self, mission_definition, signature):
        self._submit(self._start_mission(mission_definition, signature))

    def pause_mission(self):
        self._submit(self._pause_mission())

    def resume_mission(self):
        self._submit(self._resume_mission())

    def stop_mission(self):
        self._submit(self._stop_mission())

    def request_group_mission(self, token, action, definition=None, signature=None):
        loop = self._loop
        if loop is None or not self.isRunning():
            self.group_mission_result.emit(token, action, False, "Worker MAVSDK chưa sẵn sàng.")
            return
        asyncio.run_coroutine_threadsafe(
            self._group_mission_command(token, action, definition, signature), loop
        )

    async def _group_mission_command(self, token, action, definition, signature):
        async def request():
            if action in {"upload", "upload_recovery"}:
                if self._mission_running or self._mission_paused or self._group_mission_token:
                    raise RuntimeError("UAV còn Mission đang chạy hoặc tạm dừng.")
                from mission.mission_service import mission_signature

                if signature != mission_signature(definition):
                    raise RuntimeError("Chữ ký Mission nhóm không hợp lệ.")
                self._uploaded_signature = None
                self._group_uploaded_signature = None
                await self._prepare_mission_plan(definition, signature)
                if action == "upload_recovery":
                    result = await self._upload_mission_impl(
                        definition, signature, group=True, airborne_replan=True,
                    )
                else:
                    result = await self._upload_mission_impl(definition, signature, group=True)
                self._group_uploaded_signature = signature
                return result
            if action in {"start", "start_recovery"}:
                if self._group_mission_token is not None:
                    raise RuntimeError("UAV đã có lượt chạy nhóm.")
                if self._group_uploaded_signature != signature or self._uploaded_signature != signature:
                    raise RuntimeError("Mission nhóm cần được Upload lại.")
                self._group_mission_token = token
                self._group_mission_total = len(definition["waypoints"])
                if action == "start_recovery":
                    return await self._start_mission_impl(
                        definition, signature, group=True, airborne_replan=True,
                    )
                return await self._start_mission_impl(definition, signature, group=True)
            if (self._group_mission_token != token and not (
                action == "close_unknown" and self._group_mission_token is None
            )):
                raise RuntimeError("Lệnh không thuộc lượt chạy trên UAV này.")
            if action == "pause":
                return await self._pause_mission_impl()
            if action == "recovery_hold":
                await self._check_recovery_hold_request({"MISSION", "HOLD"})
                if self._mission_running:
                    await self._mission.pause_mission()
                    self._mission_running = False
                    self._mission_paused = True
                result = await self._confirm_recovery_hold()
                self._mission_paused = False
                self._group_mission_token = None
                return result
            if action == "resume":
                return await self._resume_mission_impl()
            if action == "rth":
                self._group_rth_pending = True
                try:
                    await self._rtl_impl(
                        "Người dùng yêu cầu bỏ nhiệm vụ và quay về Home.",
                        group_mission=True,
                    )
                    self._mission_running = False
                    self._mission_paused = False
                    self._group_mission_token = None
                finally:
                    self._group_rth_pending = False
                return "PX4 đã chấp nhận RTH. UAV bỏ tuyến và quay về Home."
            if action == "close_unknown":
                await self._require_live_telemetry()
                if await self._telemetry.armed() or await self._telemetry.in_air():
                    raise RuntimeError("PX4 chưa xác nhận UAV đã hạ cánh và Disarmed.")
                self._mission_running = False
                self._mission_paused = False
                self._group_mission_token = None
                self._uploaded_signature = None
                return "Telemetry xác nhận Landed và Disarmed. Đóng lượt gián đoạn."
            raise ValueError("Lệnh Mission nhóm không hợp lệ.")

        async def bounded_request():
            try:
                return await asyncio.wait_for(request(), timeout=35.0)
            except asyncio.TimeoutError as error:
                raise RuntimeError("Hết thời gian chờ PX4. Cần kiểm tra trạng thái UAV.") from error

        success, message = await self._run_operation(
            f"Mission nhóm {action}", bounded_request, publish_result=False
        )
        self.group_mission_result.emit(token, action, success, message)

    def stop_worker(self):
        if self.isRunning():
            loop = self._loop
            if loop is not None:
                future = asyncio.run_coroutine_threadsafe(
                    self._shutdown_offboard(), loop
                )
                try:
                    future.result(
                        timeout=SDK_STOP_TIMEOUT_S * SDK_STOP_ATTEMPTS + 1.0
                    )
                except Exception as error:
                    self.log_message.emit(
                        f"{self.vehicle_label}: Không xác nhận được dừng Offboard khi đóng ứng dụng: {error}"
                    )
        self._stop_requested = True
        if self.isRunning():
            self.wait(int((SDK_STOP_TIMEOUT_S * SDK_STOP_ATTEMPTS + 2.0) * 1000))

    def _submit(self, coroutine):
        if self._loop is None or not self.isRunning():
            coroutine.close()
            self.operation_finished.emit(
                "Worker", False, "Dịch vụ MAVSDK chưa khởi động."
            )
            return
        asyncio.run_coroutine_threadsafe(coroutine, self._loop)

    async def _connect(self, connection_uri):
        if self._connected:
            self.connection_changed.emit(
                True, "UAV đã kết nối; hãy ngắt kết nối trước khi đổi URI."
            )
            return
        if not connection_uri:
            self.connection_changed.emit(False, "Connection URI không được để trống.")
            return

        self.connection_changed.emit(False, f"Đang kết nối tới {connection_uri}…")
        try:
            installed_version = version("mavsdk")
        except PackageNotFoundError:
            self.connection_changed.emit(
                False,
                "Chưa cài MAVSDK. Cài phiên bản đã ghim bằng: "
                "python -m pip install -r requirements.txt",
            )
            return
        if installed_version != REQUIRED_MAVSDK_VERSION:
            self.connection_changed.emit(
                False,
                f"MAVSDK {REQUIRED_MAVSDK_VERSION} được yêu cầu, nhưng đang có "
                f"{installed_version}. Hãy cài bằng requirements.txt.",
            )
            return

        try:
            from mavsdk.asyncio import ComponentType, Configuration, Mavsdk
            from mavsdk.asyncio.plugins.action import ActionAsync
            from mavsdk.asyncio.plugins.mission import MissionAsync
            from mavsdk.asyncio.plugins.offboard import (
                OffboardAsync,
                PositionNedYaw,
                VelocityNedYaw,
            )
            from mavsdk.asyncio.plugins.telemetry import TelemetryAsync
        except ImportError as error:
            self.connection_changed.emit(
                False,
                "Không nạp được MAVSDK 4.x. Cài đúng môi trường bằng: "
                "python -m pip install -r requirements.txt. "
                f"Chi tiết: {error}",
            )
            return

        mavsdk = None
        try:
            configuration = Configuration.create_with_component_type(
                ComponentType.GROUND_STATION
            )
            mavsdk = Mavsdk(configuration)
            await mavsdk.add_any_connection(connection_uri)
            drone = await mavsdk.first_autopilot(SYSTEM_DISCOVERY_TIMEOUT_S)
            if drone is None:
                self.connection_changed.emit(
                    False,
                    f"Không tìm thấy autopilot sau {SYSTEM_DISCOVERY_TIMEOUT_S:g} giây. "
                    "Kiểm tra PX4 SITL và Connection URI.",
                )
                mavsdk.destroy()
                return

            system_id = None
            get_system_id = getattr(drone, "get_system_id", None)
            if callable(get_system_id):
                try:
                    system_id = int(await self._maybe_await(get_system_id()))
                except Exception as error:
                    self.log_message.emit(
                        f"{self.vehicle_label}: Không đọc được System ID: {error}"
                    )

            self._mavsdk = mavsdk
            self._drone = drone
            self._action = ActionAsync(drone)
            self._mission = MissionAsync(drone)
            self._telemetry = TelemetryAsync(drone)
            self._velocity_ned_yaw_type = VelocityNedYaw
            self._position_ned_yaw_type = PositionNedYaw
            self._offboard_service = OffboardService(
                OffboardAsync(drone),
                VelocityNedYaw,
                PositionNedYaw,
                self._check_offboard_safety,
                self.offboard_state_changed.emit,
            )
            self.offboard_state_changed.emit(
                "IDLE", "Offboard sẵn sàng; cần SITL + telemetry đạt điều kiện."
            )
            self._line_tracking_session = None
            self._line_tracking_task = None
            self._publish_line_tracking_state(
                "IDLE", "Đã kết nối; xác nhận PX4 SITL trước khi bắt đầu lượt bám."
            )
            self._connected = True
            self._disconnect_reported = False
            self._uploaded_signature = None
            self._mission_running = False
            self._mission_paused = False
            self._last_mission_progress = None
            self._connected_at_monotonic = time.monotonic()
            self._last_navigation_at = None
            self._last_preflight_at = None
            self._last_navigation_timestamp_utc = None
            self._latest = {
                "connected": True,
                "system_id": system_id,
                "armed": None,
                "in_air": None,
            }

            self.connection_changed.emit(
                True, f"Đã phát hiện autopilot qua {connection_uri}."
            )
            self.log_message.emit(f"{self.vehicle_label}: CONNECTED — autopilot đã được phát hiện.")
            self.log_message.emit(
                f"{self.vehicle_label}: MAVSDK {installed_version} native asyncio API."
            )
            self._publish_latest(immediate=True)
            self._start_background_task(self._monitor_telemetry())
            self._start_background_task(self._monitor_connection())
            self._start_background_task(self._monitor_status_text())
            self._start_background_task(self._monitor_preflight(drone, system_id))
            self._start_background_task(self._monitor_mission_progress())
        except Exception as error:
            self.connection_changed.emit(False, f"Kết nối thất bại: {error}")
            self.log_message.emit(f"{self.vehicle_label}: CONNECTION ERROR — {error}")
            self._connected = False
            if mavsdk is not None:
                mavsdk.destroy()
            self._mavsdk = None
            self._drone = None
            self._action = None
            self._mission = None
            self._offboard_service = None
            self._velocity_ned_yaw_type = None
            self._position_ned_yaw_type = None
            self._telemetry = None

    def _start_background_task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _monitor_telemetry(self):
        telemetry = self._telemetry
        if telemetry is None:
            return

        async def stream_position():
            async for value in telemetry.subscribe_position():
                await self._publish_position(value)

        async def stream_position_velocity_ned():
            subscribe = getattr(telemetry, "subscribe_position_velocity_ned", None)
            if callable(subscribe):
                async for value in subscribe():
                    self._record_navigation_sample()
                    self._apply_position_velocity_ned(value)
                    if self._flight_algorithm == "waypoints":
                        self._record_waypoint_flight_sample()
                    elif self._flight_status in {"PAUSED", "RETURNING", "LANDING"}:
                        self._record_nontracking_flight_sample()
                return

            # Fallback cho MAVSDK không có combined stream. MAVSDK 4.0.6
            # hiện tại có API position_velocity_ned đã được kiểm tra.
            self.log_message.emit(
                f"{self.vehicle_label}: MAVSDK không có position_velocity_ned; dùng velocity_ned."
            )
            async for value in telemetry.subscribe_velocity_ned():
                self._record_navigation_sample()
                self._apply_velocity_ned(value)
                if self._flight_algorithm == "waypoints":
                    self._record_waypoint_flight_sample()
                elif self._flight_status in {"PAUSED", "RETURNING", "LANDING"}:
                    self._record_nontracking_flight_sample()

        async def stream_battery():
            async for value in telemetry.subscribe_battery():
                # MAVSDK Telemetry reports this field on a 0..100 scale.
                self._latest.update({
                    "battery_percent": value.remaining_percent,
                    "battery_voltage_v": getattr(value, "voltage_v", None),
                    "battery_current_a": getattr(value, "current_battery_a", None),
                    "battery_timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                })
                self._publish_latest()

        async def stream_armed():
            async for value in telemetry.subscribe_armed():
                was_armed = self._latest.get("armed")
                self._latest["armed"] = bool(value)
                if bool(value) != was_armed:
                    state = "ARMED" if value else "DISARMED"
                    self.log_message.emit(f"{self.vehicle_label}: {state} — telemetry xác nhận.")
                self._publish_latest(immediate=bool(value) != was_armed)

        async def stream_in_air():
            async for value in telemetry.subscribe_in_air():
                was_in_air = self._latest.get("in_air")
                self._latest["in_air"] = bool(value)
                if bool(value) and not was_in_air:
                    self.log_message.emit(f"{self.vehicle_label}: TAKEOFF — telemetry xác nhận đang bay.")
                elif not bool(value) and was_in_air:
                    self.log_message.emit(f"{self.vehicle_label}: LANDED — telemetry xác nhận đã hạ cánh.")
                    if self._flight_status == "RETURNING":
                        if self._flight_algorithm == "waypoints":
                            self._record_waypoint_flight_sample(force=True)
                        else:
                            self._record_nontracking_flight_sample(force=True)
                        self._finish_active_flight(
                            "RTH_COMPLETED",
                            "PX4 telemetry xác nhận UAV đã hạ cánh sau RTH.",
                        )
                        self._publish_line_tracking_state(
                            "RTH_COMPLETED",
                            "UAV đã về Home và hạ cánh sau khi hoàn tất tuyến.",
                        )
                    elif self._flight_status == "LANDING":
                        self._record_waypoint_flight_sample(force=True)
                        self._finish_active_flight(
                            "COMPLETED",
                            "Waypoint Mission hoàn tất và PX4 xác nhận đã hạ cánh.",
                        )
                    elif self._active_flight_id is not None:
                        self._finish_active_flight(
                            "FAILED",
                            "UAV đã hạ cánh trước khi tuyến hoàn tất hoặc RTH được xác nhận.",
                        )
                self._publish_latest(immediate=bool(value) != was_in_air)

        async def stream_flight_mode():
            async for value in telemetry.subscribe_flight_mode():
                mode = getattr(value, "name", str(value))
                previous = self._latest.get("flight_mode")
                self._latest["flight_mode"] = mode
                if mode != previous:
                    self.log_message.emit(f"{self.vehicle_label}: FLIGHT MODE {mode}.")
                    if _is_return_flight_mode(mode):
                        self._mark_flight_returning(
                            "PX4 tự chuyển sang chế độ Return/RTH.",
                            event_type="RTL_DETECTED",
                        )
                        service = self._offboard_service
                        if service is not None and service.active:
                            await service.relinquish_to_px4(
                                f"PX4 chuyển sang chế độ {mode}; tiếp tục Return."
                            )
                    if mode == "MISSION":
                        self.mission_state_changed.emit("Mission đang chạy.")
                        self.log_message.emit(
                            f"{self.vehicle_label}: MISSION MODE CONFIRMED — telemetry báo PX4 MISSION."
                        )
                self._publish_latest(immediate=mode != previous)

        async def stream_gps():
            async for value in telemetry.subscribe_gps_info():
                self._latest["gps_fix"] = getattr(
                    value.fix_type, "name", str(value.fix_type)
                )
                self._latest["gps_satellites"] = int(value.num_satellites)
                self._publish_latest()

        async def stream_health():
            async for value in telemetry.subscribe_health():
                flags = {
                    "health_global_ok": bool(value.is_global_position_ok),
                    "health_home_ok": bool(value.is_home_position_ok),
                    "health_local_ok": bool(value.is_local_position_ok),
                }
                changed = any(self._latest.get(key) != flag for key, flag in flags.items())
                self._latest.update(flags)
                self._publish_latest(immediate=changed)

        async def stream_heading():
            async for value in telemetry.subscribe_heading():
                self._latest["heading_deg"] = value.heading_deg
                self._publish_latest()

        async def stream_home():
            async for value in telemetry.subscribe_home():
                self._latest["home_lat"] = value.latitude_deg
                self._latest["home_lon"] = value.longitude_deg
                self._latest["home_absolute_altitude_m"] = value.absolute_altitude_m
                self._publish_latest()

        streams = (
            stream_position,
            stream_position_velocity_ned,
            stream_battery,
            stream_armed,
            stream_in_air,
            stream_flight_mode,
            stream_gps,
            stream_health,
            stream_heading,
            stream_home,
        )
        tasks = [asyncio.create_task(stream()) for stream in streams]
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            raise
        except Exception as error:
            self.log_message.emit(f"{self.vehicle_label}: TELEMETRY ERROR — {error}")

    async def _publish_position(self, value):
        self._latest.update({
            "gps_timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "lat": value.latitude_deg,
            "lon": value.longitude_deg,
            "relative_altitude_m": value.relative_altitude_m,
            "absolute_altitude_m": value.absolute_altitude_m,
        })
        self._publish_latest()

    def _record_navigation_sample(self):
        self._last_navigation_at = time.monotonic()
        self._last_navigation_timestamp_utc = (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

    def _apply_position_velocity_ned(self, value):
        position = getattr(value, "position", None)
        velocity = getattr(value, "velocity", None)
        if position is not None:
            self._latest.update({
                "position_north_m": position.north_m,
                "position_east_m": position.east_m,
                "position_down_m": position.down_m,
            })
        if velocity is not None:
            self._apply_velocity_ned(velocity, publish=False)
        self._publish_latest()

    def _apply_velocity_ned(self, value, publish=True):
        north = value.north_m_s
        east = value.east_m_s
        down = value.down_m_s
        self._latest.update({
            "velocity_north_m_s": north,
            "velocity_east_m_s": east,
            "velocity_down_m_s": down,
            "ground_speed_m_s": math.sqrt(north ** 2 + east ** 2 + down ** 2),
        })
        if publish:
            self._publish_latest()

    def _build_vehicle_state_snapshot(self, now_monotonic=None):
        now = time.monotonic() if now_monotonic is None else now_monotonic
        freshness_origin = (
            self._last_navigation_at
            if self._last_navigation_at is not None
            else self._connected_at_monotonic
        )
        age = (
            None
            if freshness_origin is None
            else max(0.0, now - freshness_origin)
        )
        values = dict(self._latest)
        with self._control_state_lock:
            source_type = self._position_source.value
        values.update({
            "connected": self._connected,
            "offboard_setpoint_updates": (
                getattr(self._offboard_service, "setpoint_updates", None)
                if self._connected else None
            ),
            "source_type": source_type,
            "px4_preflight_ok": self._current_preflight(now),
            "timestamp_utc": self._last_navigation_timestamp_utc,
            "telemetry_age_s": age,
            "telemetry_stale": (
                not self._connected
                or self._last_navigation_at is None
                or age is None
                or age > TELEMETRY_STALE_TIMEOUT_S
            ),
        })
        return VehicleState.from_mapping(values).to_dict()

    def _publish_latest(self, *, immediate=False):
        """Coalesce GUI snapshots while telemetry consumers in this worker run at source rate."""
        now = time.monotonic()
        previous = self._last_gui_telemetry_at
        if (not immediate and self._loop is not None and previous is not None
                and now - previous < self.GUI_TELEMETRY_INTERVAL_S):
            if self._gui_telemetry_timer is None:
                self._gui_telemetry_timer = self._loop.call_later(
                    self.GUI_TELEMETRY_INTERVAL_S - (now - previous),
                    self._emit_gui_telemetry,
                )
            return
        self._emit_gui_telemetry()

    def _emit_gui_telemetry(self):
        if self._gui_telemetry_timer is not None:
            self._gui_telemetry_timer.cancel()
            self._gui_telemetry_timer = None
        self._last_gui_telemetry_at = time.monotonic()
        self.telemetry_updated.emit(self._build_vehicle_state_snapshot())

    async def _monitor_connection(self):
        drone = self._drone
        while drone is not None and self._connected:
            try:
                connected = await self._maybe_await(drone.is_connected())
            except Exception:
                connected = False

            freshness_origin = (
                self._last_navigation_at
                if self._last_navigation_at is not None
                else self._connected_at_monotonic
            )
            stale = (
                freshness_origin is None
                or time.monotonic() - freshness_origin > TELEMETRY_STALE_TIMEOUT_S
            )
            if not connected or stale:
                reason = (
                    "Mất heartbeat MAVLink."
                    if not connected
                    else "Telemetry không cập nhật; trạng thái UAV được xem là chưa rõ."
                )
                await self._mark_disconnected(reason)
                break
            await asyncio.sleep(1.0)

    @staticmethod
    async def _maybe_await(value):
        if hasattr(value, "__await__"):
            return await value
        return value

    async def _monitor_preflight(self, drone, system_id):
        if system_id is None:
            return
        try:
            from mavsdk.asyncio.plugins.mavlink_direct import MavlinkDirectAsync

            direct = MavlinkDirectAsync(drone)
            async for message in direct.subscribe_message("SYS_STATUS"):
                if self._drone is not drone or not self._connected:
                    break
                self._apply_preflight_message(message, system_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if self._connected:
                self.log_message.emit(
                    f"{self.vehicle_label}: Không đọc được trạng thái preflight PX4: {error}"
                )

    def _apply_preflight_message(self, message, system_id):
        if (message.system_id != system_id
                or message.component_id != MAV_COMP_ID_AUTOPILOT1):
            return
        try:
            flags = json.loads(message.fields_json)["onboard_control_sensors_health"]
        except (KeyError, TypeError, json.JSONDecodeError):
            return
        if type(flags) is not int or not 0 <= flags <= 0xffffffff:
            return

        now = time.monotonic()
        previous = self._current_preflight(now)
        passed = bool(flags & MAV_SYS_STATUS_PREARM_CHECK)
        self._last_preflight_at = now
        self._latest["px4_preflight_ok"] = passed
        pending_warning = self._latest.pop("px4_preflight_warning_pending", False) if passed else False
        if previous is not passed or pending_warning:
            self._publish_latest(immediate=True)

    def _current_preflight(self, now):
        if (self._connected and self._last_preflight_at is not None
                and now - self._last_preflight_at <= PX4_PREFLIGHT_TIMEOUT_S):
            return self._latest.get("px4_preflight_ok")
        return None

    async def _monitor_status_text(self):
        try:
            async for value in self._telemetry.subscribe_status_text():
                severity = getattr(value.type, "name", str(value.type))
                line = f"PX4 [{severity}]: {value.text}"
                self.log_message.emit(line)
                changed = (
                    self._latest.get("px4_status_text") != value.text
                    or self._latest.get("px4_status_severity") != severity
                )
                self._latest["px4_status_text"] = value.text
                self._latest["px4_status_severity"] = severity
                if (str(severity).upper() in {"CRITICAL", "ALERT", "EMERGENCY"}
                        and value.text.strip().casefold().startswith("preflight")):
                    changed = changed or not self._latest.get("px4_preflight_warning_pending")
                    self._latest["px4_preflight_warning_pending"] = True
                self._publish_latest(immediate=changed)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if self._connected:
                self.log_message.emit(f"{self.vehicle_label}: Không đọc được PX4 status text: {error}")

    async def _monitor_mission_progress(self):
        while self._connected:
            if self._mission_running:
                monitored_token = self._group_mission_token
                try:
                    async for value in self._mission.subscribe_mission_progress():
                        if (not self._connected or not self._mission_running
                                or monitored_token != self._group_mission_token):
                            break
                        current = int(value.current)
                        total = int(value.total)
                        if (self._flight_algorithm == "waypoints"
                                and self._active_flight_id is not None):
                            self._waypoint_flight_progress_current = current
                            self._waypoint_flight_progress_total = total
                            if total > 0:
                                route_legs = max(
                                    1, len(self._waypoint_flight_target_speeds)
                                )
                                self._flight_last_segment_index = min(
                                    route_legs, max(1, current + 1)
                                )
                                self._flight_last_progress = min(
                                    1.0, max(0.0, current / total)
                                )
                            self._record_waypoint_flight_sample(force=True)
                        if self._group_mission_token:
                            if total != self._group_mission_total or not 0 <= current <= total:
                                continue
                            self.group_mission_event.emit(
                                self._group_mission_token, "progress", current, total, ""
                            )
                        else:
                            self.mission_progress.emit(current, total)
                        progress = (current, total)
                        if progress != self._last_mission_progress:
                            self.log_message.emit(
                                f"{self.vehicle_label}: MISSION PROGRESS {current}/{total} "
                                "— PX4 telemetry."
                            )
                            self._last_mission_progress = progress
                        if total > 0 and current >= total:
                            token = self._group_mission_token
                            if token:
                                finished = await self._mission.is_mission_finished()
                                # Wait for explicit RTH before issuing a natural end action.
                                while self._group_rth_pending and self._group_mission_token == token:
                                    await asyncio.sleep(0.05)
                                if not finished or not self._mission_running:
                                    continue
                                if self._group_mission_token != token:
                                    break
                            await self._complete_mission()
                            break
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self.log_message.emit(f"{self.vehicle_label}: MISSION PROGRESS ERROR — {error}")
                    self.mission_state_changed.emit(
                        "Không đọc được tiến độ Mission; trạng thái cần kiểm tra trên PX4."
                    )
                    if self._group_mission_token:
                        self.group_mission_event.emit(
                            self._group_mission_token, "unknown", 0, 0, str(error)
                        )
                    if not self._group_mission_token:
                        self._mission_running = False
            await asyncio.sleep(0.25)

    async def _complete_mission(self):
        self._mission_running = False
        self._mission_paused = False
        self.log_message.emit(f"{self.vehicle_label}: MISSION COMPLETED — PX4 báo current == total.")
        group_token = self._group_mission_token
        if group_token:
            self.group_mission_event.emit(
                group_token, "completed", 0, 0, "PX4 xác nhận đã hoàn tất Mission."
            )
        else:
            self.mission_state_changed.emit("Mission hoàn tất.")
        end_action = getattr(self, "_mission_end_action", "rtl")

        if (self._active_flight_id is not None
                and self._flight_algorithm == "waypoints"):
            if end_action == "rtl":
                self._set_active_flight_status(
                    "RETURNING",
                    "MISSION_ROUTE_COMPLETED_RTL",
                    "Đã hoàn thành waypoint; PX4 đang RTL về Home.",
                )
            elif end_action == "land":
                self._set_active_flight_status(
                    "LANDING",
                    "MISSION_ROUTE_COMPLETED_LAND",
                    "Đã hoàn thành waypoint; PX4 đang hạ cánh.",
                )
            else:
                self._record_waypoint_flight_sample(force=True)
                self._finish_active_flight(
                    "COMPLETED", "PX4 đã hoàn thành toàn bộ Waypoint Mission."
                )

        try:
            if end_action == "land":
                await self._action.land()
                self.log_message.emit(
                    f"{self.vehicle_label}: LAND command được PX4 chấp nhận sau Mission."
                )
                if not group_token:
                    await self._wait_until_landed()
            elif end_action == "hold":
                await self._action.hold()
                self.log_message.emit(
                    f"{self.vehicle_label}: HOLD command được PX4 chấp nhận sau Mission."
                )
            elif not group_token:
                # Return-to-launch đã được cấu hình trong MissionPlan trước upload.
                await self._wait_until_landed()
        except Exception as error:
            self.log_message.emit(f"{self.vehicle_label}: END ACTION ERROR — {error}")
            self.mission_state_changed.emit(f"Hành động kết thúc thất bại: {error}")
            if group_token:
                self.group_mission_event.emit(
                    group_token, "end_warning", 0, 0, str(error)
                )
        finally:
            if self._group_mission_token == group_token:
                self._group_mission_token = None

    async def _wait_until_landed(self, timeout_s=900.0):
        deadline = time.monotonic() + timeout_s
        while self._connected and time.monotonic() < deadline:
            try:
                in_air = bool(await self._telemetry.in_air())
                armed = bool(await self._telemetry.armed())
            except Exception:
                return
            if not in_air and not armed:
                return
            await asyncio.sleep(1.0)
        if self._connected:
            self.mission_state_changed.emit(
                "Chờ hạ cánh quá thời gian; hãy kiểm tra trạng thái PX4."
            )

    async def _read_safety_state(self):
        await self._require_live_telemetry()

        health = await self._telemetry.health()
        gps_info = await self._telemetry.gps_info()
        home = await self._telemetry.home()
        position = await self._telemetry.position()
        armed = bool(await self._telemetry.armed())
        in_air = bool(await self._telemetry.in_air())

        flight_mode = self._latest.get("flight_mode")
        status_text = str(self._latest.get("px4_status_text", ""))
        status_lower = status_text.lower()
        if ("failsafe activated" in status_lower
                or "failsafe active" in status_lower
                or flight_mode == "TERMINATION"):
            raise RuntimeError(
                "PX4 đang báo Failsafe/Termination. Không tiếp tục lệnh; "
                "kiểm tra PX4 status và nguyên nhân trước."
            )

        fix_type = getattr(gps_info.fix_type, "name", str(gps_info.fix_type))
        gps_ok = fix_type not in {"NO_GPS", "NO_FIX", "UNKNOWN"}
        if not health.is_global_position_ok or not gps_ok:
            raise RuntimeError(
                f"GPS/global position chưa đạt yêu cầu (fix={fix_type}, "
                f"global_ok={health.is_global_position_ok})."
            )
        if not health.is_home_position_ok:
            raise RuntimeError("PX4 chưa xác nhận Home position.")

        return {
            "health": health,
            "gps_fix": fix_type,
            "gps_satellites": int(gps_info.num_satellites),
            "home": {
                "lat": float(home.latitude_deg),
                "lon": float(home.longitude_deg),
                "absolute_altitude_m": float(home.absolute_altitude_m),
            },
            "position": {
                "lat": float(position.latitude_deg),
                "lon": float(position.longitude_deg),
                "relative_altitude_m": float(position.relative_altitude_m),
            },
            "armed": armed,
            "in_air": in_air,
            "flight_mode": flight_mode,
            "px4_status_text": status_text,
            "px4_status_severity": self._latest.get("px4_status_severity"),
        }

    async def _require_mission_multicopter(self):
        vehicle_type_method = getattr(self._drone, "vehicle_type", None)
        if vehicle_type_method is None:
            raise RuntimeError(
                "Không đọc được loại phương tiện từ MAVSDK; không thể xác nhận "
                "cách cất cánh Mission."
            )
        vehicle_type = await self._maybe_await(vehicle_type_method())
        vehicle_name = getattr(vehicle_type, "name", str(vehicle_type)).upper()
        supported_types = {
            "MULTICOPTER",
            "GENERICMULTIROTOR",
            "GENERIC_MULTIROTOR",
            "QUADROTOR",
            "COAXIAL",
            "HEXAROTOR",
            "OCTOROTOR",
            "TRICOPTER",
        }
        if vehicle_name not in supported_types:
            raise RuntimeError(
                f"PX4 báo loại phương tiện {vehicle_name}. Mission start từ mặt đất "
                "chỉ được bật ở đây cho multicopter. Mission VTOL cần MissionRaw; "
                "fixed-wing phải được phóng trước."
            )

    async def _arm(self):
        await self._run_operation("Arm", self._arm_impl)

    async def _arm_impl(self, *, tracking_group=False):
        state = await self._read_safety_state()
        if state["in_air"]:
            raise RuntimeError("Không Arm lại khi UAV đang bay.")
        if state["armed"]:
            return "UAV đã Armed theo telemetry."
        if not await self._telemetry.health_all_ok():
            raise RuntimeError(
                "PX4 chưa báo toàn bộ health checks đạt; xem health và PX4 status."
            )
        if tracking_group:
            await self._check_group_tracking_health()
            if (self._latest.get("flight_mode") not in TRACKING_HOLD_MODES
                    or self._latest.get("in_air") is not False
                    or self._latest.get("armed") is not False):
                raise RuntimeError("PX4 phải giữ vị trí, Disarmed và ở mặt đất trước Arm tự động.")
        await self._action.arm()
        await self._wait_for_state("armed", True, 8.0)
        return "UAV đã Armed; telemetry xác nhận."

    async def _disarm(self):
        await self._run_operation("Disarm", self._disarm_impl)

    async def _disarm_impl(self):
        await self._require_live_telemetry()
        if await self._telemetry.in_air():
            raise RuntimeError("Không cho phép Disarm khi UAV đang bay.")
        if not await self._telemetry.armed():
            return "UAV đã Disarmed theo telemetry."
        await self._action.disarm()
        await self._wait_for_state("armed", False, 8.0)
        return "UAV đã Disarmed; telemetry xác nhận đang ở mặt đất."

    async def _takeoff(self, altitude_m):
        await self._run_operation(
            "Takeoff", lambda: self._takeoff_impl(altitude_m)
        )

    async def _takeoff_impl(self, altitude_m, *, configure_altitude=True, group=False):
        state = await self._read_safety_state()
        await self._require_mission_multicopter()
        if state["in_air"]:
            raise RuntimeError("Takeoff không hợp lệ khi UAV đã ở trên không.")
        if not state["armed"]:
            raise RuntimeError("Hãy Arm UAV trước khi yêu cầu Takeoff.")
        if not await self._telemetry.health_all_ok():
            raise RuntimeError("PX4 health checks chưa đạt; Takeoff bị từ chối.")
        if (
            not math.isfinite(altitude_m)
            or not 1.0 <= altitude_m <= MAX_MANUAL_TAKEOFF_ALTITUDE_M
        ):
            raise ValueError(
                "Độ cao Takeoff thủ công phải nằm trong khoảng 1–"
                f"{MAX_MANUAL_TAKEOFF_ALTITUDE_M:g} m trên SITL."
            )

        if configure_altitude:
            await self._action.set_takeoff_altitude(float(altitude_m))
        if group:
            await self._check_group_tracking_health()
        await self._action.takeoff()
        await self._wait_for_state("in_air", True, 30.0)
        return (
            "PX4 đã nhận Takeoff và telemetry xác nhận UAV rời mặt đất; "
            f"độ cao mục tiêu {altitude_m:g} m. Tốc độ do PX4 điều khiển."
        )

    async def _check_group_launch_safety(self):
        state = await self._read_safety_state()
        if state["armed"] or state["in_air"]:
            raise RuntimeError("Cần UAV ở mặt đất và Disarmed trước cất cánh tự động.")
        if state["flight_mode"] not in TRACKING_GROUND_MODES:
            raise RuntimeError("Chế độ PX4 chưa cho phép chuẩn bị cất cánh.")
        await self._check_group_tracking_health()

    async def _check_group_tracking_health(self):
        await self._require_live_telemetry()
        latest = self._latest
        issue = tracking_px4_issue(latest, self._current_preflight(time.monotonic()))
        if issue:
            raise RuntimeError(issue)
        if any(latest.get(key) is not True for key in (
            "health_local_ok", "health_global_ok", "health_home_ok",
        )):
            raise RuntimeError("PX4 chưa xác nhận Global/Local/Home health.")

    async def _check_group_offboard_entry(self):
        await self._check_group_tracking_health()
        if self._latest.get("flight_mode") not in TRACKING_HOLD_MODES:
            raise RuntimeError("Cần PX4 giữ vị trí trước khi mở Offboard.")

    async def _launch_group_tracking(self, target_altitude):
        await self._check_group_launch_safety()
        from mavsdk.asyncio.plugins.param import ParamAsync

        after_takeoff = await ParamAsync(self._drone).get_param_int("COM_TAKEOFF_ACT")
        if after_takeoff != 0:
            raise RuntimeError(
                "PX4 được cấu hình chạy Mission sau Takeoff. M6 cần COM_TAKEOFF_ACT=0 (Hold)."
            )
        if self._latest.get("flight_mode") not in TRACKING_HOLD_MODES:
            self._publish_line_tracking_state("STARTING", "Đang chuyển PX4 sang Hold trước Arm.")
            await self._action.hold()
            deadline = time.monotonic() + OFFBOARD_MODE_TIMEOUT_S
            while self._latest.get("flight_mode") not in TRACKING_HOLD_MODES:
                await self._require_live_telemetry()
                if time.monotonic() >= deadline:
                    raise RuntimeError("PX4 chưa xác nhận Hold; không gửi Arm.")
                await asyncio.sleep(0.1)
        # Configure altitude while disarmed. A rejected parameter must not arm the UAV.
        await self._action.set_takeoff_altitude(float(target_altitude))
        await self._check_group_launch_safety()
        self._publish_line_tracking_state("STARTING", "Đang Arm tự động.")
        await self._arm_impl(tracking_group=True)
        await self._check_group_tracking_health()
        self._publish_line_tracking_state(
            "STARTING", f"Đang cất cánh tới {target_altitude:g} m AGL; chờ UAV ổn định."
        )
        await self._takeoff_impl(target_altitude, configure_altitude=False, group=True)
        await self._wait_for_group_tracking_hover(target_altitude)

    async def _wait_for_group_tracking_hover(self, target_altitude):
        deadline = time.monotonic() + GROUP_TRACKING_CLIMB_TIMEOUT_S
        stable_since = None
        while True:
            await self._check_group_tracking_health()
            now = time.monotonic()
            state = self._latest
            mode = state.get("flight_mode")
            if state.get("armed") is False or mode in {
                "RETURN_TO_LAUNCH", "RTL", "AUTO_RTL", "MISSION", "OFFBOARD", "LAND", "TERMINATION",
            }:
                raise RuntimeError(f"PX4 dừng cất cánh hoặc đổi chế độ ({mode or 'chưa rõ'}).")
            altitude = _optional_finite(state.get("relative_altitude_m"))
            speed = _optional_finite(state.get("ground_speed_m_s"))
            if (state.get("armed") is True and state.get("in_air") is True
                    and mode in TRACKING_HOLD_MODES and altitude is not None
                    and abs(altitude - target_altitude) <= GROUP_TRACKING_ALTITUDE_TOLERANCE_M
                    and speed is not None and abs(speed) <= GROUP_TRACKING_STABLE_SPEED_M_S):
                if stable_since is None:
                    stable_since = now
                if now - stable_since >= GROUP_TRACKING_STABLE_TIME_S:
                    await self._check_offboard_safety()
                    return
            else:
                stable_since = None
            if now >= deadline:
                raise RuntimeError(
                    f"PX4 chưa xác nhận UAV giữ ổn định gần {target_altitude:g} m AGL; chưa mở Offboard."
                )
            await asyncio.sleep(0.2)

    async def _hold(self):
        await self._run_operation("Hold", self._hold_impl)

    async def _check_recovery_hold(self):
        await self._check_group_tracking_health()
        if (self._latest.get("flight_mode") != "HOLD" or self._latest.get("armed") is not True
                or self._latest.get("in_air") is not True):
            raise RuntimeError("Cần PX4 xác nhận Hold khi đang bay để đổi tuyến.")

    async def _check_recovery_hold_request(self, modes):
        await self._require_live_telemetry()
        if (self._latest.get("flight_mode") not in modes or self._latest.get("armed") is not True
                or self._latest.get("in_air") is not True):
            raise RuntimeError("UAV đã rời chế độ bay dự kiến; không ghi đè chế độ PX4.")

    async def _confirm_recovery_hold(self):
        deadline = time.monotonic() + 10.0
        stable_since = None
        while time.monotonic() < deadline:
            await self._require_live_telemetry()
            speed = _optional_finite(self._latest.get("ground_speed_m_s"))
            if (self._latest.get("flight_mode") == "HOLD" and self._latest.get("armed") is True
                    and self._latest.get("in_air") is True and speed is not None and abs(speed) <= 0.5):
                now = time.monotonic()
                if stable_since is None:
                    stable_since = now
                if now - stable_since >= 0.6:
                    await self._check_recovery_hold()
                    return "PX4 xác nhận UAV giữ vị trí để tái phân công."
            else:
                stable_since = None
            await asyncio.sleep(0.2)
        raise RuntimeError("Chưa xác nhận UAV đã giữ vị trí ổn định.")

    async def _hold_impl(self):
        await self._require_live_telemetry()
        if not await self._telemetry.in_air():
            raise RuntimeError("Hold thủ công chỉ khả dụng khi UAV đang bay.")
        if self._flight_status == "RETURNING":
            self._finish_active_flight(
                "STOPPED", "Người dùng thay lệnh RTH bằng Hold thủ công."
            )
        if self._line_tracking_session is not None:
            await self._end_line_tracking(
                "Lệnh Hold từ trang UAV dừng bám đường.",
                final_state="STOPPED",
                clear_session=True,
            )
            return "Đã dừng bám đường; PX4 chuyển sang Hold."
        if self._offboard_service is not None and self._offboard_service.active:
            await self._offboard_service.stop(
                "Lệnh Hold từ trang UAV yêu cầu dừng Offboard."
            )
            return "Đã dừng Offboard; MAVSDK yêu cầu PX4 Hold."
        await self._action.hold()
        self._interrupt_group_mission("PX4 đã chấp nhận Hold thủ công.")
        return "PX4 đã chấp nhận lệnh Hold; đây không phải Pause Mission."

    async def _return_to_launch(self):
        await self._run_operation("RTL", self._rtl_impl)

    async def _request_route_completion_rtl(self):
        if (self._flight_status == "RETURNING"
                or _is_return_flight_mode(self._latest.get("flight_mode"))):
            return
        if self._operation_busy:
            raise RuntimeError(
                "Không thể gửi RTL tự động vì một lệnh MAVSDK khác đang chạy."
            )

        self._operation_busy = True
        reason = (
            "Đã hoàn tất Polygonal Spiral; tự động yêu cầu PX4 quay về Home. "
            "Tiếp tục ghi telemetry đến khi hạ cánh."
        )
        try:
            self._assert_sitl_control_authorized()
            result = await self._rtl_impl(reason)
        finally:
            self._operation_busy = False
        self.log_message.emit(f"{self.vehicle_label}: AUTO RTL — {result}")

    async def _complete_tracking_end_action(self, end_action):
        if end_action == "rtl":
            await self._request_route_completion_rtl()
            return
        if self._operation_busy:
            raise RuntimeError("Một lệnh MAVSDK khác đang được xử lý.")
        self._operation_busy = True
        try:
            await self._require_live_telemetry()
            await self._end_line_tracking(
                "Đã đến cuối tuyến; dừng Offboard.", "STOPPING", True, release_group=False,
            )
            if end_action == "land":
                await self._land_impl()
                self._publish_line_tracking_state("LANDING", "PX4 đã nhận lệnh hạ cánh tại điểm cuối.")
            else:
                self._publish_line_tracking_state("HOLDING", "PX4 đang giữ vị trí tại điểm cuối.")
        finally:
            self._operation_busy = False

    async def _rtl_impl(
            self,
            reason="Người dùng yêu cầu RTH; tiếp tục ghi telemetry đến khi hạ cánh.",
            *,
            group_mission=False,
    ):
        await self._read_safety_state()
        if not await self._telemetry.in_air():
            raise RuntimeError("RTL chỉ được gửi khi UAV đang bay.")
        self._mark_flight_returning(
            reason,
            event_type="RTL_REQUESTED",
        )
        group_tracking = self._group_tracking_token
        try:
            if group_tracking and self._line_tracking_session is not None:
                await self._end_line_tracking(
                    "Dừng setpoint trước RTH.", "STOPPING", True, release_group=False,
                )
            else:
                await self._stop_offboard_before_navigation("RTL")
            await self._action.return_to_launch()
            if group_tracking:
                self._publish_line_tracking_state("RETURNING", "PX4 đã nhận RTH về Home.")
            if not group_mission:
                self._interrupt_group_mission("PX4 đã chấp nhận RTL thủ công.")
        except Exception as error:
            if group_tracking:
                self._publish_line_tracking_state("RETURN_ERROR", f"PX4 chưa xác nhận RTH: {error}.")
            if (self._active_flight_id is not None
                    and not _is_return_flight_mode(
                        self._latest.get("flight_mode")
                    )):
                self._finish_active_flight(
                    "FAILED", f"Không thể yêu cầu RTH: {error}"
                )
            raise
        finally:
            if group_tracking and self._line_tracking_session is None:
                self._group_tracking_token = None
        return "PX4 đã chấp nhận lệnh Return to Launch."

    async def _land(self):
        await self._run_operation("Land", self._land_impl)

    async def _land_impl(self):
        await self._require_live_telemetry()
        if not await self._telemetry.in_air():
            raise RuntimeError("Land chỉ được gửi khi UAV đang bay.")
        if self._flight_status == "RETURNING":
            self._finish_active_flight(
                "STOPPED", "Người dùng thay lệnh RTH bằng Land thủ công."
            )
        await self._stop_offboard_before_navigation("Land")
        await self._action.land()
        self._interrupt_group_mission("PX4 đã chấp nhận Land thủ công.")
        return "PX4 đã chấp nhận lệnh Land tại vị trí hiện tại."

    async def _start_offboard_velocity(self, north_m_s, east_m_s):
        async def start():
            if self._line_tracking_session is not None:
                raise RuntimeError(
                    "Hãy Stop phiên bám đường trước khi chạy Offboard thủ công."
                )
            if (
                self._offboard_service is None
                or self._velocity_ned_yaw_type is None
                or self._position_ned_yaw_type is None
            ):
                raise RuntimeError("Dịch vụ MAVSDK Offboard chưa khởi tạo.")
            north_m_s = _finite_command("Vận tốc North", north_m_s)
            east_m_s = _finite_command("Vận tốc East", east_m_s)
            if math.hypot(north_m_s, east_m_s) > MAX_MANUAL_OFFBOARD_SPEED_M_S:
                raise ValueError(
                    "Offboard thủ công giới hạn vận tốc ngang tổng hợp ở "
                    f"{MAX_MANUAL_OFFBOARD_SPEED_M_S:.1f} m/s."
                )
            await self._require_offboard_multicopter()
            await self._check_offboard_safety()
            yaw_deg = self._latest.get("heading_deg")
            if yaw_deg is None or not math.isfinite(float(yaw_deg)):
                raise RuntimeError("Chưa có heading telemetry hợp lệ để giữ yaw.")
            hold_down_m = self._latest.get("position_down_m")
            if hold_down_m is None or not math.isfinite(float(hold_down_m)):
                raise RuntimeError(
                    "Chưa có Local NED Down hợp lệ để khóa độ cao khi vào Offboard."
                )
            hold_relative_altitude_m = self._latest.get("relative_altitude_m")
            if (hold_relative_altitude_m is not None
                    and not math.isfinite(float(hold_relative_altitude_m))):
                hold_relative_altitude_m = None
            await self._offboard_service.start(
                float(north_m_s),
                float(east_m_s),
                float(yaw_deg) % 360.0,
                float(hold_down_m),
                hold_relative_altitude_m,
            )
            return (
                "Offboard đã chạy; giữ độ cao được chốt tại thời điểm Start. "
                f"Vận tốc ngang tổng hợp ≤ {MAX_MANUAL_OFFBOARD_SPEED_M_S:.1f} m/s."
            )

        await self._run_operation("Offboard Start", start)

    async def _stop_offboard_velocity(self):
        async def stop():
            if self._line_tracking_session is not None:
                await self._end_line_tracking(
                    "Dừng Offboard theo yêu cầu.",
                    final_state="STOPPED",
                    clear_session=True,
                )
                return "Đã dừng bám đường; PX4 chuyển sang Hold."
            if self._offboard_service is None:
                return "Offboard chưa được khởi tạo hoặc đã ngắt kết nối."
            return await self._offboard_service.stop()

        # Stop chỉ kết thúc một phiên Offboard đã được mở dưới SITL interlock.
        # Cho phép gọi stop dù telemetry vừa stale để thoát khỏi Offboard.
        await self._run_operation("Offboard Stop", stop, requires_sitl=False)

    async def _start_line_tracking(
        self,
        start_latitude_deg,
        start_longitude_deg,
        end_latitude_deg,
        end_longitude_deg,
        reference_speed_m_s,
        cross_track_gain_per_m,
        target_altitude_agl_m,
    ):
        async def start():
            if self._offboard_service is None:
                raise RuntimeError("Dịch vụ MAVSDK Offboard chưa khởi tạo.")
            if self._line_tracking_session is not None:
                raise RuntimeError(
                    "Đã có phiên bám đường; dùng Resume hoặc Stop trước khi tạo phiên mới."
                )
            if self._line_tracking_task is not None:
                raise RuntimeError("Vòng bám đường trước đó chưa kết thúc.")
            await self._require_offboard_multicopter()
            await self._check_offboard_safety()
            if self._offboard_service.active:
                raise RuntimeError("Hãy dừng Offboard hiện tại trước khi bám đường.")

            start_gps = GeodeticPoint(
                start_latitude_deg, start_longitude_deg, 0.0
            )
            end_gps = GeodeticPoint(
                end_latitude_deg, end_longitude_deg, 0.0
            )
            speed = _finite_command("V_ref", reference_speed_m_s)
            gain = _finite_command("k_e", cross_track_gain_per_m)
            target_altitude = _finite_command(
                "Độ cao thực hiện nhiệm vụ", target_altitude_agl_m
            )
            if not 0.0 < speed <= MAX_HORIZONTAL_SPEED_M_S:
                raise ValueError(
                    "Tốc độ bám phải lớn hơn 0 và không quá "
                    f"{MAX_HORIZONTAL_SPEED_M_S:.1f} m/s."
                )
            if gain < 0.0:
                raise ValueError("k_e phải lớn hơn hoặc bằng 0 m⁻¹.")
            if not 1.0 <= target_altitude <= MAX_MANUAL_TAKEOFF_ALTITUDE_M:
                raise ValueError(
                    "Độ cao bám phải nằm trong khoảng 1–"
                    f"{MAX_MANUAL_TAKEOFF_ALTITUDE_M:g} m AGL."
                )

            current = self._require_tracking_position()
            start_ned = self._gps_point_to_local_ned(
                start_gps, current
            )
            end_ned = self._gps_point_to_local_ned(end_gps, current)
            line = build_line_geometry(start_ned, end_ned)
            self._line_tracking_session = {
                "segment_start": start_ned,
                "segment_end": end_ned,
                "reference_speed_m_s": speed,
                "cross_track_gain_per_m": gain,
                "target_altitude_agl_m": target_altitude,
                "segment_length_m": line.length_m,
                "segments": [{
                    "segment_start": start_ned,
                    "segment_end": end_ned,
                    "segment_length_m": line.length_m,
                    "segment_kind": "line",
                    "segment_number": 1,
                }],
                "active_segment_index": 0,
                "segment_count": 1,
                "route_tracking": False,
            }
            self._publish_line_tracking_state(
                "STARTING",
                "Đã kiểm tra đoạn AB; đang khởi tạo Offboard từ telemetry hiện tại.",
                target_altitude_agl_m=target_altitude,
                segment_length_m=line.length_m,
            )
            try:
                await self._activate_line_tracking_session()
            except Exception as error:
                self._line_tracking_session = None
                state = (
                    "FAULT"
                    if self._offboard_service.active
                    or self._offboard_service.faulted
                    else "FAILED"
                )
                self._publish_line_tracking_state(state, str(error))
                raise
            return (
                f"Bắt đầu bám đoạn AB dài {line.length_m:.1f} m; "
                f"V_ref={speed:.2f} m/s, độ cao mục tiêu {target_altitude:.1f} m AGL."
            )

        await self._run_operation("Line tracking Start", start)

    async def _start_route_tracking(
        self,
        route_segments_json,
        reference_speed_m_s,
        cross_track_gain_per_m,
        target_altitude_agl_m,
    ):
        await self._run_operation(
            "Line tracking Start",
            lambda: self._start_route_tracking_impl(
                route_segments_json, reference_speed_m_s,
                cross_track_gain_per_m, target_altitude_agl_m,
            ),
        )

    async def _start_route_tracking_impl(
            self, route_segments_json, reference_speed_m_s,
            cross_track_gain_per_m, target_altitude_agl_m, end_action="rtl", *,
            group_token=None, airborne_replan=False):
        if end_action not in {"rtl", "land", "hold"}:
            raise ValueError("Hành động khi hoàn tất tuyến không hợp lệ.")
        if self._offboard_service is None:
            raise RuntimeError("Dịch vụ MAVSDK Offboard chưa khởi tạo.")
        if self._line_tracking_session is not None:
            raise RuntimeError(
                "Đã có phiên bám đường; dùng Resume hoặc Stop trước khi tạo phiên mới."
            )
        if self._line_tracking_task is not None:
            raise RuntimeError("Vòng bám đường trước đó chưa kết thúc.")
        if self._group_tracking_token is not None:
            raise RuntimeError("Phiên bám nhóm trước chưa được đóng.")
        if group_token and (self._mission_running or self._mission_paused or self._group_mission_token):
            raise RuntimeError("UAV còn lượt Waypoints chưa kết thúc.")
        await self._require_offboard_multicopter()
        launch_from_ground = False
        if group_token:
            await self._require_live_telemetry()
            launch_from_ground = (
                self._latest.get("armed") is False and self._latest.get("in_air") is False
            )
            if launch_from_ground and airborne_replan:
                raise RuntimeError("Tuyến tái phân công chỉ bắt đầu khi UAV đang Hold trên không.")
            if launch_from_ground:
                await self._check_group_launch_safety()
        if not launch_from_ground:
            await self._check_offboard_safety(tracking_group=bool(group_token))
            if group_token:
                await self._check_group_offboard_entry()
        if self._offboard_service.active or self._offboard_service.faulted:
            raise RuntimeError("Hãy dừng Offboard hiện tại trước khi bám đường.")

        try:
            raw_segments = json.loads(route_segments_json)
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError("Danh sách đoạn bay không phải JSON hợp lệ.") from error
        if not isinstance(raw_segments, list) or len(raw_segments) < (1 if group_token else 2):
            raise ValueError("Tuyến không có đủ đoạn liên tục để bám.")
        if len(raw_segments) > 4000:
            raise ValueError("Tuyến có quá nhiều đoạn để bám an toàn.")

        speed = _finite_command("V_ref", reference_speed_m_s)
        gain = _finite_command("k_e", cross_track_gain_per_m)
        target_altitude = _finite_command(
            "Độ cao thực hiện nhiệm vụ", target_altitude_agl_m
        )
        if not 0.0 < speed <= MAX_HORIZONTAL_SPEED_M_S:
            raise ValueError(
                "Tốc độ bám phải lớn hơn 0 và không quá "
                f"{MAX_HORIZONTAL_SPEED_M_S:.1f} m/s."
            )
        if gain < 0.0:
            raise ValueError("k_e phải lớn hơn hoặc bằng 0 m⁻¹.")
        if not 1.0 <= target_altitude <= MAX_MANUAL_TAKEOFF_ALTITUDE_M:
            raise ValueError(
                "Độ cao bám phải nằm trong khoảng 1–"
                f"{MAX_MANUAL_TAKEOFF_ALTITUDE_M:g} m AGL."
            )

        tracking_segments, route_count, total_length, approach_length = self._build_tracking_route(
            raw_segments, airborne_replan=airborne_replan,
        )
        if group_token:
            self._group_tracking_token = group_token
            if launch_from_ground:
                await self._launch_group_tracking(target_altitude)
                # PX4 may update its local origin when arming/taking off.
                tracking_segments, route_count, total_length, approach_length = (
                    self._build_tracking_route(raw_segments)
                )
        else:
            await self._start_flight_log(total_length, route_count)
        total_tracking_length = total_length + approach_length
        self._line_tracking_session = {
            **tracking_segments[0],
            "reference_speed_m_s": speed,
            "cross_track_gain_per_m": gain,
            "target_altitude_agl_m": target_altitude,
            "segments": tracking_segments,
            "active_segment_index": 0,
            "segment_count": len(tracking_segments),
            "route_segment_count": route_count,
            "route_tracking": True,
            "route_ever_started": False,
            "endpoint_capture_count": 0,
            "route_area_id": str(raw_segments[0].get("area_id") or ""),
            "route_length_m": total_length,
            "end_action": end_action,
            "airborne_replan": airborne_replan,
        }
        approach_description = (
            f"chặng tiếp cận {approach_length:.1f} m rồi "
            if approach_length > 0.0 else ""
        )
        self._publish_line_tracking_state(
            "STARTING",
            f"Đã kiểm tra tuyến {route_count} đoạn; {approach_description}"
            "đang khởi tạo Offboard.",
            segment_index=1,
            segment_count=len(tracking_segments),
            route_segment_count=route_count,
            route_segment_index=(
                tracking_segments[0]["segment_number"]
                if tracking_segments[0]["segment_kind"] != "approach"
                else None
            ),
            segment_type=tracking_segments[0]["segment_kind"],
            segment_start_gps=tracking_segments[0].get("segment_start_gps"),
            segment_end_gps=tracking_segments[0].get("segment_end_gps"),
            route_length_m=total_tracking_length,
            target_altitude_agl_m=target_altitude,
        )
        try:
            if group_token:
                await self._check_group_offboard_entry()
            await self._activate_line_tracking_session()
        except (Exception, asyncio.CancelledError) as error:
            self._line_tracking_session = None
            if group_token and self._offboard_service.active:
                try:
                    await self._offboard_service.stop("Không xác nhận được Offboard; yêu cầu PX4 Hold.")
                except Exception as stop_error:
                    self._publish_line_tracking_state("FAULT", f"PX4 chưa xác nhận Hold: {stop_error}")
            state = (
                "FAULT"
                if self._offboard_service.active
                or self._offboard_service.faulted
                else "FAILED"
            )
            self._publish_line_tracking_state(state, str(error))
            self._finish_active_flight(
                "FAILED", f"Không khởi động được bám tuyến: {error}"
            )
            raise
        if (self._active_flight_id is not None
                and self._line_tracking_session is None
                and self._line_tracking_status == "COMPLETED"):
            self._finish_active_flight(
                "COMPLETED", "Tuyến đã hoàn tất tại thời điểm bắt đầu."
            )
        return (
            f"Bắt đầu bám {route_count} đoạn tuyến"
            + (f" sau chặng tiếp cận {approach_length:.1f} m"
               if approach_length > 0.0 else "")
            + f", tổng dài {total_tracking_length:.1f} m; "
            f"V_ref={speed:.2f} m/s, độ cao thực hiện nhiệm vụ "
            f"{target_altitude:.1f} m AGL."
        )

    def _build_tracking_route(self, raw_segments, *, airborne_replan=False):
        current = self._require_tracking_position()
        segments = []
        previous_end = None
        total_length = 0.0
        for index, raw_segment in enumerate(raw_segments, start=1):
            if not isinstance(raw_segment, dict):
                raise ValueError(f"Đoạn {index} phải là object.")
            start_data = raw_segment.get("start")
            end_data = raw_segment.get("end")
            if not isinstance(start_data, dict) or not isinstance(end_data, dict):
                raise ValueError(f"Đoạn {index} thiếu đầu mút GPS.")
            start_gps = GeodeticPoint(
                start_data.get("lat"), start_data.get("lon"), 0.0
            )
            end_gps = GeodeticPoint(
                end_data.get("lat"), end_data.get("lon"), 0.0
            )
            start_ned = self._gps_point_to_local_ned(start_gps, current)
            end_ned = self._gps_point_to_local_ned(end_gps, current)
            if previous_end is not None and _point_distance(
                    previous_end, start_ned) > 0.5:
                raise ValueError(
                    f"Tuyến bị đứt giữa đoạn {index - 1} và {index}."
                )
            segment_kind = str(
                raw_segment.get("kind") or "boundary_scan"
            )
            if segment_kind == "circular_arc":
                arc_data = raw_segment.get("arc")
                if not isinstance(arc_data, dict):
                    raise ValueError(f"Đoạn cung {index} thiếu thông số hình học.")
                center_data = arc_data.get("center")
                if not isinstance(center_data, dict):
                    raise ValueError(f"Đoạn cung {index} thiếu tâm GPS.")
                center_gps = GeodeticPoint(
                    center_data.get("lat"), center_data.get("lon"), 0.0
                )
                center_ned = self._gps_point_to_local_ned(center_gps, current)
                radius = _finite_command(
                    f"Bán kính cung {index}", arc_data.get("radius_m")
                )
                theta_start = _finite_command(
                    f"Góc bắt đầu cung {index}",
                    arc_data.get("theta_start_rad"),
                )
                theta_sweep = _finite_command(
                    f"Góc quét cung {index}",
                    arc_data.get("theta_sweep_rad"),
                )
                if radius <= 0.0 or not 0.0 < abs(theta_sweep) < math.pi:
                    raise ValueError(f"Thông số cung tròn {index} không hợp lệ.")
                expected_start = _arc_point_ned(
                    center_ned, radius, theta_start
                )
                expected_end = _arc_point_ned(
                    center_ned, radius, theta_start + theta_sweep
                )
                if (_point_distance(expected_start, start_ned) > 0.25
                        or _point_distance(expected_end, end_ned) > 0.25):
                    raise ValueError(
                        f"Đầu mút cung {index} không khớp phương trình đã lưu."
                    )
                turn_sign = 1.0 if theta_sweep > 0.0 else -1.0
                start_tangent = NEDPoint(
                    north_m=turn_sign * math.cos(theta_start),
                    east_m=-turn_sign * math.sin(theta_start),
                )
                end_tangent = NEDPoint(
                    north_m=turn_sign * math.cos(theta_start + theta_sweep),
                    east_m=-turn_sign * math.sin(theta_start + theta_sweep),
                )
                segment_length = radius * abs(theta_sweep)
                route_segment = {
                    "segment_kind": segment_kind,
                    "arc_center": center_ned,
                    "arc_radius_m": radius,
                    "arc_theta_start_rad": theta_start,
                    "arc_theta_sweep_rad": theta_sweep,
                }
            else:
                if segment_kind not in {
                        "boundary_scan", "transition", "terminal_transition", "recovery_transit"
                }:
                    raise ValueError(
                        f"Đoạn {index} có loại hình học không hỗ trợ."
                    )
                line = build_line_geometry(start_ned, end_ned)
                segment_length = line.length_m
                start_tangent = line.tangent
                end_tangent = line.tangent
                route_segment = {"segment_kind": segment_kind}
            route_segment.update({
                "segment_start": start_ned,
                "segment_end": end_ned,
                "segment_length_m": segment_length,
                "segment_number": index,
                "segment_start_tangent": start_tangent,
                "segment_end_tangent": end_tangent,
                "segment_start_gps": {
                    "lat": start_gps.latitude_deg,
                    "lon": start_gps.longitude_deg,
                },
                "segment_end_gps": {
                    "lat": end_gps.latitude_deg,
                    "lon": end_gps.longitude_deg,
                },
            })
            segments.append(route_segment)
            previous_end = end_ned
            if segment_kind != "recovery_transit":
                total_length += segment_length

        current_gps = {
            "lat": float(self._latest["lat"]),
            "lon": float(self._latest["lon"]),
        }
        approach_length = _point_distance(
            current, segments[0]["segment_start"]
        )
        tracking_segments = list(segments)
        if approach_length > LINE_END_CAPTURE_RADIUS_M:
            approach_line = build_line_geometry(
                current, segments[0]["segment_start"]
            )
            tracking_segments.insert(0, {
                "segment_start": current,
                "segment_end": segments[0]["segment_start"],
                "segment_length_m": approach_line.length_m,
                "segment_kind": "approach",
                "segment_number": 0,
                "segment_start_tangent": approach_line.tangent,
                "segment_end_tangent": approach_line.tangent,
                "segment_start_gps": current_gps,
                "segment_end_gps": segments[0]["segment_start_gps"],
            })
        else:
            approach_length = 0.0

        for previous, following in zip(
                tracking_segments, tracking_segments[1:]):
            turn_angle = _route_turn_angle_degrees(previous, following)
            if turn_angle > ROUTE_MAX_TURN_ANGLE_DEG and not (
                    airborne_replan and self._is_recovery_transfer(previous, following)):
                previous_label = (
                    "chặng tiếp cận" if previous["segment_kind"] == "approach"
                    else f"đoạn {previous['segment_number']}"
                )
                raise ValueError(
                    f"Góc chuyển giữa {previous_label} và "
                    f"đoạn {following['segment_number']} là {turn_angle:.1f}°, "
                    f"vượt giới hạn {ROUTE_MAX_TURN_ANGLE_DEG:.0f}°."
                )
        return tracking_segments, len(segments), total_length, approach_length

    @staticmethod
    def _is_recovery_transfer(previous, following):
        return any(segment["segment_kind"] in {"approach", "recovery_transit"}
                   for segment in (previous, following))

    async def _settle_recovery_turn(self):
        await self._offboard_service.update_horizontal_velocity(0.0, 0.0)
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if await self._check_offboard_safety() != "OFFBOARD":
                raise RuntimeError("PX4 đã rời Offboard trước khi chuyển chặng tiếp cận.")
            speed = _optional_finite(self._latest.get("ground_speed_m_s"))
            if speed is not None and abs(speed) <= 0.5:
                return
            await asyncio.sleep(0.1)
        raise RuntimeError("UAV chưa giảm tốc đủ để đổi hướng sang chặng tiếp cận.")

    async def _activate_line_tracking_session(self):
        session = self._line_tracking_session
        if session is None or self._offboard_service is None:
            raise RuntimeError("Không có cấu hình đoạn đường để bám.")
        await self._require_offboard_multicopter()
        await self._check_offboard_safety()
        if session.get("airborne_replan") and not session.get("route_ever_started"):
            await self._check_recovery_hold()
        current = self._require_tracking_position()
        output = self._compute_line_tracking_output(current, session)
        segment_length = output.segment_length_m
        distance_to_endpoint = _point_distance(
            current, session["segment_end"]
        )
        capture_radius = self._tracking_capture_radius(session)
        if (distance_to_endpoint <= capture_radius
                and session.get("route_tracking")
                and session["active_segment_index"] + 1 < session["segment_count"]):
            next_segment = session["segments"][
                session["active_segment_index"] + 1
            ]
            next_label = (
                f"đoạn tuyến {next_segment['segment_number']}"
                if next_segment["segment_kind"] != "approach"
                else "chặng tiếp cận"
            )
            turn_angle = _route_turn_angle_degrees(session, next_segment)
            if turn_angle > ROUTE_MAX_TURN_ANGLE_DEG and not (
                    session.get("airborne_replan") and self._is_recovery_transfer(session, next_segment)):
                raise RuntimeError(
                    f"Góc chuyển sang {next_label} "
                    f"là {turn_angle:.1f}°, vượt giới hạn "
                    f"{ROUTE_MAX_TURN_ANGLE_DEG:.0f}°."
                )
            session["active_segment_index"] += 1
            session.update(next_segment)
            await self._activate_line_tracking_session()
            return
        if distance_to_endpoint <= capture_radius:
            if self._group_tracking_token:
                raise RuntimeError("UAV đã ở điểm cuối trước khi xác nhận bám nhóm.")
            self._line_tracking_status = "COMPLETED"
            self._publish_line_tracking_sample(
                "COMPLETED",
                "UAV đã ở trong bán kính kết thúc của điểm B; không cần vào Offboard.",
                session,
                current,
                output,
                distance_to_endpoint,
            )
            self._line_tracking_session = None
            return
        if (not session.get("route_tracking")
                and output.projection_parameter_s * segment_length >= segment_length):
            raise RuntimeError(
                "UAV đã vượt qua điểm B theo hướng A→B. Đảo chiều A/B hoặc "
                "chọn điểm B nằm phía trước UAV rồi thử lại."
            )
        if (session.get("route_tracking")
                and not session.get("route_ever_started")
                and session.get("segment_kind") != "approach"
                and output.projection_parameter_s * segment_length >= segment_length
                and distance_to_endpoint > LINE_END_CAPTURE_RADIUS_M):
            raise RuntimeError(
                "UAV đã ở quá điểm cuối của đoạn đầu tuyến. Hãy tạo tuyến từ "
                "vị trí hiện tại hoặc chọn khu vực có đầu tuyến ở phía trước UAV."
            )

        yaw_deg = _finite_command("Heading", self._latest.get("heading_deg"))
        current_down = _finite_command(
            "Local NED Down", self._latest.get("position_down_m")
        )
        current_altitude = _finite_command(
            "Độ cao tương đối", self._latest.get("relative_altitude_m")
        )
        # NED Down increases downward. Translate the Takeoff AGL target from
        # current relative altitude into the current PX4 local-NED origin.
        target_down = (
            current_down + current_altitude
            - session["target_altitude_agl_m"]
        )
        await self._offboard_service.start(
            output.velocity_north_m_s,
            output.velocity_east_m_s,
            yaw_deg % 360.0,
            target_down,
            session["target_altitude_agl_m"],
        )
        if self._group_tracking_token:
            deadline = time.monotonic() + OFFBOARD_MODE_TIMEOUT_S
            while self._latest.get("flight_mode") != "OFFBOARD":
                await self._check_offboard_safety()
                if not self._offboard_service.active or time.monotonic() >= deadline:
                    raise RuntimeError("Telemetry chưa xác nhận PX4 ở chế độ Offboard.")
                await asyncio.sleep(0.1)
            await self._check_offboard_safety()
        if session.get("route_tracking"):
            session["route_ever_started"] = True
        if self._flight_status == "PAUSED":
            self._set_active_flight_status(
                "RUNNING", "RESUMED", "Tiếp tục bám quỹ đạo sau Pause."
            )
        self._line_tracking_status = "ACTIVE"
        current = self._require_tracking_position()
        output = self._compute_line_tracking_output(current, session)
        distance_to_endpoint = _point_distance(current, session["segment_end"])
        self._publish_line_tracking_sample(
            "ACTIVE",
            "PX4 ở Offboard; NCTEF đang cập nhật vận tốc từ telemetry NED.",
            session,
            current,
            output,
            distance_to_endpoint,
        )
        self._line_tracking_task = self._start_background_task(
            self._line_tracking_loop()
        )

    def _tracking_capture_radius(self, session):
        if self._group_tracking_token:
            return min(LINE_END_CAPTURE_RADIUS_M, 0.25 * session["segment_length_m"])
        return LINE_END_CAPTURE_RADIUS_M

    async def _line_tracking_loop(self):
        try:
            interval = 1.0 / LINE_TRACKING_RATE_HZ
            while self._line_tracking_status == "ACTIVE":
                await asyncio.sleep(interval)
                mode = await self._check_offboard_safety()
                if self._group_tracking_token and mode != "OFFBOARD":
                    if _is_return_flight_mode(mode):
                        await self._offboard_service.relinquish_to_px4(
                            f"PX4 tự chuyển sang {mode}; dừng gửi setpoint."
                        )
                        self._publish_line_tracking_state(
                            "FAILED", f"PX4 chuyển sang {mode} trước khi xác nhận hoàn tất tuyến."
                        )
                        self._line_tracking_session = None
                        return
                    raise RuntimeError(f"PX4 đã rời Offboard ({mode or 'chưa rõ'}).")
                session = self._line_tracking_session
                if session is None:
                    raise RuntimeError("Cấu hình bám đường đã bị xóa.")
                current = self._require_tracking_position()
                output = self._compute_line_tracking_output(current, session)
                distance_to_endpoint = _point_distance(
                    current, session["segment_end"]
                )
                segment_length = output.segment_length_m
                capture_radius = self._tracking_capture_radius(session)
                along_track = output.projection_parameter_s * segment_length
                endpoint_passed = (
                    along_track >= segment_length
                    and abs(output.cross_track_error_m)
                    <= capture_radius
                )
                endpoint_captured = (
                    distance_to_endpoint <= capture_radius
                    or endpoint_passed
                )
                if session.get("route_tracking"):
                    session["endpoint_capture_count"] = (
                        session.get("endpoint_capture_count", 0) + 1
                        if endpoint_captured else 0
                    )
                    endpoint_captured = session["endpoint_capture_count"] >= 2

                if endpoint_captured and session.get("route_tracking"):
                    active_index = session["active_segment_index"]
                    if active_index + 1 < session["segment_count"]:
                        next_segment = session["segments"][active_index + 1]
                        if session.get("segment_kind") == "approach":
                            transition_message = (
                                "Đã tới điểm đầu tuyến; bắt đầu đoạn tuyến "
                                f"1/{session['route_segment_count']}."
                            )
                        else:
                            transition_message = (
                                f"Đã qua đoạn tuyến {session['segment_number']}; "
                                f"chuyển sang đoạn tuyến "
                                f"{next_segment['segment_number']}/"
                                f"{session['route_segment_count']}."
                            )
                        turn_angle = _route_turn_angle_degrees(
                            session, next_segment
                        )
                        if session.get("airborne_replan") and self._is_recovery_transfer(session, next_segment):
                            await self._settle_recovery_turn()
                            current = self._require_tracking_position()
                        elif turn_angle > ROUTE_MAX_TURN_ANGLE_DEG:
                            next_label = (
                                f"đoạn tuyến {next_segment['segment_number']}"
                                if next_segment["segment_kind"] != "approach"
                                else "chặng tiếp cận"
                            )
                            raise RuntimeError(
                                f"Góc chuyển sang {next_label} là "
                                f"{turn_angle:.1f}°, vượt giới hạn "
                                f"{ROUTE_MAX_TURN_ANGLE_DEG:.0f}°."
                            )
                        session["active_segment_index"] = active_index + 1
                        session["endpoint_capture_count"] = 0
                        session.update(next_segment)
                        next_output = self._compute_line_tracking_output(
                            current, session
                        )
                        await self._offboard_service.update_horizontal_velocity(
                            next_output.velocity_north_m_s,
                            next_output.velocity_east_m_s,
                        )
                        self._publish_line_tracking_sample(
                            "ACTIVE",
                            transition_message,
                            session,
                            current,
                            next_output,
                            _point_distance(current, session["segment_end"]),
                        )
                        continue

                if endpoint_captured:
                    if session.get("route_tracking"):
                        end_action = session.get("end_action", "rtl")
                        end_label = {"rtl": "RTL về Home", "land": "hạ cánh", "hold": "giữ vị trí"}[end_action]
                        self._publish_line_tracking_sample(
                            "COMPLETED",
                            f"Đã hoàn tất tuyến tìm kiếm; đang yêu cầu PX4 {end_label}.",
                            session,
                            current,
                            output,
                            distance_to_endpoint,
                        )
                        group_token = self._group_tracking_token
                        try:
                            await self._complete_tracking_end_action(end_action)
                        except Exception as error:
                            if not group_token:
                                raise
                            detail = f"Đã hoàn tất tuyến; PX4 chưa xác nhận {end_label}: {error}"
                            if self._group_tracking_token == group_token:
                                try:
                                    await self._end_line_tracking(detail, "END_ERROR", True)
                                except Exception as stop_error:
                                    self._publish_line_tracking_state(
                                        "END_ERROR", f"{detail} · {stop_error}",
                                    )
                        return

                    await self._offboard_service.stop(
                        "Đã tới điểm cuối tuyến; dừng bám và yêu cầu PX4 Hold."
                    )
                    self._line_tracking_status = "COMPLETED"
                    self._publish_line_tracking_sample(
                        "COMPLETED",
                        "Đã tới đoạn cuối của tuyến; PX4 chuyển sang Hold.",
                        session,
                        current,
                        output,
                        distance_to_endpoint,
                    )
                    self._finish_active_flight(
                        "COMPLETED", "Đã hoàn tất toàn bộ tuyến Polygonal Spiral."
                    )
                    self._line_tracking_session = None
                    return

                await self._offboard_service.update_horizontal_velocity(
                    output.velocity_north_m_s,
                    output.velocity_east_m_s,
                )
                self._publish_line_tracking_sample(
                    "ACTIVE",
                    "NCTEF đã cập nhật vận tốc theo vị trí UAV mới.",
                    session,
                    current,
                    output,
                    distance_to_endpoint,
                )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.log_message.emit(f"{self.vehicle_label}: LINE TRACKING STOPPED — {error}")
            state = "FAILED"
            if self._offboard_service is not None and self._offboard_service.active:
                try:
                    await self._offboard_service.stop(
                        "Dừng bám đường do lỗi telemetry/an toàn."
                    )
                except Exception as stop_error:
                    error = RuntimeError(f"{error}; dừng/Hold lỗi: {stop_error}")
                    state = "FAULT"
            if (self._offboard_service is not None
                    and self._offboard_service.faulted):
                state = "FAULT"
            self._line_tracking_status = state
            self._publish_line_tracking_state(state, str(error))
            if self._active_flight_id is not None:
                if (self._flight_status == "RETURNING"
                        or _is_return_flight_mode(
                            self._latest.get("flight_mode")
                        )):
                    self._mark_flight_returning(
                        "PX4 đang thực hiện Return/RTH.",
                        event_type="RTL_DETECTED",
                    )
                else:
                    interrupted = (
                        not self._connected
                        or self._latest.get("telemetry_stale") is True
                        or "mất kết nối" in str(error).lower()
                        or "telemetry" in str(error).lower()
                    )
                    self._finish_active_flight(
                        "INTERRUPTED" if interrupted else "FAILED",
                        str(error),
                    )
            self._line_tracking_session = None
        finally:
            if self._line_tracking_task is asyncio.current_task():
                self._line_tracking_task = None
            if self._line_tracking_session is None:
                self._group_tracking_token = None

    async def _pause_line_tracking(self):
        await self._run_operation(
            "Line tracking Pause",
            lambda: self._pause_line_tracking_impl(legacy=True), requires_sitl=False,
        )

    async def _pause_line_tracking_impl(self, *, legacy=False):
        if legacy and self._group_tracking_token:
            raise RuntimeError("Điều khiển lượt bám nhóm ở tab Mission.")
        if self._line_tracking_status != "ACTIVE" or self._line_tracking_session is None:
            raise RuntimeError("Không có lượt bám đang chạy để Pause.")
        await self._end_line_tracking("Pause bám đường; PX4 giữ vị trí.", "PAUSED", False)
        return "Đã Pause; PX4 chuyển sang Hold. Có thể Resume từ vị trí hiện tại."

    async def _resume_line_tracking(self):
        await self._run_operation(
            "Line tracking Resume", lambda: self._resume_line_tracking_impl(legacy=True)
        )

    async def _resume_line_tracking_impl(self, *, legacy=False):
        if legacy and self._group_tracking_token:
            raise RuntimeError("Điều khiển lượt bám nhóm ở tab Mission.")
        if self._line_tracking_status != "PAUSED" or self._line_tracking_session is None:
            raise RuntimeError("Không có lượt bám đã Pause để Resume.")
        if not self._group_tracking_token:
            await self._activate_line_tracking_session()
            return "Đã tiếp tục bám từ vị trí telemetry hiện tại."
        if (self._current_preflight(time.monotonic()) is not True
                or self._latest.get("flight_mode") not in {"HOLD", "POSCTL", "POSITION"}):
            raise RuntimeError("Cần PX4 giữ vị trí và preflight hiện tại đạt trước Resume.")
        try:
            await self._activate_line_tracking_session()
        except (Exception, asyncio.CancelledError) as error:
            try:
                await self._end_line_tracking("Resume thất bại; yêu cầu PX4 Hold.", "PAUSED", False)
            except Exception as stop_error:
                raise RuntimeError(f"{error}; PX4 chưa xác nhận Hold: {stop_error}") from stop_error
            raise
        return "Đã tiếp tục bám từ vị trí telemetry hiện tại."

    async def _stop_line_tracking(self):
        async def stop():
            if self._group_tracking_token:
                raise RuntimeError("Điều khiển lượt bám nhóm ở tab Mission.")
            if self._line_tracking_session is None:
                if self._offboard_service is not None and (
                    self._offboard_service.active or self._offboard_service.faulted
                ):
                    result = await self._offboard_service.stop(
                        "Stop được yêu cầu từ tab UAV."
                    )
                    self._publish_line_tracking_state(
                        "STOPPED", "Đã dừng setpoint Offboard; PX4 chuyển sang Hold."
                    )
                    return result
                return "Không có lượt bám đường đang chạy."
            await self._end_line_tracking(
                "Stop bám đường theo yêu cầu; PX4 giữ vị trí.",
                final_state="STOPPED",
                clear_session=True,
            )
            return "Đã dừng bám đường; PX4 chuyển sang Hold."

        await self._run_operation(
            "Line tracking Stop", stop, requires_sitl=False
        )

    async def _end_line_tracking(self, reason, final_state, clear_session, *, release_group=True):
        task = self._line_tracking_task
        self._line_tracking_task = None
        self._line_tracking_status = final_state
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._offboard_service is not None and (
            self._offboard_service.active or self._offboard_service.faulted
        ):
            try:
                await self._offboard_service.stop(reason)
            except Exception as error:
                self._line_tracking_status = "FAULT"
                self._finish_active_flight(
                    "INTERRUPTED"
                    if final_state in {"DISCONNECTED", "INTERRUPTED"}
                    else "FAILED",
                    f"{reason} PX4 chưa xác nhận Hold: {error}",
                )
                self._publish_line_tracking_state(
                    "FAULT",
                    f"{reason} PX4 chưa xác nhận Hold: {error}",
                )
                raise
        if clear_session:
            self._line_tracking_session = None
        self._publish_line_tracking_state(final_state, reason)
        if clear_session and release_group:
            self._group_tracking_token = None
        if final_state == "PAUSED":
            self._set_active_flight_status("PAUSED", "PAUSED", reason)
        elif final_state == "RETURNING":
            self._set_active_flight_status("RETURNING", "RTL_REQUESTED", reason)
        elif final_state == "STOPPED":
            self._finish_active_flight("STOPPED", reason)
        elif final_state in {"DISCONNECTED", "INTERRUPTED"}:
            self._finish_active_flight("INTERRUPTED", reason)
        elif final_state in {"FAILED", "FAULT"}:
            self._finish_active_flight("FAILED", reason)

    def _require_tracking_position(self):
        required = (
            "lat", "lon", "position_north_m", "position_east_m",
        )
        values = {
            key: _finite_command(key, self._latest.get(key))
            for key in required
        }
        return NEDPoint(
            north_m=values["position_north_m"],
            east_m=values["position_east_m"],
        )

    def _gps_point_to_local_ned(self, gps_point, current_ned):
        current_altitude = self._latest.get("absolute_altitude_m")
        if current_altitude is None or not math.isfinite(float(current_altitude)):
            current_altitude = 0.0
        current_gps = GeodeticPoint(
            self._latest["lat"], self._latest["lon"], current_altitude
        )
        offset = geodetic_to_local_ned(
            GeodeticPoint(
                gps_point.latitude_deg,
                gps_point.longitude_deg,
                current_altitude,
            ),
            current_gps,
        )
        return NEDPoint(
            north_m=current_ned.north_m + offset.north_m,
            east_m=current_ned.east_m + offset.east_m,
        )

    async def _start_flight_log(self, total_path_length_m, segment_count,
                                algorithm="trajectory_tracking"):
        if self._flight_logger is None:
            raise RuntimeError("Flight logger chưa được gắn vào DroneClient.")
        if self._active_flight_id is not None:
            raise RuntimeError("Đã có chuyến bay đang được ghi log.")
        future = self._flight_logger.start_flight(
            total_path_length_m,
            segment_count,
            FLIGHT_LOG_TOLERANCE_M,
            algorithm,
        )
        flight_id = await asyncio.wrap_future(future)
        self._active_flight_id = int(flight_id)
        self._flight_algorithm = str(algorithm)
        self._flight_started_monotonic = time.monotonic()
        self._flight_status = "RUNNING"
        self._flight_last_sample_monotonic = None
        self._flight_last_progress = 0.0
        self._flight_last_segment_index = None
        self.log_message.emit(
            f"{self.vehicle_label}: FLIGHT LOG STARTED — Flight {flight_id} ({algorithm})."
        )

    async def _start_waypoint_flight_log(self, mission_definition):
        waypoints = mission_definition.get("waypoints", [])
        if not waypoints:
            raise RuntimeError("Không thể ghi log Waypoints Mission rỗng.")

        start_latitude = _optional_finite(self._latest.get("lat"))
        start_longitude = _optional_finite(self._latest.get("lon"))
        if start_latitude is None or start_longitude is None:
            start = mission_definition.get("source_route", {}).get(
                "start_position", {}
            )
            start_latitude = _optional_finite(start.get("lat"))
            start_longitude = _optional_finite(start.get("lon"))
        if start_latitude is None or start_longitude is None:
            raise RuntimeError("Không có GPS điểm bắt đầu để ghi log Waypoints.")

        altitude = _optional_finite(self._latest.get("absolute_altitude_m"))
        altitude = 0.0 if altitude is None else altitude
        origin = GeodeticPoint(start_latitude, start_longitude, altitude)
        path = [NEDPoint(0.0, 0.0)]
        for index, waypoint in enumerate(waypoints, start=1):
            latitude = _optional_finite(waypoint.get("lat"))
            longitude = _optional_finite(waypoint.get("lon"))
            if latitude is None or longitude is None:
                raise RuntimeError(
                    f"Waypoint {index} không hợp lệ để ghi flight log."
                )
            local = geodetic_to_local_ned(
                GeodeticPoint(latitude, longitude, altitude), origin
            )
            path.append(NEDPoint(local.north_m, local.east_m))

        total_length_m = sum(
            _point_distance(first, second)
            for first, second in zip(path, path[1:])
        )
        speeds = []
        for waypoint in waypoints:
            speed = _optional_finite(waypoint.get("speed_m_s"))
            speeds.append(0.0 if speed is None else speed)

        self._waypoint_flight_origin = origin
        self._waypoint_flight_path = path
        self._waypoint_flight_target_speeds = speeds
        self._waypoint_flight_progress_current = 0
        self._waypoint_flight_progress_total = len(waypoints)
        await self._start_flight_log(
            total_length_m,
            len(waypoints),
            algorithm="waypoints",
        )

    def _record_waypoint_flight_sample(self, force=False):
        if (self._active_flight_id is None
                or self._flight_algorithm != "waypoints"
                or self._waypoint_flight_origin is None
                or len(self._waypoint_flight_path) < 2):
            return

        now = time.monotonic()
        if (not force and self._flight_last_sample_monotonic is not None
                and now - self._flight_last_sample_monotonic < 0.08):
            return

        latitude = _optional_finite(self._latest.get("lat"))
        longitude = _optional_finite(self._latest.get("lon"))
        current = None
        if latitude is not None and longitude is not None:
            try:
                local = geodetic_to_local_ned(
                    GeodeticPoint(
                        latitude,
                        longitude,
                        self._waypoint_flight_origin.altitude_amsl_m,
                    ),
                    self._waypoint_flight_origin,
                )
                current = NEDPoint(local.north_m, local.east_m)
            except (TypeError, ValueError):
                current = None

        route_legs = len(self._waypoint_flight_target_speeds)
        total = self._waypoint_flight_progress_total or route_legs
        progress_current = max(0, self._waypoint_flight_progress_current)
        leg_index = min(max(progress_current, 0), route_legs - 1)
        segment_start = self._waypoint_flight_path[leg_index]
        segment_end = self._waypoint_flight_path[leg_index + 1]
        north_delta = segment_end.north_m - segment_start.north_m
        east_delta = segment_end.east_m - segment_start.east_m
        segment_length_sq = north_delta * north_delta + east_delta * east_delta
        cross_track_error = None
        if current is not None and segment_length_sq > 1e-9:
            relative_north = current.north_m - segment_start.north_m
            relative_east = current.east_m - segment_start.east_m
            projection_fraction = min(1.0, max(0.0, (
                relative_north * north_delta
                + relative_east * east_delta
            ) / segment_length_sq))
            error_north = relative_north - projection_fraction * north_delta
            error_east = relative_east - projection_fraction * east_delta
            cross_track_error = (
                north_delta * error_east - east_delta * error_north
            ) / math.sqrt(segment_length_sq)

        returning = self._flight_status in {"RETURNING", "LANDING"}
        if returning:
            cross_track_error = None
        desired_speed = self._waypoint_flight_target_speeds[leg_index]
        if self._flight_status == "PAUSED" or returning:
            desired_speed = 0.0
        actual_north = _optional_finite(
            self._latest.get("velocity_north_m_s")
        )
        actual_east = _optional_finite(
            self._latest.get("velocity_east_m_s")
        )
        actual_down = _optional_finite(
            self._latest.get("velocity_down_m_s")
        )
        actual_speed = _speed_3d(actual_north, actual_east, actual_down)
        self._flight_last_segment_index = leg_index + 1
        if total > 0:
            self._flight_last_progress = min(
                1.0, max(0.0, progress_current / total)
            )
        self._queue_flight_sample({
            "position_n_m": _optional_finite(
                self._latest.get("position_north_m")
            ),
            "position_e_m": _optional_finite(
                self._latest.get("position_east_m")
            ),
            "position_d_m": _optional_finite(
                self._latest.get("position_down_m")
            ),
            "desired_vn_m_s": None,
            "desired_ve_m_s": None,
            "desired_vd_m_s": None,
            "actual_vn_m_s": actual_north,
            "actual_ve_m_s": actual_east,
            "actual_vd_m_s": actual_down,
            "desired_speed_m_s": desired_speed,
            "actual_speed_m_s": actual_speed,
            "cross_track_error_m": cross_track_error,
            "segment_index": leg_index + 1,
            "trajectory_progress": self._flight_last_progress,
            "controller_state": "PX4_MISSION_" + str(self._flight_status or "RUNNING"),
            "mission_state": self._flight_status or "RUNNING",
        }, now, force=force)

    def _set_active_flight_status(self, status, event_type, details):
        if self._active_flight_id is None:
            return
        if self._flight_logger is not None:
            self._flight_logger.record_event(
                self._active_flight_id, event_type, details
            )
            self._flight_logger.set_status(
                self._active_flight_id, status, details
            )
        self._flight_status = status

    def _mark_flight_returning(self, details, event_type):
        if self._active_flight_id is None:
            return
        if self._flight_status != "RETURNING":
            self._set_active_flight_status("RETURNING", event_type, details)
            self.log_message.emit(
                f"{self.vehicle_label}: FLIGHT {self._active_flight_id} RETURNING — {details}"
            )

        session = self._line_tracking_session
        task = self._line_tracking_task
        self._line_tracking_session = None
        self._line_tracking_task = None
        self._line_tracking_status = "RETURNING"
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        if session is not None:
            self._publish_line_tracking_state("RETURNING", details)

    def _finish_active_flight(self, status, reason):
        flight_id = self._active_flight_id
        if flight_id is None:
            return
        elapsed = (
            0.0 if self._flight_started_monotonic is None
            else max(0.0, time.monotonic() - self._flight_started_monotonic)
        )
        if self._flight_logger is not None:
            self._flight_logger.finish_flight(
                flight_id, status, elapsed, reason
            )
        self.log_message.emit(
            f"{self.vehicle_label}: FLIGHT LOG FINISHED — Flight {flight_id} {status}."
        )
        self._active_flight_id = None
        self._flight_started_monotonic = None
        self._flight_status = None
        self._flight_last_sample_monotonic = None
        self._flight_last_progress = None
        self._flight_last_segment_index = None
        self._flight_algorithm = None
        self._waypoint_flight_origin = None
        self._waypoint_flight_path = []
        self._waypoint_flight_target_speeds = []
        self._waypoint_flight_progress_current = 0
        self._waypoint_flight_progress_total = 0

    def _record_nontracking_flight_sample(self, force=False):
        if self._active_flight_id is None:
            return
        now = time.monotonic()
        if (not force and self._flight_last_sample_monotonic is not None
                and now - self._flight_last_sample_monotonic < 0.08):
            return
        actual_n = _optional_finite(self._latest.get("velocity_north_m_s"))
        actual_e = _optional_finite(self._latest.get("velocity_east_m_s"))
        actual_d = _optional_finite(self._latest.get("velocity_down_m_s"))
        actual_speed = (
            None if any(value is None for value in (actual_n, actual_e, actual_d))
            else math.sqrt(actual_n * actual_n + actual_e * actual_e + actual_d * actual_d)
        )
        self._queue_flight_sample({
            "position_n_m": _optional_finite(self._latest.get("position_north_m")),
            "position_e_m": _optional_finite(self._latest.get("position_east_m")),
            "position_d_m": _optional_finite(self._latest.get("position_down_m")),
            "desired_vn_m_s": None,
            "desired_ve_m_s": None,
            "desired_vd_m_s": None,
            "actual_vn_m_s": actual_n,
            "actual_ve_m_s": actual_e,
            "actual_vd_m_s": actual_d,
            "desired_speed_m_s": None,
            "actual_speed_m_s": actual_speed,
            "cross_track_error_m": None,
            "segment_index": self._flight_last_segment_index,
            "trajectory_progress": self._flight_last_progress,
            "controller_state": self._flight_status,
            "mission_state": self._flight_status,
        }, now, force=force)

    def _queue_flight_sample(self, sample, now=None, force=False):
        if self._active_flight_id is None or self._flight_logger is None:
            return
        now = time.monotonic() if now is None else now
        if (not force and self._flight_last_sample_monotonic is not None
                and now - self._flight_last_sample_monotonic < 0.08):
            return
        started = self._flight_started_monotonic or now
        payload = dict(sample)
        payload.update({
            "timestamp_utc": (datetime.now(timezone.utc)
                              .isoformat(timespec="milliseconds")
                              .replace("+00:00", "Z")),
            "elapsed_time_s": max(0.0, now - started),
        })
        self._flight_last_sample_monotonic = now
        self._flight_logger.record_sample(self._active_flight_id, payload)

    def _compute_line_tracking_output(self, current, session):
        if session.get("segment_kind") == "circular_arc":
            return self._compute_circular_arc_tracking_output(current, session)
        result = self._tracking_service.execute(TrackingInput(
            uav_position=current,
            segment_start=session["segment_start"],
            segment_end=session["segment_end"],
            reference_speed_m_s=session["reference_speed_m_s"],
            cross_track_gain_per_m=session["cross_track_gain_per_m"],
        ))
        if not result.is_valid:
            raise RuntimeError(result.error_message or "NCTEF không tính được setpoint.")
        return result

    def _compute_circular_arc_tracking_output(self, current, session):
        center = session["arc_center"]
        radius = session["arc_radius_m"]
        theta_start = session["arc_theta_start_rad"]
        theta_sweep = session["arc_theta_sweep_rad"]
        position_angle = math.atan2(
            current.north_m - center.north_m,
            current.east_m - center.east_m,
        )
        turn_direction = 1.0 if theta_sweep > 0.0 else -1.0
        directed_progress = (
            turn_direction * (position_angle - theta_start)
        ) % (2.0 * math.pi)
        if directed_progress > math.pi:
            directed_progress -= 2.0 * math.pi
        parameter = directed_progress / abs(theta_sweep)
        clamped_parameter = max(0.0, min(1.0, parameter))
        theta = theta_start + turn_direction * abs(theta_sweep) * clamped_parameter
        projection = _arc_point_ned(center, radius, theta)
        tangent = NEDPoint(
            north_m=turn_direction * math.cos(theta),
            east_m=-turn_direction * math.sin(theta),
        )
        normal = NEDPoint(
            north_m=-tangent.east_m,
            east_m=tangent.north_m,
        )
        cross_track = (
            (current.north_m - projection.north_m) * normal.north_m
            + (current.east_m - projection.east_m) * normal.east_m
        )
        projected_uav = NEDPoint(
            north_m=projection.north_m + cross_track * normal.north_m,
            east_m=projection.east_m + cross_track * normal.east_m,
        )
        tangent_target = NEDPoint(
            north_m=projection.north_m + tangent.north_m,
            east_m=projection.east_m + tangent.east_m,
        )
        reference_speed = session["reference_speed_m_s"]
        result = self._tracking_service.execute(TrackingInput(
            uav_position=projected_uav,
            segment_start=projection,
            segment_end=tangent_target,
            reference_speed_m_s=reference_speed,
            cross_track_gain_per_m=session["cross_track_gain_per_m"],
        ))
        if not result.is_valid:
            raise RuntimeError(
                result.error_message or "NCTEF không tính được vận tốc trên cung."
            )
        return replace(
            result,
            segment_length_m=radius * abs(theta_sweep),
            projection_point_g=projection,
            projection_parameter_s=parameter,
            distance_uav_to_line_m=abs(cross_track),
            cross_track_error_m=cross_track,
            path_tangent=tangent,
            path_normal=normal,
            path_heading_rad=math.atan2(tangent.east_m, tangent.north_m),
        )

    def _publish_line_tracking_sample(
        self, state, message, session, current, output, distance_to_endpoint
    ):
        current_altitude = self._latest.get("absolute_altitude_m")
        if current_altitude is None or not math.isfinite(float(current_altitude)):
            current_altitude = 0.0
        current_gps = GeodeticPoint(
            self._latest["lat"], self._latest["lon"], current_altitude
        )
        projection = output.projection_point_g
        q_gps = local_ned_to_geodetic(
            LocalNED(
                projection.north_m - current.north_m,
                projection.east_m - current.east_m,
                0.0,
            ),
            current_gps,
        )
        along_track = (
            output.projection_parameter_s * output.segment_length_m
        )
        confirmed_fraction = None
        if (self._group_tracking_token
                and session.get("segment_kind") not in {"approach", "recovery_transit", "circular_arc"}
                and abs(output.cross_track_error_m) <= self._tracking_capture_radius(session)):
            confirmed_fraction = min(1.0, max(0.0, output.projection_parameter_s))
        self._publish_line_tracking_state(
            state,
            message,
            cross_track_error_m=output.cross_track_error_m,
            along_track_m=along_track,
            confirmed_segment_fraction=confirmed_fraction,
            route_progress=(1.0 if state == "COMPLETED" else self._route_progress(session, along_track)),
            segment_length_m=output.segment_length_m,
            distance_to_endpoint_m=distance_to_endpoint,
            target_altitude_agl_m=session["target_altitude_agl_m"],
            segment_index=session.get("active_segment_index", 0) + 1,
            segment_count=session.get("segment_count", 1),
            segment_type=session.get("segment_kind", "line"),
            route_area_id=session.get("route_area_id"),
            desired_velocity_north_m_s=output.velocity_north_m_s,
            desired_velocity_east_m_s=output.velocity_east_m_s,
            q_latitude_deg=q_gps.latitude_deg,
            q_longitude_deg=q_gps.longitude_deg,
            route_segment_index=(
                session.get("segment_number")
                if session.get("route_tracking")
                and session.get("segment_kind") != "approach"
                else None
            ),
            route_segment_count=session.get("route_segment_count"),
            segment_start_gps=session.get("segment_start_gps"),
            segment_end_gps=session.get("segment_end_gps"),
        )
        if self._active_flight_id is not None:
            segment_index = (
                int(session.get("segment_number", 0))
                if session.get("segment_kind") != "approach" else None
            )
            progress = self._route_progress(session, along_track)
            if state == "COMPLETED":
                progress = 1.0
            self._flight_last_segment_index = segment_index
            if progress is not None:
                self._flight_last_progress = progress
            desired_n = _optional_finite(output.velocity_north_m_s)
            desired_e = _optional_finite(output.velocity_east_m_s)
            desired_d = _optional_finite(output.velocity_down_m_s)
            actual_n = _optional_finite(self._latest.get("velocity_north_m_s"))
            actual_e = _optional_finite(self._latest.get("velocity_east_m_s"))
            actual_d = _optional_finite(self._latest.get("velocity_down_m_s"))
            desired_speed = _speed_3d(desired_n, desired_e, desired_d)
            actual_speed = _speed_3d(actual_n, actual_e, actual_d)
            self._queue_flight_sample({
                "position_n_m": _optional_finite(
                    self._latest.get("position_north_m")
                ),
                "position_e_m": _optional_finite(
                    self._latest.get("position_east_m")
                ),
                "position_d_m": _optional_finite(
                    self._latest.get("position_down_m")
                ),
                "desired_vn_m_s": desired_n,
                "desired_ve_m_s": desired_e,
                "desired_vd_m_s": desired_d,
                "actual_vn_m_s": actual_n,
                "actual_ve_m_s": actual_e,
                "actual_vd_m_s": actual_d,
                "desired_speed_m_s": desired_speed,
                "actual_speed_m_s": actual_speed,
                "cross_track_error_m": _optional_finite(
                    output.cross_track_error_m
                ),
                "segment_index": segment_index,
                "trajectory_progress": progress,
                "controller_state": state,
                "mission_state": self._flight_status or state,
            })

    @staticmethod
    def _route_progress(session, along_track_m):
        total_length = _optional_finite(session.get("route_length_m"))
        if total_length is None or total_length <= 0.0:
            return None
        if session.get("segment_kind") == "approach":
            return 0.0
        current_number = int(session.get("segment_number", 0))
        completed = sum(
            float(segment.get("segment_length_m", 0.0))
            for segment in session.get("segments", ())
            if segment.get("segment_kind") not in {"approach", "recovery_transit"}
            and int(segment.get("segment_number", 0)) < current_number
        )
        current_length = _optional_finite(session.get("segment_length_m")) or 0.0
        current_completed = (0.0 if session.get("segment_kind") == "recovery_transit"
                             else max(0.0, min(current_length, float(along_track_m))))
        return max(0.0, min(1.0, (completed + current_completed) / total_length))

    def _publish_line_tracking_state(self, state, message, **values):
        self._line_tracking_status = state
        payload = {"state": state, "message": str(message), **values}
        if self._group_tracking_token:
            self.group_tracking_state_changed.emit(self._group_tracking_token, payload)
        else:
            self.line_tracking_state_changed.emit(json.dumps(payload, allow_nan=False))

    async def _check_offboard_safety(self, *, tracking_group=False):
        await self._require_live_telemetry()
        mode = self._latest.get("flight_mode")
        if _is_return_flight_mode(mode):
            if (self._offboard_service is not None
                    and self._offboard_service.active):
                return mode
            raise RuntimeError(
                f"PX4 đang ở chế độ Return ({mode}); không thể bắt đầu Offboard."
            )
        if self._latest.get("armed") is not True:
            raise RuntimeError("UAV chưa Armed; Offboard không tự Arm UAV.")
        if self._latest.get("in_air") is not True:
            raise RuntimeError("UAV chưa ở trên không; Offboard không tự Takeoff.")
        if self._latest.get("health_local_ok") is not True:
            raise RuntimeError("PX4 chưa xác nhận local position health.")
        if self._mission_running or self._latest.get("flight_mode") == "MISSION":
            raise RuntimeError("Mission đang chạy; không thể mở Offboard đồng thời.")
        issue = tracking_px4_issue(
            self._latest, self._current_preflight(time.monotonic()),
            require_preflight=tracking_group or self._group_tracking_token is not None,
        )
        if issue:
            raise RuntimeError(issue)
        return mode

    async def _require_offboard_multicopter(self):
        vehicle_type_method = getattr(self._drone, "vehicle_type", None)
        if vehicle_type_method is None:
            raise RuntimeError(
                "Không xác định được loại phương tiện; MAVSDK NED velocity "
                "Offboard chỉ được mở cho multicopter ở Phase 6."
            )
        vehicle_type = await self._maybe_await(vehicle_type_method())
        vehicle_name = getattr(vehicle_type, "name", str(vehicle_type)).upper()
        supported_types = {
            "MULTICOPTER", "GENERICMULTIROTOR", "GENERIC_MULTIROTOR",
            "QUADROTOR", "COAXIAL", "HEXAROTOR", "OCTOROTOR", "TRICOPTER",
        }
        if vehicle_name not in supported_types:
            raise RuntimeError(
                f"PX4 báo loại phương tiện {vehicle_name}; Offboard velocity NED "
                "Phase 6 hiện chỉ hỗ trợ multicopter."
            )

    async def _stop_offboard_before_navigation(self, command_name):
        if self._line_tracking_session is not None:
            await self._end_line_tracking(
                f"Dừng bám đường trước lệnh {command_name}.",
                final_state="STOPPED",
                clear_session=True,
            )
        if self._offboard_service is not None and self._offboard_service.active:
            await self._offboard_service.stop(
                f"Dừng Offboard trước lệnh {command_name}."
            )

    async def _shutdown_offboard(self):
        if self._line_tracking_session is not None:
            try:
                await self._end_line_tracking(
                    "Ứng dụng đang đóng; dừng bám đường và yêu cầu PX4 Hold.",
                    final_state="INTERRUPTED",
                    clear_session=True,
                )
            except Exception as error:
                self.log_message.emit(
                    f"{self.vehicle_label}: Không dừng được line tracking khi đóng ứng dụng: {error}"
                )
        if self._offboard_service is not None:
            try:
                await self._offboard_service.stop(
                    "Ứng dụng đang đóng; dừng Offboard và yêu cầu PX4 Hold."
                )
            except Exception as error:
                self.log_message.emit(
                    f"{self.vehicle_label}: OFFBOARD STOP khi đóng ứng dụng thất bại — {error}"
                )
        if self._active_flight_id is not None:
            self._finish_active_flight(
                "INTERRUPTED",
                "Ứng dụng đóng trước khi có xác nhận kết thúc chuyến bay.",
            )

    def _schedule_offboard_safety_stop(self, reason):
        service = self._offboard_service
        if self._line_tracking_session is not None:
            self._start_background_task(
                self._stop_line_tracking_for_safety(reason)
            )
        elif service is not None and service.active:
            self._start_background_task(self._stop_offboard_for_safety(reason))

    async def _stop_line_tracking_for_safety(self, reason):
        try:
            await self._end_line_tracking(
                reason,
                final_state="FAILED",
                clear_session=True,
            )
        except Exception as error:
            self.log_message.emit(
                f"{self.vehicle_label}: Không dừng được line tracking an toàn: {error}"
            )

    async def _stop_offboard_for_safety(self, reason):
        service = self._offboard_service
        if service is not None and service.active:
            try:
                await service.stop(reason)
            except Exception as error:
                self.log_message.emit(f"{self.vehicle_label}: OFFBOARD SAFETY STOP FAILED — {error}")

    async def _upload_mission(self, mission_definition, signature):
        async def legacy():
            if self._group_mission_token is not None:
                raise RuntimeError("Điều khiển Mission nhóm ở tab Mission trên Bản đồ.")
            return await self._upload_mission_impl(mission_definition, signature)

        await self._run_operation("Upload Mission", legacy)

    async def _upload_mission_impl(self, mission_definition, signature, *, group=False,
                                   airborne_replan=False):
        from mission.mission_service import (
            validate_mission,
        )

        state = await self._read_safety_state()
        await self._require_mission_multicopter()
        if group and self._current_preflight(time.monotonic()) is not True:
            raise RuntimeError("PX4 chưa xác nhận preflight hiện tại.")
        if group and not state["health"].is_local_position_ok:
            raise RuntimeError("PX4 Local position health chưa đạt.")
        if group and state["flight_mode"] == "OFFBOARD":
            raise RuntimeError("PX4 đang ở chế độ Offboard, chưa thể nạp Mission mới.")
        if airborne_replan:
            await self._check_recovery_hold()
        elif state["in_air"]:
            raise RuntimeError("Chỉ Upload Mission mới khi UAV đang ở mặt đất.")
        if state["armed"] and not airborne_replan:
            raise RuntimeError("Disarm UAV trước khi Upload Mission mới.")

        validation_state = {
            "connected": True,
            "health_global_ok": bool(
                state["health"].is_global_position_ok
            ),
            "health_home_ok": bool(state["health"].is_home_position_ok),
            "gps_fix": state["gps_fix"],
            "in_air": state["in_air"],
            "home": state["home"],
            "position": state["position"],
            "flight_mode": state["flight_mode"],
            "px4_status_text": state["px4_status_text"],
            "px4_status_severity": state["px4_status_severity"],
        }
        errors, _warnings = validate_mission(
            mission_definition, validation_state, [], airborne_replan=airborne_replan
        )
        if errors:
            raise RuntimeError("Mission không hợp lệ: " + " ".join(errors))

        if (self._prepared_mission_plan is None
                or self._prepared_signature != signature):
            raise RuntimeError(
                "MissionPlan chưa được tạo cho cấu hình hiện tại."
            )
        return_to_launch = mission_definition["end_action"] == "rtl"
        await self._require_live_telemetry()
        await self._mission.set_return_to_launch_after_mission(
            return_to_launch
        )
        if airborne_replan:
            await self._check_recovery_hold()
        await self._mission.upload_mission(self._prepared_mission_plan)
        if airborne_replan:
            await self._check_recovery_hold()
        if not group:
            self._group_uploaded_signature = None
        self._uploaded_signature = signature
        self._mission_end_action = mission_definition["end_action"]
        self._mission_running = False
        self._mission_paused = False
        return (
            f"PX4 xác nhận Upload thành công: "
            f"{len(mission_definition['waypoints'])} waypoint. "
            + ("UAV đang giữ vị trí." if airborne_replan else "UAV chưa Armed và chưa cất cánh.")
        )

    async def _create_mission_plan(self, mission_definition, signature):
        await self._run_operation(
            "Create MissionPlan",
            lambda: self._prepare_mission_plan(mission_definition, signature),
            requires_sitl=False,
        )

    async def _prepare_mission_plan(self, mission_definition, signature):
        from mission.mission_service import build_mission_plan

        self._prepared_mission_plan = build_mission_plan(mission_definition)
        self._prepared_signature = signature
        return (
            f"Đã tạo MAVSDK MissionPlan với "
            f"{len(mission_definition['waypoints'])} MissionItem; chưa Upload."
        )

    async def _start_mission(self, mission_definition, signature):
        async def legacy():
            if (self._group_mission_token is not None
                    or self._group_uploaded_signature == signature):
                raise RuntimeError("Điều khiển Mission nhóm ở tab Mission trên Bản đồ.")
            return await self._start_mission_impl(mission_definition, signature)

        await self._run_operation("Action Mission", legacy)

    async def _start_mission_impl(self, mission_definition, signature, *, group=False,
                                  airborne_replan=False):
        from mission.mission_service import validate_mission

        if not self._connected:
            raise RuntimeError("UAV chưa kết nối.")
        if not mission_definition.get("waypoints"):
            raise RuntimeError("Mission rỗng.")
        if self._uploaded_signature != signature:
            raise RuntimeError(
                "Cấu hình Mission chưa được Upload hoặc đã thay đổi sau Upload."
            )
        state = await self._read_safety_state()
        await self._require_mission_multicopter()
        if group and self._current_preflight(time.monotonic()) is not True:
            raise RuntimeError("PX4 chưa xác nhận preflight hiện tại.")
        if group and not state["health"].is_local_position_ok:
            raise RuntimeError("PX4 Local position health chưa đạt.")
        if group and state["flight_mode"] == "OFFBOARD":
            raise RuntimeError("PX4 đang ở chế độ Offboard, chưa thể bắt đầu Mission mới.")
        if airborne_replan:
            await self._check_recovery_hold()
        elif group and state["armed"]:
            raise RuntimeError("Disarm UAV trước khi bắt đầu Mission nhóm.")
        if state["in_air"] and not airborne_replan:
            raise RuntimeError(
                "Mission mới chỉ được bắt đầu khi UAV đang ở mặt đất."
            )
        if not await self._telemetry.health_all_ok():
            raise RuntimeError("PX4 health checks chưa đạt.")
        validation_state = {
            "connected": True,
            "health_global_ok": bool(
                state["health"].is_global_position_ok
            ),
            "health_home_ok": bool(state["health"].is_home_position_ok),
            "gps_fix": state["gps_fix"],
            "in_air": state["in_air"],
            "home": state["home"],
            "position": state["position"],
            "flight_mode": state["flight_mode"],
            "px4_status_text": state["px4_status_text"],
            "px4_status_severity": state["px4_status_severity"],
        }
        errors, _warnings = validate_mission(
            mission_definition, validation_state, [], airborne_replan=airborne_replan
        )
        if errors:
            raise RuntimeError("Mission không hợp lệ: " + " ".join(errors))

        if group:
            await self._reset_group_mission_to_first_item(len(mission_definition["waypoints"]))
            if airborne_replan:
                await self._check_recovery_hold()
            else:
                if await self._telemetry.armed() or await self._telemetry.in_air():
                    raise RuntimeError("PX4 phải xác nhận UAV ở mặt đất và Disarmed trước khi Arm.")
                await self._wait_for_group_preflight_before_arm()
        else:
            await self._require_live_telemetry()
        if not state["armed"]:
            await self._action.arm()
            await self._wait_for_state("armed", True, 8.0)
            self.log_message.emit(f"{self.vehicle_label}: ARMED — telemetry xác nhận.")

        self._mission_end_action = mission_definition["end_action"]
        if not group:
            await self._start_waypoint_flight_log(mission_definition)
        try:
            await self._require_live_telemetry()
            await self._mission.start_mission()
            if group:
                await self._confirm_group_mission_takeoff()
        except Exception as error:
            self._finish_active_flight(
                "FAILED", f"PX4 không Start được Waypoint Mission: {error}"
            )
            raise
        self._mission_running = True
        self._mission_paused = False
        self._last_mission_progress = None
        self._waypoint_flight_progress_current = 0
        self._waypoint_flight_progress_total = len(
            mission_definition["waypoints"]
        )
        self._flight_last_segment_index = 1
        self._flight_last_progress = 0.0
        if not group:
            self.mission_state_changed.emit("PX4 đã chấp nhận Start Mission.")
        self.log_message.emit(
            f"{self.vehicle_label}: MISSION START REQUEST ACCEPTED — đang chờ tiến độ PX4."
        )
        if group:
            return ("PX4 xác nhận UAV đang thực hiện Mission mới."
                    if airborne_replan else "PX4 xác nhận UAV đã cất cánh và đang thực hiện Mission.")
        return (
            "PX4 đã chấp nhận Start Mission. Với multicopter, PX4 thực hiện "
            "cất cánh tự động theo Mission; không gửi Action.takeoff riêng."
        )

    async def _reset_group_mission_to_first_item(self, total):
        # PX4 can retain a previous cursor across uploads, including the RTL item.
        await self._mission.set_current_mission_item(0)
        deadline = time.monotonic() + GROUP_MISSION_FIRST_ITEM_TIMEOUT_S
        while True:
            await self._require_live_telemetry()
            progress = await self._mission.mission_progress()
            if progress.current == 0 and progress.total == total:
                self.log_message.emit(
                    f"{self.vehicle_label}: PX4 xác nhận waypoint đầu (0/{total})."
                )
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"PX4 chưa xác nhận waypoint đầu của Mission ({progress.current}/{progress.total}). "
                    "Kiểm tra PX4 và Upload lại."
                )
            await asyncio.sleep(0.25)

    async def _confirm_group_mission_takeoff(self):
        deadline = time.monotonic() + GROUP_MISSION_TAKEOFF_TIMEOUT_S
        while time.monotonic() < deadline:
            await self._require_live_telemetry()
            mode = self._latest.get("flight_mode")
            if mode in {"RTL", "AUTO_RTL", "RETURN_TO_LAUNCH", "LAND", "TERMINATION"}:
                raise RuntimeError(f"PX4 chuyển sang {mode} trong lúc chờ xác nhận cất cánh.")
            if mode == "MISSION" and self._latest.get("in_air") is True:
                return
            if self._latest.get("armed") is False:
                raise RuntimeError("PX4 đã Disarm trong lúc chờ xác nhận cất cánh.")
            await asyncio.sleep(0.25)
        raise RuntimeError("PX4 đã nhận Start nhưng chưa xác nhận UAV cất cánh trong Mission.")

    async def _wait_for_group_preflight_before_arm(self):
        deadline = time.monotonic() + GROUP_MISSION_PREFLIGHT_WAIT_S
        while True:
            await self._require_live_telemetry()
            if self._latest.get("armed") is not False or self._latest.get("in_air") is not False:
                raise RuntimeError("PX4 chưa xác nhận UAV ở mặt đất và Disarmed trước khi Arm.")
            now = time.monotonic()
            preflight = self._current_preflight(now)
            if preflight is True:
                return
            if now >= deadline:
                if preflight is None:
                    raise RuntimeError("Chưa có bản tin preflight PX4 còn mới. Chưa gửi Arm.")
                status = str(self._latest.get("px4_status_text") or "").strip()
                detail = f" PX4 gần nhất: {status}" if status.casefold().startswith("preflight") else ""
                raise RuntimeError(f"PX4 vẫn báo preflight chưa đạt. Chưa gửi Arm.{detail}")
            await asyncio.sleep(0.25)

    async def _pause_mission(self):
        async def legacy():
            if self._group_mission_token is not None:
                raise RuntimeError("Điều khiển Mission nhóm ở tab Mission trên Bản đồ.")
            return await self._pause_mission_impl()

        await self._run_operation("Pause Mission", legacy)

    async def _pause_mission_impl(self):
        await self._require_live_telemetry()
        if not self._mission_running:
            raise RuntimeError("Không có Mission đang chạy để Pause.")
        await self._mission.pause_mission()
        self._mission_running = False
        self._mission_paused = True
        self._record_waypoint_flight_sample(force=True)
        self._set_active_flight_status(
            "PAUSED", "MISSION_PAUSED", "Waypoints Mission được Pause qua Mission API."
        )
        self.mission_state_changed.emit("Mission đã được Pause qua Mission API.")
        return "Mission API đã chấp nhận Pause Mission. UAV có thể vẫn đang bay/giữ vị trí."

    async def _resume_mission(self):
        async def legacy():
            if self._group_mission_token is not None:
                raise RuntimeError("Điều khiển Mission nhóm ở tab Mission trên Bản đồ.")
            return await self._resume_mission_impl()

        await self._run_operation("Resume Mission", legacy)

    async def _resume_mission_impl(self):
        await self._require_live_telemetry()
        if not self._mission_paused:
            raise RuntimeError("Không có Mission đã Pause để tiếp tục.")
        await self._read_safety_state()
        await self._mission.start_mission()
        self._mission_paused = False
        self._mission_running = True
        self._set_active_flight_status(
            "RUNNING", "MISSION_RESUMED", "Waypoints Mission được Resume."
        )
        self.mission_state_changed.emit("Đã gửi yêu cầu Resume Mission.")
        return "PX4 đã chấp nhận tiếp tục Mission."

    async def _stop_mission(self):
        async def legacy():
            if self._group_mission_token is not None:
                raise RuntimeError("Điều khiển Mission nhóm ở tab Mission trên Bản đồ.")
            return await self._stop_mission_impl()

        await self._run_operation("Stop Mission", legacy)

    async def _stop_mission_impl(self):
        await self._require_live_telemetry()
        if not self._mission_running and not self._mission_paused:
            raise RuntimeError("Không có Waypoint Mission để dừng.")

        if self._mission_running:
            await self._mission.pause_mission()
        if await self._telemetry.in_air():
            await self._action.hold()

        self._mission_running = False
        self._mission_paused = False
        reason = "Waypoints Mission dừng theo yêu cầu; PX4 chuyển sang Hold."
        self._record_waypoint_flight_sample(force=True)
        self._finish_active_flight("STOPPED", reason)
        self.mission_state_changed.emit("Mission đã dừng theo yêu cầu; PX4 Hold.")
        return reason

    def _interrupt_group_mission(self, reason):
        if self._group_mission_token and (self._mission_running or self._mission_paused):
            self._mission_running = False
            self._mission_paused = False
            self.group_mission_event.emit(
                self._group_mission_token, "interrupted", 0, 0, reason
            )
            self._group_mission_token = None

    async def _run_operation(self, name, operation, requires_sitl=True, *, publish_result=True):
        if self._operation_busy:
            message = "Một lệnh MAVSDK khác đang được xử lý; hãy đợi kết quả."
            if publish_result:
                self.operation_finished.emit(name, False, message)
            return False, message

        if requires_sitl:
            try:
                self._assert_sitl_control_authorized()
            except RuntimeError as error:
                message = str(error)
                self.log_message.emit(
                    f"{self.vehicle_label}: {name.upper()} BLOCKED — {message}"
                )
                if publish_result:
                    self.operation_finished.emit(name, False, message)
                return False, message

        self._operation_busy = True
        self.log_message.emit(f"{self.vehicle_label}: {name.upper()} — đang kiểm tra trạng thái.")
        try:
            result = await operation()
        except Exception as error:
            message = str(error)
            self.log_message.emit(f"{self.vehicle_label}: {name.upper()} FAILED — {message}")
            if publish_result:
                self.operation_finished.emit(name, False, message)
            return False, message
        else:
            self.log_message.emit(f"{self.vehicle_label}: {name.upper()} — {result}")
            if publish_result:
                self.operation_finished.emit(name, True, result)
            return True, result
        finally:
            self._operation_busy = False

    async def _wait_for_state(self, key, expected, timeout_s):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            actual = await self._telemetry.armed() if key == "armed" else (
                await self._telemetry.in_air()
            )
            if bool(actual) is bool(expected):
                return
            await asyncio.sleep(0.25)
        raise TimeoutError(f"Telemetry chưa xác nhận {key}={expected}.")

    async def _mark_disconnected(self, reason):
        if self._disconnect_reported:
            return
        self._disconnect_reported = True
        if self._line_tracking_session is not None:
            try:
                await self._end_line_tracking(
                    f"Mất kết nối/telemetry ({reason}); dừng bám đường.",
                    final_state="DISCONNECTED",
                    clear_session=True,
                )
            except Exception as error:
                self.log_message.emit(
                    f"{self.vehicle_label}: Không dừng được line tracking khi mất kết nối: {error}"
                )
        if self._active_flight_id is not None:
            self._finish_active_flight(
                "INTERRUPTED",
                f"Mất kết nối trước khi xác nhận kết thúc: {reason}",
            )
        if self._offboard_service is not None and self._offboard_service.active:
            try:
                await self._offboard_service.stop(
                    f"Kết nối/telemetry bị mất ({reason}); dừng Offboard để PX4 Hold."
                )
            except Exception as error:
                self.log_message.emit(
                    f"{self.vehicle_label}: Không xác nhận được Offboard stop khi mất kết nối: {error}"
                )
        self._connected = False
        self.set_sitl_control_authorized(False)
        self._uploaded_signature = None
        self._group_uploaded_signature = None
        self._group_mission_token = None
        self._group_tracking_token = None
        self._mission_running = False
        self._mission_paused = False
        # Giữ mẫu nhận gần nhất nhưng đánh dấu disconnected/stale để UI không
        # biến dữ liệu cuối thành một phép đo mới hoặc xóa mất chẩn đoán hữu ích.
        self._publish_latest(immediate=True)
        self.connection_changed.emit(False, reason)
        self.mission_state_changed.emit(
            "Trạng thái Mission chưa rõ do mất kết nối; không tự động tiếp tục."
        )
        self.log_message.emit(f"{self.vehicle_label}: DISCONNECTED — {reason}")
        current_task = asyncio.current_task()
        for task in tuple(self._tasks):
            if task is not current_task:
                task.cancel()
        mavsdk = self._mavsdk
        self._mavsdk = None
        self._drone = None
        self._action = None
        self._telemetry = None
        self._mission = None
        self._offboard_service = None
        self._velocity_ned_yaw_type = None
        self._position_ned_yaw_type = None
        self.offboard_state_changed.emit(
            "DISCONNECTED", "Offboard không còn gắn với phiên kết nối hiện tại."
        )
        self._publish_line_tracking_state(
            "DISCONNECTED", "Line tracking không còn gắn với phiên kết nối hiện tại."
        )
        if mavsdk is not None:
            mavsdk.destroy()

    async def _disconnect(self):
        if not self._connected:
            self.connection_changed.emit(False, "Đã ngắt kết nối.")
            return
        await self._mark_disconnected("Đã ngắt kết nối theo yêu cầu người dùng.")
        for task in tuple(self._tasks):
            task.cancel()
        self._tasks.clear()
        self._mavsdk = None
        self._drone = None
        self._action = None
        self._telemetry = None
        self._mission = None


def _finite_command(label, value):
    if isinstance(value, bool):
        raise ValueError(f"{label} phải là số hữu hạn.")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} phải là số hữu hạn.") from error
    if not math.isfinite(numeric):
        raise ValueError(f"{label} phải là số hữu hạn.")
    return numeric


def _optional_finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def _speed_3d(north_m_s, east_m_s, down_m_s):
    if any(value is None for value in (north_m_s, east_m_s, down_m_s)):
        return None
    return math.sqrt(
        north_m_s * north_m_s
        + east_m_s * east_m_s
        + down_m_s * down_m_s
    )


def _is_return_flight_mode(mode):
    if mode is None:
        return False
    normalized = str(mode).strip().upper().replace("-", "_").replace(" ", "_")
    return normalized in {
        "RTL", "AUTO_RTL", "RETURN_TO_LAUNCH", "AUTO_RETURN_TO_LAUNCH",
        "RETURN", "AUTO_RETURN",
    }


def _point_distance(first, second):
    return math.hypot(
        first.north_m - second.north_m,
        first.east_m - second.east_m,
    )


def _arc_point_ned(center, radius_m, theta_rad):
    return NEDPoint(
        north_m=center.north_m + radius_m * math.sin(theta_rad),
        east_m=center.east_m + radius_m * math.cos(theta_rad),
    )


def _route_turn_angle_degrees(previous, following):
    first = previous.get("segment_end_tangent")
    second = following.get("segment_start_tangent")
    if first is None:
        first = _unit_segment_direction(
            previous["segment_start"], previous["segment_end"]
        )
    if second is None:
        second = _unit_segment_direction(
            following["segment_start"], following["segment_end"]
        )
    cosine = (
        first.north_m * second.north_m
        + first.east_m * second.east_m
    )
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _unit_segment_direction(start, end):
    delta_north = end.north_m - start.north_m
    delta_east = end.east_m - start.east_m
    length = math.hypot(delta_north, delta_east)
    if length <= 0.0:
        raise ValueError("Không xác định được tangent của segment tuyến.")
    return NEDPoint(delta_north / length, delta_east / length)

