"""Replan the unconfirmed portion of a SITL search mission."""

from itertools import accumulate, combinations
import math
from uuid import uuid4

from .mission_coordinator import TaskStatus
from .route_partition import (
    _append_distinct, _assign_groups_by_approach, _EPSILON_M, _gps_distance_m,
    _sample_fragment, _segment_point, _vehicle_data, clip_spiral_line, partition_waypoints,
)


def build_recovery_partition(plan, vehicles, excluded, reason, *, surveyed_waypoints=()):
    """Balance the remaining work and assign it to the available UAVs."""
    vehicles = tuple(sorted(vehicles, key=lambda vehicle: vehicle.vehicle_id))
    if plan.method == "waypoints":
        result = _replan_waypoints(plan, vehicles, surveyed_waypoints)
    else:
        result = _replan_continuous(plan, vehicles)
    if result is None:
        return None

    original_loads = [task.route.get("flight_length_m", task.route["path_length_m"])
                      for task in plan.tasks.values()]
    loads = [group.get("flight_length_m", group["path_length_m"]) for group in result["partitions"]]
    return {
        **result,
        "route_id": plan.route_id, "route_version": uuid4().hex,
        "area_id": plan.area_id, "area_name": plan.area_name,
        "algorithm": plan.method, "frame": plan.frame, "recovery": True,
        "previous_version": plan.version, "excluded": sorted(excluded), "reason": reason,
        "previous_load_spread_m": max(original_loads) - min(original_loads),
        "load_spread_m": max(loads) - min(loads),
    }


def _replan_waypoints(plan, vehicles, surveyed_waypoints):
    surveyed = set(surveyed_waypoints)
    for task in plan.tasks.values():
        surveyed.update(task.surveyed_waypoint_numbers())
    remaining = {}
    anchors = set()
    for task in plan.tasks.values():
        if task.status is TaskStatus.COMPLETED:
            continue
        points = task.route["points"]
        reached = task.reached_waypoint_count
        # Keep the last confirmed point only if the next target of this group is unconfirmed.
        if 0 < reached < len(points) and task.waypoint_number(reached) not in surveyed:
            number = task.waypoint_number(reached - 1)
            anchors.add(number)
            remaining[number] = {**points[reached - 1], "original_waypoint_index": number,
                                 "recovery_anchor": True}
        for offset in range(reached, len(points)):
            number = task.waypoint_number(offset)
            if number not in surveyed:
                remaining[number] = {**points[offset], "original_waypoint_index": number}
            elif (points[offset].get("recovery_anchor") and offset + 1 < len(points)
                  and task.waypoint_number(offset + 1) not in surveyed):
                # A second failure can occur before this UAV reaches an inherited anchor.
                anchors.add(number)
                remaining[number] = points[offset]
    if not remaining:
        return None
    if not vehicles:
        raise ValueError("Không còn UAV đủ điều kiện nhận phần tuyến còn lại.")

    # An ordinal is shared at group boundaries. Different ordinals may have the same GPS.
    points = [remaining[index] for index in sorted(remaining)]
    if len(points) == 1:
        result = _assign_last_waypoint(points[0], vehicles)
    else:
        blocked = {index for index, point in enumerate(points)
                   if point["original_waypoint_index"] in anchors}
        result = partition_waypoints(points, vehicles, blocked_boundaries=blocked)
        if result.get("assignment_error"):
            # Pick the largest feasible team and minimize its approach distance.
            for count in range(min(len(vehicles) - 1, result["positive_edge_count"]), 0, -1):
                options = (partition_waypoints(points, subset, blocked_boundaries=blocked)
                           for subset in combinations(vehicles, count))
                result = min((option for option in options if not option.get("assignment_error")),
                             key=lambda option: option["total_approach_distance_m"], default=result)
                if not result.get("assignment_error"):
                    break
            else:
                raise ValueError(result["assignment_error"])
    return {
        **result,
        "original_route_version": plan.original_route_version,
        "unassigned_labels": [vehicle.label for vehicle in vehicles
                              if vehicle.vehicle_id not in result["vehicle_ids"]],
    }


def _assign_last_waypoint(point, vehicles):
    vehicle = min(vehicles, key=lambda v: _gps_distance_m({"lat": v.lat, "lon": v.lon}, point))
    start = {"lat": vehicle.lat, "lon": vehicle.lon}
    distance = _gps_distance_m(start, point)
    name = point.get("id") or point.get("waypoint_id") or f"W{point['original_waypoint_index']}"
    return {
        "vehicle_ids": [vehicle.vehicle_id], "positive_edge_count": 0,
        "total_path_length_m": 0.0, "total_approach_distance_m": distance,
        "partitions": [{
            **_vehicle_data(vehicle), "group_index": 1, "partition_index": 1,
            "points": [point], "path_length_m": 0.0,
            "waypoint_start_index": 1, "waypoint_end_index": 1,
            "start_waypoint_id": name, "end_waypoint_id": name,
            "start_waypoint": point, "end_waypoint": point,
            "start_distance_m": 0.0, "end_distance_m": 0.0,
            "approach_start": start, "approach_distance_m": distance,
        }],
    }


