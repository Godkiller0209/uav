"""Sinh quỹ đạo xoắn ốc đa giác bằng các lớp offset hướng vào trong.

Quỹ đạo gồm các đoạn thẳng bậc nhất và tùy chọn cung tròn bo góc. Các lớp
dùng cùng chỉ số đỉnh bắt đầu.
Điểm N là giao giữa tia kéo ngược cạnh rời đỉnh bắt đầu lớp trong theo CCW
với đường bao lớp ngoài. Connector xanh nối N tới A của lớp trong. Module dùng
chung phép chiếu GPS/XY với bộ tạo Archimedean Spiral.
"""

import math

from .archimedean_spiral import (
    _distance,
    _project_polygon,
    _signed_area,
    _unproject_point,
)


_EPSILON_M = 1e-7
_MAX_OFFSET_LAYERS = 5000
_MAX_TRACKING_TURN_ANGLE_DEG = 150.0
_EARTH_RADIUS_M = 6_371_000.0


def create_inward_polygonal_spiral(
        coordinates, spacing_m, start_position, orientation="counterclockwise",
        smoothing_radius_m=0.0):
    """Tạo Polygonal Spiral và tùy chọn bo các góc bằng cung tròn.

    ``spacing_m`` là khoảng cách vuông góc giữa các cạnh song song tương ứng
    của hai lớp offset. ``start_position`` chọn đỉnh A gần UAV nhất trên vòng
    offset đầu tiên nằm bên trong ranh giới khu vực. Thuật toán bay CCW.
    """
    _validate_spacing(spacing_m)
    _validate_smoothing_radius(smoothing_radius_m)
    _validate_gps_point(start_position, "Vị trí UAV")
    if orientation not in {"auto", "counterclockwise"}:
        raise ValueError("Thuật toán này chỉ bay ngược chiều kim đồng hồ.")

    origin_lat, origin_lon, polygon = _project_polygon(coordinates)
    _validate_convex_polygon(polygon)
    polygon = _remove_collinear_vertices(polygon)
    if len(polygon) < 3:
        raise ValueError("Polygon cần ít nhất 3 đỉnh không thẳng hàng.")

    latitude_scale = math.cos(math.radians(origin_lat))
    start_xy = (
        math.radians(start_position["lon"] - origin_lon)
        * _EARTH_RADIUS_M * latitude_scale,
        math.radians(start_position["lat"] - origin_lat) * _EARTH_RADIUS_M,
    )
    layers = _create_offset_layers(polygon, spacing_m)
    if len(layers) < 2:
        raise ValueError(
            "Khoảng cách offset quá lớn nên không tạo được lớp đa giác đầu tiên bên trong."
        )

    # layers[0] is the search-area boundary. The flight path starts on the
    # first inset ring so A is inside the area, as requested.
    start_layer_index = 1
    outermost_layer = layers[start_layer_index]
    start_index = min(
        range(len(outermost_layer)),
        key=lambda index: _distance(outermost_layer[index], start_xy),
    )

    polygon_is_ccw = _signed_area(polygon) > 0
    direction = "counterclockwise"
    step = _index_step(direction, polygon_is_ccw)
    return _build_path(
        layers,
        start_layer_index,
        start_index,
        step,
        direction,
        origin_lat,
        origin_lon,
        spacing_m,
        start_xy,
        start_position,
        float(smoothing_radius_m),
    )


