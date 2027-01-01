"""Reconstruct fleet metrics from archive records without filling telemetry gaps."""

from collections import defaultdict
import csv
from datetime import datetime
import json
import math
from statistics import pstdev

from swarm.route_partition import EARTH_RADIUS_M, _gps_distance_m, _project_points, _segment_point
from trajectory_planning.coverage.archimedean_spiral import _point_in_polygon


MAX_SAMPLE_GAP_S = 2.0
MAX_BATTERY_GAP_S = 5.0


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _sum_known(values):
    values = [value for value in values if value is not None]
    return sum(values) if values else None


def _gps(data):
    lat, lon = data.get("lat"), data.get("lon")
    return (_finite(lat) and _finite(lon) and abs(lat) <= 90 and abs(lon) <= 180)


def _waypoint_error(sample, route):
    points = route.get("points", [])
    current = sample.get("reached_waypoint_count")
    if type(current) is not int or not 0 < current < len(points) or not _gps(sample):
        return None
    first_point, next_point = points[current - 1], points[current]
    if (first_point.get("original_waypoint_index") is not None
            and next_point["original_waypoint_index"] != first_point["original_waypoint_index"] + 1):
        return None
    first, second, uav = _project_points([first_point, next_point, sample])[0]
    dx, dy = second[0] - first[0], second[1] - first[1]
    length = math.hypot(dx, dy)
    if length <= 1e-7:
        return None
    x, y = uav[0] - first[0], uav[1] - first[1]
    if not 0 <= (x * dx + y * dy) / length <= length:
        return None
    return (dx * y - dy * x) / length


def _stamp_delta(first, second):
    try:
        return (datetime.fromisoformat(second.replace("Z", "+00:00"))
                - datetime.fromisoformat(first.replace("Z", "+00:00"))).total_seconds()
    except (AttributeError, TypeError, ValueError):
        return None


