"""Coordinate conversion helpers for the small local SAR operating area.

Geodetic altitude inputs and origins are AMSL. Local vectors use NED metres;
planner XY uses EN metres (X=East, Y=North).
"""

from dataclasses import dataclass
from enum import Enum
import math


EARTH_RADIUS_M = 6_371_000.0
_POLAR_COS_EPSILON = 1e-12


class OriginMode(str, Enum):
    SIM_HOME = "SIM_HOME"
    VEHICLE_START = "VEHICLE_START"
    FIXED_MAP_ORIGIN = "FIXED_MAP_ORIGIN"


@dataclass(frozen=True)
class GeodeticPoint:
    """WGS84 latitude/longitude and absolute altitude in metres AMSL."""

    latitude_deg: float
    longitude_deg: float
    altitude_amsl_m: float

    def __post_init__(self):
        latitude = _finite_number("latitude", self.latitude_deg)
        longitude = _finite_number("longitude", self.longitude_deg)
        altitude = _finite_number("altitude_amsl_m", self.altitude_amsl_m)
        if not -90.0 <= latitude <= 90.0:
            raise ValueError("Latitude must be between -90 and 90 degrees.")
        if not -180.0 <= longitude <= 180.0:
            raise ValueError("Longitude must be between -180 and 180 degrees.")
        object.__setattr__(self, "latitude_deg", latitude)
        object.__setattr__(self, "longitude_deg", longitude)
        object.__setattr__(self, "altitude_amsl_m", altitude)


@dataclass(frozen=True)
class LocalNED:
    """Local position in metres: North, East, Down; Down is positive."""

    north_m: float
    east_m: float
    down_m: float

    def __post_init__(self):
        for name in ("north_m", "east_m", "down_m"):
            object.__setattr__(self, name, _finite_number(name, getattr(self, name)))


def resolve_origin(
    mode,
    *,
    sim_home=None,
    vehicle_start=None,
    fixed_map_origin=None,
):
    """Resolve an origin explicitly; never silently substitute another mode."""
    try:
        selected_mode = OriginMode(mode)
    except (TypeError, ValueError) as error:
        choices = ", ".join(item.value for item in OriginMode)
        raise ValueError(f"Unknown origin mode; choose one of: {choices}.") from error

    candidates = {
        OriginMode.SIM_HOME: sim_home,
        OriginMode.VEHICLE_START: vehicle_start,
        OriginMode.FIXED_MAP_ORIGIN: fixed_map_origin,
    }
    origin = candidates[selected_mode]
    if not isinstance(origin, GeodeticPoint):
        raise ValueError(
            f"Origin for {selected_mode.value} is unavailable or invalid."
        )
    return origin


def geodetic_to_local_ned(point, origin):
    """Project a WGS84 point to a local tangent plane anchored at ``origin``.

    The equirectangular projection is intended for the project's small search
    areas. Easting wraps longitude across the antimeridian. Down is
    ``origin altitude AMSL - point altitude AMSL``.
    """
    _require_geodetic(point, "point")
    _require_geodetic(origin, "origin")
    cosine_latitude = math.cos(math.radians(origin.latitude_deg))
    if abs(cosine_latitude) < _POLAR_COS_EPSILON:
        raise ValueError("Local EN projection is undefined at the poles.")

    delta_longitude = (
        (point.longitude_deg - origin.longitude_deg + 180.0) % 360.0
    ) - 180.0
    north = EARTH_RADIUS_M * math.radians(
        point.latitude_deg - origin.latitude_deg
    )
    east = (
        EARTH_RADIUS_M
        * cosine_latitude
        * math.radians(delta_longitude)
    )
    down = origin.altitude_amsl_m - point.altitude_amsl_m
    return LocalNED(north, east, down)


def local_ned_to_geodetic(position, origin):
    """Convert local NED metres to WGS84 with absolute altitude in AMSL."""
    if not isinstance(position, LocalNED):
        raise TypeError("position must be a LocalNED instance.")
    _require_geodetic(origin, "origin")
    cosine_latitude = math.cos(math.radians(origin.latitude_deg))
    if abs(cosine_latitude) < _POLAR_COS_EPSILON:
        raise ValueError("Local EN projection is undefined at the poles.")

    latitude = origin.latitude_deg + math.degrees(
        position.north_m / EARTH_RADIUS_M
    )
    if not -90.0 <= latitude <= 90.0:
        raise ValueError("NED position projects beyond the valid latitude range.")
    longitude = origin.longitude_deg + math.degrees(
        position.east_m / (EARTH_RADIUS_M * cosine_latitude)
    )
    longitude = ((longitude + 180.0) % 360.0) - 180.0
    altitude = origin.altitude_amsl_m - position.down_m
    return GeodeticPoint(latitude, longitude, altitude)


def enu_to_ned(east_m, north_m, up_m):
    """Reorder an ENU vector as NED and invert its vertical axis."""
    return LocalNED(
        _finite_number("north_m", north_m),
        _finite_number("east_m", east_m),
        -_finite_number("up_m", up_m),
    )


def ned_to_enu(position):
    """Reorder a NED vector as ENU and invert its vertical axis."""
    if not isinstance(position, LocalNED):
        raise TypeError("position must be a LocalNED instance.")
    return position.east_m, position.north_m, -position.down_m


def planner_xy_to_ned(x_east_m, y_north_m, down_m=0.0):
    """Map planner local XY (X=East, Y=North) into the NED vector order."""
    return LocalNED(
        _finite_number("y_north_m", y_north_m),
        _finite_number("x_east_m", x_east_m),
        _finite_number("down_m", down_m),
    )


def ned_to_planner_xy(position):
    """Map a NED vector to planner XY (X=East, Y=North)."""
    if not isinstance(position, LocalNED):
        raise TypeError("position must be a LocalNED instance.")
    return position.east_m, position.north_m


def _require_geodetic(value, name):
    if not isinstance(value, GeodeticPoint):
        raise TypeError(f"{name} must be a GeodeticPoint instance.")


def _finite_number(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number.")
    return result
