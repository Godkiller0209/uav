"""Build the worker's GPS route payload from analytic Polygonal Spiral segments."""


def tracking_route_segments(segments, area_id):
    def gps(point):
        return {"lat": point["lat"], "lon": point["lon"]}

    route = []
    for segment in segments:
        item = {
            "area_id": area_id,
            "kind": segment["type"],
            "start": gps(segment["start"]),
            "end": gps(segment["end"]),
        }
        if item["kind"] == "circular_arc":
            geometry = segment["geometry"]
            item["arc"] = {
                "center": gps(geometry["center"]),
                "radius_m": geometry["radius_m"],
                "theta_start_rad": geometry["theta_start_rad"],
                "theta_sweep_rad": geometry["theta_sweep_rad"],
            }
        route.append(item)
    return route
