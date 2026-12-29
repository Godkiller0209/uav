"""Validate saved polygonal spiral geometry and adapt it for path tracking.

The planner's stored line and circular arc equations and JSON schema remain the
source of truth. This module creates an in-memory horizontal NED view for later
tracking; it does not invent altitude or write normalized data back to JSON.
"""

from dataclasses import dataclass
import math

from .coordinate_transform import LocalNED, planner_xy_to_ned


_EARTH_RADIUS_M = 6_371_000.0
_POSITION_TOLERANCE_M = 0.03
_GEOMETRY_TOLERANCE_M = 1e-5


@dataclass(frozen=True)
class LineEquation:
    """The saved first-degree equation in planner coordinates (East, North)."""

    form: str
    slope: float | None = None
    intercept_m: float | None = None
    east_constant_m: float | None = None


@dataclass(frozen=True)
class CircularArcEquation:
    """Analytic circular arc in the planner's East/North frame."""

    form: str
    center_east_m: float
    center_north_m: float
    radius_m: float
    theta_start_rad: float
    theta_sweep_rad: float


@dataclass(frozen=True)
class PathSegment:
    """A line or circular arc in horizontal NED coordinates.

    ``start_ned_m`` and ``end_ned_m`` are offsets from the UAV GPS origin
    recorded when the route was generated. Their Down component is zero only
    because this is a horizontal path representation; the trajectory JSON has
    no altitude datum or target altitude.
    """

    index: int
    kind: str
    layer_index: int
    start_ned_m: LocalNED
    end_ned_m: LocalNED
    length_m: float
    tangent_north: float
    tangent_east: float
    equation: LineEquation | CircularArcEquation
    center_ned_m: LocalNED | None = None
    radius_m: float | None = None
    theta_start_rad: float | None = None
    theta_sweep_rad: float | None = None


@dataclass(frozen=True)
class AdaptedPolygonalSpiral:
    """Validated path segments plus the origins needed to interpret them."""

    area_id: str
    area_name: str
    start_source: str | None
    local_frame_origin_gps: tuple[float, float]
    uav_origin_gps: tuple[float, float]
    horizontal_frame: str
    vertical_reference: str
    segments: tuple[PathSegment, ...]


