"""SI-unit data models for the planar NCTEF controller."""

from dataclasses import asdict, dataclass
import math


@dataclass(frozen=True)
class NEDPoint:
    """A horizontal point or vector in local NED order, in metres."""

    north_m: float
    east_m: float

    def __post_init__(self):
        object.__setattr__(self, "north_m", _finite("north_m", self.north_m))
        object.__setattr__(self, "east_m", _finite("east_m", self.east_m))

    @classmethod
    def from_mapping(cls, value, label):
        if not isinstance(value, dict):
            raise ValueError(f"{label} must be an object with north_m/east_m.")
        return cls(
            north_m=_finite(f"{label}.north_m", value.get("north_m")),
            east_m=_finite(f"{label}.east_m", value.get("east_m")),
        )


@dataclass(frozen=True)
class LineEquation:
    """Normalized general and parametric equation of an infinite line."""

    normal_north: float
    normal_east: float
    constant_m: float
    start: NEDPoint
    direction_north_m: float
    direction_east_m: float

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class TrackingInput:
    """One offline NCTEF calculation request, expressed in local NED metres."""

    uav_position: NEDPoint
    segment_start: NEDPoint
    segment_end: NEDPoint
    reference_speed_m_s: float
    cross_track_gain_per_m: float

    def __post_init__(self):
        for name in ("uav_position", "segment_start", "segment_end"):
            if not isinstance(getattr(self, name), NEDPoint):
                raise ValueError(f"{name} must be an NEDPoint.")
        speed = _finite("reference_speed_m_s", self.reference_speed_m_s)
        gain = _finite("cross_track_gain_per_m", self.cross_track_gain_per_m)
        if speed <= 0.0:
            raise ValueError("V_ref must be greater than 0 m/s.")
        if gain < 0.0:
            raise ValueError("k_e must be greater than or equal to 0 m^-1.")
        object.__setattr__(self, "reference_speed_m_s", speed)
        object.__setattr__(self, "cross_track_gain_per_m", gain)

    @classmethod
    def from_mapping(cls, value):
        if not isinstance(value, dict):
            raise ValueError("Tracking input must be a JSON object.")
        return cls(
            uav_position=NEDPoint.from_mapping(
                value.get("uav_position"), "uav_position"
            ),
            segment_start=NEDPoint.from_mapping(
                value.get("segment_start"), "segment_start"
            ),
            segment_end=NEDPoint.from_mapping(
                value.get("segment_end"), "segment_end"
            ),
            reference_speed_m_s=_finite(
                "reference_speed_m_s", value.get("reference_speed_m_s")
            ),
            cross_track_gain_per_m=_finite(
                "cross_track_gain_per_m", value.get("cross_track_gain_per_m")
            ),
        )


@dataclass(frozen=True)
class TrackingOutput:
    """NCTEF result; vector components use North/East order and SI units."""

    is_valid: bool
    error_message: str | None = None
    line_equation: LineEquation | None = None
    segment_length_m: float | None = None
    projection_point_g: NEDPoint | None = None
    projection_parameter_s: float | None = None
    distance_uav_to_line_m: float | None = None
    cross_track_error_m: float | None = None
    path_tangent: NEDPoint | None = None
    path_normal: NEDPoint | None = None
    path_heading_rad: float | None = None
    correction_angle_rad: float | None = None
    desired_heading_rad: float | None = None
    velocity_tangent_m_s: float | None = None
    velocity_normal_m_s: float | None = None
    velocity_tangent_vector: NEDPoint | None = None
    velocity_normal_vector: NEDPoint | None = None
    velocity_north_m_s: float | None = None
    velocity_east_m_s: float | None = None
    velocity_down_m_s: float | None = None
    velocity_magnitude_m_s: float | None = None

    @classmethod
    def invalid(cls, message):
        return cls(is_valid=False, error_message=str(message))

    def to_dict(self):
        return asdict(self)


def _finite(label, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number.")
    return result
