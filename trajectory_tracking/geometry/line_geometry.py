"""Robust 2D line geometry in local North/East coordinates."""

from dataclasses import dataclass
import math

from ..models.tracking_data import LineEquation, NEDPoint


MIN_SEGMENT_LENGTH_M = 1e-9


@dataclass(frozen=True)
class Projection:
    """Orthogonal projection onto the infinite line through A and B."""

    point_g: NEDPoint
    parameter_s: float
    along_track_m: float
    cross_track_error_m: float
    distance_m: float


@dataclass(frozen=True)
class LineGeometry:
    start: NEDPoint
    end: NEDPoint
    delta_north_m: float
    delta_east_m: float
    length_m: float
    tangent: NEDPoint
    normal: NEDPoint
    heading_rad: float
    equation: LineEquation

    def project(self, point):
        if not isinstance(point, NEDPoint):
            raise ValueError("Projection point must be an NEDPoint.")
        relative_north = point.north_m - self.start.north_m
        relative_east = point.east_m - self.start.east_m
        along_track = (
            relative_north * self.tangent.north_m
            + relative_east * self.tangent.east_m
        )
        cross_track = (
            relative_north * self.normal.north_m
            + relative_east * self.normal.east_m
        )
        projected = NEDPoint(
            north_m=(
                self.start.north_m + along_track * self.tangent.north_m
            ),
            east_m=(
                self.start.east_m + along_track * self.tangent.east_m
            ),
        )
        distance = math.hypot(
            point.north_m - projected.north_m,
            point.east_m - projected.east_m,
        )
        return Projection(
            point_g=projected,
            parameter_s=along_track / self.length_m,
            along_track_m=along_track,
            cross_track_error_m=cross_track,
            distance_m=distance,
        )


def build_line_geometry(start, end, minimum_length_m=MIN_SEGMENT_LENGTH_M):
    """Build line equation, unit tangent/normal, and bearing from A to B."""
    if not isinstance(start, NEDPoint) or not isinstance(end, NEDPoint):
        raise ValueError("Line endpoints must be NEDPoint instances.")
    if (isinstance(minimum_length_m, bool)
            or not isinstance(minimum_length_m, (int, float))
            or not math.isfinite(minimum_length_m)
            or minimum_length_m <= 0.0):
        raise ValueError("Minimum segment length must be finite and positive.")

    delta_north = end.north_m - start.north_m
    delta_east = end.east_m - start.east_m
    length = math.hypot(delta_north, delta_east)
    if length <= minimum_length_m:
        raise ValueError("Segment AB is zero-length or too short to track.")

    tangent = NEDPoint(delta_north / length, delta_east / length)
    normal = NEDPoint(-tangent.east_m, tangent.north_m)
    constant = -(
        normal.north_m * start.north_m
        + normal.east_m * start.east_m
    )
    equation = LineEquation(
        normal_north=normal.north_m,
        normal_east=normal.east_m,
        constant_m=constant,
        start=start,
        direction_north_m=delta_north,
        direction_east_m=delta_east,
    )
    return LineGeometry(
        start=start,
        end=end,
        delta_north_m=delta_north,
        delta_east_m=delta_east,
        length_m=length,
        tangent=tangent,
        normal=normal,
        heading_rad=_wrap_pi(math.atan2(tangent.east_m, tangent.north_m)),
        equation=equation,
    )


def build_cartesian_line_equation(
    start,
    end,
    coordinate_origin,
    vertical_tolerance_m=MIN_SEGMENT_LENGTH_M,
):
    """Express a line as y=a*x+b (or x=c) in an origin-relative EN frame.

    Coordinates are translated so ``coordinate_origin`` is (x=0, y=0), with
    x=East and y=North. The returned parametric direction is A-to-B and uses
    an unbounded parameter s in R.
    """
    if (not isinstance(start, NEDPoint)
            or not isinstance(end, NEDPoint)
            or not isinstance(coordinate_origin, NEDPoint)):
        raise ValueError("Line endpoints and coordinate origin must be NEDPoint instances.")
    if (isinstance(vertical_tolerance_m, bool)
            or not isinstance(vertical_tolerance_m, (int, float))
            or not math.isfinite(vertical_tolerance_m)
            or vertical_tolerance_m <= 0.0):
        raise ValueError("Vertical tolerance must be finite and positive.")

    x_a = start.east_m - coordinate_origin.east_m
    y_a = start.north_m - coordinate_origin.north_m
    x_b = end.east_m - coordinate_origin.east_m
    y_b = end.north_m - coordinate_origin.north_m
    delta_x = x_b - x_a
    delta_y = y_b - y_a

    if math.hypot(delta_x, delta_y) <= vertical_tolerance_m:
        raise ValueError("Segment AB is zero-length or too short to describe.")

    parametric = {
        "start_x_m": x_a,
        "start_y_m": y_a,
        "direction_x_m": delta_x,
        "direction_y_m": delta_y,
    }
    if abs(delta_x) <= vertical_tolerance_m:
        return {
            "form": "vertical",
            "c_m": (x_a + x_b) / 2.0,
            **parametric,
        }

    slope = delta_y / delta_x
    intercept = y_a - slope * x_a
    return {
        "form": "slope_intercept",
        "a": slope,
        "b_m": intercept,
        **parametric,
    }


def _wrap_pi(angle):
    return (angle + math.pi) % (2.0 * math.pi) - math.pi