def adapt_polygonal_spiral(trajectory, expected_area_id=None):
    """Validate a saved/generated Polygonal Spiral and return NED path data.

    The planner stores absolute GPS and local EN coordinates, plus each
    segment's equation relative to the generation-time UAV origin. The
    adapter checks those representations against each other, verifies segment
    order/continuity, then maps planner X=East/Y=North to NED North/East.
    """
    _require_mapping(trajectory, "Quỹ đạo")
    if trajectory.get("algorithm") != "inward_polygonal_spiral":
        raise ValueError("Quỹ đạo không phải Polygonal Inward Spiral.")
    if trajectory.get("area_type") != "convex_polygon":
        raise ValueError("Quỹ đạo phải được tạo từ polygon lồi.")
    if trajectory.get("projection") != "local_equirectangular":
        raise ValueError("Quỹ đạo dùng phép chiếu không được hỗ trợ.")

    area_id = trajectory.get("area_id")
    if not isinstance(area_id, str) or not area_id.strip():
        raise ValueError("Quỹ đạo thiếu area_id hợp lệ.")
    if expected_area_id is not None and area_id != expected_area_id:
        raise ValueError("area_id của quỹ đạo không khớp khu vực đang chọn.")
    area_name = trajectory.get("area_name")
    if not isinstance(area_name, str) or not area_name.strip():
        raise ValueError("Quỹ đạo thiếu area_name hợp lệ.")

    local_origin = _gps_point(
        trajectory.get("local_frame_origin"), "Gốc local_frame_origin"
    )
    uav_frame = _require_mapping(
        trajectory.get("uav_relative_frame"), "uav_relative_frame"
    )
    if _integer(uav_frame.get("schema_version"),
                "uav_relative_frame schema_version", minimum=1) != 1:
        raise ValueError("Phiên bản uav_relative_frame không được hỗ trợ.")
    if (uav_frame.get("origin_type") != "uav_position_at_generation"
            or uav_frame.get("x_axis") != "east"
            or uav_frame.get("y_axis") != "north"
            or uav_frame.get("units") != "m"
            or uav_frame.get("projection") != "local_equirectangular"):
        raise ValueError("Metadata hệ tọa độ UAV-relative không hợp lệ.")
    uav_origin = _gps_point(uav_frame.get("origin_gps"), "Gốc UAV")

    saved_uav_position = trajectory.get("uav_position")
    if saved_uav_position is not None:
        saved_uav_origin = _gps_point(saved_uav_position, "uav_position")
        if _gps_distance_m(saved_uav_origin, uav_origin) > _POSITION_TOLERANCE_M:
            raise ValueError(
                "uav_position không khớp gốc uav_relative_frame.origin_gps."
            )

    if trajectory.get("orientation") != "counterclockwise":
        raise ValueError("Chiều quỹ đạo Polygonal Spiral không được hỗ trợ.")
    if _integer(trajectory.get("geometry_order"),
                "geometry_order", minimum=1) != 1:
        raise ValueError("Quỹ đạo phải chứa hình học bậc nhất.")
    smoothing_radius_m = _nonnegative_number(
        trajectory.get("smoothing_radius_m", 0.0), "smoothing_radius_m"
    )
    if _integer(trajectory.get("discontinuity_count"),
                "discontinuity_count", minimum=0) != 0:
        raise ValueError("Quỹ đạo khai báo có điểm đứt.")
    _positive_number(trajectory.get("spacing_m"), "spacing_m")

    layers = trajectory.get("layers")
    if not isinstance(layers, list) or len(layers) < 2:
        raise ValueError("Quỹ đạo phải có ít nhất hai lớp offset.")
    start_layer_index = _integer(
        trajectory.get("start_layer_index"), "start_layer_index", minimum=0
    )
    if start_layer_index >= len(layers):
        raise ValueError("start_layer_index nằm ngoài danh sách layers.")
    start_vertex_index = _integer(
        trajectory.get("start_vertex_index"),
        "start_vertex_index",
        minimum=0,
    )
    _validate_layers(layers, local_origin, start_vertex_index)

    segments = trajectory.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ValueError("Quỹ đạo không có segment để bám theo.")
    terminal_indices = [
        index for index, segment in enumerate(segments)
        if isinstance(segment, dict)
        and segment.get("type") == "terminal_transition"
    ]
    terminal_center = None
    if terminal_indices:
        if len(terminal_indices) != 1 or terminal_indices[0] != len(segments) - 1:
            raise ValueError(
                "Đoạn terminal_transition phải xuất hiện đúng một lần ở cuối tuyến."
            )
        terminal_center = _trajectory_point(
            trajectory.get("terminal_center"), len(segments), "terminal_center"
        )
        _validate_gps_matches_local(
            terminal_center, local_origin, len(segments), "terminal_center"
        )
        final_layer_vertices = [
            _trajectory_point(vertex, len(layers), f"vertex {index + 1}")
            for index, vertex in enumerate(layers[-1]["vertices"])
        ]
        expected_center = _polygon_centroid_xy(final_layer_vertices)
        _require_pair_close(
            (terminal_center["x_m"], terminal_center["y_m"]),
            expected_center,
            _POSITION_TOLERANCE_M,
            "terminal_center không phải trọng tâm của lớp offset cuối.",
        )
    elif (trajectory.get("terminal_center") is not None
            or trajectory.get("terminal_transition_details") is not None):
        raise ValueError(
            "Metadata đoạn vào tâm không khớp danh sách segments."
        )

    trajectory_start_point = _trajectory_point(
        trajectory.get("start_point"), 1, "start_point"
    )
    _validate_gps_matches_local(
        trajectory_start_point, local_origin, 1, "start_point"
    )

    local_uav_origin = _project_gps(uav_origin, local_origin)
    path_segments = []
    previous_end = None
    total_length = 0.0
    for expected_index, raw_segment in enumerate(segments, start=1):
        segment = _require_mapping(raw_segment, f"Segment {expected_index}")
        index = _integer(segment.get("index"), "index", minimum=1)
        if index != expected_index:
            raise ValueError(
                f"Thứ tự segment sai: vị trí {expected_index} có index {index}."
            )
        kind = segment.get("type")
        if kind not in {
            "boundary_scan", "transition", "terminal_transition", "circular_arc"
        }:
            raise ValueError(f"Segment {index} có type không hỗ trợ.")
        layer_index = _integer(
            segment.get("layer_index"), f"segment {index} layer_index", minimum=0
        )
        if layer_index >= len(layers):
            raise ValueError(f"Segment {index} tham chiếu layer không tồn tại.")

        start_point = _trajectory_point(segment.get("start"), index, "start")
        end_point = _trajectory_point(segment.get("end"), index, "end")
        _validate_gps_matches_local(start_point, local_origin, index, "start")
        _validate_gps_matches_local(end_point, local_origin, index, "end")
        if kind == "terminal_transition":
            if layer_index != len(layers) - 1:
                raise ValueError(
                    f"Segment {index} terminal_transition không thuộc lớp cuối."
                )
            _require_pair_close(
                (end_point["x_m"], end_point["y_m"]),
                (terminal_center["x_m"], terminal_center["y_m"]),
                _POSITION_TOLERANCE_M,
                f"Segment {index} không kết thúc tại trọng tâm lớp cuối.",
            )
            final_vertices = [
                (vertex["x_m"], vertex["y_m"])
                for vertex in final_layer_vertices
            ]
            terminal_start = (start_point["x_m"], start_point["y_m"])
            starts_on_boundary = _point_on_polygon_boundary(
                terminal_start, final_vertices
            )
            starts_after_fillet = (
                index > 1
                and segments[index - 2].get("type") == "circular_arc"
                and segments[index - 2].get("smooths_segment_types")
                == ["boundary_scan", "terminal_transition"]
            )
            if not starts_on_boundary and not starts_after_fillet:
                raise ValueError(
                    f"Segment {index} không bắt đầu trên biên cuối hoặc sau cung bo N."
                )
            start_vertex = final_vertices[start_vertex_index]
            if math.dist(
                    (start_point["x_m"], start_point["y_m"]), start_vertex
            ) <= _POSITION_TOLERANCE_M:
                raise ValueError(
                    "Lớp offset cuối vẫn khép kín về điểm bắt đầu trước khi vào tâm."
                )

        if index == 1:
            _require_pair_close(
                (start_point["x_m"], start_point["y_m"]),
                (trajectory_start_point["x_m"], trajectory_start_point["y_m"]),
                _GEOMETRY_TOLERANCE_M,
                "Điểm bắt đầu quỹ đạo không khớp segment đầu tiên.",
            )
        length = _positive_number(
            segment.get("length_m"), f"segment {index} length_m"
        )
        geometry = _require_mapping(
            segment.get("geometry"), f"segment {index} geometry"
        )
        relative = _require_mapping(
            segment.get("uav_relative_geometry"),
            f"segment {index} uav_relative_geometry",
        )
        relative_start = _pair(relative.get("start_xy_m"),
                               f"segment {index} start_xy_m")
        relative_end = _pair(relative.get("end_xy_m"),
                             f"segment {index} end_xy_m")
        if previous_end is not None:
            _require_pair_close(
                relative_start, previous_end, _POSITION_TOLERANCE_M,
                f"Quỹ đạo bị đứt giữa segment {index - 1} và {index}.",
            )
        expected_start = (
            start_point["x_m"] - local_uav_origin[0],
            start_point["y_m"] - local_uav_origin[1],
        )
        expected_end = (
            end_point["x_m"] - local_uav_origin[0],
            end_point["y_m"] - local_uav_origin[1],
        )
        _require_pair_close(
            relative_start, expected_start, _POSITION_TOLERANCE_M,
            f"Tọa độ UAV-relative đầu segment {index} không khớp GPS/frame.",
        )
        _require_pair_close(
            relative_end, expected_end, _POSITION_TOLERANCE_M,
            f"Tọa độ UAV-relative cuối segment {index} không khớp GPS/frame.",
        )

        if kind == "circular_arc":
            if geometry.get("kind") != "circular_arc":
                raise ValueError(f"Segment {index} thiếu hình học circular_arc.")
            arc = _validate_arc_segment(
                segment,
                geometry,
                relative,
                start_point,
                end_point,
                relative_start,
                relative_end,
                local_origin,
                local_uav_origin,
                length,
                index,
            )
            equation = arc["equation"]
            center_ned = planner_xy_to_ned(
                arc["center_relative_xy_m"][0],
                arc["center_relative_xy_m"][1],
            )
            tangent = arc["tangent_start_xy"]
            path_segments.append(PathSegment(
                index=index,
                kind=kind,
                layer_index=layer_index,
                start_ned_m=planner_xy_to_ned(*relative_start),
                end_ned_m=planner_xy_to_ned(*relative_end),
                length_m=length,
                tangent_north=tangent[1],
                tangent_east=tangent[0],
                equation=equation,
                center_ned_m=center_ned,
                radius_m=arc["radius_m"],
                theta_start_rad=arc["theta_start_rad"],
                theta_sweep_rad=arc["theta_sweep_rad"],
            ))
            previous_end = relative_end
            total_length += length
            continue

        if geometry.get("kind") != "line":
            raise ValueError(f"Segment {index} không phải hình học line.")
        dx = end_point["x_m"] - start_point["x_m"]
        dy = end_point["y_m"] - start_point["y_m"]
        local_length = math.hypot(dx, dy)
        _require_close(length, local_length, _POSITION_TOLERANCE_M,
                       f"Độ dài segment {index} không khớp hai đầu mút.")
        _validate_parameterization(
            geometry.get("parameterization"),
            (start_point["x_m"], start_point["y_m"]),
            (dx, dy),
            index,
            "geometry",
        )
        relative_dx = relative_end[0] - relative_start[0]
        relative_dy = relative_end[1] - relative_start[1]
        relative_length = math.hypot(relative_dx, relative_dy)
        _require_close(length, relative_length, _POSITION_TOLERANCE_M,
                       f"Độ dài UAV-relative segment {index} không khớp.")
        _validate_parameterization(
            relative.get("parameterization"), relative_start,
            (relative_dx, relative_dy), index, "uav_relative_geometry",
        )
        equation = _validate_equation(relative.get("equation"),
                                      relative_start, relative_end, index)
        previous_end = relative_end

        tangent = _pair(segment.get("tangent_xy"),
                        f"segment {index} tangent_xy")
        expected_tangent = (dx / local_length, dy / local_length)
        _require_pair_close(
            tangent, expected_tangent, 1e-5,
            f"Hướng tangent của segment {index} không khớp hình học.",
        )
        tangent_norm = math.hypot(*tangent)
        _require_close(tangent_norm, 1.0, 1e-5,
                       f"Tangent segment {index} không phải vector đơn vị.")

        start_ned = planner_xy_to_ned(relative_start[0], relative_start[1])
        end_ned = planner_xy_to_ned(relative_end[0], relative_end[1])
        path_segments.append(PathSegment(
            index=index,
            kind=kind,
            layer_index=layer_index,
            start_ned_m=start_ned,
            end_ned_m=end_ned,
            length_m=length,
            tangent_north=tangent[1],
            tangent_east=tangent[0],
            equation=equation,
        ))
        total_length += length

    curve_count = sum(segment.kind == "circular_arc" for segment in path_segments)
    declared_curve_count = trajectory.get("smoothing_curve_count")
    if declared_curve_count is not None and _integer(
            declared_curve_count, "smoothing_curve_count", minimum=0
    ) != curve_count:
        raise ValueError("smoothing_curve_count không khớp danh sách cung.")
    if trajectory.get("smoothed", False) != bool(curve_count):
        raise ValueError("Metadata smoothed không khớp danh sách cung tròn.")
    if curve_count and smoothing_radius_m <= 0.0:
        raise ValueError("Quỹ đạo có cung nhưng smoothing_radius_m không hợp lệ.")

    path_length = _positive_number(
        trajectory.get("path_length_m"), "path_length_m"
    )
    _require_close(
        path_length, total_length,
        max(_POSITION_TOLERANCE_M, total_length * 1e-5),
        "path_length_m không khớp tổng độ dài các segment.",
    )

    start_source = trajectory.get("start_source")
    if start_source is not None and start_source not in {
            "telemetry", "manual", "fleet_centroid"}:
        raise ValueError("start_source của quỹ đạo không được hỗ trợ.")

    return AdaptedPolygonalSpiral(
        area_id=area_id,
        area_name=area_name,
        start_source=start_source,
        local_frame_origin_gps=local_origin,
        uav_origin_gps=uav_origin,
        horizontal_frame="NED",
        vertical_reference="unspecified; horizontal path only",
        segments=tuple(path_segments),
    )