def _build_path(
        layers, start_layer_index, start_index, step, direction,
        origin_lat, origin_lon, spacing_m, uav_origin_xy, uav_origin_gps,
        smoothing_radius_m):
    segments = []
    key_points = []
    transition_details = []
    terminal_transition_details = None
    layer_start_points = []
    path_xy = []
    total_length = 0.0
    start_xy = layers[start_layer_index][start_index]

    def add_key_point(label, layer_index, point_xy):
        key_points.append({
            "label": label,
            "layer_index": layer_index,
            "point": _point_data(point_xy, origin_lat, origin_lon),
        })

    def add_segment(start, end, kind, layer_index, from_layer=None):
        nonlocal total_length
        length = _distance(start, end)
        if length <= _EPSILON_M:
            return
        dx, dy = end[0] - start[0], end[1] - start[1]
        segment = {
            "index": len(segments) + 1,
            "type": kind,
            "layer_index": layer_index,
            "start": _point_data(start, origin_lat, origin_lon),
            "end": _point_data(end, origin_lat, origin_lon),
            "geometry": {
                "kind": "line",
                "parameterization": {
                    "origin_xy_m": [start[0], start[1]],
                    "direction_xy_m": [dx, dy],
                    "t_start": 0.0,
                    "t_end": 1.0,
                },
            },
            "uav_relative_geometry": _uav_relative_line_geometry(
                start, end, uav_origin_xy
            ),
            "tangent_xy": [dx / length, dy / length],
            "length_m": length,
        }
        if from_layer is not None:
            segment["from_layer_index"] = from_layer
        segments.append(segment)
        total_length += length
        if not path_xy:
            path_xy.append(start)
        elif _distance(path_xy[-1], start) > _EPSILON_M:
            raise ValueError("Quỹ đạo bị đứt tại điểm nối giữa hai đoạn.")
        path_xy.append(end)
        return segment

    for layer_index in range(start_layer_index, len(layers)):
        polygon = layers[layer_index]
        layer_start = polygon[start_index]
        relative_layer_index = layer_index - start_layer_index
        label = "A" if relative_layer_index == 0 else f"A{relative_layer_index}"
        add_key_point(label, layer_index, layer_start)
        layer_start_points.append({
            "layer_index": layer_index,
            "vertex_index": start_index,
            "label": label,
            "point": _point_data(layer_start, origin_lat, origin_lon),
        })

        if layer_index < len(layers) - 1:
            inner_polygon = layers[layer_index + 1]
            transition = _find_transition_point_N(
                polygon,
                inner_polygon,
                start_index,
                step,
            )
            N = transition["N"]
            boundary_points = _boundary_arc_to_point(
                polygon,
                start_index,
                step,
                N,
            )
            for start, end in zip(boundary_points, boundary_points[1:]):
                add_segment(start, end, "boundary_scan", layer_index)

            inner_start = inner_polygon[start_index]
            transition_label = f"N{relative_layer_index + 1}"
            add_key_point(transition_label, layer_index, N)
            add_segment(N, inner_start, "transition", layer_index + 1, layer_index)
            transition_details.append({
                "from_layer_index": layer_index,
                "to_layer_index": layer_index + 1,
                "start_vertex_index": start_index,
                "inner_start_vertex_index": start_index,
                "inner_next_vertex_index": transition[
                    "inner_next_vertex_index"
                ],
                "outer_edge_index": transition["outer_edge_index"],
                "outer_edge_fraction": transition["outer_edge_fraction"],
                "ray_direction_xy": transition["ray_direction_xy"],
                "N": _point_data(N, origin_lat, origin_lon),
                "outer_start": _point_data(layer_start, origin_lat, origin_lon),
                "inner_start": _point_data(inner_start, origin_lat, origin_lon),
            })
        else:
            center = _polygon_centroid(polygon)
            terminal = _find_terminal_transition_point(
                polygon, center, start_index, step
            )
            N = terminal["N"]
            boundary_points = _boundary_arc_to_point(
                polygon, start_index, step, N
            )
            if len(boundary_points) < 2:
                raise ValueError(
                    "Điểm vào tâm trùng điểm bắt đầu lớp offset cuối."
                )
            for start, end in zip(boundary_points, boundary_points[1:]):
                add_segment(start, end, "boundary_scan", layer_index)
            add_key_point("N_center", layer_index, N)
            add_key_point("C", layer_index, center)
            terminal_segment = add_segment(
                N, center, "terminal_transition", layer_index, layer_index
            )
            if terminal_segment is None:
                raise ValueError(
                    "Không tạo được đoạn thẳng từ biên offset cuối vào trọng tâm."
                )
            terminal_transition_details = {
                "layer_index": layer_index,
                "reference_edge_index": terminal["reference_edge_index"],
                "reference_next_vertex_index": terminal[
                    "reference_next_vertex_index"
                ],
                "boundary_edge_index": terminal["boundary_edge_index"],
                "boundary_edge_fraction": terminal["boundary_edge_fraction"],
                "ray_direction_xy": terminal["ray_direction_xy"],
                "turn_angle_degrees": terminal["turn_angle_degrees"],
                "boundary_point": _point_data(N, origin_lat, origin_lon),
                "center_point": _point_data(center, origin_lat, origin_lon),
            }

    if not segments:
        raise ValueError("Không tạo được đoạn quỹ đạo nào.")

    raw_segment_count = len(segments)
    segments, smoothing_details, skipped_smoothing_count = (
        _apply_circular_fillet_smoothing(
            segments,
            smoothing_radius_m,
            origin_lat,
            origin_lon,
            uav_origin_xy,
        )
    )
    segments = [
        {**segment, "index": index}
        for index, segment in enumerate(segments, start=1)
    ]
    path_xy = []
    total_length = 0.0
    for segment in segments:
        start = segment["start"]
        end = segment["end"]
        segment_start = (start["x_m"], start["y_m"])
        segment_end = (end["x_m"], end["y_m"])
        if path_xy and _distance(path_xy[-1], segment_start) > 1e-5:
            raise ValueError("Làm mượt làm quỹ đạo bị đứt tại điểm nối.")
        if not path_xy:
            path_xy.append(segment_start)
        path_xy.append(segment_end)
        total_length += segment["length_m"]

    layer_data = []
    for index, layer in enumerate(layers):
        layer_data.append({
            "index": index,
            "start_vertex_index": start_index,
            "vertices": [
                _point_data(point, origin_lat, origin_lon)
                for point in layer
            ],
            "area_m2": abs(_signed_area(layer)),
        })

    path_points = []
    for point in path_xy:
        point_data = _point_data(point, origin_lat, origin_lon)
        if (not path_points
                or _distance(
                    (path_points[-1]["x_m"], path_points[-1]["y_m"]), point
                ) > _EPSILON_M):
            path_points.append(point_data)

    start_point_data = _point_data(start_xy, origin_lat, origin_lon)
    return {
        "algorithm": "inward_polygonal_spiral",
        "area_type": "convex_polygon",
        "projection": "local_equirectangular",
        "local_frame_origin": {"lat": origin_lat, "lon": origin_lon},
        "spacing_m": float(spacing_m),
        "smoothing_radius_m": float(smoothing_radius_m),
        "smoothing_curve_count": len(smoothing_details),
        "smoothing_skipped_count": skipped_smoothing_count,
        "orientation": direction,
        "uav_relative_frame": {
            "schema_version": 1,
            "origin_type": "uav_position_at_generation",
            "origin_gps": {
                "lat": float(uav_origin_gps["lat"]),
                "lon": float(uav_origin_gps["lon"]),
            },
            "x_axis": "east",
            "y_axis": "north",
            "units": "m",
            "projection": "local_equirectangular",
        },
        "start_layer_index": start_layer_index,
        "start_vertex_index": start_index,
        "start_point": start_point_data,
        "layers": layer_data,
        "segments": segments,
        "raw_segment_count": raw_segment_count,
        "key_points": key_points,
        "layer_start_points": layer_start_points,
        "transition_details": transition_details,
        "terminal_center": _point_data(
            _polygon_centroid(layers[-1]), origin_lat, origin_lon
        ),
        "terminal_transition_details": terminal_transition_details,
        "smoothing_details": smoothing_details,
        "path_points": path_points,
        "path_length_m": total_length,
        "discontinuity_count": 0,
        "geometry_order": 1,
        "smoothed": bool(smoothing_details),
        "traversal_model": (
            "homologous_vertices_with_N_links_and_center_terminal"
            + ("_circular_fillet" if smoothing_details else "")
        ),
    }


