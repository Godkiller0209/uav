"""Metric route partitioning and fleet-origin helpers for M3 previews."""

from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations, permutations
import math
import re


EARTH_RADIUS_M = 6_371_000.0
_EPSILON_M = 1e-7
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class FleetVehicle:
    vehicle_id: str
    label: str
    marker_color: str
    lat: float
    lon: float


def fresh_fleet_vehicles(states):
    """Return connected, Fresh, identity-checked UAVs with valid GPS."""
    if not isinstance(states, (list, tuple)):
        raise ValueError("Telemetry Fleet phải là danh sách UAV.")

    vehicles = []
    seen_ids = set()
    for index, state in enumerate(states, start=1):
        if not isinstance(state, dict):
            raise ValueError(f"Telemetry UAV {index} không hợp lệ.")
        if state.get("connected") is not True:
            continue
        if state.get("telemetry_stale") is not False:
            continue
        if state.get("identity_status") != "OK":
            continue
        if state.get("connection_status") == "IDENTITY_MISMATCH":
            continue

        vehicle_id = state.get("vehicle_id")
        label = state.get("label")
        marker_color = state.get("marker_color")
        if not isinstance(vehicle_id, str) or not vehicle_id.strip():
            raise ValueError(f"Telemetry UAV {index} thiếu vehicle_id.")
        try:
            lat = _finite_number(
                state.get("lat"), f"UAV {vehicle_id} latitude"
            )
            lon = _finite_number(
                state.get("lon"), f"UAV {vehicle_id} longitude"
            )
        except ValueError:
            continue
        if vehicle_id in seen_ids:
            raise ValueError(f"vehicle_id {vehicle_id} bị lặp trong Fleet.")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"UAV {vehicle_id} thiếu nhãn.")
        if not isinstance(marker_color, str) or not _COLOR_RE.fullmatch(marker_color):
            raise ValueError(f"Màu marker UAV {vehicle_id} không hợp lệ.")
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            raise ValueError(f"GPS UAV {vehicle_id} nằm ngoài giới hạn.")

        seen_ids.add(vehicle_id)
        vehicles.append(FleetVehicle(vehicle_id, label, marker_color, lat, lon))
    return tuple(vehicles)


def waypoint_ready_fleet_vehicles(states):
    """Return only Fresh, healthy vehicles eligible for waypoint assignment."""
    fresh = fresh_fleet_vehicles(states)
    states_by_id = {
        state.get("vehicle_id"): state
        for state in states
        if isinstance(state, dict)
    }
    return tuple(
        vehicle for vehicle in fresh
        if not waypoint_readiness_issues(states_by_id[vehicle.vehicle_id])
    )


def waypoint_readiness_issues(state):
    """Explain the telemetry gates used by Mission Waypoints preview."""
    issues = []
    connection = state.get("connection_status")
    if state.get("identity_status") == "MISMATCH" or connection == "IDENTITY_MISMATCH":
        issues.append(state.get("connection_message") or "System ID không khớp.")
    elif connection != "CONNECTED" or state.get("connected") is not True:
        issues.append(state.get("connection_message") or "Chưa kết nối UAV.")
    else:
        if state.get("telemetry_stale") is not False:
            issues.append("Telemetry chưa Fresh.")
        if state.get("identity_status") != "OK":
            issues.append("Chưa xác nhận System ID.")
        try:
            _latitude(state.get("lat"), "Latitude")
            _longitude(state.get("lon"), "Longitude")
        except ValueError:
            issues.append("Chưa có tọa độ GPS hợp lệ.")
        pending_health = [
            name for name, key in (
                ("Global", "health_global_ok"),
                ("Local", "health_local_ok"),
                ("Home", "health_home_ok"),
            )
            if state.get(key) is not True
        ]
        if pending_health:
            issues.append("Health chưa đạt: " + ", ".join(pending_health) + ".")
        severity = str(state.get("px4_status_severity") or "").upper()
        status_text = state.get("px4_status_text") or ""
        critical = severity in {"ERROR", "CRITICAL", "ALERT", "EMERGENCY"}
        preflight_warning = status_text.casefold().startswith("preflight")
        preflight = state.get("px4_preflight_ok")
        if preflight is False:
            message = "PX4 chưa đạt preflight ở chế độ hiện tại."
            if critical and preflight_warning:
                message += f" Cảnh báo gần nhất: {status_text}"
            issues.append(message)
        elif preflight is not True:
            issues.append("Chưa xác nhận preflight PX4.")
        # PREARM_CHECK only attests to preflight in the current PX4 mode.
        if critical and not preflight_warning:
            issues.append(f"PX4 gần nhất ({severity}): {status_text or 'Không có chi tiết'}")
    return issues


