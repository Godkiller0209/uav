import json
import tempfile
from pathlib import Path
import unittest

from trajectory_planning.coverage.polygonal_spiral_store import (
    clear_trajectories,
    sync_areas,
)


class PolygonalSpiralStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name) / "trajectories.json"
        self.area = {
            "id": "area-a",
            "name": "Area A",
            "coordinates": [
                {"lat": 21.0, "lon": 105.0},
                {"lat": 21.0, "lon": 105.001},
                {"lat": 21.001, "lon": 105.001},
            ],
        }

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_area_records_are_added_and_removed_with_saved_areas(self):
        self.assertEqual(sync_areas([self.area], path=self.path), 0)
        document = self._read()
        self.assertEqual([item["area_id"] for item in document["areas"]], ["area-a"])

        self.assertEqual(sync_areas([], path=self.path), 1)
        self.assertEqual(self._read()["areas"], [])

    def test_geometry_change_clears_old_trajectory(self):
        sync_areas([self.area], path=self.path)
        document = self._read()
        document["areas"][0]["trajectory"] = {"segments": [{"type": "line"}]}
        self.path.write_text(json.dumps(document), encoding="utf-8")
        changed_area = dict(self.area)
        changed_area["coordinates"] = [
            *self.area["coordinates"], {"lat": 21.002, "lon": 105.0}
        ]

        sync_areas([changed_area], path=self.path)
        self.assertIsNone(self._read()["areas"][0]["trajectory"])

    def test_changing_start_location_can_clear_generated_routes(self):
        sync_areas([self.area], path=self.path)
        document = self._read()
        document["areas"][0]["trajectory"] = {"segments": [{"type": "line"}]}
        self.path.write_text(json.dumps(document), encoding="utf-8")

        self.assertEqual(clear_trajectories(path=self.path), 1)
        self.assertIsNone(self._read()["areas"][0]["trajectory"])

    def _read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