def _uav_relative_line_geometry(start, end, uav_origin_xy):
    relative_start = (
        start[0] - uav_origin_xy[0],
        start[1] - uav_origin_xy[1],
    )
    relative_end = (
        end[0] - uav_origin_xy[0],
        end[1] - uav_origin_xy[1],
    )
    dx = relative_end[0] - relative_start[0]
    dy = relative_end[1] - relative_start[1]

    if abs(dx) <= _EPSILON_M:
        equation = {
            "form": "vertical",
            "expression": "x = c",
            "c_m": round(relative_start[0], 8),
        }
    else:
        slope = dy / dx
        intercept = relative_start[1] - slope * relative_start[0]
        equation = {
            "form": "slope_intercept",
            "expression": "y = m*x + b",
            "m": round(slope, 12),
            "b_m": round(intercept, 8),
        }

    return {
        "start_xy_m": [round(relative_start[0], 8), round(relative_start[1], 8)],
        "end_xy_m": [round(relative_end[0], 8), round(relative_end[1], 8)],
        "equation": equation,
        "parameterization": {
            "origin_xy_m": [
                round(relative_start[0], 8),
                round(relative_start[1], 8),
            ],
            "direction_xy_m": [round(dx, 8), round(dy, 8)],
            "t_start": 0.0,
            "t_end": 1.0,
        },
    }