def fleet_centroid_gps(vehicles):
    """Find the horizontal centroid in a local metric frame and return GPS."""
    vehicles = tuple(vehicles)
    if not vehicles:
        raise ValueError("Cần ít nhất một UAV Fresh để tính tâm đội.")

    reference_lat = sum(vehicle.lat for vehicle in vehicles) / len(vehicles)
    reference_lon = vehicles[0].lon
    latitude_scale = math.cos(math.radians(reference_lat))
    if abs(latitude_scale) < 1e-6:
        raise ValueError("Không thể tính tâm Fleet gần vùng cực.")

    east_values = []
    north_values = []
    for vehicle in vehicles:
        delta_lon = _wrapped_longitude_delta(vehicle.lon, reference_lon)
        east_values.append(
            math.radians(delta_lon) * EARTH_RADIUS_M * latitude_scale
        )
        north_values.append(
            math.radians(vehicle.lat - reference_lat) * EARTH_RADIUS_M
        )
    east = sum(east_values) / len(east_values)
    north = sum(north_values) / len(north_values)
    return {
        "lat": reference_lat + math.degrees(north / EARTH_RADIUS_M),
        "lon": reference_lon + math.degrees(
            east / (EARTH_RADIUS_M * latitude_scale)
        ),
    }


def partition_waypoints(waypoints, vehicles, *, blocked_boundaries=()):
    """Partition the original waypoint chain, then match groups to vehicles."""
    points = _validate_waypoint_records(waypoints, "Waypoints")
    vehicle_list = tuple(sorted(
        _normalize_waypoint_vehicles(vehicles),
        key=lambda vehicle: vehicle.vehicle_id,
    ))
    xy_points, _origin = _project_points(points)
    edge_lengths = [
        math.dist(first, second)
        for first, second in zip(xy_points, xy_points[1:])
    ]
    total_length = sum(edge_lengths)
    if not math.isfinite(total_length) or total_length <= _EPSILON_M:
        raise ValueError("Tuyến Waypoints có tổng chiều dài bằng 0.")

    cumulative = [0.0]
    for length in edge_lengths:
        cumulative.append(cumulative[-1] + length)

    count = len(vehicle_list)
    result = _empty_partition_result("waypoints", total_length, vehicle_list)
    result["partition_method"] = (
        "original_waypoint_boundaries_minimax_length_then_minimum_approach"
    )
    result["positive_edge_count"] = sum(
        length > _EPSILON_M for length in edge_lengths
    )
    result["target_group_length_m"] = total_length / count if count else None
    if not count:
        result["assignment_error"] = (
            "Không có UAV đủ điều kiện để nhận Mission Waypoints (K = 0)."
        )
        result["vehicle_ids"] = []
        return result
    if result["positive_edge_count"] < count:
        result["assignment_error"] = (
            f"Tuyến chỉ có {result['positive_edge_count']} cạnh dài dương, "
            f"không thể chia thành {count} nhóm hợp lệ."
        )
        return result

    boundary_indices, group_ranges, group_lengths = _choose_waypoint_boundaries(
        cumulative, count, blocked_boundaries
    )
    if boundary_indices is None:
        result["assignment_error"] = (
            f"Không tìm được {count} nhóm Waypoints liên tiếp, mỗi nhóm có "
            "ít nhất một cạnh dài dương."
        )
        return result

    assignments, total_approach_distance = _assign_waypoint_groups(
        points, group_ranges, vehicle_list
    )
    target_length = total_length / count
    deviations = [abs(length - target_length) for length in group_lengths]
    result.update({
        "boundary_waypoint_indices": [index + 1 for index in boundary_indices],
        "boundary_waypoint_ids": [
            _waypoint_id(points[index], index) for index in boundary_indices
        ],
        "max_group_length_deviation_m": max(deviations),
        "sum_group_length_deviation_m": sum(deviations),
        "total_approach_distance_m": total_approach_distance,
    })

    for group_index, (start_index, end_index) in enumerate(group_ranges):
        vehicle, approach_distance = assignments[group_index]
        group_points = [dict(point) for point in points[start_index:end_index + 1]]
        result["partitions"].append({
            **_vehicle_data(vehicle),
            "partition_index": group_index + 1,
            "group_index": group_index + 1,
            "waypoint_start_index": start_index + 1,
            "waypoint_end_index": end_index + 1,
            "start_waypoint_id": _waypoint_id(points[start_index], start_index),
            "end_waypoint_id": _waypoint_id(points[end_index], end_index),
            "start_waypoint": dict(points[start_index]),
            "end_waypoint": dict(points[end_index]),
            "start_distance_m": cumulative[start_index],
            "end_distance_m": cumulative[end_index],
            "path_length_m": group_lengths[group_index],
            "approach_distance_m": approach_distance,
            "approach_start": {"lat": vehicle.lat, "lon": vehicle.lon},
            "points": group_points,
        })
    return result


