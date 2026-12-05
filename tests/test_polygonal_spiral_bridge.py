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
            bridge.trajectory_ready.connect(emitted.append)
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

                self.assertEqual(generated["algorithm"], "inward_polygonal_spiral")
                self.assertTrue(generated["segments"])
                self.assertEqual(generated["discontinuity_count"], 0)
                self.assertEqual(
                    stored["areas"][0]["trajectory"]["geometry_order"], 1
                )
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