def _boundary_arc_to_point(polygon, start_index, step, end):
    """Đi theo chiều step từ đỉnh bắt đầu tới điểm N trên đường bao."""
    points = [polygon[start_index]]
    current_index = start_index
    for _ in range(len(polygon)):
        next_index = (current_index + step) % len(polygon)
        start = polygon[current_index]
        next_point = polygon[next_index]
        if _point_lies_on_segment(end, start, next_point):
            if _distance(points[-1], end) > _EPSILON_M:
                points.append(end)
            return points
        points.append(next_point)
        current_index = next_index
    raise ValueError("Không xác định được cung CCW từ A tới N trên đường bao.")


def _point_lies_on_segment(point, start, end):
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length_squared = dx * dx + dy * dy
    if length_squared <= _EPSILON_M * _EPSILON_M:
        return _distance(point, start) <= _EPSILON_M
    fraction = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared
    if not -1e-9 <= fraction <= 1.0 + 1e-9:
        return False
    closest = (start[0] + fraction * dx, start[1] + fraction * dy)
    return _distance(point, closest) <= 1e-5


def _polygon_centroid(polygon):
    cross_sum = 0.0
    centroid_x_sum = 0.0
    centroid_y_sum = 0.0
    for start, end in _edges(polygon):
        cross = start[0] * end[1] - end[0] * start[1]
        cross_sum += cross
        centroid_x_sum += (start[0] + end[0]) * cross
        centroid_y_sum += (start[1] + end[1]) * cross
    if abs(cross_sum) <= _EPSILON_M:
        raise ValueError("Không tính được trọng tâm của polygon offset cuối.")
    return (
        centroid_x_sum / (3.0 * cross_sum),
        centroid_y_sum / (3.0 * cross_sum),
    )


def _find_transition_point_N(outer, inner, start_index, step):
    """Giao tia kéo dài cạnh rời A_inner theo CCW với polygon lớp ngoài.

    Tia bắt đầu ở A_inner và kéo ngược cạnh CCW từ đỉnh kế tiếp, tức theo
    hướng CW qua A_inner. Với lớp lồi nằm trong lớp ngoài, tia cắt lớp ngoài
    tại N.
    """
    vertex_count = len(inner)
    next_index = (start_index + step) % vertex_count
    inner_start = inner[start_index]
    next_vertex = inner[next_index]
    ray_direction = (
        inner_start[0] - next_vertex[0],
        inner_start[1] - next_vertex[1],
    )

    hit = _first_ray_polygon_intersection(
        inner_start, ray_direction, outer
    )
    if hit is None:
        raise ValueError(
            "Không tìm thấy điểm N: tia kéo dài cạnh tại đỉnh A lớp trong "
            "không cắt được biên lớp ngoài."
        )
    point_N, ray_parameter, edge_index, edge_parameter = hit
    return {
        "N": point_N,
        "outer_edge_index": edge_index,
        "outer_edge_fraction": edge_parameter,
        "inner_next_vertex_index": next_index,
        "ray_direction_xy": [ray_direction[0], ray_direction[1]],
        "ray_parameter": ray_parameter,
    }


def _find_terminal_transition_point(polygon, center, start_index, step):
    """Find a final boundary point by extending layer-edge rays from center.

    The first candidate uses the same corresponding edge at the final layer's
    start vertex as `_find_transition_point_N`. Alternatives follow the same
    CCW edge order when the first candidate would make a turn too sharp for
    the route tracker.
    """
    vertex_count = len(polygon)
    rejected_turns = []
    for offset in range(vertex_count):
        reference_index = (start_index + offset * step) % vertex_count
        next_index = (reference_index + step) % vertex_count
        reference = polygon[reference_index]
        next_vertex = polygon[next_index]
        ray_direction = (
            reference[0] - next_vertex[0],
            reference[1] - next_vertex[1],
        )
        hit = _first_ray_polygon_intersection(center, ray_direction, polygon)
        if hit is None:
            continue
        point, _ray_parameter, boundary_edge_index, edge_fraction = hit
        if _distance(point, polygon[start_index]) <= _EPSILON_M:
            continue
        boundary_points = _boundary_arc_to_point(
            polygon, start_index, step, point
        )
        if len(boundary_points) < 2:
            continue
        incoming = (
            point[0] - boundary_points[-2][0],
            point[1] - boundary_points[-2][1],
        )
        into_center = (center[0] - point[0], center[1] - point[1])
        incoming_length = math.hypot(*incoming)
        center_length = math.hypot(*into_center)
        cosine = (
            (incoming[0] * into_center[0] + incoming[1] * into_center[1])
            / max(_EPSILON_M, incoming_length * center_length)
        )
        turn_angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
        candidate = {
            "N": point,
            "reference_edge_index": reference_index,
            "reference_next_vertex_index": next_index,
            "boundary_edge_index": boundary_edge_index,
            "boundary_edge_fraction": edge_fraction,
            "ray_direction_xy": list(ray_direction),
            "turn_angle_degrees": turn_angle,
        }
        if turn_angle <= _MAX_TRACKING_TURN_ANGLE_DEG:
            return candidate
        rejected_turns.append(turn_angle)

    if rejected_turns:
        smallest_turn = min(rejected_turns)
        raise ValueError(
            "Không tìm được điểm kết thúc lớp cuối có hướng vào trọng tâm "
            f"trong giới hạn chuyển hướng {_MAX_TRACKING_TURN_ANGLE_DEG:.0f}° "
            f"(góc tốt nhất {smallest_turn:.1f}°)."
        )
    raise ValueError(
        "Không tìm được giao điểm tia từ trọng tâm với biên offset cuối."
    )


