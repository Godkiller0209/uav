"""Persist the latest Archimedean Spiral and remove it when its area is gone."""

import json
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[2]
TRAJECTORY_FILE = PROJECT_DIR / "data" / "trajectories.json"
ALGORITHM = "archimedean_spiral"


def save_trajectory(trajectory, path=TRAJECTORY_FILE):
    """Save the latest Archimedean Spiral result as JSON."""
    if not isinstance(trajectory, dict) or trajectory.get("algorithm") != ALGORITHM:
        raise ValueError("Trajectory phải là kết quả Archimedean Spiral.")

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(trajectory, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def remove_if_area_missing(areas, path=TRAJECTORY_FILE):
    """Delete the saved spiral if it belongs to an area no longer saved.

    The JSON file stores only the latest spiral, rather than a collection of
    trajectories. If its area is still present, the trajectory is preserved.
    """
    source = Path(path)
    if not source.exists():
        return False

    try:
        trajectory = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Không đọc được file trajectories.json: {error}") from error

    if (not isinstance(trajectory, dict)
            or trajectory.get("algorithm") != ALGORITHM):
        raise ValueError("File trajectories.json không đúng định dạng Archimedean Spiral.")

    area_id = trajectory.get("area_id")
    current_area_ids = {area["id"] for area in areas}
    if area_id in current_area_ids:
        return False
    if area_id is None and current_area_ids:
        # Older results without an area ID cannot safely be matched while
        # other saved areas still exist.
        return False

    try:
        source.unlink()
    except OSError as error:
        raise ValueError(f"Không xóa được quỹ đạo Archimedean cũ: {error}") from error
    return True