def _remaining_continuous(task, origin):
    if task.status is TaskStatus.COMPLETED:
        return []
    remaining = []
    for index, segment in enumerate(task.route["segments"][task.restart_index:],
                                    start=task.restart_index):
        if segment["type"] == "recovery_transit":
            continue
        if index == task.restart_index and segment["type"] != "circular_arc":
            fraction = task.confirmed_segment_fraction
            if segment["length_m"] * (1.0 - fraction) <= _EPSILON_M:
                continue
            segment = clip_spiral_line(segment, fraction, 1.0, origin)
        remaining.append(segment)
    return remaining


def _connect_search_segments(segments, origin):
    route = []
    for segment in segments:
        if route:
            start = route[-1]["end"]
            end = segment["start"]
            start_xy = _segment_point(start, origin, "Đầu chặng nối")["xy"]
            end_xy = _segment_point(end, origin, "Cuối chặng nối")["xy"]
            gap = math.dist(start_xy, end_xy)
            if gap > _EPSILON_M:
                route.append({"type": "recovery_transit", "start": start, "end": end,
                              "length_m": gap})
        route.append(segment)
    return route


def _split_continuous_route(route, count, origin):
    """Cut a connected chain near equal travel distances, with search in every group."""
    if count == 1:
        return [route] if any(s["type"] != "recovery_transit" for s in route) else None
    cumulative = list(accumulate((segment["length_m"] for segment in route), initial=0.0))
    target = cumulative[-1] / count
    cuts = [(distance, index, 0.0) for index, distance in enumerate(cumulative[1:-1], 1)]
    for index, segment in enumerate(route):
        if segment["type"] not in {"circular_arc", "recovery_transit"} and (
                cumulative[index] + _EPSILON_M < target < cumulative[index + 1] - _EPSILON_M):
            cuts.append((target, index, (target - cumulative[index]) / segment["length_m"]))
            break
    for _, index, fraction in sorted(cuts, key=lambda cut: (abs(cut[0] - target), cut[0])):
        left, right = route[:index], route[index:]
        if fraction:
            segment = route[index]
            left.append(clip_spiral_line(segment, 0.0, fraction, origin))
            right[0] = clip_spiral_line(segment, fraction, 1.0, origin)
        if not any(segment["type"] != "recovery_transit" for segment in left):
            continue
        remaining_groups = _split_continuous_route(right, count - 1, origin)
        if remaining_groups is not None:
            return [left, *remaining_groups]
    return None


def _replan_continuous(plan, vehicles):
    tasks = sorted(plan.tasks.values(), key=lambda task: task.group_index)
    if all(task.status is TaskStatus.COMPLETED for task in tasks):
        return None
    origin = plan.frame.get("local_frame_origin")
    if not origin:
        raise ValueError("Kế hoạch thiếu gốc hình học Polygonal Spiral.")
    search_segments = [segment for task in tasks for segment in _remaining_continuous(task, origin)]
    if not search_segments:
        return None
    if not vehicles:
        raise ValueError("Không còn UAV đủ điều kiện nhận phần tuyến còn lại.")
    route = _connect_search_segments(search_segments, origin)

    for count in range(len(vehicles), 0, -1):
        groups = _split_continuous_route(route, count, origin)
        if groups is not None:
            break
    # A gap between two different groups is covered by their approaches, not by a transit leg.
    for group in groups:
        if group[0]["type"] == "recovery_transit":
            del group[0]
        if group[-1]["type"] == "recovery_transit":
            group.pop()
    starts = [group[0]["start"] for group in groups]
    assignments, total_approach = min(
        (_assign_groups_by_approach(starts, subset) for subset in combinations(vehicles, count)),
        key=lambda candidate: candidate[1],
    )
    assigned_ids = {vehicle.vehicle_id for vehicle, _ in assignments}
    partitions = []
    for number, (segments, (vehicle, approach)) in enumerate(zip(groups, assignments), 1):
        preview = []
        for segment in segments:
            for point in _sample_fragment(segment, origin):
                _append_distinct(preview, point)
        search = [segment for segment in segments if segment["type"] != "recovery_transit"]
        search_length = sum(segment["length_m"] for segment in search)
        travel_length = sum(segment["length_m"] for segment in segments)
        partitions.append({
            **_vehicle_data(vehicle), "group_index": number, "partition_index": number,
            "points": preview, "segments": segments,
            "path_length_m": search_length, "flight_length_m": travel_length,
            "transit_length_m": travel_length - search_length,
            "straight_length_m": sum(s["length_m"] for s in search if s["type"] != "circular_arc"),
            "approach_start": {"lat": vehicle.lat, "lon": vehicle.lon},
            "approach_distance_m": approach,
        })
    return {
        "partitions": partitions,
        "original_route_version": plan.original_route_version,
        "total_path_length_m": sum(group["flight_length_m"] for group in partitions),
        "total_search_length_m": sum(group["path_length_m"] for group in partitions),
        "total_approach_distance_m": total_approach,
        "unassigned_labels": [v.label for v in vehicles if v.vehicle_id not in assigned_ids],
    }