def _first_ray_polygon_intersection(ray_origin, ray_direction, polygon):
    intersections = []
    for edge_index, (edge_start, edge_end) in enumerate(_edges(polygon)):
        hit = _ray_segment_intersection(
            ray_origin, ray_direction, edge_start, edge_end
        )
        if hit is not None:
            point, ray_parameter, edge_parameter = hit
            intersections.append(
                (ray_parameter, edge_index, edge_parameter, point)
            )
    if not intersections:
        return None
    ray_parameter, edge_index, edge_parameter, point = min(
        intersections, key=lambda item: item[0]
    )
    return point, ray_parameter, edge_index, edge_parameter


def _apply_circular_fillet_smoothing(
        raw_segments, requested_radius_m, origin_lat, origin_lon,
        uav_origin_xy):
    if requested_radius_m <= _EPSILON_M or len(raw_segments) < 2:
        return list(raw_segments), [], 0

    start_trim = [0.0] * len(raw_segments)
    end_trim = [0.0] * len(raw_segments)
    corner_arcs = {}
    smoothing_details = []
    skipped_count = 0

    for previous_index, (previous, following) in enumerate(
            zip(raw_segments, raw_segments[1:])):
        previous_start = _xy(previous["start"])
        corner = _xy(previous["end"])
        following_start = _xy(following["start"])
        following_end = _xy(following["end"])
        if _distance(corner, following_start) > 1e-5:
            raise ValueError("Không thể làm mượt quỹ đạo đang bị đứt đoạn.")

        previous_delta = (
            corner[0] - previous_start[0], corner[1] - previous_start[1]
        )
        following_delta = (
            following_end[0] - following_start[0],
            following_end[1] - following_start[1],
        )
        previous_length = math.hypot(*previous_delta)
        following_length = math.hypot(*following_delta)
        if previous_length <= _EPSILON_M or following_length <= _EPSILON_M:
            skipped_count += 1
            continue

        incoming = (
            previous_delta[0] / previous_length,
            previous_delta[1] / previous_length,
        )
        outgoing = (
            following_delta[0] / following_length,
            following_delta[1] / following_length,
        )
        cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
        dot = max(-1.0, min(
            1.0,
            incoming[0] * outgoing[0] + incoming[1] * outgoing[1],
        ))
        signed_turn = math.atan2(cross, dot)
        turn = abs(signed_turn)
        if turn < math.radians(3.0):
            continue
        if turn >= math.radians(170.0):
            skipped_count += 1
            continue

        tangent_factor = math.tan(turn / 2.0)
        max_trim = 0.25 * min(previous_length, following_length)
        trim_distance = min(requested_radius_m * tangent_factor, max_trim)
        if trim_distance <= _EPSILON_M or tangent_factor <= _EPSILON_M:
            skipped_count += 1
            continue
        radius = trim_distance / tangent_factor
        if radius <= 0.05:
            skipped_count += 1
            continue

        before = (
            corner[0] - trim_distance * incoming[0],
            corner[1] - trim_distance * incoming[1],
        )
        after = (
            corner[0] + trim_distance * outgoing[0],
            corner[1] + trim_distance * outgoing[1],
        )
        turn_sign = 1.0 if signed_turn > 0.0 else -1.0
        left_normal_in = (-incoming[1], incoming[0])
        center = (
            before[0] + turn_sign * radius * left_normal_in[0],
            before[1] + turn_sign * radius * left_normal_in[1],
        )
        theta_start = math.atan2(before[1] - center[1], before[0] - center[0])
        theta_end = theta_start + signed_turn
        computed_after = (
            center[0] + radius * math.cos(theta_end),
            center[1] + radius * math.sin(theta_end),
        )
        if _distance(computed_after, after) > 1e-5:
            skipped_count += 1
            continue

        end_trim[previous_index] = trim_distance
        start_trim[previous_index + 1] = trim_distance
        corner_arcs[previous_index] = {
            "start": before,
            "end": after,
            "center": center,
            "radius_m": radius,
            "theta_start_rad": theta_start,
            "theta_sweep_rad": signed_turn,
            "turn_angle_rad": signed_turn,
            "trim_distance_m": trim_distance,
            "corner_xy_m": corner,
        }

    smoothed_segments = []
    for index, raw in enumerate(raw_segments):
        raw_start = _xy(raw["start"])
        raw_end = _xy(raw["end"])
        raw_length = _distance(raw_start, raw_end)
        direction = (
            (raw_end[0] - raw_start[0]) / raw_length,
            (raw_end[1] - raw_start[1]) / raw_length,
        )
        line_start = (
            raw_start[0] + start_trim[index] * direction[0],
            raw_start[1] + start_trim[index] * direction[1],
        )
        line_end = (
            raw_end[0] - end_trim[index] * direction[0],
            raw_end[1] - end_trim[index] * direction[1],
        )
        line_segment = _rebuild_line_segment(
            raw, line_start, line_end, origin_lat, origin_lon, uav_origin_xy
        )
        if line_segment is not None:
            smoothed_segments.append(line_segment)

        arc_data = corner_arcs.get(index)
        if arc_data is not None:
            following = raw_segments[index + 1]
            arc_segment = _build_arc_segment(
                arc_data,
                following["layer_index"],
                raw["type"],
                following["type"],
                origin_lat,
                origin_lon,
                uav_origin_xy,
            )
            smoothed_segments.append(arc_segment)
            smoothing_details.append({
                "after_segment_index": raw["index"],
                "before_segment_index": following["index"],
                "corner_point": _point_data(
                    arc_data["corner_xy_m"], origin_lat, origin_lon
                ),
                "radius_m": arc_data["radius_m"],
                "turn_angle_degrees": math.degrees(
                    arc_data["turn_angle_rad"]
                ),
                "trim_distance_m": arc_data["trim_distance_m"],
            })

    if not smoothed_segments:
        raise ValueError("Không tạo được tuyến sau khi làm mượt các góc.")
    return smoothed_segments, smoothing_details, skipped_count


