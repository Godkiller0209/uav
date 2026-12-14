import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from GUI import map_bridge as map_bridge_module
from GUI.map_bridge import MapBridge


class PolygonalSpiralBridgeTests(unittest.TestCase):
    def test_generate_saves_segments_and_area_deletion_removes_record(self):
        area = {
            "id": "test-square",
            "name": "Test square",
            "coordinates": [
                {"lat": 21.0, "lon": 105.0},
                {"lat": 21.0, "lon": 105.001},
                {"lat": 21.001, "lon": 105.001},
                {"lat": 21.001, "lon": 105.0},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            areas_file = root / "search_areas.json"
            trajectories_file = root / "polygonal_spiral_trajectories.json"
            archimedean_file = root / "trajectories.json"
            bridge = MapBridge()
            emitted = []
            statuses = []
            bridge.trajectory_ready.connect(emitted.append)
            bridge.status_changed.connect(statuses.append)
            document = {"schema_version": 1, "areas": [area]}

            with (
                patch.object(map_bridge_module, "SEARCH_AREAS_FILE", areas_file),
                patch.object(
                    map_bridge_module,
                    "POLYGONAL_SPIRAL_FILE",
                    trajectories_file,
                ),
                patch.object(
                    map_bridge_module,
                    "TRAJECTORY_FILE",
                    archimedean_file,
                ),
                patch.object(
                    map_bridge_module,
                    "remove_waypoint_routes_not_matching_areas",
                    return_value=0,
                ),
            ):
                bridge.save_search_areas(json.dumps(document))
                bridge.generate_polygonal_spiral(
                    json.dumps(area),
                    8.0,
                    json.dumps(area["coordinates"][0]),
                )
                stored = json.loads(
                    trajectories_file.read_text(encoding="utf-8")
                )
                generated = json.loads(emitted[-1])
                stored_equation = stored["areas"][0]["trajectory"][
                    "segments"
                ][0]["uav_relative_geometry"]["equation"]

                self.assertEqual(generated["algorithm"], "inward_polygonal_spiral")
                self.assertTrue(generated["segments"])
                self.assertEqual(generated["discontinuity_count"], 0)
                self.assertIn(stored_equation["form"], {
                    "vertical", "slope_intercept"
                })
                self.assertEqual(
                    stored["areas"][0]["trajectory"]["geometry_order"], 1
                )
                bridge.load_polygonal_spiral("test-square")
                loaded = json.loads(emitted[-1])
                self.assertEqual(loaded["area_id"], "test-square")
                self.assertEqual(
                    loaded["segments"][0]["uav_relative_geometry"]["equation"],
                    stored_equation,
                )
                malformed_store = json.loads(
                    trajectories_file.read_text(encoding="utf-8")
                )
                equation = malformed_store["areas"][0]["trajectory"][
                    "segments"
                ][0]["uav_relative_geometry"]["equation"]
                if equation["form"] == "vertical":
                    equation["c_m"] += 2.0
                else:
                    equation["b_m"] += 2.0
                trajectories_file.write_text(
                    json.dumps(malformed_store), encoding="utf-8"
                )
                emitted_count = len(emitted)
                bridge.load_polygonal_spiral("test-square")
                self.assertEqual(len(emitted), emitted_count)
                self.assertIn("Không thể nạp Polygonal Spiral", statuses[-1])
                archimedean_file.write_text(json.dumps({
                    "algorithm": "archimedean_spiral",
                    "area_id": area["id"],
                    "segments": [],
                }), encoding="utf-8")

                bridge.save_search_areas(json.dumps({
                    "schema_version": 1,
                    "areas": [],
                }))
                stored_after_delete = json.loads(
                    trajectories_file.read_text(encoding="utf-8")
                )

            self.assertEqual(stored_after_delete["areas"], [])
            self.assertFalse(archimedean_file.exists())


if __name__ == "__main__":
    unittest.main()