def _polygon_centroid_xy(vertices):
    cross_sum = 0.0
    centroid_x_sum = 0.0
    centroid_y_sum = 0.0
    for start, end in zip(vertices, vertices[1:] + vertices[:1]):
        cross = start["x_m"] * end["y_m"] - end["x_m"] * start["y_m"]
        cross_sum += cross
        centroid_x_sum += (start["x_m"] + end["x_m"]) * cross
        centroid_y_sum += (start["y_m"] + end["y_m"]) * cross
    if abs(cross_sum) <= _GEOMETRY_TOLERANCE_M:
        raise ValueError("Không tính được trọng tâm của lớp offset cuối.")
    return (
        centroid_x_sum / (3.0 * cross_sum),
        centroid_y_sum / (3.0 * cross_sum),
    )


def _point_on_polygon_boundary(point, vertices):
    for start, end in zip(vertices, vertices[1:] + vertices[:1]):
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        length_squared = dx * dx + dy * dy
        if length_squared <= _GEOMETRY_TOLERANCE_M ** 2:
            distance = math.dist(point, start)
        else:
            fraction = max(0.0, min(
                1.0,
                ((point[0] - start[0]) * dx
                 + (point[1] - start[1]) * dy) / length_squared,
            ))
            closest = (
                start[0] + fraction * dx,
                start[1] + fraction * dy,
            )
            distance = math.dist(point, closest)
        if distance <= _POSITION_TOLERANCE_M:
            return True
    return False