def _rebuild_line_segment(
        raw, start, end, origin_lat, origin_lon, uav_origin_xy):
    length = _distance(start, end)
    if length <= _EPSILON_M:
        return None
    result = dict(raw)
    dx, dy = end[0] - start[0], end[1] - start[1]
    result.update({
        "start": _point_data(start, origin_lat, origin_lon),
        "end": _point_data(end, origin_lat, origin_lon),
        "geometry": {
            "kind": "line",
            "parameterization": {
                "origin_xy_m": [start[0], start[1]],
                "direction_xy_m": [dx, dy],
                "t_start": 0.0,
                "t_end": 1.0,
            },
        },
        "uav_relative_geometry": _uav_relative_line_geometry(
            start, end, uav_origin_xy
        ),
        "tangent_xy": [dx / length, dy / length],
        "length_m": length,
    })
    result.pop("from_layer_index", None)
    if raw.get("from_layer_index") is not None:
        result["from_layer_index"] = raw["from_layer_index"]
    return result


def _build_arc_segment(
        arc, layer_index, previous_kind, next_kind,
        origin_lat, origin_lon, uav_origin_xy):
    start = arc["start"]
    end = arc["end"]
    center = arc["center"]
    radius = arc["radius_m"]
    theta_start = arc["theta_start_rad"]
    theta_sweep = arc["theta_sweep_rad"]
    theta_end = theta_start + theta_sweep
    turn_sign = 1.0 if theta_sweep > 0.0 else -1.0
    tangent_start = (
        -turn_sign * math.sin(theta_start),
        turn_sign * math.cos(theta_start),
    )
    tangent_end = (
        -turn_sign * math.sin(theta_end),
        turn_sign * math.cos(theta_end),
    )
    center_relative = (
        center[0] - uav_origin_xy[0], center[1] - uav_origin_xy[1]
    )
    start_relative = (
        start[0] - uav_origin_xy[0], start[1] - uav_origin_xy[1]
    )
    end_relative = (
        end[0] - uav_origin_xy[0], end[1] - uav_origin_xy[1]
    )
    equation = {
        "form": "circular_arc",
        "expression": (
            "x(t)=c_x+R*cos(theta_0+delta*t); "
            "y(t)=c_y+R*sin(theta_0+delta*t)"
        ),
        "center_xy_m": [round(center_relative[0], 8), round(center_relative[1], 8)],
        "radius_m": round(radius, 8),
        "theta_start_rad": round(theta_start, 12),
        "theta_sweep_rad": round(theta_sweep, 12),
        "t_start": 0.0,
        "t_end": 1.0,
    }
    return {
        "index": 0,
        "type": "circular_arc",
        "layer_index": layer_index,
        "start": _point_data(start, origin_lat, origin_lon),
        "end": _point_data(end, origin_lat, origin_lon),
        "geometry": {
            "kind": "circular_arc",
            "center": _point_data(center, origin_lat, origin_lon),
            "radius_m": radius,
            "theta_start_rad": theta_start,
            "theta_sweep_rad": theta_sweep,
            "parameterization": {
                "center_xy_m": [center[0], center[1]],
                "radius_m": radius,
                "theta_start_rad": theta_start,
                "theta_sweep_rad": theta_sweep,
                "t_start": 0.0,
                "t_end": 1.0,
            },
        },
        "uav_relative_geometry": {
            "start_xy_m": [round(start_relative[0], 8), round(start_relative[1], 8)],
            "end_xy_m": [round(end_relative[0], 8), round(end_relative[1], 8)],
            "equation": equation,
            "parameterization": dict(equation),
        },
        "tangent_xy": list(tangent_start),
        "tangent_xy_start": list(tangent_start),
        "tangent_xy_end": list(tangent_end),
        "length_m": radius * abs(theta_sweep),
        "smooths_segment_types": [previous_kind, next_kind],
    }