def _vehicle_metrics(records, assignments, method):
    rms_error = xy_distance = air_time = energy = None
    phases = {}
    errors = []
    cte_series, actual_speed, desired_speed = [], [], []
    gps_points = []
    battery_values = []
    gps_prev = battery_prev = air_prev = None
    invalid = missing_intervals = 0
    gap_s = 0.0
    first_airborne = last_landed = None
    last_counter = setpoint_updates = None
    for rec in records:
        data, elapsed = rec["data"], rec["elapsed_s"]
        if rec["kind"] in {"counter_baseline", "telemetry"}:
            counter = data.get("offboard_setpoint_updates")
            if type(counter) is int:
                if last_counter is not None and counter >= last_counter:
                    setpoint_updates = (setpoint_updates or 0) + counter - last_counter
                last_counter = counter
            elif rec["kind"] == "telemetry" and data.get("quality") == "DISCONNECTED":
                last_counter = None
        if rec["kind"] == "tracking":
            error = data.get("cross_track_error_m")
            if _finite(error):
                errors.append(error)
                cte_series.append((elapsed, error))
            north, east = data.get("desired_vn_m_s"), data.get("desired_ve_m_s")
            if _finite(north) and _finite(east):
                desired_speed.append((elapsed, math.hypot(north, east)))
            continue
        if rec["kind"] != "telemetry":
            continue
        if data.get("quality") != "FRESH":
            invalid += 1
            actual_speed.append((elapsed, None))
            desired_speed.append((elapsed, None))
            cte_series.append((elapsed, None))
            continue
        if data.get("in_air") is True and first_airborne is None:
            first_airborne = elapsed
        if data.get("in_air") is False and first_airborne is not None:
            last_landed = elapsed
        if air_prev:
            previous_time, previous_data, previous_invalid = air_prev
            dt = elapsed - previous_time
            if invalid != previous_invalid or dt > MAX_SAMPLE_GAP_S:
                gap_s += max(0, dt)
                missing_intervals += 1
                actual_speed.append((elapsed, None))
                desired_speed.append((elapsed, None))
                cte_series.append((elapsed, None))
            elif data.get("in_air") is True and previous_data.get("in_air") is True:
                air_time = (air_time or 0.0) + max(0, dt)
        air_prev = (elapsed, data, invalid)
        north, east = data.get("velocity_north_m_s"), data.get("velocity_east_m_s")
        if data.get("new_navigation") and _finite(north) and _finite(east):
            actual_speed.append((elapsed, math.hypot(north, east)))
        if data.get("new_gps") and _gps(data):
            phase = data.get("phase")
            if gps_prev and data.get("in_air") is True and gps_prev[0].get("in_air") is True:
                dt = _stamp_delta(gps_prev[0].get("gps_timestamp_utc"), data.get("gps_timestamp_utc"))
                if dt is not None and 0 < dt <= MAX_SAMPLE_GAP_S and gps_prev[1] == invalid:
                    d = _gps_distance_m(gps_prev[0], data)
                    xy_distance = (xy_distance or 0.0) + d
                    if phase == gps_prev[0].get("phase") and phase:
                        phases[phase] = phases.get(phase, 0.0) + d
            if phase == "SEARCH" and data.get("in_air") is True:
                gps_points.append({"lat": data["lat"], "lon": data["lon"]})
                if method == "waypoints":
                    error = _waypoint_error(data, assignments.get(rec["task_id"], {}))
                    if _finite(error):
                        errors.append(error)
                        cte_series.append((elapsed, error))
            gps_prev = (data, invalid)
        stamp = data.get("battery_timestamp_utc")
        voltage, current, remaining = (data.get(field) for field in
                                       ("battery_voltage_v", "battery_current_a", "battery_percent"))
        age = _stamp_delta(stamp, rec["timestamp_utc"])
        if age is None or not 0 <= age <= MAX_BATTERY_GAP_S:
            continue
        if _finite(remaining) and 0 <= remaining <= 100:
            battery_values.append(remaining)
        if (_finite(voltage) and voltage > 0 and _finite(current) and current >= 0
                and data.get("in_air") is True):
            if battery_prev and battery_prev[0] == stamp:
                continue
            if battery_prev and battery_prev[2] == invalid:
                dt = _stamp_delta(battery_prev[0], stamp)
                if dt is not None and 0 < dt <= MAX_BATTERY_GAP_S:
                    energy = (energy or 0.0) + (battery_prev[1] + voltage * current) / 2 * dt / 3600
            battery_prev = (stamp, voltage * current, invalid)
        else:
            battery_prev = None
    if air_prev and invalid != air_prev[2]:
        missing_intervals += 1
    if errors:
        rms_error = math.sqrt(sum(error ** 2 for error in errors) / len(errors))
    return {
        "distance_m": xy_distance, "phase_distance_m": phases, "observed_air_time_s": air_time,
        "landing_after_takeoff_s": (last_landed - first_airborne
                                   if last_landed is not None and first_airborne is not None else None),
        "energy_wh": energy, "battery_start_percent": battery_values[0] if battery_values else None,
        "battery_last_percent": battery_values[-1] if battery_values else None,
        "cte_rms_m": rms_error, "cte_sample_count": len(errors),
        "missing_intervals": missing_intervals, "gap_s": gap_s,
        "cte_series": cte_series, "actual_speed_series": actual_speed,
        "desired_speed_series": desired_speed,
        "offboard_setpoint_updates": setpoint_updates,
    }, gps_points


def _completion(method, baseline, attempts, frame):
    if not baseline:
        return None
    if method == "waypoints":
        def numbers(route, count):
            return {p.get("original_waypoint_index", route.get("waypoint_start_index", 1) + i)
                    for i, p in enumerate(route["points"][:count])}
        expected = set().union(*(numbers(r, len(r["points"])) for r in baseline))
        reached = set().union(*(numbers(r, data["reached_waypoint_count"]) for r, data in attempts))
        return 100 * len(expected & reached) / len(expected) if expected else None
    origin = frame.get("local_frame_origin")
    if not origin:
        return None
    spans = defaultdict(list)
    for route, state in attempts:
        index = state["restart_index"]
        complete = state["status"] == "COMPLETED"
        for i, segment in enumerate(route["segments"]):
            if segment["type"] == "recovery_transit" or (not complete and i > index):
                continue
            fraction = 1.0 if complete or i < index else state["confirmed_segment_fraction"]
            if segment["type"] == "circular_arc" and fraction < 1:
                continue
            if fraction > 0:
                spans[segment.get("index")].append((segment, fraction))
    length = covered = 0.0
    for route in baseline:
        for segment in route["segments"]:
            length += segment["length_m"]
            candidates = spans[segment.get("index")]
            if segment["type"] == "circular_arc":
                if any(other["geometry"] == segment["geometry"] for other, _ in candidates):
                    covered += segment["length_m"]
                continue
            start = _segment_point(segment["start"], origin, "Đầu đoạn")["xy"]
            end = _segment_point(segment["end"], origin, "Cuối đoạn")["xy"]
            dx, dy = end[0] - start[0], end[1] - start[1]
            denominator = dx ** 2 + dy ** 2
            if denominator <= 1e-14:
                continue
            intervals = []
            for other, fraction in candidates:
                first = _segment_point(other["start"], origin, "Đầu đoạn")["xy"]
                last = _segment_point(other["end"], origin, "Cuối đoạn")["xy"]
                a = ((first[0] - start[0]) * dx + (first[1] - start[1]) * dy) / denominator
                b = ((last[0] - start[0]) * dx + (last[1] - start[1]) * dy) / denominator
                intervals.append((max(0.0, a), min(1.0, a + (b - a) * fraction)))
            cursor = 0.0
            for a, b in sorted(intervals):
                if b > max(a, cursor):
                    covered += (b - max(a, cursor)) * segment["length_m"]
                    cursor = b
    return min(100.0, 100 * covered / length) if length > 0 else None