def _validate_arc_segment(
        segment, geometry, relative, start_point, end_point, relative_start,
        relative_end, local_origin, local_uav_origin, length, index):
    center = _trajectory_point(
        geometry.get("center"), index, "circular arc center"
    )
    _validate_gps_matches_local(center, local_origin, index, "arc center")
    radius = _positive_number(
        geometry.get("radius_m"), f"segment {index} radius_m"
    )
    theta_start = _finite_number(
        geometry.get("theta_start_rad"), f"segment {index} theta_start_rad"
    )
    theta_sweep = _finite_number(
        geometry.get("theta_sweep_rad"), f"segment {index} theta_sweep_rad"
    )
    if (abs(theta_sweep) <= _GEOMETRY_TOLERANCE_M
            or abs(theta_sweep) > math.radians(170.0) + 1e-7):
        raise ValueError(f"Góc quét của cung segment {index} không hợp lệ.")
    expected_length = radius * abs(theta_sweep)
    _require_close(
        length, expected_length, _POSITION_TOLERANCE_M,
        f"Độ dài cung segment {index} không khớp R·|Δθ|.",
    )

    parameterization = _require_mapping(
        geometry.get("parameterization"),
        f"segment {index} arc parameterization",
    )
    _validate_unit_parameter(parameterization, index, "geometry")
    _require_pair_close(
        _pair(parameterization.get("center_xy_m"), "arc center_xy_m"),
        (center["x_m"], center["y_m"]),
        _GEOMETRY_TOLERANCE_M,
        f"Tâm parameterization của cung segment {index} không khớp.",
    )
    _require_close(
        _positive_number(parameterization.get("radius_m"), "arc radius_m"),
        radius, _GEOMETRY_TOLERANCE_M,
        f"Bán kính parameterization của cung segment {index} không khớp.",
    )
    _require_close(
        _finite_number(parameterization.get("theta_start_rad"), "theta_start_rad"),
        theta_start, _GEOMETRY_TOLERANCE_M,
        f"Góc bắt đầu parameterization của cung segment {index} không khớp.",
    )
    _require_close(
        _finite_number(parameterization.get("theta_sweep_rad"), "theta_sweep_rad"),
        theta_sweep, _GEOMETRY_TOLERANCE_M,
        f"Góc quét parameterization của cung segment {index} không khớp.",
    )

    absolute_center = (center["x_m"], center["y_m"])
    expected_start = (
        absolute_center[0] + radius * math.cos(theta_start),
        absolute_center[1] + radius * math.sin(theta_start),
    )
    theta_end = theta_start + theta_sweep
    expected_end = (
        absolute_center[0] + radius * math.cos(theta_end),
        absolute_center[1] + radius * math.sin(theta_end),
    )
    _require_pair_close(
        (start_point["x_m"], start_point["y_m"]), expected_start,
        _POSITION_TOLERANCE_M,
        f"Đầu cung segment {index} không khớp phương trình tham số.",
    )
    _require_pair_close(
        (end_point["x_m"], end_point["y_m"]), expected_end,
        _POSITION_TOLERANCE_M,
        f"Cuối cung segment {index} không khớp phương trình tham số.",
    )

    relative_equation = _require_mapping(
        relative.get("equation"), f"segment {index} arc equation"
    )
    relative_parameterization = _require_mapping(
        relative.get("parameterization"),
        f"segment {index} relative arc parameterization",
    )
    _validate_unit_parameter(relative_parameterization, index, "uav_relative_geometry")
    if relative_equation.get("form") != "circular_arc":
        raise ValueError(f"Phương trình segment {index} không phải circular_arc.")
    center_relative_expected = (
        absolute_center[0] - local_uav_origin[0],
        absolute_center[1] - local_uav_origin[1],
    )
    center_relative = _pair(
        relative_equation.get("center_xy_m"),
        f"segment {index} center_xy_m",
    )
    _require_pair_close(
        center_relative, center_relative_expected, _POSITION_TOLERANCE_M,
        f"Tâm cung segment {index} không khớp UAV-relative frame.",
    )
    _require_pair_close(
        _pair(relative_parameterization.get("center_xy_m"),
              f"segment {index} parameterization center_xy_m"),
        center_relative, _GEOMETRY_TOLERANCE_M,
        f"Parameterization cung segment {index} không khớp tâm.",
    )
    for source, target, label in (
        (geometry, relative_equation, "equation"),
        (geometry, relative_parameterization, "parameterization"),
    ):
        _require_close(
            _positive_number(source.get("radius_m"), f"segment {index} radius_m"),
            _positive_number(target.get("radius_m"), f"segment {index} {label} radius_m"),
            _GEOMETRY_TOLERANCE_M,
            f"Bán kính cung segment {index} không khớp {label}.",
        )
        _require_close(
            _finite_number(target.get("theta_start_rad"), "theta_start_rad"),
            theta_start, _GEOMETRY_TOLERANCE_M,
            f"Góc bắt đầu cung segment {index} không khớp {label}.",
        )
        _require_close(
            _finite_number(target.get("theta_sweep_rad"), "theta_sweep_rad"),
            theta_sweep, _GEOMETRY_TOLERANCE_M,
            f"Góc quét cung segment {index} không khớp {label}.",
        )
    _require_pair_close(
        relative_start,
        (start_point["x_m"] - local_uav_origin[0],
         start_point["y_m"] - local_uav_origin[1]),
        _POSITION_TOLERANCE_M,
        f"Đầu cung segment {index} không khớp UAV-relative frame.",
    )
    _require_pair_close(
        relative_end,
        (end_point["x_m"] - local_uav_origin[0],
         end_point["y_m"] - local_uav_origin[1]),
        _POSITION_TOLERANCE_M,
        f"Cuối cung segment {index} không khớp UAV-relative frame.",
    )

    turn_sign = 1.0 if theta_sweep > 0.0 else -1.0
    tangent_start = (
        -turn_sign * math.sin(theta_start),
        turn_sign * math.cos(theta_start),
    )
    tangent_end = (
        -turn_sign * math.sin(theta_end),
        turn_sign * math.cos(theta_end),
    )
    for key, expected in (
        ("tangent_xy", tangent_start),
        ("tangent_xy_start", tangent_start),
        ("tangent_xy_end", tangent_end),
    ):
        _require_pair_close(
            _pair(segment.get(key), f"segment {index} {key}"),
            expected,
            1e-5,
            f"Hướng tiếp tuyến {key} của cung segment {index} không khớp.",
        )
    equation = CircularArcEquation(
        form="circular_arc",
        center_east_m=center_relative[0],
        center_north_m=center_relative[1],
        radius_m=radius,
        theta_start_rad=theta_start,
        theta_sweep_rad=theta_sweep,
    )
    return {
        "equation": equation,
        "center_relative_xy_m": center_relative,
        "radius_m": radius,
        "theta_start_rad": theta_start,
        "theta_sweep_rad": theta_sweep,
        "tangent_start_xy": tangent_start,
        "tangent_end_xy": tangent_end,
        "expected_length_m": expected_length,
    }


