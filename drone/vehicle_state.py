"""Chuẩn hóa snapshot telemetry MAVSDK dùng chung giữa worker và GUI."""

from dataclasses import asdict, dataclass, fields
from enum import Enum
import math


class PositionSource(str, Enum):
    UNKNOWN = "UNKNOWN"
    OFFLINE_SIMULATION = "OFFLINE_SIMULATION"
    PX4_SITL = "PX4_SITL"
    REAL_UAV = "REAL_UAV"


def tracking_px4_issue(state, preflight_ok, *, require_preflight=True):
    """Keep failsafe and active preflight failures blocking fleet tracking."""
    status = str(state.get("px4_status_text") or "").strip()
    severity = str(state.get("px4_status_severity") or "").upper()
    normalized = status.casefold()
    if ("failsafe active" in normalized or "failsafe activated" in normalized
            or state.get("flight_mode") == "TERMINATION"):
        return "PX4 đang ở Failsafe/Termination."
    preflight_status = normalized.startswith("preflight")
    if require_preflight and preflight_ok is not True:
        if preflight_ok is False:
            detail = f" · {status}" if preflight_status else ""
            return f"PX4 chưa đạt preflight ở chế độ hiện tại{detail}."
        return "Chưa có bản tin preflight PX4 còn mới."
    if require_preflight and state.get("px4_preflight_warning_pending") is True:
        detail = f" · {status}" if preflight_status else ""
        return f"Chờ PX4 xác nhận lại preflight sau cảnh báo mới{detail}"
    if severity in {"CRITICAL", "ALERT", "EMERGENCY"}:
        if not (require_preflight and preflight_status and preflight_ok is True):
            return f"PX4 báo {severity}: {status or 'chưa rõ nguyên nhân'}"
    return ""


@dataclass(frozen=True)
class VehicleState:
    """Trạng thái UAV mới nhất và thông tin freshness của telemetry.

    ``timestamp_utc`` là thời điểm ứng dụng nhận mẫu navigation NED gần nhất.
    ``telemetry_age_s`` được tính bằng đồng hồ monotonic để không bị ảnh hưởng
    nếu đồng hồ hệ thống thay đổi.
    """

    connected: bool = False
    source_type: str = PositionSource.UNKNOWN.value
    system_id: int | None = None
    armed: bool | None = None
    in_air: bool | None = None
    flight_mode: str | None = None
    lat: float | None = None
    lon: float | None = None
    relative_altitude_m: float | None = None
    absolute_altitude_m: float | None = None
    position_north_m: float | None = None
    position_east_m: float | None = None
    position_down_m: float | None = None
    velocity_north_m_s: float | None = None
    velocity_east_m_s: float | None = None
    velocity_down_m_s: float | None = None
    ground_speed_m_s: float | None = None
    battery_percent: float | None = None
    battery_voltage_v: float | None = None
    battery_current_a: float | None = None
    battery_timestamp_utc: str | None = None
    offboard_setpoint_updates: int | None = None
    gps_fix: str | None = None
    gps_satellites: int | None = None
    health_global_ok: bool | None = None
    health_home_ok: bool | None = None
    health_local_ok: bool | None = None
    heading_deg: float | None = None
    home_lat: float | None = None
    home_lon: float | None = None
    home_absolute_altitude_m: float | None = None
    px4_status_text: str | None = None
    px4_status_severity: str | None = None
    px4_preflight_ok: bool | None = None
    px4_preflight_warning_pending: bool = False
    timestamp_utc: str | None = None
    gps_timestamp_utc: str | None = None
    telemetry_age_s: float | None = None
    telemetry_stale: bool = True

    @classmethod
    def from_mapping(cls, values):
        """Tạo state ổn định, bỏ các key nội bộ không thuộc schema public."""
        known_fields = {field.name for field in fields(cls)}
        return cls(**{
            key: value
            for key, value in values.items()
            if key in known_fields
        })

    def to_dict(self):
        """Trả snapshot tương thích với các Qt signal đang nhận dictionary."""
        snapshot = asdict(self)
        for key, value in snapshot.items():
            if isinstance(value, float) and not math.isfinite(value):
                snapshot[key] = None
        return snapshot