def _choose_waypoint_boundaries(cumulative, group_count, blocked_boundaries):
    """Choose original waypoint cuts by minimax length balance and stable ties."""
    last_point_index = len(cumulative) - 1
    best = None
    choices = (index for index in range(1, last_point_index) if index not in blocked_boundaries)
    for cuts in combinations(choices, group_count - 1):
        boundaries = (0, *cuts, last_point_index)
        lengths = tuple(
            cumulative[end] - cumulative[start]
            for start, end in zip(boundaries, boundaries[1:])
        )
        if any(length <= _EPSILON_M for length in lengths):
            continue
        target = cumulative[-1] / group_count
        deviations = tuple(abs(length - target) for length in lengths)
        candidate = (max(deviations), sum(deviations), cuts, lengths)
        if best is None or _waypoint_partition_is_better(candidate, best):
            best = candidate
    if best is None:
        return None, None, None
    cuts = best[2]
    boundaries = (0, *cuts, last_point_index)
    ranges = tuple(zip(boundaries, boundaries[1:]))
    return cuts, ranges, best[3]


def _waypoint_partition_is_better(candidate, best):
    tolerance = 1e-9
    if candidate[0] < best[0] - tolerance:
        return True
    if candidate[0] > best[0] + tolerance:
        return False
    if candidate[1] < best[1] - tolerance:
        return True
    if candidate[1] > best[1] + tolerance:
        return False
    return candidate[2] < best[2]


def _assign_waypoint_groups(points, group_ranges, vehicles):
    """Find the minimum-total-approach bijection with deterministic ties."""
    return _assign_groups_by_approach(
        [points[start] for start, _ in group_ranges], vehicles
    )


def _assign_groups_by_approach(starts, vehicles):
    best_groups = None
    best_total = None
    tolerance = 1e-9
    for group_order in permutations(range(len(starts))):
        distances = tuple(
            _gps_distance_m(
                {"lat": vehicle.lat, "lon": vehicle.lon}, starts[group_index]
            )
            for vehicle, group_index in zip(vehicles, group_order)
        )
        total = sum(distances)
        if (best_total is None or total < best_total - tolerance
                or (abs(total - best_total) <= tolerance
                    and group_order < best_groups)):
            best_total = total
            best_groups = group_order

    assigned = [None] * len(starts)
    for vehicle, group_index in zip(vehicles, best_groups):
        approach = _gps_distance_m(
            {"lat": vehicle.lat, "lon": vehicle.lon}, starts[group_index]
        )
        assigned[group_index] = (vehicle, approach)
    return tuple(assigned), best_total