def _validate_unit_parameter(value, index, label):
    _require_close(
        _finite_number(value.get("t_start"), f"segment {index} {label} t_start"),
        0.0, 1e-12,
        f"t_start của cung segment {index} phải bằng 0.",
    )
    _require_close(
        _finite_number(value.get("t_end"), f"segment {index} {label} t_end"),
        1.0, 1e-12,
        f"t_end của cung segment {index} phải bằng 1.",
    )


def _validate_parameterization(value, origin, direction, index, label):
    parameterization = _require_mapping(value, f"segment {index} {label} parameterization")
    actual_origin = _pair(
        parameterization.get("origin_xy_m"),
        f"segment {index} {label} origin_xy_m",
    )
    actual_direction = _pair(
        parameterization.get("direction_xy_m"),
        f"segment {index} {label} direction_xy_m",
    )
    _require_pair_close(
        actual_origin, origin, _GEOMETRY_TOLERANCE_M,
        f"Gốc parameterization của segment {index} không khớp.",
    )
    _require_pair_close(
        actual_direction, direction, _GEOMETRY_TOLERANCE_M,
        f"Hướng parameterization của segment {index} không khớp.",
    )
    _require_close(
        _finite_number(parameterization.get("t_start"), "t_start"),
        0.0, 1e-12,
        f"t_start của segment {index} phải bằng 0.",
    )
    _require_close(
        _finite_number(parameterization.get("t_end"), "t_end"),
        1.0, 1e-12,
        f"t_end của segment {index} phải bằng 1.",
    )