def _xy(point):
    return point["x_m"], point["y_m"]


def _ray_segment_intersection(ray_origin, ray_direction, segment_start, segment_end):
    segment_direction = (
        segment_end[0] - segment_start[0],
        segment_end[1] - segment_start[1],
    )
    denominator = (
        ray_direction[0] * segment_direction[1]
        - ray_direction[1] * segment_direction[0]
    )
    if abs(denominator) <= 1e-12:
        return None

    delta = (
        segment_start[0] - ray_origin[0],
        segment_start[1] - ray_origin[1],
    )
    ray_parameter = (
        delta[0] * segment_direction[1]
        - delta[1] * segment_direction[0]
    ) / denominator
    edge_parameter = (
        delta[0] * ray_direction[1]
        - delta[1] * ray_direction[0]
    ) / denominator
    if ray_parameter <= _EPSILON_M:
        return None
    if not -1e-9 <= edge_parameter <= 1.0 + 1e-9:
        return None

    edge_parameter = min(1.0, max(0.0, edge_parameter))
    intersection = (
        ray_origin[0] + ray_parameter * ray_direction[0],
        ray_origin[1] + ray_parameter * ray_direction[1],
    )
    return intersection, ray_parameter, edge_parameter


def _create_offset_layers(polygon, spacing_m):
    layers = [polygon]
    while len(layers) < _MAX_OFFSET_LAYERS:
        next_layer = _offset_polygon(layers[-1], spacing_m)
        if next_layer is None:
            return layers
        layers.append(next_layer)
    raise ValueError(
        "Tạo quá nhiều lớp offset; hãy tăng khoảng cách quét."
    )


def _offset_polygon(polygon, distance_m):
    area = _signed_area(polygon)
    orientation = 1.0 if area > 0 else -1.0
    shifted_lines = []

    for start, end in _edges(polygon):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        if length <= _EPSILON_M:
            return None
        inward_normal = (-orientation * dy / length,
                         orientation * dx / length)
        shifted_start = (
            start[0] + distance_m * inward_normal[0],
            start[1] + distance_m * inward_normal[1],
        )
        shifted_lines.append((shifted_start, (dx, dy)))

    result = []
    for index in range(len(polygon)):
        previous_line = shifted_lines[index - 1]
        current_line = shifted_lines[index]
        intersection = _line_intersection(
            previous_line[0], previous_line[1],
            current_line[0], current_line[1],
        )
        if intersection is None:
            return None
        result.append(intersection)

    if not _is_convex(result):
        return None
    if abs(_signed_area(result)) >= abs(area) - _EPSILON_M:
        return None
    if any(not _inside_offset_halfplanes(point, polygon, distance_m, orientation)
           for point in result):
        return None
    return result


