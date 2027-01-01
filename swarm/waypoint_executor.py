"""Route scoped Waypoint Mission commands to the existing per-UAV workers."""

from dataclasses import dataclass
from itertools import accumulate
import math
from uuid import uuid4

from PyQt5.QtCore import QObject, pyqtSignal

from mission.mission_service import apply_default_settings, mission_signature, validate_mission
from .mission_coordinator import (
    EventKind, ExecutorEvent, TaskStatus, airborne_replan_issue, waypoint_ground_issue,
)
from .route_partition import _gps_distance_m


@dataclass
class VehicleMission:
    task_id: str
    definition: dict
    signature: str
    upload_token: str
    phase: str = "UPLOADING"
    pending: str = "upload"
    message: str = ""
    current: int = 0
    sequence: int = 0
    landed: bool = False
    cumulative_distances: tuple[float, ...] = ()

    @property
    def total(self):
        return len(self.definition["waypoints"])

    def progress_at(self, current):
        if self.cumulative_distances and self.cumulative_distances[-1] > 0:
            return self.cumulative_distances[max(0, current - 1)] / self.cumulative_distances[-1]
        return current / self.total


class WaypointExecutor(QObject):
    changed = pyqtSignal()

    def __init__(self, coordinator, fleet, settings_for, parent=None):
        super().__init__(parent)
        self.coordinator = coordinator
        self.fleet = fleet
        self.settings_for = settings_for
        self.plan = None
        self.run = None
        self.jobs = {}
        for vehicle_id in fleet.vehicle_ids():
            client = fleet.client_for(vehicle_id)
            client.group_mission_result.connect(
                lambda *args, vehicle=vehicle_id: self._result(vehicle, *args)
            )
            client.group_mission_event.connect(
                lambda *args, vehicle=vehicle_id: self._event(vehicle, *args)
            )
            client.operation_finished.connect(
                lambda *args, vehicle=vehicle_id: self._legacy_result(vehicle, *args)
            )

    def _connected(self, vehicle):
        state = self.fleet.snapshot_for(vehicle)
        return (state.get("connected") is True
                and state.get("connection_status") == "CONNECTED"
                and state.get("telemetry_stale") is False
                and state.get("identity_status") == "OK")

    def _blocked(self, vehicle, *, recovery=False):
        state = self.fleet.snapshot_for(vehicle)
        if not self._connected(vehicle):
            return "Cần kết nối, telemetry Fresh và đúng System ID."
        ground_issue = airborne_replan_issue(state) if recovery else waypoint_ground_issue(state)
        if ground_issue:
            return ground_issue
        if state.get("source_type") != "PX4_SITL":
            return "Xác nhận PX4 SITL trên trang Đội UAV."
        return ""

    def _candidate(self, area, version, footprint):
        state = self.coordinator.snapshot()
        plan = state["plan"]
        if (not plan or plan.method != "waypoints" or plan.area_id != area
                or plan.version != version):
            raise ValueError("Hãy Tạo tuyến Waypoints mới cho khu vực đang chọn.")
        if (not math.isfinite(footprint)
                or not math.isclose(footprint, plan.frame.get("camera_footprint_side_m", -1),
                                    rel_tol=0.0, abs_tol=1e-6)):
            raise ValueError("Footprint đã đổi. Hãy Tạo tuyến lại.")
        if state["issues"]:
            raise ValueError("\n".join(state["issues"]))
        blocks = [
            f"{task.route['label']} · {reason}"
            for task in plan.tasks.values()
            if (reason := self._blocked(task.proposed_vehicle_id, recovery=plan.recovery))
        ]
        if blocks:
            raise ValueError("\n".join(blocks))
        return plan

    def upload(self, area, version, footprint, *, recovery=False):
        if self.locked() and not recovery:
            raise ValueError("Đội còn lệnh đang xử lý hoặc lượt bay chưa kết thúc.")
        plan = self._candidate(area, version, footprint)
        if recovery != plan.recovery:
            raise ValueError("Kế hoạch tái phân công cần đi qua quy trình Hold của đội.")
        jobs = {}
        warnings = []
        for task in plan.tasks.values():
            vehicle = task.proposed_vehicle_id
            altitude, speed, end_action = self.settings_for(vehicle)
            definition = apply_default_settings({
                "source_route": {
                    "algorithm": "polygonal_spiral_waypoints",
                    "route_id": plan.route_id, "route_version": plan.version,
                    "task_id": task.task_id, "vehicle_id": vehicle,
                },
                "source_path": "Phân nhóm Waypoints",
                "waypoints": task.route["points"],
            }, altitude, speed)
            definition["end_action"] = end_action
            state = self.fleet.snapshot_for(vehicle)
            errors, notes = validate_mission(definition, {
                **state, "home": {"lat": state.get("home_lat"), "lon": state.get("home_lon")},
            }, airborne_replan=recovery)
            if errors:
                raise ValueError(f"{task.route['label']} · {' '.join(errors)}")
            warnings.extend(f"{task.route['label']} · {note}" for note in notes
                            if note.startswith("Waypoint đầu cách"))
            points = definition["waypoints"]
            distances = tuple(accumulate(
                (_gps_distance_m(a, b) for a, b in zip(points, points[1:])), initial=0.0,
            )) if recovery else ()
            jobs[vehicle] = VehicleMission(
                task.task_id, definition, mission_signature(definition), uuid4().hex,
                pending="upload_recovery" if recovery else "upload",
                cumulative_distances=distances,
            )
        if all(t.status is TaskStatus.PENDING for t in plan.tasks.values()):
            self.coordinator.assign_current_plan()
        elif any(t.status is not TaskStatus.ASSIGNED or t.run_id for t in plan.tasks.values()):
            raise ValueError("Kế hoạch đã có lượt chạy. Hãy Tạo tuyến mới.")
        self.plan, self.jobs, self.run = plan, jobs, None
        self.changed.emit()
        for vehicle, job in jobs.items():
            if self.coordinator.flight_archive:
                self.coordinator.flight_archive.command_sent(
                    plan.version, vehicle, job.pending, len(job.signature.encode("utf-8")),
                )
            self.fleet.client_for(vehicle).request_group_mission(
                job.upload_token, job.pending, job.definition, job.signature,
            )
        return "\n".join(["Đang gửi MissionPlan đến các UAV được giao.", *warnings])

    def check_start(self, area, version, footprint):
        plan = self._candidate(area, version, footprint)
        if (not self.plan or self.plan.version != plan.version or not self.jobs
                or any(job.phase != "UPLOADED" for job in self.jobs.values())):
            raise ValueError("Cần Upload thành công cho mọi UAV trong kế hoạch hiện tại.")
        for vehicle, job in self.jobs.items():
            altitude, speed, end_action = self.settings_for(vehicle)
            first = job.definition["waypoints"][0]
            if (altitude, speed, end_action) != (
                first["relative_altitude_m"], first["speed_m_s"], job.definition["end_action"],
            ):
                raise ValueError(f"{vehicle} đã đổi cấu hình Mission. Hãy Upload lại.")
        return plan

    def start(self, area, version, footprint, *, recovery=False):
        plan = self.check_start(area, version, footprint)
        if plan.recovery != recovery:
            raise ValueError("Kế hoạch tái phân công cần đi qua quy trình Hold của đội.")
        self.run = self.coordinator.begin_run({
            vehicle: {
                "altitude_agl_m": job.definition["waypoints"][0]["relative_altitude_m"],
                "speed_m_s": job.definition["waypoints"][0]["speed_m_s"],
                "end_action": job.definition["end_action"],
            } for vehicle, job in self.jobs.items()
        })
        for job in self.jobs.values():
            job.phase = "STARTING"
            job.pending = "start_recovery" if recovery else "start"
            job.message = ("Đang bắt đầu tuyến mới từ Hold." if recovery
                           else "Đang xác nhận waypoint đầu và cất cánh trên PX4.")
        self.changed.emit()
        for vehicle, job in self.jobs.items():
            if self.coordinator.flight_archive:
                self.coordinator.flight_archive.command_sent(
                    plan.version, vehicle, job.pending, len(job.signature.encode("utf-8")),
                )
            self.fleet.client_for(vehicle).request_group_mission(
                self.run.run_id, job.pending, job.definition, job.signature,
            )
        return "Đã gửi yêu cầu bắt đầu. Theo dõi phản hồi của từng UAV."

    def control(self, vehicle, action):
        job = self.jobs.get(vehicle)
        if action == "close_unknown":
            state = self.fleet.snapshot_for(vehicle)
            if (not self.run or not job or job.pending or job.phase != "UNKNOWN"
                    or not self._connected(vehicle)
                    or state.get("armed") is not False or state.get("in_air") is not False):
                raise ValueError("Cần telemetry Fresh xác nhận UAV đã hạ cánh và Disarmed.")
            if state.get("source_type") != "PX4_SITL":
                raise ValueError("Xác nhận lại SITL trên trang Đội UAV.")
            # After disconnect the old worker token is gone. The reconnecting
            # worker still verifies the ground state before clearing local state.
            job.pending = action
            self.changed.emit()
            if self.coordinator.flight_archive:
                self.coordinator.flight_archive.command_sent(self.plan.version, vehicle, action)
            self.fleet.client_for(vehicle).request_group_mission(self.run.run_id, action)
            return "Đang xác nhận trạng thái trên mặt đất."
        allowed = {
            "RUNNING": {"pause", "rth"}, "PAUSED": {"resume", "rth"},
            "UNKNOWN": {"rth"},
        }
        if (not self.run or not job or job.pending
                or action not in allowed.get(job.phase, set()) or not self._connected(vehicle)
                or self.fleet.snapshot_for(vehicle).get("source_type") != "PX4_SITL"):
            raise ValueError("Thao tác chưa khả dụng cho UAV này.")
        if action == "rth" and self.fleet.snapshot_for(vehicle).get("in_air") is not True:
            raise ValueError("Cần telemetry xác nhận UAV đang bay để gửi RTH.")
        job.pending = action
        self.changed.emit()
        if self.coordinator.flight_archive:
            self.coordinator.flight_archive.command_sent(self.plan.version, vehicle, action)
        self.fleet.client_for(vehicle).request_group_mission(self.run.run_id, action)
        if action == "rth":
            return "Đang chờ PX4 xác nhận lệnh RTH."
        return "Đang chờ phản hồi PX4."

    def locked(self):
        for vehicle, job in self.jobs.items():
            if job.pending or job.phase in {"RUNNING", "PAUSED", "UNKNOWN"}:
                return True
            if job.phase in {"COMPLETED", "STOPPED", "INTERRUPTED"} and not job.landed:
                state = self.fleet.snapshot_for(vehicle)
                if (not self._connected(vehicle)
                        or state.get("armed") is not False or state.get("in_air") is not False):
                    return True
                job.landed = True
        return False

    def update_vehicle(self, vehicle):
        job = self.jobs.get(vehicle)
        if not job:
            return
        if job.phase in {"COMPLETED", "STOPPED", "INTERRUPTED"}:
            state = self.fleet.snapshot_for(vehicle)
            if (self._connected(vehicle) and state.get("armed") is False
                    and state.get("in_air") is False):
                job.landed = True
        if not self._connected(vehicle):
            if job.phase in {"UPLOADING", "UPLOADED"}:
                job.phase = "UPLOAD_ERROR"
                job.message = "Mất xác nhận telemetry. Cần Upload lại."
            elif job.phase in {"STARTING", "RUNNING", "PAUSED"}:
                job.phase = "UNKNOWN"
                job.message = "Mất xác nhận telemetry trong lượt chạy."
        elif (job.phase in {"RUNNING", "PAUSED"} and self.run and job.pending != "rth"
              and self.fleet.snapshot_for(vehicle).get("flight_mode") in {
                  "TERMINATION", "AUTO_RTL", "RTL", "RETURN_TO_LAUNCH", "LAND",
              }):
            # A mode change alone cannot establish whether the search finished.
            job.phase = "UNKNOWN"
            job.message = "PX4 đã rời Mission. Chờ xác nhận kết quả từ executor."
            self._report(vehicle, job, EventKind.UNKNOWN, job.message)
        self.changed.emit()

    def _legacy_result(self, vehicle, name, success, message):
        job = self.jobs.get(vehicle)
        if job and not self.run and job.phase == "UPLOADED" and name == "Upload Mission":
            job.phase = "UPLOAD_ERROR"
            job.message = "Mission đơn đã dùng bộ nhớ PX4. Hãy Upload lại tuyến của đội."
            self.changed.emit()

    def _report(self, vehicle, job, kind, evidence="", progress=None, restart_index=None,
                reached_waypoint_count=None):
        job.sequence += 1
        try:
            self.coordinator.report(ExecutorEvent(
                self.run.run_id, job.task_id, vehicle, job.sequence, kind, progress, evidence,
                restart_index=restart_index, reached_waypoint_count=reached_waypoint_count,
            ))
        except ValueError:
            # The ledger may already be UNKNOWN following a Fleet telemetry event.
            return False
        return True

    def _result(self, vehicle, token, action, success, message):
        job = self.jobs.get(vehicle)
        is_upload = action in {"upload", "upload_recovery"}
        expected = (job.upload_token if is_upload and job else
                    self.run.run_id if self.run else None)
        if not job or token != expected or job.pending != action:
            return
        job.pending = ""
        job.message = message
        if self.coordinator.flight_archive:
            self.coordinator.flight_archive.command_result(
                self.plan.version if is_upload else token, vehicle, action, success, message,
            )
        if is_upload:
            job.phase = "UPLOADED" if success and self._connected(vehicle) else "UPLOAD_ERROR"
        elif action in {"start", "start_recovery"}:
            if success and job.phase != "UNKNOWN" and self._connected(vehicle):
                job.phase = "RUNNING"
                self._report(vehicle, job, EventKind.STARTED, message)
            else:
                # A failed reply can arrive after Arm or after PX4 received Start.
                job.phase = "UNKNOWN"
                self._report(vehicle, job, EventKind.UNKNOWN, message or "Chưa xác nhận Start.")
        elif action in {"rth", "close_unknown", "recovery_hold"} and success:
            if self._report(vehicle, job, EventKind.INTERRUPTED, message):
                job.phase = {"rth": "INTERRUPTED", "close_unknown": "STOPPED",
                             "recovery_hold": "HELD_FOR_REPLAN"}[action]
        elif action in {"pause", "resume"} and success and job.phase in {"RUNNING", "PAUSED"}:
            job.phase = "PAUSED" if action == "pause" else "RUNNING"
        self.changed.emit()

    def _event(self, vehicle, token, kind, current, total, message):
        job = self.jobs.get(vehicle)
        if not self.run or token != self.run.run_id or not job:
            return
        if kind == "progress" and job.phase in {"RUNNING", "PAUSED"}:
            if total != job.total or not job.current <= current <= total:
                return
            job.current = current
            # MAVSDK current is the target item, not the last reached waypoint.
            self._report(vehicle, job, EventKind.PROGRESS, progress=job.progress_at(current),
                         restart_index=max(0, min(total - 2, current - 1)),
                         reached_waypoint_count=min(current, total - 1))
        elif kind == "completed" and job.phase in {"RUNNING", "PAUSED", "UNKNOWN"}:
            if self._report(vehicle, job, EventKind.COMPLETED, message):
                job.phase, job.current, job.message = "COMPLETED", job.total, message
        elif kind == "interrupted" and job.phase in {"RUNNING", "PAUSED", "UNKNOWN"}:
            if self._report(vehicle, job, EventKind.INTERRUPTED, message):
                job.phase, job.message = "STOPPED", message
        elif kind == "unknown" and job.phase in {"RUNNING", "PAUSED"}:
            job.phase, job.message = "UNKNOWN", message
            self._report(vehicle, job, EventKind.UNKNOWN, message)
        elif kind == "end_warning" and job.phase == "COMPLETED":
            job.message = message
        self.changed.emit()

    def _start_ready(self, plan):
        try:
            self.check_start(
                plan.area_id, plan.version, plan.frame.get("camera_footprint_side_m", -1)
            )
        except ValueError:
            return False
        return True

    def view(self):
        selected = self.coordinator.snapshot()
        locked = self.locked()
        plan = self.plan if locked and self.plan else selected["plan"]
        if not plan:
            return {"rows": [], "locked": False}
        latest = self.plan is not None and self.plan.version == plan.version
        rows = []
        for task in plan.tasks.values():
            vehicle = task.proposed_vehicle_id
            state = self.fleet.snapshot_for(vehicle)
            job = self.jobs.get(vehicle) if latest else None
            rows.append({
                "vehicle": vehicle, "label": task.route["label"], "group": task.group_index,
                "marker_color": state.get("marker_color", task.route.get("marker_color")),
                "phase": job.phase if job else task.status.value,
                "pending": job.pending if job else "",
                "message": job.message if job else self._blocked(vehicle, recovery=plan.recovery),
                "readiness": self._blocked(vehicle, recovery=plan.recovery) if not locked else "",
                "current": job.current if job else 0,
                "total": job.total if job else len(task.route.get("points", [])),
                "progress": job.progress_at(job.current) if job and plan.recovery else None,
                "connected": self._connected(vehicle),
                "controls": (self._connected(vehicle)
                             and state.get("source_type") == "PX4_SITL"),
                "in_air": state.get("in_air") is True,
                "can_close": bool(job and job.phase == "UNKNOWN" and not job.pending
                                  and not self._blocked(vehicle)),
            })
        return {
            "rows": rows, "version": plan.version, "area": plan.area_id,
            "name": plan.area_name, "method": plan.method, "locked": locked,
            "recovery": plan.recovery,
            "original_route_version": plan.original_route_version,
            "surveyed_waypoints": self.coordinator.surveyed_waypoints(
                plan.route_id, plan.original_route_version,
            ) if plan.method == "waypoints" else [],
            "can_start": self._start_ready(plan),
            "footprint": plan.frame.get("camera_footprint_side_m"),
            "can_upload": bool(plan.method == "waypoints" and rows and not locked
                               and not selected["issues"]
                               and not plan.recovery
                               and not any(self._blocked(row["vehicle"]) for row in rows)
                               and all(task.run_id is None for task in plan.tasks.values())),

            "issues": selected["issues"] if not locked else [],
        }