def _validate_layers(layers, local_origin, start_vertex_index):
    for expected_index, raw_layer in enumerate(layers):
        layer = _require_mapping(raw_layer, f"Layer {expected_index}")
        index = _integer(layer.get("index"), "layer index", minimum=0)
        if index != expected_index:
            raise ValueError("Thứ tự layer trong quỹ đạo không liên tục.")
        if _integer(layer.get("start_vertex_index"),
                    "layer start_vertex_index", minimum=0) != start_vertex_index:
            raise ValueError("Các layer không dùng chung start_vertex_index.")
        _positive_number(layer.get("area_m2"), f"layer {index} area_m2")
        vertices = layer.get("vertices")
        if not isinstance(vertices, list) or len(vertices) < 3:
            raise ValueError(f"Layer {index} cần ít nhất ba vertices.")
        if start_vertex_index >= len(vertices):
            raise ValueError(f"start_vertex_index nằm ngoài layer {index}.")
        for vertex_index, raw_vertex in enumerate(vertices):
            point = _trajectory_point(raw_vertex, index + 1, f"vertex {vertex_index + 1}")
            _validate_gps_matches_local(
                point, local_origin, index + 1, f"vertex {vertex_index + 1}"
            )


def _validate_equation(value, start, end, index):
    equation = _require_mapping(value, f"segment {index} equation")
    form = equation.get("form")
    if form == "vertical":
        if equation.get("expression") != "x = c":
            raise ValueError(f"Biểu thức equation đứng của segment {index} sai.")
        constant = _finite_number(equation.get("c_m"), f"segment {index} c_m")
        _require_close(start[0], constant, _POSITION_TOLERANCE_M,
                       f"Phương trình x=c không đi qua đầu segment {index}.")
        _require_close(end[0], constant, _POSITION_TOLERANCE_M,
                       f"Phương trình x=c không đi qua cuối segment {index}.")
        return LineEquation(form="vertical", east_constant_m=constant)
    if form == "slope_intercept":
        if equation.get("expression") != "y = m*x + b":
            raise ValueError(f"Biểu thức equation bậc nhất của segment {index} sai.")
        slope = _finite_number(equation.get("m"), f"segment {index} m")
        intercept = _finite_number(equation.get("b_m"), f"segment {index} b_m")
        for label, point in (("đầu", start), ("cuối", end)):
            predicted_north = slope * point[0] + intercept
            _require_close(
                point[1], predicted_north, _POSITION_TOLERANCE_M,
                f"Phương trình y=mx+b không đi qua {label} segment {index}.",
            )
        return LineEquation(
            form="slope_intercept",
            slope=slope,
            intercept_m=intercept,
        )
    raise ValueError(f"Segment {index} equation có dạng không hỗ trợ.")


