import json
from pathlib import Path
import tempfile
import unittest

from trajectory_planning.coverage.archimedean_spiral_store import (
    remove_if_area_missing,
    save_trajectory,
)


class ArchimedeanSpiralStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name) / "trajectories.json"

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_removes_trajectory_when_its_area_is_deleted(self):
        save_trajectory({
            "algorithm": "archimedean_spiral",
            "area_id": "deleted-area",
            "segments": [],
        }, path=self.path)

        removed = remove_if_area_missing([], path=self.path)

        self.assertTrue(removed)
        self.assertFalse(self.path.exists())

    def test_keeps_trajectory_while_its_area_still_exists(self):
        save_trajectory({
            "algorithm": "archimedean_spiral",
            "area_id": "active-area",
            "segments": [],
        }, path=self.path)

        removed = remove_if_area_missing(
            [{"id": "active-area"}], path=self.path
        )

        self.assertFalse(removed)
        self.assertTrue(self.path.exists())
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored["area_id"], "active-area")

    def test_keeps_legacy_trajectory_without_area_id_if_areas_remain(self):
        self.path.write_text(json.dumps({
            "algorithm": "archimedean_spiral",
            "segments": [],
        }), encoding="utf-8")

        removed = remove_if_area_missing(
            [{"id": "active-area"}], path=self.path
        )

        self.assertFalse(removed)
        self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