def _gps_distance_m(first, second):
    mean_latitude = math.radians((first["lat"] + second["lat"]) / 2.0)
    east = (
        math.radians(_wrapped_longitude_delta(second["lon"], first["lon"]))
        * EARTH_RADIUS_M * math.cos(mean_latitude)
    )
    north = math.radians(second["lat"] - first["lat"]) * EARTH_RADIUS_M
    return math.hypot(east, north)


def _waypoint_id(point, index):
    for key in ("id", "waypoint_id"):
        value = point.get(key)
        if value is not None and str(value).strip():
            return value
    return f"W{point.get('original_waypoint_index', index + 1)}"


def partition_polygonal_spiral(trajectory, vehicles):
    """Balance straight distance and assign whole analytic arcs to groups."""
    if not isinstance(trajectory, dict):
        raise ValueError("Quỹ đạo Polygonal Spiral không hợp lệ.")
    segments = trajectory.get("segments")
    origin = trajectory.get("local_frame_origin")
    if not isinstance(segments, list) or not segments:
        raise ValueError("Quỹ đạo Polygonal Spiral không có segment.")
    if not isinstance(origin, dict):
        raise ValueError("Quỹ đạo thiếu local_frame_origin.")
    origin = {
        "lat": _latitude(origin.get("lat"), "Latitude local frame"),
        "lon": _longitude(origin.get("lon"), "Longitude local frame"),
    }

    normalized_segments = []
    total_length = 0.0
    previous_xy = None
    for index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict):
            raise ValueError(f"Segment {index} không hợp lệ.")
        length = _finite_number(segment.get("length_m"), f"Segment {index} length")
        if length <= _EPSILON_M:
            raise ValueError(f"Segment {index} phải có chiều dài dương.")
        start = _segment_point(segment.get("start"), origin, f"Segment {index} start")
        end = _segment_point(segment.get("end"), origin, f"Segment {index} end")
        if previous_xy is not None and math.dist(previous_xy, start["xy"]) > _EPSILON_M:
            raise ValueError(f"Quỹ đạo bị đứt tại segment {index}.")
        geometry_kind = segment.get("type")
        is_arc = geometry_kind == "circular_arc"
        if is_arc:
            _arc_parameterization(segment, index)
        straight_length = 0.0 if is_arc else math.dist(start["xy"], end["xy"])
        if not is_arc and straight_length <= _EPSILON_M:
            raise ValueError(f"Đoạn thẳng {index} có hai đầu trùng nhau.")
        normalized_segments.append({
            "source": segment,
            "start": start,
            "end": end,
            "length_m": length,
            "straight_length_m": straight_length,
        })
        total_length += length
        previous_xy = end["xy"]
    if total_length <= _EPSILON_M:
        raise ValueError("Quỹ đạo Polygonal Spiral có tổng chiều dài bằng 0.")

    vehicle_list = sorted(
        _normalize_waypoint_vehicles(vehicles), key=lambda vehicle: vehicle.vehicle_id
    )
    result = _empty_partition_result("polygonal_spiral", total_length, vehicle_list)
    straight_total = sum(segment["straight_length_m"] for segment in normalized_segments)
    result.update({
        "partition_method": "equal_straight_length_then_minimum_approach",
        "total_straight_length_m": straight_total,
    })
    count = len(vehicle_list)
    if not count:
        result["assignment_error"] = "Không có UAV đủ điều kiện nhận quỹ đạo."
        return result
    if count > 3:
        result["assignment_error"] = "Phân công quỹ đạo này hỗ trợ tối đa 3 UAV."
        return result
    if count > 1 and straight_total <= _EPSILON_M:
        result["assignment_error"] = "Tuyến không có đoạn thẳng để chia cho nhiều UAV."
        return result

    groups = _split_spiral_groups(normalized_segments, straight_total, count, origin)
    starts = [group[0]["start"] for group in groups]
    assignments, total_approach = _assign_groups_by_approach(starts, vehicle_list)
    result["total_approach_distance_m"] = total_approach
    path_cursor = 0.0
    for index, fragments in enumerate(groups):
        vehicle, approach = assignments[index]
        display_points = []
        for fragment in fragments:
            for point in _sample_fragment(fragment, origin):
                _append_distinct(display_points, point)
        path_length = sum(fragment["length_m"] for fragment in fragments)
        result["partitions"].append({
            **_vehicle_data(vehicle),
            "group_index": index + 1,
            "partition_index": index + 1,
            "start": fragments[0]["start"],
            "end": fragments[-1]["end"],
            "start_distance_m": path_cursor,
            "end_distance_m": path_cursor + path_length,
            "path_length_m": path_length,
            "straight_length_m": sum(
                math.dist(
                    _segment_point(fragment["start"], origin, "Đầu đoạn")["xy"],
                    _segment_point(fragment["end"], origin, "Cuối đoạn")["xy"],
                )
                for fragment in fragments
                if fragment["type"] != "circular_arc"
            ),
            "approach_start": {"lat": vehicle.lat, "lon": vehicle.lon},
            "approach_distance_m": approach,
            "points": display_points,
            "segments": fragments,
        })
        path_cursor += path_length
    return result


