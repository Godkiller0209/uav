"""Chuẩn hóa snapshot telemetry MAVSDK dùng chung giữa worker và GUI."""

from dataclasses import asdict, dataclass, fields
from enum import Enum
import math


class PositionSource(str, Enum):
    UNKNOWN = "UNKNOWN"
    OFFLINE_SIMULATION = "OFFLINE_SIMULATION"
    PX4_SITL = "PX4_SITL"
    REAL_UAV = "REAL_UAV"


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
    timestamp_utc: str | None = None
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
