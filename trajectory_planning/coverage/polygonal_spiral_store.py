"""Lưu quỹ đạo polygonal spiral riêng theo từng khu vực."""

import json
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[2]
TRAJECTORIES_FILE = PROJECT_DIR / "data" / "polygonal_spiral_trajectories.json"
SCHEMA_VERSION = 1


def sync_areas(areas, path=TRAJECTORIES_FILE):
    """Thêm khu vực mới, bỏ khu vực đã xóa và vô hiệu hóa tuyến lỗi thời."""
    document = _read_document(path)
    existing_by_id = {
        entry["area_id"]: entry for entry in document["areas"]
    }
    current_ids = {area["id"] for area in areas}
    synchronized = []

    for area in areas:
        existing = existing_by_id.get(area["id"])
        geometry_unchanged = (
            existing is not None
            and existing.get("coordinates") == area["coordinates"]
        )
        trajectory = existing.get("trajectory") if geometry_unchanged else None
        if trajectory and area["name"] != existing.get("area_name"):
            trajectory = dict(trajectory)
            trajectory["area_name"] = area["name"]

        synchronized.append({
            "area_id": area["id"],
            "area_name": area["name"],
            "coordinates": area["coordinates"],
            "trajectory": trajectory,
        })

    removed_count = len(set(existing_by_id) - current_ids)
    new_document = {
        "schema_version": SCHEMA_VERSION,
        "algorithm": "inward_polygonal_spiral",
        "areas": synchronized,
    }
    if not Path(path).exists() or new_document != document:
        _write_document(new_document, path)
    return removed_count


def save_area_trajectory(area, trajectory, path=TRAJECTORIES_FILE):
    """Cập nhật quỹ đạo của một khu vực, giữ nguyên các khu vực còn lại."""
    document = _read_document(path)
    for entry in document["areas"]:
        if entry["area_id"] == area["id"]:
            entry["area_name"] = area["name"]
            entry["coordinates"] = area["coordinates"]
            entry["trajectory"] = trajectory
            _write_document(document, path)
            return

    document["areas"].append({
        "area_id": area["id"],
        "area_name": area["name"],
        "coordinates": area["coordinates"],
        "trajectory": trajectory,
    })
    _write_document(document, path)


def load_area_trajectory(area_id, path=TRAJECTORIES_FILE):
    """Load the saved trajectory for one area without changing the store."""
    if not isinstance(area_id, str) or not area_id.strip():
        raise ValueError("area_id phải là chuỗi không rỗng.")

    document = _read_document(path)
    matches = []
    seen_ids = set()
    for entry in document["areas"]:
        if not isinstance(entry, dict):
            raise ValueError("Mỗi record trong areas phải là object JSON.")
        entry_id = entry.get("area_id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("Record khu vực thiếu area_id hợp lệ.")
        if entry_id in seen_ids:
            raise ValueError(f"area_id {entry_id} bị lặp trong store quỹ đạo.")
        seen_ids.add(entry_id)
        if entry_id == area_id:
            matches.append(entry)

    if not matches or matches[0].get("trajectory") is None:
        return None
    trajectory = matches[0]["trajectory"]
    if not isinstance(trajectory, dict):
        raise ValueError(f"Quỹ đạo của area_id {area_id} phải là object JSON.")
    if trajectory.get("area_id") != area_id:
        raise ValueError(
            f"area_id trong trajectory không khớp record {area_id}."
        )
    return trajectory


def clear_trajectories(path=TRAJECTORIES_FILE):
    """Xóa quỹ đạo đã tạo khi vị trí UAV bắt đầu thay đổi."""
    document = _read_document(path)
    cleared_count = 0
    for entry in document["areas"]:
        if entry.get("trajectory") is not None:
            entry["trajectory"] = None
            cleared_count += 1
    if cleared_count:
        _write_document(document, path)
    return cleared_count


def clear_area_trajectory(area_id, path=TRAJECTORIES_FILE):
    """Xóa quỹ đạo của một khu vực nhưng giữ polygon và các khu vực khác."""
    if not isinstance(area_id, str) or not area_id.strip():
        raise ValueError("area_id phải là chuỗi không rỗng.")

    document = _read_document(path)
    for entry in document["areas"]:
        if entry.get("area_id") == area_id:
            if entry.get("trajectory") is None:
                return False
            entry["trajectory"] = None
            _write_document(document, path)
            return True
    return False


def _read_document(path):
    source = Path(path)
    if not source.exists():
        return {
            "schema_version": SCHEMA_VERSION,
            "algorithm": "inward_polygonal_spiral",
            "areas": [],
        }
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Không đọc được file quỹ đạo đa giác: {error}") from error
    if (not isinstance(document, dict)
            or document.get("schema_version") != SCHEMA_VERSION
            or document.get("algorithm") != "inward_polygonal_spiral"
            or not isinstance(document.get("areas"), list)):
        raise ValueError("File quỹ đạo đa giác không đúng schema hỗ trợ.")
    return document


def _write_document(document, path):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(document, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