def _coverage(frame, gps):
    side = frame.get("camera_footprint_side_m")
    area = frame.get("area_coordinates") or ()
    if not _finite(side) or side <= 0 or len(area) < 3 or not any(gps.values()):
        return None
    polygon, (lat, lon, scale) = _project_points(area)
    xmin, xmax = min(x for x, _ in polygon), max(x for x, _ in polygon)
    ymin, ymax = min(y for _, y in polygon), max(y for _, y in polygon)
    resolution = max(0.25, min(side / 4, 2.0), (max(xmax - xmin, ymax - ymin) / 160))
    columns, rows = math.ceil((xmax - xmin) / resolution), math.ceil((ymax - ymin) / resolution)
    inside = {(col, row) for col in range(columns) for row in range(rows)
              if _point_in_polygon((xmin + (col + 0.5) * resolution,
                                    ymin + (row + 0.5) * resolution), polygon)}
    if not inside:
        return None
    covered = set()
    shared = set()
    for points in gps.values():
        local = set()
        for point in points:
            x = math.radians((point["lon"] - lon + 180) % 360 - 180) * EARTH_RADIUS_M * scale
            y = math.radians(point["lat"] - lat) * EARTH_RADIUS_M
            first_col = max(0, math.ceil((x - side / 2 - xmin) / resolution - 0.5))
            last_col = min(columns - 1, math.floor((x + side / 2 - xmin) / resolution - 0.5))
            first_row = max(0, math.ceil((y - side / 2 - ymin) / resolution - 0.5))
            last_row = min(rows - 1, math.floor((y + side / 2 - ymin) / resolution - 0.5))
            local.update((col, row) for col in range(first_col, last_col + 1)
                         for row in range(first_row, last_row + 1) if (col, row) in inside)
        shared.update(covered & local)
        covered.update(local)
    return {"covered_percent": 100 * len(covered) / len(inside),
            "overlap_percent": 100 * len(shared) / len(inside), "grid_m": resolution,
            "footprint_side_m": side, "model": "square_axis_aligned_at_observed_search_gps"}