def _inside_offset_halfplanes(point, polygon, distance_m, orientation):
    for start, end in _edges(polygon):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        inward_distance = orientation * (
            dx * (point[1] - start[1]) - dy * (point[0] - start[0])
        ) / length
        if inward_distance < distance_m - 1e-5:
            return False
    return True


def _line_intersection(first_point, first_direction,
                       second_point, second_direction):
    denominator = (first_direction[0] * second_direction[1]
                   - first_direction[1] * second_direction[0])
    if abs(denominator) <= 1e-12:
        return None
    delta_x = second_point[0] - first_point[0]
    delta_y = second_point[1] - first_point[1]
    parameter = (delta_x * second_direction[1]
                 - delta_y * second_direction[0]) / denominator
    return (
        first_point[0] + parameter * first_direction[0],
        first_point[1] + parameter * first_direction[1],
    )


def _validate_convex_polygon(polygon):
    if not _is_convex(polygon):
        raise ValueError(
            "Quỹ đạo xoắn ốc đa giác hiện chỉ hỗ trợ polygon lồi đơn giản."
        )


def _is_convex(polygon):
    if len(polygon) < 3:
        return False
    signs = set()
    for index in range(len(polygon)):
        first = polygon[index]
        second = polygon[(index + 1) % len(polygon)]
        third = polygon[(index + 2) % len(polygon)]
        cross = ((second[0] - first[0]) * (third[1] - second[1])
                 - (second[1] - first[1]) * (third[0] - second[0]))
        if abs(cross) > _EPSILON_M:
            signs.add(1 if cross > 0 else -1)
    return len(signs) == 1


def _remove_collinear_vertices(polygon):
    points = list(polygon)
    changed = True
    while changed and len(points) > 3:
        changed = False
        for index in range(len(points)):
            previous = points[index - 1]
            current = points[index]
            following = points[(index + 1) % len(points)]
            cross = ((current[0] - previous[0])
                     * (following[1] - current[1])
                     - (current[1] - previous[1])
                     * (following[0] - current[0]))
            if abs(cross) <= _EPSILON_M:
                points.pop(index)
                changed = True
                break
    return points


def _index_step(direction, polygon_is_ccw):
    wants_ccw = direction == "counterclockwise"
    return 1 if wants_ccw == polygon_is_ccw else -1


def _point_data(point, origin_lat, origin_lon):
    latitude, longitude = _unproject_point(
        point[0], point[1], origin_lat, origin_lon
    )
    return {
        "x_m": round(point[0], 8),
        "y_m": round(point[1], 8),
        "lat": round(latitude, 7),
        "lon": round(longitude, 7),
    }


def _validate_spacing(spacing_m):
    if (isinstance(spacing_m, bool)
            or not isinstance(spacing_m, (int, float))
            or not math.isfinite(spacing_m)
            or spacing_m <= 0):
        raise ValueError("Khoảng cách offset phải là số lớn hơn 0.")


def _validate_smoothing_radius(radius_m):
    if (isinstance(radius_m, bool)
            or not isinstance(radius_m, (int, float))
            or not math.isfinite(radius_m)
            or radius_m < 0.0):
        raise ValueError("Bán kính làm mượt phải là số hữu hạn không âm.")


def _validate_gps_point(point, label):
    if not isinstance(point, dict) or not {"lat", "lon"}.issubset(point):
        raise ValueError(f"{label} cần có lat và lon.")
    latitude, longitude = point["lat"], point["lon"]
    if (isinstance(latitude, bool) or isinstance(longitude, bool)
            or not isinstance(latitude, (int, float))
            or not isinstance(longitude, (int, float))
            or not math.isfinite(latitude) or not math.isfinite(longitude)
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180):
        raise ValueError(f"Tọa độ GPS của {label} không hợp lệ.")


def _edges(polygon):
    return ((polygon[index], polygon[(index + 1) % len(polygon)])
            for index in range(len(polygon)))
