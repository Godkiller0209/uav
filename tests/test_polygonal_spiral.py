import math
import unittest

from trajectory_planning.coverage.polygonal_spiral import (
    create_inward_polygonal_spiral,
)


def gps_polygon(points_m):
    origin_lat, origin_lon = 21.0, 105.0
    earth_radius = 6_371_000.0
    latitude_scale = math.cos(math.radians(origin_lat))
    return [
        {
            "lat": origin_lat + math.degrees(y / earth_radius),
            "lon": origin_lon + math.degrees(
                x / (earth_radius * latitude_scale)
            ),
        }
        for x, y in points_m
    ]


SAMPLES = {
    "triangle": [(0, 0), (100, 0), (45, 80)],
    "quadrilateral": [(0, 0), (120, 0), (100, 80), (10, 70)],
    "pentagon": [(0, 0), (70, -20), (130, 35), (95, 105), (20, 90)],
    "hexagon": [(0, 0), (55, -10), (110, 20), (110, 80), (55, 100), (0, 75)],
    "heptagon": [
        (100 * math.cos(2 * math.pi * index / 7),
         100 * math.sin(2 * math.pi * index / 7))
        for index in range(7)
    ],
}


class PolygonalSpiralTests(unittest.TestCase):
    def test_convex_polygons_with_different_side_counts(self):
        for name, points in SAMPLES.items():
            with self.subTest(polygon=name):
                coordinates = gps_polygon(points)
                result = create_inward_polygonal_spiral(
                    coordinates,
                    spacing_m=8.0,
                    start_position=coordinates[0],
                )
                self.assertGreaterEqual(len(result["layers"]), 2)
                self.assertTrue(result["segments"])
                self.assertEqual(result["discontinuity_count"], 0)
                self.assertFalse(result["smoothed"])
                self.assertEqual(result["geometry_order"], 1)
                self.assertTrue(all(
                    segment["geometry"]["kind"] == "line"
                    for segment in result["segments"]
                ))

    def test_offset_edges_are_parallel_and_separated_by_spacing(self):
        result = create_inward_polygonal_spiral(
            gps_polygon(SAMPLES["quadrilateral"]),
            spacing_m=7.0,
            start_position={"lat": 21.0, "lon": 105.0},
        )
        for first, second in zip(result["layers"], result["layers"][1:]):
            for index, outer_start in enumerate(first["vertices"]):
                outer_end = first["vertices"][(index + 1) % len(first["vertices"])]
                inner_start = second["vertices"][index]
                dx = outer_end["x_m"] - outer_start["x_m"]
                dy = outer_end["y_m"] - outer_start["y_m"]
                edge_length = math.hypot(dx, dy)
                signed_distance = abs(
                    dx * (inner_start["y_m"] - outer_start["y_m"])
                    - dy * (inner_start["x_m"] - outer_start["x_m"])
                ) / edge_length
                self.assertAlmostEqual(signed_distance, 7.0, places=5)

    def test_segments_are_connected_and_include_geometric_transition(self):
        coordinates = gps_polygon(SAMPLES["hexagon"])
        result = create_inward_polygonal_spiral(
            coordinates, 8.0, coordinates[0]
        )
        segments = result["segments"]
        for previous, following in zip(segments, segments[1:]):
            self.assertAlmostEqual(
                previous["end"]["x_m"], following["start"]["x_m"], places=7
            )
            self.assertAlmostEqual(
                previous["end"]["y_m"], following["start"]["y_m"], places=7
            )
        self.assertTrue(any(
            item["label"].startswith("N") for item in result["key_points"]
        ))
        self.assertEqual(
            result["traversal_model"],
            "homologous_vertices_with_N_links_and_center_terminal",
        )

    def test_layer_starts_match_and_N_is_ray_intersection(self):
        coordinates = gps_polygon(SAMPLES["pentagon"])
        result = create_inward_polygonal_spiral(
            coordinates, 8.0, coordinates[0]
        )
        layers = result["layers"]
        layer_starts = {
            item["layer_index"]: item
            for item in result["layer_start_points"]
        }

        first_flight_layer = result["start_layer_index"]
        self.assertEqual(set(layer_starts), set(range(first_flight_layer, len(layers))))
        self.assertEqual(first_flight_layer, 1)
        self.assertEqual(result["orientation"], "counterclockwise")
        self.assertEqual(
            [layer_starts[index]["label"] for index in range(first_flight_layer, len(layers))],
            ["A"] + [f"A{index}" for index in range(1, len(layers) - first_flight_layer)],
        )
        for layer_index, start in layer_starts.items():
            self.assertEqual(start["vertex_index"], result["start_vertex_index"])
            vertex = layers[layer_index]["vertices"][start["vertex_index"]]
            self.assertAlmostEqual(start["point"]["x_m"], vertex["x_m"])
            self.assertAlmostEqual(start["point"]["y_m"], vertex["y_m"])

        scan_segments = {}
        transition_segments = {}
        for segment in result["segments"]:
            if segment["type"] == "boundary_scan":
                scan_segments.setdefault(segment["layer_index"], []).append(segment)
            elif segment["type"] == "transition":
                transition_segments.setdefault(
                    segment["from_layer_index"], []
                ).append(segment)

        self.assertEqual(set(scan_segments), set(range(first_flight_layer, len(layers))))

        signed_area = sum(
            vertex["x_m"] * layers[0]["vertices"][(index + 1) % len(layers[0]["vertices"])]["y_m"]
            - layers[0]["vertices"][(index + 1) % len(layers[0]["vertices"])]["x_m"]
            * vertex["y_m"]
            for index, vertex in enumerate(layers[0]["vertices"])
        )
        polygon_is_ccw = signed_area > 0
        step = 1 if polygon_is_ccw else -1

        for layer_index, segments in scan_segments.items():
            vertices = layers[layer_index]["vertices"]
            for segment in segments:
                for endpoint_name in ("start", "end"):
                    self.assertTrue(any(
                        self._point_is_on_edge(
                            segment[endpoint_name],
                            vertices[index],
                            vertices[(index + 1) % len(vertices)],
                        )
                        for index in range(len(vertices))
                    ))
                segment_dx = segment["end"]["x_m"] - segment["start"]["x_m"]
                segment_dy = segment["end"]["y_m"] - segment["start"]["y_m"]
                follows_ccw_edge = False
                for index in range(len(vertices)):
                    edge_start = vertices[index]
                    edge_end = vertices[(index + step) % len(vertices)]
                    if (self._point_is_on_edge(segment["start"], edge_start, edge_end)
                            and self._point_is_on_edge(segment["end"], edge_start, edge_end)):
                        edge_dx = edge_end["x_m"] - edge_start["x_m"]
                        edge_dy = edge_end["y_m"] - edge_start["y_m"]
                        if segment_dx * edge_dx + segment_dy * edge_dy > 0:
                            follows_ccw_edge = True
                            break
                self.assertTrue(follows_ccw_edge)

        self.assertEqual(
            len(result["transition_details"]),
            len(layers) - first_flight_layer - 1,
        )
        for detail in result["transition_details"]:
            outer_layer = detail["from_layer_index"]
            inner_layer = detail["to_layer_index"]
            A = layer_starts[outer_layer]["point"]
            inner_start = layer_starts[inner_layer]["point"]
            N = detail["N"]
            next_index = (
                result["start_vertex_index"] + step
            ) % len(layers[inner_layer]["vertices"])
            self.assertEqual(
                detail["inner_next_vertex_index"], next_index
            )
            next_inner = layers[inner_layer]["vertices"][next_index]
            ray_x = inner_start["x_m"] - next_inner["x_m"]
            ray_y = inner_start["y_m"] - next_inner["y_m"]
            n_x = N["x_m"] - inner_start["x_m"]
            n_y = N["y_m"] - inner_start["y_m"]
            self.assertAlmostEqual(ray_x * n_y - ray_y * n_x, 0.0, places=5)
            self.assertGreater(ray_x * n_x + ray_y * n_y, 0.0)
            self.assertTrue(any(
                self._point_is_on_edge(
                    N,
                    layers[outer_layer]["vertices"][index],
                    layers[outer_layer]["vertices"][(index + 1) % len(layers[outer_layer]["vertices"])],
                )
                for index in range(len(layers[outer_layer]["vertices"]))
            ))
            outer_vertices = layers[outer_layer]["vertices"]
            start_vertex_index = result["start_vertex_index"]
            self.assertTrue(any(
                (index == start_vertex_index
                 or (index + 1) % len(outer_vertices) == start_vertex_index)
                and self._point_is_on_edge(
                    N,
                    outer_vertices[index],
                    outer_vertices[(index + 1) % len(outer_vertices)],
                )
                for index in range(len(outer_vertices))
            ))
            links = transition_segments[outer_layer]
            self.assertEqual(len(links), 1)
            self.assertAlmostEqual(links[0]["start"]["x_m"], N["x_m"])
            self.assertAlmostEqual(links[0]["start"]["y_m"], N["y_m"])
            self.assertAlmostEqual(links[0]["end"]["x_m"], inner_start["x_m"])
            self.assertAlmostEqual(links[0]["end"]["y_m"], inner_start["y_m"])

            scan = scan_segments[outer_layer]
            self.assertAlmostEqual(scan[0]["start"]["x_m"], A["x_m"])
            self.assertAlmostEqual(scan[0]["start"]["y_m"], A["y_m"])
            self.assertAlmostEqual(scan[-1]["end"]["x_m"], N["x_m"])
            self.assertAlmostEqual(scan[-1]["end"]["y_m"], N["y_m"])

        inner_layer_index = len(layers) - 1
        inner_scan = scan_segments[inner_layer_index]
        terminal_segments = [
            segment for segment in result["segments"]
            if segment["type"] == "terminal_transition"
        ]
        self.assertEqual(len(terminal_segments), 1)
        terminal = terminal_segments[0]
        self.assertEqual(result["segments"][-1], terminal)
        self.assertAlmostEqual(
            inner_scan[-1]["end"]["x_m"], terminal["start"]["x_m"]
        )
        self.assertAlmostEqual(
            inner_scan[-1]["end"]["y_m"], terminal["start"]["y_m"]
        )
        self.assertGreater(
            math.hypot(
                terminal["start"]["x_m"]
                - layer_starts[inner_layer_index]["point"]["x_m"],
                terminal["start"]["y_m"]
                - layer_starts[inner_layer_index]["point"]["y_m"],
            ),
            1e-5,
        )
        self.assertAlmostEqual(
            terminal["end"]["x_m"], result["terminal_center"]["x_m"]
        )
        self.assertAlmostEqual(
            terminal["end"]["y_m"], result["terminal_center"]["y_m"]
        )

        labels = {item["label"] for item in result["key_points"]}
        self.assertIn("A", labels)
        self.assertTrue(any(label.startswith("A1") for label in labels))
        self.assertTrue(any(label.startswith("N") for label in labels))

    @staticmethod
    def _vertex_index(point, vertices):
        for index, vertex in enumerate(vertices):
            if (math.isclose(point["x_m"], vertex["x_m"], abs_tol=1e-6)
                    and math.isclose(point["y_m"], vertex["y_m"], abs_tol=1e-6)):
                return index
        raise AssertionError("Điểm quỹ đạo không trùng với đỉnh lớp offset.")

    @staticmethod
    def _point_is_on_edge(point, start, end):
        dx = end["x_m"] - start["x_m"]
        dy = end["y_m"] - start["y_m"]
        length_squared = dx * dx + dy * dy
        fraction = (
            (point["x_m"] - start["x_m"]) * dx
            + (point["y_m"] - start["y_m"]) * dy
        ) / length_squared
        if not -1e-7 <= fraction <= 1.0 + 1e-7:
            return False
        closest_x = start["x_m"] + fraction * dx
        closest_y = start["y_m"] + fraction * dy
        return math.hypot(
            point["x_m"] - closest_x,
            point["y_m"] - closest_y,
        ) <= 1e-5

    def test_start_vertex_is_nearest_to_uav_on_outermost_layer(self):
        points = SAMPLES["quadrilateral"]
        coordinates = gps_polygon(points)
        start = coordinates[2]
        result = create_inward_polygonal_spiral(coordinates, 8.0, start)

        self.assertEqual(result["start_layer_index"], 1)
        self.assertEqual(result["start_vertex_index"], 2)
        start_point = result["start_point"]
        first_inset_vertex = result["layers"][1]["vertices"][2]
        boundary_vertex = result["layers"][0]["vertices"][2]
        self.assertAlmostEqual(start_point["x_m"], first_inset_vertex["x_m"])
        self.assertAlmostEqual(start_point["y_m"], first_inset_vertex["y_m"])
        self.assertGreater(
            math.hypot(
                start_point["x_m"] - boundary_vertex["x_m"],
                start_point["y_m"] - boundary_vertex["y_m"],
            ),
            0.0,
        )

        first_segment = result["segments"][0]
        self.assertAlmostEqual(first_segment["start"]["x_m"], start_point["x_m"])
        self.assertAlmostEqual(first_segment["start"]["y_m"], start_point["y_m"])

    def test_clockwise_input_still_generates_counterclockwise_scan(self):
        coordinates = list(reversed(gps_polygon(SAMPLES["hexagon"])))
        result = create_inward_polygonal_spiral(
            coordinates, spacing_m=8.0, start_position=coordinates[0]
        )
        self.assertEqual(result["orientation"], "counterclockwise")
        self.assertEqual(result["start_layer_index"], 1)

        for segment in result["segments"]:
            if segment["type"] != "boundary_scan":
                continue
            layer = result["layers"][segment["layer_index"]]
            vertices = layer["vertices"]
            follows_ccw_edge = False
            for index in range(len(vertices)):
                edge_start = vertices[index]
                edge_end = vertices[(index - 1) % len(vertices)]
                if (self._point_is_on_edge(segment["start"], edge_start, edge_end)
                        and self._point_is_on_edge(segment["end"], edge_start, edge_end)):
                    edge_dx = edge_end["x_m"] - edge_start["x_m"]
                    edge_dy = edge_end["y_m"] - edge_start["y_m"]
                    segment_dx = segment["end"]["x_m"] - segment["start"]["x_m"]
                    segment_dy = segment["end"]["y_m"] - segment["start"]["y_m"]
                    follows_ccw_edge = segment_dx * edge_dx + segment_dy * edge_dy > 0
                    if follows_ccw_edge:
                        break
            self.assertTrue(follows_ccw_edge)

    def test_spacing_that_cannot_create_first_inset_layer_is_rejected(self):
        coordinates = gps_polygon(SAMPLES["triangle"])
        with self.assertRaisesRegex(ValueError, "lớp đa giác đầu tiên"):
            create_inward_polygonal_spiral(
                coordinates,
                spacing_m=1000.0,
                start_position=coordinates[0],
            )

    def test_non_convex_polygon_is_rejected(self):
        concave = gps_polygon([(0, 0), (80, 0), (40, 30), (80, 80), (0, 80)])
        with self.assertRaisesRegex(ValueError, "polygon lồi"):
            create_inward_polygonal_spiral(concave, 5.0, concave[0])

    def test_invalid_spacing_is_rejected(self):
        coordinates = gps_polygon(SAMPLES["quadrilateral"])
        with self.assertRaisesRegex(ValueError, "lớn hơn 0"):
            create_inward_polygonal_spiral(coordinates, 0.0, coordinates[0])


if __name__ == "__main__":
    unittest.main()