def fleet_metrics(archive, footprint_side_m=None):
    summary, metadata, records = (archive[key] for key in ("summary", "metadata", "records"))
    method = summary["method"]
    frame = dict(metadata["frame"])
    if footprint_side_m is not None:
        frame["camera_footprint_side_m"] = footprint_side_m
    vehicle_records, assigned_lengths = defaultdict(list), defaultdict(dict)
    assignments, latest = {}, {}
    baseline, recoveries, planners, communication = [], [], [], []
    tracking_sample_count = 0
    recovery = None
    for rec in records:
        kind, data, vehicle = rec["kind"], rec["data"], rec["vehicle_id"]
        if vehicle:
            vehicle_records[vehicle].append(rec)
        if kind == "assignment":
            route = data["route"]
            assignments[rec["task_id"]] = route
            assigned_lengths[rec["plan_version"]][vehicle] = route.get("flight_length_m", route["path_length_m"])
            if not data["recovery"]:
                baseline.append(route)
        elif kind == "task":
            latest[rec["task_id"]] = data
        elif kind == "command":
            communication.append(data.get("application_payload_bytes"))
        elif kind == "tracking":
            tracking_sample_count += 1
        elif kind == "planner":
            planners.append(data)
            if recovery:
                recovery["planner_wall_s"] = data["wall_s"]
        elif kind == "recovery":
            stage = data["stage"]
            if stage == "HOLDING" and not recovery:
                recovery = {"elapsed_s": rec["elapsed_s"], "hold_s": None,
                            "prepare_s": None, "restart_s": None, "total_s": None}
            elif recovery:
                elapsed = rec["elapsed_s"] - recovery["elapsed_s"]
                if stage in {"UPLOADING", "PREPARING"}:
                    recovery["hold_s"] = max(0, elapsed - (recovery.get("planner_wall_s") or 0))
                    recovery["prepare_started_s"] = elapsed
                elif stage == "STARTING" and recovery["hold_s"] is not None:
                    recovery["prepare_s"] = elapsed - recovery["prepare_started_s"]
                elif stage in {"DONE", "FAILED"}:
                    recovery["stage"] = stage
                    recovery["total_s"] = elapsed
                    if stage == "DONE" and recovery["prepare_s"] is not None:
                        recovery["restart_s"] = elapsed - recovery["prepare_started_s"] - recovery["prepare_s"]
                    recoveries.append(recovery)
                    recovery = None
    if recovery:
        recoveries.append(recovery)
    attempts = [(assignments[task], data) for task, data in latest.items() if task in assignments]
    vehicles, paths = {}, {}
    for vehicle, history in vehicle_records.items():
        vehicles[vehicle], paths[vehicle] = _vehicle_metrics(history, assignments, method)
    return {
        "completion_percent": _completion(method, baseline, attempts, frame),
        "distance_m": _sum_known(s["distance_m"] for s in vehicles.values()),
        "energy_wh_observed": _sum_known(s["energy_wh"] for s in vehicles.values()),
        "duration_s": summary["duration_s"],
        "vehicles": vehicles,
        "balance": {version: {"by_vehicle_m": loads, "spread_m": max(loads.values()) - min(loads.values()),
                              "stddev_m": pstdev(loads.values())}
                    for version, loads in assigned_lengths.items()},
        "coverage_estimate": _coverage(frame, paths),
        "coverage_footprint_override_m": footprint_side_m,
        "recovery": recoveries, "planner": planners,
        "planner_wall_s": _sum_known(item.get("wall_s") for item in planners),
        "planner_cpu_s": _sum_known(item.get("cpu_s") for item in planners),
        "command_requests": len(communication), "application_payload_bytes": _sum_known(communication),
        "payload_size_sample_count": sum(size is not None for size in communication),
        "offboard_search_samples": tracking_sample_count if method == "polygonal_spiral" else None,
        "offboard_setpoint_updates": (_sum_known(s["offboard_setpoint_updates"] for s in vehicles.values())
                                      if method == "polygonal_spiral" else None),
        "mavlink_wire_bytes": None,
    }


def export_fleet_csv(path, archive, metrics):
    summary = archive["summary"]
    columns = ("experiment_id", "run_id", "mission_id", "method", "scenario_id", "fleet_size",
               "timestamp_utc", "elapsed_s", "kind", "vehicle_id", "task_id", "plan_version",
               "execution_id", "quality", "phase", "lat", "lon", "relative_altitude_m",
               "position_north_m", "position_east_m", "position_down_m", "flight_mode",
               "velocity_north_m_s", "velocity_east_m_s", "velocity_down_m_s",
               "desired_vn_m_s", "desired_ve_m_s", "offboard_setpoint_updates",
               "battery_percent", "battery_voltage_v", "battery_current_a",
               "cross_track_error_m", "progress", "status", "data_json")
    identity = {column: summary[column] for column in columns[:6]}
    routes = {rec["task_id"]: rec["data"]["route"] for rec in archive["records"]
              if rec["kind"] == "assignment"}
    with open(path, "w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for rec in archive["records"]:
            data = rec["data"]
            row = {**identity, **data, **rec, "data_json": rec["payload_json"]}
            if (summary["method"] == "waypoints" and rec["kind"] == "telemetry"
                    and data.get("quality") == "FRESH" and data.get("phase") == "SEARCH"
                    and data.get("new_gps") and data.get("in_air") is True):
                row["cross_track_error_m"] = _waypoint_error(data, routes.get(rec["task_id"], {}))
            writer.writerow(row)
        totals = {**metrics, "vehicles": {
            vehicle: {key: value for key, value in data.items() if not key.endswith("_series")}
            for vehicle, data in metrics["vehicles"].items()
        }}
        writer.writerow({**identity, "kind": "metrics", "status": summary["status"],
                         "data_json": json.dumps(totals, ensure_ascii=False, allow_nan=False)})