def _trajectory_point(value, index, label):
    point = _require_mapping(value, f"segment {index} {label}")
    gps = _gps_point(point, f"segment {index} {label}")
    return {
        "lat": gps[0],
        "lon": gps[1],
        "x_m": _finite_number(point.get("x_m"), f"segment {index} {label} x_m"),
        "y_m": _finite_number(point.get("y_m"), f"segment {index} {label} y_m"),
    }


def _validate_gps_matches_local(point, origin, index, label):
    expected_xy = _project_gps((point["lat"], point["lon"]), origin)
    _require_pair_close(
        (point["x_m"], point["y_m"]), expected_xy,
        _POSITION_TOLERANCE_M,
        f"GPS và local XY không khớp tại {label} segment {index}.",
    )


def _project_gps(point, origin):
    origin_lat, origin_lon = origin
    latitude, longitude = point
    delta_lon = ((longitude - origin_lon + 180.0) % 360.0) - 180.0
    east = (
        _EARTH_RADIUS_M * math.cos(math.radians(origin_lat))
        * math.radians(delta_lon)
    )
    north = _EARTH_RADIUS_M * math.radians(latitude - origin_lat)
    return east, north


def _gps_distance_m(left, right):
    return math.hypot(*_project_gps(right, left))


def _gps_point(value, label):
    point = _require_mapping(value, label)
    latitude = _finite_number(point.get("lat"), f"{label} latitude")
    longitude = _finite_number(point.get("lon"), f"{label} longitude")
    if not -90.0 <= latitude <= 90.0:
        raise ValueError(f"{label}: latitude ngoài giới hạn GPS.")
    if not -180.0 <= longitude <= 180.0:
        raise ValueError(f"{label}: longitude ngoài giới hạn GPS.")
    return latitude, longitude


def _pair(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{label} phải gồm đúng hai số.")
    return (
        _finite_number(value[0], f"{label}[0]"),
        _finite_number(value[1], f"{label}[1]"),
    )


def _require_mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} phải là object JSON.")
    return value


def _integer(value, label, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{label} phải là số nguyên không nhỏ hơn {minimum}.")
    return value


def _positive_number(value, label):
    result = _finite_number(value, label)
    if result <= 0.0:
        raise ValueError(f"{label} phải lớn hơn 0.")
    return result


def _nonnegative_number(value, label):
    result = _finite_number(value, label)
    if result < 0.0:
        raise ValueError(f"{label} phải lớn hơn hoặc bằng 0.")
    return result


def _finite_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} phải là số hữu hạn.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} phải là số hữu hạn.")
    return result


def _require_close(actual, expected, tolerance, message):
    if abs(actual - expected) > tolerance:
        raise ValueError(message)


def _require_pair_close(actual, expected, tolerance, message):
    if math.dist(actual, expected) > tolerance:
        raise ValueError(message)