def _split_spiral_groups(segments, straight_total, count, origin):
    cuts = [straight_total * index / count for index in range(1, count)]
    # Keep the comparison tolerance smaller than the gap between cut targets.
    tolerance = min(_EPSILON_M, straight_total / count / 4)
    groups = [[]]
    cursor = 0.0
    cut_index = 0
    for segment in segments:
        length = segment["straight_length_m"]
        if length == 0.0:
            groups[-1].append(deepcopy(segment["source"]))
            continue

        end = cursor + length
        start_fraction = 0.0
        while cut_index < len(cuts) and cuts[cut_index] <= end + tolerance:
            cut = cuts[cut_index]
            fraction = 1.0 if abs(end - cut) <= tolerance else (cut - cursor) / length
            groups[-1].append(_line_fragment(segment, start_fraction, fraction, origin))
            # Close the group before processing the next segment, including arcs.
            groups.append([])
            start_fraction = fraction
            cut_index += 1
        if start_fraction < 1.0:
            groups[-1].append(_line_fragment(segment, start_fraction, 1.0, origin))
        cursor = end
    if len(groups) != count or any(not group for group in groups):
        raise ValueError("Không thể tạo đủ nhóm quỹ đạo liên tiếp.")
    return groups


def _empty_partition_result(algorithm, total_length, vehicles):
    return {
        "algorithm": algorithm,
        "partition_method": "equal_cumulative_path_length",
        "total_path_length_m": total_length,
        "vehicle_ids": [vehicle.vehicle_id for vehicle in vehicles],
        "partitions": [],
    }


def _normalize_waypoint_vehicles(vehicles):
    normalized = []
    for vehicle in vehicles:
        if isinstance(vehicle, FleetVehicle):
            normalized.append(vehicle)
        elif isinstance(vehicle, dict):
            normalized.append(FleetVehicle(
                vehicle_id=str(vehicle["vehicle_id"]),
                label=str(vehicle["label"]),
                marker_color=str(vehicle["marker_color"]),
                lat=_latitude(vehicle.get("lat"), "UAV latitude"),
                lon=_longitude(vehicle.get("lon"), "UAV longitude"),
            ))
        else:
            raise ValueError("Cấu hình UAV phân công không hợp lệ.")
    ids = [vehicle.vehicle_id for vehicle in normalized]
    if len(set(ids)) != len(ids):
        raise ValueError("Danh sách UAV phân công có vehicle_id bị trùng.")
    return tuple(normalized)


def _vehicle_data(vehicle):
    return {
        "vehicle_id": vehicle.vehicle_id,
        "label": vehicle.label,
        "marker_color": vehicle.marker_color,
    }


