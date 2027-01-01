"""Cầu nối QWebChannel giữa bản đồ JavaScript và ứng dụng Python."""

import json
import math
from pathlib import Path
import uuid

from PyQt5.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from coverage_path_planning.coverage_path import create_multi_area_coverage_path
from coverage_path_planning.waypoint_store import (
    clear_saved_waypoints as clear_waypoint_routes,
    clear_waypoint_routes_for_area,
    remove_waypoint_routes_not_matching_areas,
    save_waypoints,
)
from coverage_path_planning.polygonal_spiral_waypoints import (
    sample_polygonal_spiral,
)
from mission.mission_service import load_latest_route
from trajectory_planning.coverage.archimedean_spiral import (
    create_archimedean_spiral,
)
from trajectory_planning.coverage.archimedean_spiral_store import (
    remove_if_area_missing as remove_orphaned_archimedean_spiral,
    save_trajectory as save_archimedean_spiral,
)
from trajectory_planning.coverage.polygonal_spiral import (
    create_inward_polygonal_spiral,
)
from trajectory_planning.coverage.polygonal_spiral_store import (
    clear_area_trajectory as clear_polygonal_area_trajectory,
    clear_trajectories as clear_saved_polygonal_spirals,
    load_area_trajectory as load_saved_polygonal_spiral,
    save_area_trajectory as save_polygonal_spiral,
    sync_areas as sync_polygonal_spiral_areas,
)
from trajectory_planning.trajectory_adapter import adapt_polygonal_spiral
from swarm.route_partition import (
    fleet_centroid_gps,
    fresh_fleet_vehicles,
    partition_polygonal_spiral,
    partition_waypoints,
    waypoint_ready_fleet_vehicles,
    waypoint_readiness_issues,
)


PROJECT_DIR = Path(__file__).resolve().parent.parent
SEARCH_AREAS_FILE = PROJECT_DIR / "data" / "search_areas.json"
LEGACY_SEARCH_AREA_FILE = PROJECT_DIR / "data" / "search_area.json"
TRAJECTORY_FILE = PROJECT_DIR / "data" / "trajectories.json"
POLYGONAL_SPIRAL_FILE = (
    PROJECT_DIR / "data" / "polygonal_spiral_trajectories.json"
)

SEARCH_AREAS_SCHEMA_VERSION = 1


