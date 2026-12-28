"""Sample a saved Polygonal Spiral into GPS waypoints for PX4 Mission."""

import math


EARTH_RADIUS_M = 6_371_000.0
_MIN_POINT_SEPARATION_M = 0.01


def sample_polygonal_spiral(trajectory, maximum_spacing_m):
    """Return ordered GPS points sampled along the analytic reference path.

    Lines remain collinear and circular arcs are sampled from their stored
    analytic parameterization. The returned point-to-point distance is at
    most ``maximum_spacing_m`` on each source segment.
    """
    spacing = _positive_finite(maximum_spacing_m, "Khoảng cách waypoint")
    if not 0.5 <= spacing <= 100.0:
        raise ValueError("Khoảng cách waypoint phải nằm trong khoảng 0.5–100 m.")
    origin = trajectory.get("local_frame_origin")
    if not isinstance(origin, dict):
        raise ValueError("Quỹ đạo thiếu local_frame_origin.")
    origin_lat = _finite_coordinate(origin.get("lat"), "Latitude gốc")
    origin_lon = _finite_coordinate(origin.get("lon"), "Longitude gốc")
    latitude_scale = math.cos(math.radians(origin_lat))
    if abs(latitude_scale) < 1e-6:
        raise ValueError("Không thể lấy mẫu tuyến gần vùng cực.")

    segments = trajectory.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ValueError("Quỹ đạo không có segment để tạo waypoint.")

    points = []
    previous_xy = None
    for segment_index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict):
            raise ValueError(f"Segment {segment_index} không hợp lệ.")
        start = _point_xy(segment.get("start"), f"Segment {segment_index} start")
        end = _point_xy(segment.get("end"), f"Segment {segment_index} end")
        length = _positive_finite(
            segment.get("length_m"), f"Độ dài segment {segment_index}"
        )
        sample_count = max(1, math.ceil(length / spacing))
        geometry = segment.get("geometry") or {}

        if segment.get("type") == "circular_arc":
            parameterization = geometry.get("parameterization") or {}
            center_values = parameterization.get("center_xy_m")
            if (not isinstance(center_values, list)
                    or len(center_values) != 2):
                raise ValueError(
                    f"Cung segment {segment_index} thiếu tâm analytic."
                )
            center = (
                _finite_coordinate(center_values[0], "Tâm cung East"),
                _finite_coordinate(center_values[1], "Tâm cung North"),
            )
            radius = _positive_finite(
                parameterization.get("radius_m"),
                f"Bán kính cung segment {segment_index}",
            )
            theta_start = _finite_coordinate(
                parameterization.get("theta_start_rad"), "Góc đầu cung"
            )
            theta_sweep = _finite_coordinate(
                parameterization.get("theta_sweep_rad"), "Góc quét cung"
            )

            def point_at(parameter):
                theta = theta_start + theta_sweep * parameter
                return (
                    center[0] + radius * math.cos(theta),
                    center[1] + radius * math.sin(theta),
                )
        else:
            def point_at(parameter):
                return (
                    start[0] + (end[0] - start[0]) * parameter,
                    start[1] + (end[1] - start[1]) * parameter,
                )

        for sample_index in range(sample_count + 1):
            if segment_index > 1 and sample_index == 0:
                continue
            if sample_index == sample_count:
                local_xy = end
                gps = segment["end"]
                latitude = _finite_coordinate(gps.get("lat"), "Waypoint lat")
                longitude = _finite_coordinate(gps.get("lon"), "Waypoint lon")
            elif sample_index == 0:
                local_xy = start
                gps = segment["start"]
                latitude = _finite_coordinate(gps.get("lat"), "Waypoint lat")
                longitude = _finite_coordinate(gps.get("lon"), "Waypoint lon")
            else:
                local_xy = point_at(sample_index / sample_count)
                latitude = origin_lat + math.degrees(
                    local_xy[1] / EARTH_RADIUS_M
                )
                longitude = origin_lon + math.degrees(
                    local_xy[0] / (EARTH_RADIUS_M * latitude_scale)
                )

            if (previous_xy is not None
                    and math.dist(previous_xy, local_xy) < _MIN_POINT_SEPARATION_M):
                continue
            points.append({"lat": latitude, "lon": longitude})
            previous_xy = local_xy

    if len(points) < 2:
        raise ValueError("Tuyến cần ít nhất hai waypoint để tạo Mission.")
    return points


def _point_xy(point, label):
    if not isinstance(point, dict):
        raise ValueError(f"{label} không hợp lệ.")
    return (
        _finite_coordinate(point.get("x_m"), f"{label} East"),
        _finite_coordinate(point.get("y_m"), f"{label} North"),
    )


def _positive_finite(value, label):
    number = _finite_coordinate(value, label)
    if number <= 0.0:
        raise ValueError(f"{label} phải lớn hơn 0.")
    return number


def _finite_coordinate(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} phải là số hữu hạn.")
    if not math.isfinite(value):
        raise ValueError(f"{label} phải là số hữu hạn.")
    return float(value)