def _validate_gps_points(points, label):
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise ValueError(f"{label} cần ít nhất hai tọa độ.")
    normalized = []
    for index, point in enumerate(points, start=1):
        if not isinstance(point, dict):
            raise ValueError(f"{label} điểm {index} không hợp lệ.")
        normalized.append({
            "lat": _latitude(point.get("lat"), f"{label} điểm {index} latitude"),
            "lon": _longitude(point.get("lon"), f"{label} điểm {index} longitude"),
        })
    return normalized


def _validate_waypoint_records(points, label):
    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise ValueError(f"{label} cần ít nhất hai tọa độ.")
    normalized = []
    for index, point in enumerate(points, start=1):
        if not isinstance(point, dict):
            raise ValueError(f"{label} điểm {index} không hợp lệ.")
        normalized_point = dict(point)
        normalized_point["lat"] = _latitude(
            point.get("lat"), f"{label} điểm {index} latitude"
        )
        normalized_point["lon"] = _longitude(
            point.get("lon"), f"{label} điểm {index} longitude"
        )
        normalized.append(normalized_point)
    return normalized


def _project_points(points):
    reference_lat = points[0]["lat"]
    reference_lon = points[0]["lon"]
    latitude_scale = math.cos(math.radians(reference_lat))
    if abs(latitude_scale) < 1e-6:
        raise ValueError("Không thể chia tuyến gần vùng cực.")
    projected = []
    for point in points:
        delta_lon = _wrapped_longitude_delta(point["lon"], reference_lon)
        projected.append((
            math.radians(delta_lon) * EARTH_RADIUS_M * latitude_scale,
            math.radians(point["lat"] - reference_lat) * EARTH_RADIUS_M,
        ))
    return projected, (reference_lat, reference_lon, latitude_scale)


def _unproject_point(point, origin):
    reference_lat, reference_lon, latitude_scale = origin
    return {
        "lat": reference_lat + math.degrees(point[1] / EARTH_RADIUS_M),
        "lon": _normalize_longitude(
            reference_lon
            + math.degrees(point[0] / (EARTH_RADIUS_M * latitude_scale))
        ),
    }


def _segment_point(point, origin, label):
    if not isinstance(point, dict):
        raise ValueError(f"{label} không hợp lệ.")
    lat = _latitude(point.get("lat"), f"{label} latitude")
    lon = _longitude(point.get("lon"), f"{label} longitude")
    x = point.get("x_m")
    y = point.get("y_m")
    if x is None or y is None:
        reference_lat = origin["lat"]
        latitude_scale = math.cos(math.radians(reference_lat))
        x = math.radians(_wrapped_longitude_delta(lon, origin["lon"]))
        x *= EARTH_RADIUS_M * latitude_scale
        y = math.radians(lat - reference_lat) * EARTH_RADIUS_M
    return {"xy": (_finite_number(x, f"{label} East"),
                   _finite_number(y, f"{label} North")),
            "lat": lat, "lon": lon}


def _arc_parameterization(segment, index):
    geometry = segment.get("geometry")
    parameterization = (
        geometry.get("parameterization")
        if isinstance(geometry, dict) else None
    )
    if not isinstance(parameterization, dict):
        raise ValueError(f"Cung segment {index} thiếu tham số analytic.")
    center = parameterization.get("center_xy_m")
    if not isinstance(center, (list, tuple)) or len(center) != 2:
        raise ValueError(f"Cung segment {index} thiếu tâm.")
    return {
        "center_xy_m": [
            _finite_number(center[0], f"Cung {index} center East"),
            _finite_number(center[1], f"Cung {index} center North"),
        ],
        "radius_m": _positive_number(
            parameterization.get("radius_m"), f"Cung {index} radius"
        ),
        "theta_start_rad": _finite_number(
            parameterization.get("theta_start_rad"), f"Cung {index} theta start"
        ),
        "theta_sweep_rad": _finite_number(
            parameterization.get("theta_sweep_rad"), f"Cung {index} theta sweep"
        ),
    }