class MapBridge(QObject):
    """Nhận, kiểm tra và lưu polygon do trang bản đồ gửi lên."""

    status_changed = pyqtSignal(str)
    search_areas_loaded = pyqtSignal(str)
    search_areas_saved = pyqtSignal(str)
    coverage_path_ready = pyqtSignal(str)
    trajectory_ready = pyqtSignal(str)
    mission_route_changed = pyqtSignal(str)
    live_uav_telemetry_changed = pyqtSignal(str)
    live_fleet_telemetry_changed = pyqtSignal(str)
    route_partition_ready = pyqtSignal(str)
    trajectory_algorithm_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mission_waypoints = []
        self._live_uav_telemetry = {"connected": False}
        self._live_fleet_telemetry = None
        self._fleet_display_timer = QTimer(self)
        self._fleet_display_timer.setSingleShot(True)
        self._fleet_display_timer.setInterval(100)
        self._fleet_display_timer.timeout.connect(self._publish_live_fleet_preview)
        self._route_partition = None
        self.route_edit_locked = lambda: False

    @pyqtSlot(str)
    def select_trajectory_algorithm(self, algorithm):
        if algorithm in {"waypoints", "polygonal_spiral", "archimedean_spiral"}:
            self.trajectory_algorithm_changed.emit(algorithm)

    def set_mission_route(self, waypoints):
        """Tampilkan route Mission tanpa menulis atau mengubah data sumber."""
        if not isinstance(waypoints, list):
            raise ValueError("Waypoint Mission phải là một danh sách.")
        for index, point in enumerate(waypoints, start=1):
            self._validate_gps_point(point, f"Waypoint Mission {index}")

        self._mission_waypoints = [
            {"lat": float(point["lat"]), "lon": float(point["lon"])}
            for point in waypoints
        ]
        self.mission_route_changed.emit(
            json.dumps(self._mission_waypoints, ensure_ascii=False)
        )

    @pyqtSlot()
    def clear_mission_route(self):
        self._mission_waypoints = []
        self.mission_route_changed.emit("[]")

    @pyqtSlot(str, result=str)
    def clear_waypoint_artifacts_for_area(self, area_id):
        """Remove the completed Waypoints route and its generated reference."""
        if self.route_edit_locked():
            return json.dumps({"ok": False, "error": "Đội UAV đang thực hiện Mission."})
        try:
            removed_routes = clear_waypoint_routes_for_area(str(area_id))
            removed_trajectory = clear_polygonal_area_trajectory(
                str(area_id), path=POLYGONAL_SPIRAL_FILE
            )
        except (OSError, TypeError, ValueError) as error:
            return json.dumps({
                "ok": False,
                "error": f"Không xóa được dữ liệu Waypoints: {error}",
            }, ensure_ascii=False)

        self.clear_mission_route()
        if (self._route_partition
                and self._route_partition.get("area_id") == str(area_id)):
            self._publish_route_partition(None)
        message = (
            f"Đã xóa {removed_routes} tuyến Waypoints và "
            f"{'quỹ đạo tham chiếu' if removed_trajectory else 'không có quỹ đạo tham chiếu'} "
            f"đã lưu của khu vực {area_id}; polygon tìm kiếm vẫn được giữ."
        )
        self.status_changed.emit(message)
        return json.dumps({
            "ok": True,
            "removed_routes": removed_routes,
            "removed_trajectory": bool(removed_trajectory),
            "message": message,
        }, ensure_ascii=False)

    def set_live_uav_telemetry(self, telemetry):
        """Phát telemetry thật để JavaScript di chuyển marker UAV."""
        if not isinstance(telemetry, dict):
            raise ValueError("Telemetry UAV phải là một object.")
        self._live_uav_telemetry = dict(telemetry)
        self.live_uav_telemetry_changed.emit(
            json.dumps(self._live_uav_telemetry, ensure_ascii=False)
        )

    def set_live_fleet_telemetry(self, states):
        """Keep the latest fleet state for planning and group map updates."""
        if not isinstance(states, (list, tuple)):
            raise ValueError("Telemetry Fleet phải là danh sách UAV.")
        self._live_fleet_telemetry = [
            dict(state) for state in states if isinstance(state, dict)
        ]
        if not self._fleet_display_timer.isActive():
            self._fleet_display_timer.start()

    def _fleet_display_states(self):
        fields = (
            "vehicle_id", "label", "marker_color", "lat", "lon",
            "connected", "connection_status", "telemetry_stale", "identity_status",
            "flight_mode", "armed", "in_air", "relative_altitude_m", "ground_speed_m_s",
        )
        return [
            {
                **{key: state.get(key) for key in fields},
                "waypoint_readiness_issues": waypoint_readiness_issues(state),
            }
            for state in (self._live_fleet_telemetry or [])
        ]

    def _publish_live_fleet_preview(self):
        self.live_fleet_telemetry_changed.emit(
            json.dumps(self._fleet_display_states(), ensure_ascii=False)
        )

    def _resolve_route_origin(self, offline_position_json):
        """Use the fresh fleet centroid, then retain legacy offline fallback."""
        vehicles = ()
        if self._live_fleet_telemetry is not None:
            vehicles = fresh_fleet_vehicles(self._live_fleet_telemetry)
        if vehicles:
            return fleet_centroid_gps(vehicles), "fleet_centroid", vehicles

        # MapBridge can still be used without GPSMap/FleetManager by existing
        # integrations and offline bridge callers.
        if (self._live_fleet_telemetry is None
                and self._has_fresh_live_position(self._live_uav_telemetry)):
            position = {
                "lat": float(self._live_uav_telemetry["lat"]),
                "lon": float(self._live_uav_telemetry["lon"]),
            }
            self._validate_gps_point(position, "GPS Telemetry UAV")
            return position, "telemetry", vehicles

        start_position = json.loads(offline_position_json)
        if start_position is None:
            raise ValueError(
                "Chưa có vị trí GPS Fresh của UAV nào trong đội hoặc điểm gốc "
                "giả lập offline. Hãy kết nối ít nhất một UAV hoặc chọn điểm gốc offline."
            )
        self._validate_gps_point(start_position, "Vị trí UAV giả lập")
        return {
            "lat": float(start_position["lat"]),
            "lon": float(start_position["lon"]),
        }, "manual", vehicles

    def _publish_route_partition(self, partition):
        self._route_partition = partition
        self.route_partition_ready.emit(
            json.dumps(partition, ensure_ascii=False, allow_nan=False)
        )

    def display_recovery_partition(self, partition):
        """Show the in-memory route without replacing the saved baseline route."""
        self._publish_route_partition(partition)

    @staticmethod
    def _route_partition_summary(partition):
        parts = partition.get("partitions", [])
        origin_ids = partition.get("origin_vehicle_ids", [])
        origin_note = (
            " Gốc tuyến là tâm GPS của " + ", ".join(origin_ids) + "."
            if partition.get("origin_source") == "fleet_centroid"
            else " Gốc tuyến lấy từ vị trí offline đã chọn."
            if partition.get("origin_source") == "manual"
            else " Gốc tuyến lấy từ GPS telemetry UAV."
        )
        if partition.get("algorithm") == "waypoints":
            assignment_error = partition.get("assignment_error")
            if assignment_error:
                return (
                    origin_note + " " + assignment_error
                    + " Tuyến Waypoints chung vẫn được tạo; chưa có phân công."
                )
            details = ", ".join(
                f"nhóm {part['group_index']} → {part['label']} "
                f"{part['start_waypoint_id']}–{part['end_waypoint_id']}: "
                f"tìm kiếm {part['path_length_m']:.1f} m, "
                f"tiếp cận {part['approach_distance_m']:.1f} m"
                for part in parts
            )
            return (
                origin_note
                + f" Chia {partition['total_path_length_m']:.1f} m tại waypoint "
                + "gốc thành " + str(len(parts)) + " nhóm liên tiếp: "
                + details + ". Tổng khoảng tiếp cận "
                + f"{partition['total_approach_distance_m']:.1f} m. "
                + "Preview chưa gửi nhiệm vụ lên PX4."
            )
        if partition.get("assignment_error"):
            return (
                origin_note + " " + partition["assignment_error"]
                + " Chỉ hiển thị tuyến chung."
            )
        details = ", ".join(
            f"nhóm {part['group_index']} → {part['label']}: "
            f"đoạn thẳng {part['straight_length_m']:.1f} m, "
            f"tổng tuyến {part['path_length_m']:.1f} m, "
            f"tiếp cận {part['approach_distance_m']:.1f} m"
            for part in parts
        )
        return (
            origin_note
            + f" Chia theo {partition['total_straight_length_m']:.1f} m đoạn thẳng: "
            f"{details}. Đây là preview, chưa gửi nhiệm vụ lên PX4."
        )

    @pyqtSlot(result=str)
    def latest_mission_route(self):
        return json.dumps(self._mission_waypoints, ensure_ascii=False)

    @pyqtSlot(result=str)
    def latest_live_uav_telemetry(self):
        return json.dumps(self._live_uav_telemetry, ensure_ascii=False)

    @pyqtSlot(result=str)
    def latest_live_fleet_telemetry(self):
        return json.dumps(self._fleet_display_states(), ensure_ascii=False)

    @pyqtSlot(result=str)
    def latest_route_partition(self):
        return json.dumps(self._route_partition, ensure_ascii=False)

    @staticmethod
    def _has_fresh_live_position(telemetry):
        """Chỉ dùng GPS của phiên đang kết nối và có telemetry navigation mới."""
        return (
            isinstance(telemetry, dict)
            and telemetry.get("connected") is True
            and telemetry.get("telemetry_stale") is False
            and telemetry.get("lat") is not None
            and telemetry.get("lon") is not None
        )

    @pyqtSlot()
    def load_search_areas(self):
        areas_loaded_successfully = True
        try:
            areas_document = self._read_search_areas()
            self._validate_search_areas(areas_document)
        except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
            areas_loaded_successfully = False
            self.status_changed.emit(f"Không thể đọc khu vực đã lưu: {error}")
            areas_document = {
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": [],
            }

        if areas_loaded_successfully:
            try:
                sync_polygonal_spiral_areas(
                    areas_document["areas"], path=POLYGONAL_SPIRAL_FILE
                )
            except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
                self.status_changed.emit(
                    "Đã tải khu vực nhưng không đồng bộ được dữ liệu quỹ đạo đa giác: "
                    f"{error}"
                )
            try:
                removed_archimedean_trajectory = (
                    remove_orphaned_archimedean_spiral(
                        areas_document["areas"], path=TRAJECTORY_FILE
                    )
                )
                if removed_archimedean_trajectory:
                    self.status_changed.emit(
                        "Đã xóa quỹ đạo Archimedean thuộc khu vực không còn được lưu."
                    )
            except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
                self.status_changed.emit(
                    "Đã tải khu vực nhưng không đồng bộ được quỹ đạo Archimedean cũ: "
                    f"{error}"
                )

        self.search_areas_loaded.emit(
            json.dumps(areas_document, ensure_ascii=False)
        )

    @pyqtSlot(str)
    def save_search_areas(self, areas_json):
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            areas_document = json.loads(areas_json)
            self._validate_search_areas(areas_document)

            SEARCH_AREAS_FILE.parent.mkdir(parents=True, exist_ok=True)
            SEARCH_AREAS_FILE.write_text(
                json.dumps(areas_document, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
            self.status_changed.emit(f"Không thể lưu các khu vực: {error}")
            return

        try:
            removed_routes = remove_waypoint_routes_not_matching_areas(
                areas_document["areas"]
            )
            removed_polygonal_trajectories = sync_polygonal_spiral_areas(
                areas_document["areas"], path=POLYGONAL_SPIRAL_FILE
            )
            removed_archimedean_trajectory = (
                remove_orphaned_archimedean_spiral(
                    areas_document["areas"], path=TRAJECTORY_FILE
                )
            )
        except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
            self.search_areas_saved.emit(
                json.dumps(areas_document, ensure_ascii=False)
            )
            self.status_changed.emit(
                "Đã lưu khu vực nhưng không thể đồng bộ dữ liệu tuyến cũ: "
                f"{error}"
            )
            return

        self.search_areas_saved.emit(
            json.dumps(areas_document, ensure_ascii=False)
        )
        if self._route_partition and (
            self._route_partition.get("area_id") not in {
                area["id"] for area in areas_document["areas"]
            }
            or (removed_routes and self._route_partition.get("algorithm") == "waypoints")
            or (removed_polygonal_trajectories
                and self._route_partition.get("algorithm") == "polygonal_spiral")
        ):
            self._publish_route_partition(None)
        if removed_routes:
            archimedean_note = (
                " Quỹ đạo Archimedean không còn khu vực tương ứng cũng đã bị xóa."
                if removed_archimedean_trajectory else ""
            )
            self.status_changed.emit(
                f"Đã lưu {len(areas_document['areas'])} khu vực. "
                "Tuyến waypoint cũ đã bị xóa; hãy tạo lại tuyến cho danh sách mới."
                f"{archimedean_note}"
            )
        elif removed_polygonal_trajectories or removed_archimedean_trajectory:
            removed_items = []
            if removed_polygonal_trajectories:
                removed_items.append(
                    f"quỹ đạo đa giác của {removed_polygonal_trajectories} khu vực đã bỏ"
                )
            if removed_archimedean_trajectory:
                removed_items.append("quỹ đạo Archimedean của khu vực đã bỏ")
            self.status_changed.emit(
                f"Đã lưu {len(areas_document['areas'])} khu vực và xóa "
                + "; ".join(removed_items)
                + "."
            )
        else:
            self.status_changed.emit(
                f"Đã lưu {len(areas_document['areas'])} khu vực vào "
                "data/search_areas.json"
            )

    @pyqtSlot()
    def clear_saved_waypoints(self):
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            removed_routes = clear_waypoint_routes()
        except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Không thể xóa tuyến waypoint cũ: {error}"
            )
            return

        if removed_routes:
            if self._route_partition and self._route_partition["algorithm"] == "waypoints":
                self._publish_route_partition(None)
            self.status_changed.emit(
                "Đã xóa tuyến waypoint cũ vì vị trí bắt đầu UAV thay đổi."
            )

    @pyqtSlot(str, result=str)
    def load_waypoint_route_preview(self, area_id):
        """Read the saved Waypoints route for map preview without changing it."""
        try:
            route_data = load_latest_route()
            source_route = route_data["source_route"]
            if source_route.get("algorithm") != "polygonal_spiral_waypoints":
                raise ValueError("Chưa có tuyến Waypoints được lưu.")

            area_metadata = next(
                (area for area in source_route["areas"]
                 if str(area.get("area_id")) == str(area_id)),
                None,
            )
            if area_metadata is None:
                raise ValueError(
                    "Khu vực này chưa có tuyến Waypoints đã lưu."
                )
            start_index = int(area_metadata["waypoint_start"]) - 1
            end_index = int(area_metadata["waypoint_end"])
            waypoints = route_data["waypoints"][start_index:end_index]
            if not waypoints:
                raise ValueError("Tuyến Waypoints đã lưu không có điểm.")

            footprint_side_m = float(source_route.get(
                "camera_footprint_side_m",
                source_route.get("coverage_spacing_m", source_route["spacing_m"]),
            ))
            if not math.isfinite(footprint_side_m) or footprint_side_m <= 0:
                raise ValueError("Cạnh footprint lưu trong tuyến không hợp lệ.")
            return json.dumps({
                "is_valid": True,
                "area_id": str(area_id),
                "area_name": area_metadata["area_name"],
                "camera_footprint_side_m": footprint_side_m,
                "start_position": source_route["start_position"],
                "start_source": source_route.get("start_source", "unknown"),
                "route_version": source_route.get("route_version"),
                "waypoints": waypoints,
            }, ensure_ascii=False, allow_nan=False)
        except (OSError, KeyError, TypeError, ValueError) as error:
            return json.dumps({
                "is_valid": False,
                "area_id": str(area_id),
                "error": str(error),
            }, ensure_ascii=False)

    @pyqtSlot()
    def clear_saved_polygonal_spirals(self):
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            cleared_count = clear_saved_polygonal_spirals(
                path=POLYGONAL_SPIRAL_FILE
            )
        except (OSError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Không thể xóa quỹ đạo đa giác đã lưu: {error}"
            )
            return
        if cleared_count:
            if (self._route_partition
                    and self._route_partition["algorithm"] == "polygonal_spiral"):
                self._publish_route_partition(None)
            self.status_changed.emit(
                "Đã xóa quỹ đạo đa giác cũ vì vị trí bắt đầu UAV thay đổi."
            )

    def _read_search_areas(self):
        if SEARCH_AREAS_FILE.exists():
            return json.loads(SEARCH_AREAS_FILE.read_text(encoding="utf-8"))

        if LEGACY_SEARCH_AREA_FILE.exists():
            legacy_coordinates = json.loads(
                LEGACY_SEARCH_AREA_FILE.read_text(encoding="utf-8")
            )
            self._validate_coordinates(legacy_coordinates)
            return {
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": [{
                    "id": f"area-{uuid.uuid4().hex[:8]}",
                    "name": "Khu vực 1",
                    "coordinates": legacy_coordinates,
                }],
            }

        return {
            "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
            "areas": [],
        }

    @classmethod
    def _validate_search_areas(cls, document):
        if (not isinstance(document, dict)
                or set(document) != {"schema_version", "areas"}):
            raise ValueError("Dữ liệu cần có schema_version và areas.")
        if document["schema_version"] != SEARCH_AREAS_SCHEMA_VERSION:
            raise ValueError("Phiên bản dữ liệu khu vực không được hỗ trợ.")
        if not isinstance(document["areas"], list):
            raise ValueError("areas phải là một danh sách.")

        area_ids = set()
        for index, area in enumerate(document["areas"], start=1):
            if (not isinstance(area, dict)
                    or set(area) != {"id", "name", "coordinates"}):
                raise ValueError(
                    f"Khu vực {index} phải có id, name và coordinates."
                )
            if (not isinstance(area["id"], str) or not area["id"].strip()
                    or area["id"] in area_ids):
                raise ValueError(f"Mã khu vực {index} không hợp lệ hoặc bị trùng.")
            if not isinstance(area["name"], str) or not area["name"].strip():
                raise ValueError(f"Tên khu vực {index} không được để trống.")

            area_ids.add(area["id"])
            cls._validate_coordinates(area["coordinates"])

    @pyqtSlot(str, float, str)
    def generate_coverage_path(self, areas_json, spacing_m, uav_json):
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            areas = json.loads(areas_json)
            self._validate_search_areas({
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": areas,
            })

            live_telemetry = self._live_uav_telemetry
            has_live_position = self._has_fresh_live_position(live_telemetry)
            if has_live_position:
                uav_position = {
                    "lat": float(live_telemetry["lat"]),
                    "lon": float(live_telemetry["lon"]),
                }
                self._validate_gps_point(uav_position, "GPS Telemetry UAV")
                start_source = "telemetry"
            else:
                uav_position = json.loads(uav_json)
                if uav_position is None:
                    raise ValueError(
                        "Chưa có GPS Telemetry Fresh hoặc điểm gốc giả lập. "
                        "Hãy đợi GPS cập nhật hoặc chọn điểm gốc offline trên bản đồ."
                    )
                self._validate_gps_point(uav_position, "Vị trí UAV giả lập")
                uav_position = {
                    "lat": float(uav_position["lat"]),
                    "lon": float(uav_position["lon"]),
                }
                start_source = "manual"

            coverage_path = create_multi_area_coverage_path(
                areas,
                spacing_m,
                uav_position,
                algorithm="zigzag",
            )
            coverage_path["start_position"] = uav_position
            coverage_path["start_source"] = start_source
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self.status_changed.emit(f"Không thể tạo đường quét: {error}")
            return

        self.coverage_path_ready.emit(
            json.dumps(coverage_path, ensure_ascii=False)
        )

        try:
            save_waypoints(
                coverage_path["areas"],
                coverage_path["algorithm"],
                coverage_path["spacing_m"],
                uav_position,
                coverage_path["waypoints"],
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Đã tạo đường quét nhưng không lưu được waypoint: {error}"
            )
            return

        self.status_changed.emit(
            f"Đã tạo tuyến qua {len(coverage_path['areas'])} khu vực, "
            f"{coverage_path['lane_count']} làn quét, "
            f"{len(coverage_path['waypoints'])} waypoint, "
            f"khoảng cách tối đa {coverage_path['spacing_m']} m; "
            f"điểm gốc từ {'GPS Telemetry UAV' if start_source == 'telemetry' else 'vị trí giả lập'}. "
            "Đã lưu vào data/waypoints.json."
        )

    @pyqtSlot(str, float, str)
    def generate_waypoint_route(
            self, area_json, camera_footprint_side_m, uav_json):
        """Use square camera footprint for offset and waypoint spacing."""
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            area = json.loads(area_json)
            self._validate_search_areas({
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": [area],
            })
            camera_footprint_side_m = float(camera_footprint_side_m)
            if (not math.isfinite(camera_footprint_side_m)
                    or not 0.5 <= camera_footprint_side_m <= 100.0):
                raise ValueError(
                    "Cạnh vùng phủ camera phải nằm trong khoảng 0.5–100 m."
                )

            start_position, start_source, active_vehicles = (
                self._resolve_route_origin(uav_json)
            )
            origin_vehicle_ids = [
                vehicle.vehicle_id for vehicle in active_vehicles
            ]
            route_id = f"{area['id']}:polygonal_spiral_waypoints"
            route_version = uuid.uuid4().hex
            route_frame = {
                "coordinates": "WGS84 latitude/longitude degrees",
                "planner_frame": "local_equirectangular_xy",
                "x_axis": "east",
                "y_axis": "north",
                "distance_units": "m",
            }

            trajectory = create_inward_polygonal_spiral(
                area["coordinates"],
                camera_footprint_side_m,
                start_position,
                orientation="auto",
                smoothing_radius_m=0.0,
            )
            trajectory["area_id"] = area["id"]
            trajectory["area_name"] = area["name"]
            trajectory["uav_position"] = start_position
            trajectory["start_source"] = start_source
            trajectory["origin_vehicle_ids"] = origin_vehicle_ids
            trajectory["route_id"] = route_id
            trajectory["route_version"] = route_version
            adapt_polygonal_spiral(trajectory, expected_area_id=area["id"])
            waypoints = sample_polygonal_spiral(
                trajectory, camera_footprint_side_m
            )
            waypoint_vehicles = (
                waypoint_ready_fleet_vehicles(self._live_fleet_telemetry)
                if self._live_fleet_telemetry is not None else ()
            )
            partition = partition_waypoints(waypoints, waypoint_vehicles)
            partition.update({
                "area_id": area["id"],
                "area_name": area["name"],
                "origin_source": start_source,
                "origin_vehicle_ids": origin_vehicle_ids,
                "route_id": route_id,
                "route_version": route_version,
                "frame": {**route_frame, "camera_footprint_side_m": camera_footprint_side_m,
                          "area_coordinates": area["coordinates"]},
            })
            waypoint_path_length = partition["total_path_length_m"]
            area_metadata = {
                "area_id": area["id"],
                "area_name": area["name"],
                "lane_count": max(0, len(trajectory["layers"]) - 1),
                "spacing_m": camera_footprint_side_m,
                "waypoint_start": 1,
                "waypoint_end": len(waypoints),
            }
            route = {
                "algorithm": "polygonal_spiral_waypoints",
                "spacing_m": camera_footprint_side_m,
                "coverage_spacing_m": camera_footprint_side_m,
                "camera_footprint_side_m": camera_footprint_side_m,
                "camera_footprint_shape": "square",
                "smoothing_radius_m": 0.0,
                "lane_count": area_metadata["lane_count"],
                "areas": [area_metadata],
                "waypoints": waypoints,
                "start_position": start_position,
                "start_source": start_source,
                "origin_vehicle_ids": origin_vehicle_ids,
                "path_length_m": waypoint_path_length,
                "route_id": route_id,
                "route_version": route_version,
                "frame": route_frame,
            }
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Không thể tạo Mission Waypoints: {error}"
            )
            return

        try:
            save_polygonal_spiral(
                area, trajectory, path=POLYGONAL_SPIRAL_FILE
            )
            save_waypoints(
                route["areas"],
                route["algorithm"],
                route["spacing_m"],
                start_position,
                waypoints,
                route_metadata={
                    "coverage_spacing_m": camera_footprint_side_m,
                    "camera_footprint_side_m": camera_footprint_side_m,
                    "camera_footprint_shape": "square",
                    "smoothing_radius_m": 0.0,
                    "path_length_m": waypoint_path_length,
                    "start_source": start_source,
                    "origin_vehicle_ids": origin_vehicle_ids,
                    "route_id": route_id,
                    "route_version": route_version,
                    "frame": route_frame,
                },
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Đã tạo tuyến nhưng không lưu được dữ liệu Waypoints: {error}"
            )
            return

        self.coverage_path_ready.emit(
            json.dumps(route, ensure_ascii=False, allow_nan=False)
        )
        self.trajectory_ready.emit(
            json.dumps(trajectory, ensure_ascii=False, allow_nan=False)
        )
        self._publish_route_partition(partition)
        self.status_changed.emit(
            f"Đã tạo Mission Waypoints cho {area['name']}: "
            f"{len(trajectory['segments'])} segment tham chiếu, "
            f"{len(waypoints)} waypoint, footprint camera hình vuông cạnh "
            f"{camera_footprint_side_m:.1f} m dùng cho spacing lớp và "
            "khoảng cách waypoint, không bo góc; dài "
            f"{waypoint_path_length:.1f} m theo các waypoint. Dùng chung hình học offset "
            "gốc với Polygonal Spiral; đã lưu vào data/waypoints.json."
            + self._route_partition_summary(partition)
        )

    @pyqtSlot(str, float, float, str, float)
    def generate_archimedean_spiral(
            self, area_json, spacing_m, initial_radius_m,
            center_json, footprint_width_m):
        """Tạo Spiral cho đúng polygon được chọn, không đổi tuyến Mission cũ."""
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        try:
            area = json.loads(area_json)
            self._validate_search_areas({
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": [area],
            })
            center = json.loads(center_json)
            trajectory = create_archimedean_spiral(
                area["coordinates"],
                spacing_m,
                initial_radius_m=initial_radius_m,
                center=center,
                footprint_width_m=footprint_width_m,
            )
            trajectory["area_id"] = area["id"]
            trajectory["area_name"] = area["name"]
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self.status_changed.emit(f"Không thể tạo Archimedean Spiral: {error}")
            return

        self.trajectory_ready.emit(
            json.dumps(trajectory, ensure_ascii=False)
        )
        try:
            save_archimedean_spiral(trajectory, path=TRAJECTORY_FILE)
        except (OSError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Đã tạo Spiral nhưng không lưu được trajectories.json: {error}"
            )
            return

        message = (
            f"Đã tạo Spiral cho {area['name']}: {len(trajectory['segments'])} "
            f"đoạn, dài {trajectory['path_length_m']:.1f} m, "
            f"{trajectory['discontinuity_count']} điểm đứt. "
            "Quỹ đạo chỉ được hiển thị, chưa gửi tới PX4."
        )
        if spacing_m > footprint_width_m:
            message += " Cảnh báo: spacing lớn hơn footprint, có thể bỏ sót vùng."
        if trajectory["coverage_ratio"] is not None:
            message += (
                f" Coverage Ratio ước lượng: "
                f"{trajectory['coverage_ratio'] * 100:.1f}%."
            )
        self.status_changed.emit(message)

    @pyqtSlot(str, float, str)
    @pyqtSlot(str, float, float, str)
    def generate_polygonal_spiral(
            self, area_json, spacing_m, smoothing_radius_m, uav_json=None):
        """Tạo, hiển thị và lưu tuyến offset đa giác cho polygon đang chọn."""
        if self.route_edit_locked():
            self.status_changed.emit("Đội UAV đang thực hiện Mission. Chờ kết thúc trước khi sửa tuyến.")
            return
        if uav_json is None:
            uav_json = smoothing_radius_m
            smoothing_radius_m = 1.0
        try:
            area = json.loads(area_json)
            self._validate_search_areas({
                "schema_version": SEARCH_AREAS_SCHEMA_VERSION,
                "areas": [area],
            })
            start_position, start_source, active_vehicles = (
                self._resolve_route_origin(uav_json)
            )
            origin_vehicle_ids = [
                vehicle.vehicle_id for vehicle in active_vehicles
            ]
            route_id = f"{area['id']}:inward_polygonal_spiral"
            route_version = uuid.uuid4().hex
            route_frame = {
                "coordinates": "WGS84 latitude/longitude degrees",
                "planner_frame": "local_equirectangular_xy",
                "x_axis": "east",
                "y_axis": "north",
                "distance_units": "m",
            }

            trajectory = create_inward_polygonal_spiral(
                area["coordinates"],
                spacing_m,
                start_position,
                orientation="auto",
                smoothing_radius_m=smoothing_radius_m,
            )
            trajectory["area_id"] = area["id"]
            trajectory["area_name"] = area["name"]
            trajectory["uav_position"] = start_position
            trajectory["start_source"] = start_source
            trajectory["origin_vehicle_ids"] = origin_vehicle_ids
            trajectory["route_id"] = route_id
            trajectory["route_version"] = route_version
            adapt_polygonal_spiral(trajectory, expected_area_id=area["id"])
            partition = partition_polygonal_spiral(
                trajectory,
                waypoint_ready_fleet_vehicles(self._live_fleet_telemetry or []),
            )
            route_frame["local_frame_origin"] = trajectory["local_frame_origin"]
            route_frame.update(area_coordinates=area["coordinates"], spacing_m=spacing_m,
                               smoothing_radius_m=smoothing_radius_m)
            partition.update({
                "area_id": area["id"],
                "area_name": area["name"],
                "origin_source": start_source,
                "origin_vehicle_ids": origin_vehicle_ids,
                "route_id": route_id,
                "route_version": route_version,
                "frame": route_frame,
            })
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Không thể tạo quỹ đạo xoắn ốc đa giác: {error}"
            )
            return

        try:
            save_polygonal_spiral(
                area, trajectory, path=POLYGONAL_SPIRAL_FILE
            )
        except (OSError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Đã tạo quỹ đạo nhưng không lưu được polygonal_spiral_trajectories.json: {error}"
            )
            return

        self.trajectory_ready.emit(
            json.dumps(trajectory, ensure_ascii=False)
        )
        self._publish_route_partition(partition)
        self.status_changed.emit(
            f"Đã tạo quỹ đạo đa giác cho {area['name']}: "
            f"{len(trajectory['layers'])} lớp offset, "
            f"{len(trajectory['segments'])} segment "
            f"({trajectory['raw_segment_count']} đoạn thẳng ban đầu), "
            f"dài {trajectory['path_length_m']:.1f} m, "
            f"chiều {trajectory['orientation']}; "
            f"{trajectory['smoothing_curve_count']} cung làm mượt "
            f"(R tối đa {trajectory['smoothing_radius_m']:.1f} m), "
            f"{trajectory['smoothing_skipped_count']} góc không bo do hình học, "
            "đoạn cuối vào trọng tâm lớp offset trong cùng. "
            "Đoạn cong được lưu bằng phương trình tham số. "
            "Đã lưu vào data/polygonal_spiral_trajectories.json."
            + self._route_partition_summary(partition)
        )

    @pyqtSlot(str)
    def load_polygonal_spiral(self, area_id):
        """Nạp và kiểm tra tuyến đã lưu cho khu vực được chọn trên bản đồ."""
        try:
            trajectory = load_saved_polygonal_spiral(
                area_id, path=POLYGONAL_SPIRAL_FILE
            )
            if trajectory is None:
                self.status_changed.emit(
                    "Khu vực đang chọn chưa có Polygonal Spiral đã lưu."
                )
                return
            adapted = adapt_polygonal_spiral(
                trajectory, expected_area_id=area_id
            )
        except (OSError, TypeError, ValueError) as error:
            self.status_changed.emit(
                f"Không thể nạp Polygonal Spiral đã lưu: {error}"
            )
            return

        self.trajectory_ready.emit(
            json.dumps(trajectory, ensure_ascii=False)
        )
        self.status_changed.emit(
            f"Đã nạp và kiểm tra quỹ đạo cho {adapted.area_name}: "
            f"{len(adapted.segments)} đoạn liên tục, "
            f"{sum(segment.kind == 'circular_arc' for segment in adapted.segments)} cung bo góc, "
            f"{trajectory['path_length_m']:.1f} m."
            + (
                " Đoạn cuối đã vào trọng tâm lớp offset cuối."
                if adapted.segments[-1].kind == "terminal_transition"
                else " Tuyến cũ chưa có đoạn vào trọng tâm; hãy tạo lại để dùng chức năng mới."
            )
        )

    @staticmethod
    def _validate_coordinates(coordinates):
        if not isinstance(coordinates, list) or len(coordinates) < 3:
            raise ValueError("Polygon cần có ít nhất 3 điểm.")

        for index, point in enumerate(coordinates, start=1):
            if not isinstance(point, dict) or set(point) != {"lat", "lon"}:
                raise ValueError(f"Điểm {index} phải có lat và lon.")

            latitude = point["lat"]
            longitude = point["lon"]
            if (isinstance(latitude, bool) or isinstance(longitude, bool)
                    or not isinstance(latitude, (int, float))
                    or not isinstance(longitude, (int, float))):
                raise ValueError(f"Tọa độ điểm {index} phải là số.")
            if (not math.isfinite(latitude) or not math.isfinite(longitude)
                    or not -90 <= latitude <= 90
                    or not -180 <= longitude <= 180):
                raise ValueError(f"Tọa độ điểm {index} nằm ngoài giới hạn GPS.")

    @staticmethod
    def _validate_gps_point(point, label):
        if not isinstance(point, dict) or not {"lat", "lon"}.issubset(point):
            raise ValueError(f"{label} phải có lat và lon.")
        latitude = point["lat"]
        longitude = point["lon"]
        if (isinstance(latitude, bool) or isinstance(longitude, bool)
                or not isinstance(latitude, (int, float))
                or not isinstance(longitude, (int, float))):
            raise ValueError(f"{label}: lat/lon phải là số.")
        if (not math.isfinite(latitude) or not math.isfinite(longitude)
                or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180):
            raise ValueError(f"{label}: tọa độ nằm ngoài giới hạn GPS.")