def _line_fragment(segment, first_fraction, second_fraction, origin):
    source = segment["source"]
    if first_fraction == 0.0 and second_fraction == 1.0:
        return deepcopy(source)
    start_xy = segment["start"]["xy"]
    end_xy = segment["end"]["xy"]
    first = _interpolate_xy(start_xy, end_xy, first_fraction)
    second = _interpolate_xy(start_xy, end_xy, second_fraction)
    frame = (origin["lat"], origin["lon"], math.cos(math.radians(origin["lat"])))
    start = (deepcopy(source["start"]) if first_fraction == 0.0
             else _unproject_point(first, frame))
    end = (deepcopy(source["end"]) if second_fraction == 1.0
           else _unproject_point(second, frame))
    start.update({"x_m": first[0], "y_m": first[1]})
    end.update({"x_m": second[0], "y_m": second[1]})
    dx, dy = second[0] - first[0], second[1] - first[1]
    length = math.hypot(dx, dy)
    fragment = {
        "index": source.get("index"),
        "source_segment_index": source.get("index"),
        "type": source.get("type", "boundary_scan"),
        "layer_index": source.get("layer_index"),
        "start": start,
        "end": end,
        "length_m": length,
        "tangent_xy": [dx / length, dy / length],
        "geometry": {
            "kind": "line",
            "parameterization": {
                "origin_xy_m": list(first),
                "direction_xy_m": [dx, dy],
                "t_start": 0.0,
                "t_end": 1.0,
            },
        },
    }
    return fragment


def clip_spiral_line(segment, first_fraction, second_fraction, origin):
    """Build an analytic line for a subsection of an existing route segment."""
    return _line_fragment({
        "source": segment,
        "start": _segment_point(segment["start"], origin, "Đầu đoạn"),
        "end": _segment_point(segment["end"], origin, "Cuối đoạn"),
    }, first_fraction, second_fraction, origin)


def _sample_fragment(fragment, origin):
    if fragment["type"] != "circular_arc":
        return [fragment["start"], fragment["end"]]
    parameterization = fragment["geometry"]["parameterization"]
    length = fragment["length_m"]
    radius = parameterization["radius_m"]
    sweep = parameterization["theta_sweep_rad"]
    sample_count = max(2, math.ceil(length / 1.0))
    center = parameterization["center_xy_m"]
    projected_origin = (
        origin["lat"], origin["lon"], math.cos(math.radians(origin["lat"]))
    )
    points = []
    for index in range(sample_count + 1):
        theta = parameterization["theta_start_rad"] + sweep * index / sample_count
        xy = (center[0] + radius * math.cos(theta),
              center[1] + radius * math.sin(theta))
        point = _unproject_point(xy, projected_origin)
        point.update({"x_m": xy[0], "y_m": xy[1]})
        points.append(point)
    points[0], points[-1] = fragment["start"], fragment["end"]
    return points


def _append_distinct(points, point):
    if not points or math.dist(
        (points[-1]["lat"], points[-1]["lon"]),
        (point["lat"], point["lon"]),
    ) > 1e-12:
        points.append(point)


def _interpolate_xy(first, second, fraction):
    return (
        first[0] + (second[0] - first[0]) * fraction,
        first[1] + (second[1] - first[1]) * fraction,
    )


def _wrapped_longitude_delta(longitude, reference):
    return (longitude - reference + 180.0) % 360.0 - 180.0


def _normalize_longitude(longitude):
    return (longitude + 180.0) % 360.0 - 180.0


def _latitude(value, label):
    number = _finite_number(value, label)
    if not -90.0 <= number <= 90.0:
        raise ValueError(f"{label} nằm ngoài [-90, 90].")
    return number


def _longitude(value, label):
    number = _finite_number(value, label)
    if not -180.0 <= number <= 180.0:
        raise ValueError(f"{label} nằm ngoài [-180, 180].")
    return number


def _finite_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} phải là số hữu hạn.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} phải là số hữu hạn.")
    return number


def _positive_number(value, label):
    number = _finite_number(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} phải lớn hơn 0.")
    return number
