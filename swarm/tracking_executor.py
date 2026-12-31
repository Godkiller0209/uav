"""Coordinate continuous route tracking across existing MAVSDK workers."""

from dataclasses import dataclass, field
import json
import math

from PyQt5.QtCore import QObject, Qt, pyqtSignal

from drone.offboard_service import MAX_HORIZONTAL_SPEED_M_S
from trajectory_planning.tracking_route import tracking_route_segments
from .mission_coordinator import EventKind, ExecutorEvent, TaskStatus, tracking_start_issue


@dataclass
class TrackingJob:
    task_id: str
    settings: tuple
    phase: str = "STARTING"
    pending: str = "start"
    message: str = "Đang kiểm tra tuyến và khởi tạo Offboard."
    sequence: int = 0
    progress: float = 0.0
    sample: dict = field(default_factory=dict)
    landed: bool = False


class TrackingExecutor(QObject):
    changed = pyqtSignal()

    def __init__(self, coordinator, fleet, settings_for, waypoint_locked, parent=None):
        super().__init__(parent)
        self.coordinator = coordinator
        self.fleet = fleet
        self.settings_for = settings_for
        self.waypoint_locked = waypoint_locked
        self.plan = None
        self.run = None
        self.jobs = {}
        for vehicle in fleet.vehicle_ids():
            client = fleet.client_for(vehicle)
            client.group_tracking_state_changed.connect(
                lambda token, sample, v=vehicle: self._event(v, token, sample),
                Qt.QueuedConnection,
            )
            client.group_tracking_result.connect(
                lambda token, action, ok, message, v=vehicle:
                    self._result(v, token, action, ok, message),
                Qt.QueuedConnection,
            )

    @staticmethod
    def _observed(state):
        return (state.get("connected") is True and state.get("connection_status") == "CONNECTED"
                and state.get("telemetry_stale") is False and state.get("identity_status") == "OK")

    def locked(self):
        for vehicle, job in self.jobs.items():
            if job.pending or job.phase in {"STARTING", "RUNNING", "PAUSED", "UNKNOWN"}:
                return True
            if not self._confirm_landing(vehicle, job):
                return True
        return False

    def _confirm_landing(self, vehicle, job):
        state = self.fleet.snapshot_for(vehicle)
        if (self._observed(state) and state.get("armed") is False
                and state.get("in_air") is False):
            job.landed = True
        return job.landed

    def check_start(self, area, version, _footprint):
        if self.locked() or self.waypoint_locked():
            raise ValueError("Đội còn lượt đang hoạt động hoặc chưa xác nhận hạ cánh.")
        current = self.coordinator.snapshot()
        plan = current["plan"]
        if (not plan or plan.method != "polygonal_spiral"
                or plan.area_id != area or plan.version != version):
            raise ValueError("Hãy Generate tuyến Xoắn ốc đa giác cho khu vực đang chọn.")
        if current["issues"]:
            raise ValueError("\n".join(current["issues"]))
        if any(task.run_id or task.status not in {TaskStatus.PENDING, TaskStatus.ASSIGNED}
               for task in plan.tasks.values()):
            raise ValueError("Kế hoạch đã chạy. Hãy Generate phiên bản mới.")
        for task in plan.tasks.values():
            vehicle = task.proposed_vehicle_id
            issue = tracking_start_issue(self.fleet.snapshot_for(vehicle))
            if issue:
                raise ValueError(f"{task.route['label']} · {issue}")
            altitude, speed, gain, end_action = self.settings_for(vehicle)
            if (not all(math.isfinite(value) for value in (altitude, speed, gain))
                    or not 1 <= altitude <= 100
                    or not 0 < speed <= MAX_HORIZONTAL_SPEED_M_S or gain < 0):
                raise ValueError(f"{task.route['label']} · Cấu hình độ cao, V_ref hoặc k_e không hợp lệ.")
            if end_action not in {"rtl", "land", "hold"}:
                raise ValueError(f"{task.route['label']} · Hành động khi hoàn tất không hợp lệ.")
        return plan

    def start(self, area, version, footprint):
        plan = self.check_start(area, version, footprint)
        commands = {}
        jobs = {}
        for task in plan.tasks.values():
            vehicle = task.proposed_vehicle_id
            altitude, speed, gain, end_action = self.settings_for(vehicle)
            try:
                payload = json.dumps(
                    tracking_route_segments(task.route["segments"], plan.area_id), allow_nan=False
                )
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"{task.route['label']} · Hình học nhóm không hợp lệ: {error}") from error
            commands[vehicle] = (payload, (speed, gain, altitude, end_action))
            jobs[vehicle] = TrackingJob(task.task_id, (altitude, speed, gain, end_action))
        if all(task.status is TaskStatus.PENDING for task in plan.tasks.values()):
            self.coordinator.assign_current_plan()
        self.run = self.coordinator.begin_run()
        self.plan = plan
        self.jobs = jobs
        self.changed.emit()
        for vehicle, (payload, settings) in commands.items():
            self.fleet.client_for(vehicle).request_group_tracking(self.run.run_id, "start", payload, settings)
        return "Đã gửi yêu cầu bám quỹ đạo cho từng UAV."

    def control(self, vehicle, action):
        job = self.jobs.get(vehicle)
        state = self.fleet.snapshot_for(vehicle) if job else {}
        allowed = {
            "RUNNING": {"pause", "rth"},
            "PAUSED": {"resume", "rth"},
            "UNKNOWN": {"rth", "close_unknown"},
        }
        if (not job or job.pending or action not in allowed.get(job.phase, set())
                or not self._observed(state) or state.get("source_type") != "PX4_SITL"):
            raise ValueError("Thao tác chưa khả dụng cho UAV này.")
        if action == "close_unknown":
            if state.get("armed") is not False or state.get("in_air") is not False:
                raise ValueError("Cần xác nhận UAV đã hạ cánh và Disarmed.")
        elif action in {"rth", "resume"} and state.get("in_air") is not True:
            raise ValueError("Cần xác nhận UAV đang bay.")
        job.pending = action
        self.changed.emit()
        self.fleet.client_for(vehicle).request_group_tracking(self.run.run_id, action)
        return "Đang chờ xác nhận của PX4."

    def _report(self, vehicle, job, kind, evidence="", progress=None):
        job.sequence += 1
        return self.coordinator.report(ExecutorEvent(
            self.run.run_id, job.task_id, vehicle, job.sequence, kind, progress, evidence,
        ))

    def update_vehicle(self, vehicle):
        job = self.jobs.get(vehicle)
        if (job and job.phase in {"STARTING", "RUNNING", "PAUSED"}
                and not self._observed(self.fleet.snapshot_for(vehicle))):
            # Coordinator receives this Fleet snapshot before the executor.
            job.phase = "UNKNOWN"
            job.message = "Mất xác nhận telemetry; giữ tiến độ đã ghi."
            self.changed.emit()
        elif job and job.phase in {"COMPLETED", "INTERRUPTED"} and not job.landed:
            if self._confirm_landing(vehicle, job):
                self.changed.emit()

    def _result(self, vehicle, token, action, ok, message):
        job = self.jobs.get(vehicle)
        if not self.run or token != self.run.run_id or not job or job.pending != action:
            return
        job.pending = ""
        if action == "close_unknown" and ok and job.phase == "UNKNOWN":
            self._report(vehicle, job, EventKind.INTERRUPTED, message)
            job.phase = "INTERRUPTED"
            job.message = message
        elif action == "start" and job.phase == "STARTING":
            if ok:
                message = "PX4 chưa cung cấp mẫu xác nhận Offboard."
            self._report(vehicle, job, EventKind.UNKNOWN, message)
            job.phase = "UNKNOWN"
        if not ok or job.phase == "UNKNOWN":
            job.message = message
        self.changed.emit()

    def _event(self, vehicle, token, sample):
        job = self.jobs.get(vehicle)
        if not self.run or token != self.run.run_id or not job:
            return
        state = sample["state"]
        message = sample["message"]
        if state == "ACTIVE" and job.phase in {"STARTING", "RUNNING", "PAUSED"}:
            if job.phase == "STARTING":
                self._report(vehicle, job, EventKind.STARTED, message)
            job.phase = "RUNNING"
            progress = sample.get("route_progress")
            if isinstance(progress, (int, float)) and math.isfinite(progress):
                progress = min(1.0, max(job.progress, progress))
                if progress > job.progress:
                    self._report(vehicle, job, EventKind.PROGRESS, progress=progress)
                    job.progress = progress
            job.sample = sample
        elif state == "PAUSED" and job.phase == "RUNNING":
            job.phase = "PAUSED"
        elif state == "COMPLETED" and job.phase == "RUNNING":
            self._report(vehicle, job, EventKind.COMPLETED, message, 1.0)
            job.phase = "COMPLETED"
            job.progress = 1.0
            job.sample = sample
        elif state in {"STOPPED", "RETURNING"} and job.phase in {"RUNNING", "PAUSED", "UNKNOWN"}:
            self._report(vehicle, job, EventKind.INTERRUPTED, message)
            job.phase = "INTERRUPTED"
        elif state in {"FAILED", "FAULT", "DISCONNECTED", "RETURN_ERROR"} and job.phase in {
                "STARTING", "RUNNING", "PAUSED"}:
            self._report(vehicle, job, EventKind.UNKNOWN, message or "PX4 chưa xác nhận trạng thái.")
            job.phase = "UNKNOWN"
        if state != "ACTIVE":
            job.message = message
        elif job.phase == "RUNNING":
            job.message = "PX4 xác nhận Offboard; đang bám tuyến."
        self.changed.emit()

    def view(self):
        selected = self.coordinator.snapshot()
        locked = self.locked()
        plan = self.plan if locked else selected["plan"]
        if not plan or plan.method != "polygonal_spiral":
            return {"rows": [], "locked": locked}
        rows = []
        for task in plan.tasks.values():
            vehicle = task.proposed_vehicle_id
            state = self.fleet.snapshot_for(vehicle)
            job = self.jobs.get(vehicle) if self.plan and self.plan.version == plan.version else None
            sample = job.sample if job else {}
            observed = self._observed(state)
            settings = job.settings if job else self.settings_for(vehicle)
            rows.append({
                "vehicle": vehicle, "label": task.route["label"], "group": task.group_index,
                "marker_color": state.get("marker_color", task.route.get("marker_color")),
                "phase": job.phase if job else task.status.value,
                "pending": job.pending if job else "",
                "message": job.message if job else tracking_start_issue(state),
                "progress": job.progress if job else 0.0,
                "segment": sample.get("route_segment_index"),
                "segment_type": sample.get("segment_type"),
                "total": len(task.route["segments"]),
                "cross_track_m": sample.get("cross_track_error_m"),
                "controls": observed and state.get("source_type") == "PX4_SITL",
                "in_air": state.get("in_air") is True,
                "can_close": bool(job and job.phase == "UNKNOWN" and not job.pending
                                  and observed and state.get("source_type") == "PX4_SITL"
                                  and state.get("armed") is False and state.get("in_air") is False),
                "settings": list(settings),
            })
        try:
            self.check_start(plan.area_id, plan.version, 0)
        except ValueError as error:
            issues = [] if locked else [str(error)]
            can_start = False
        else:
            issues = []
            can_start = True
        return {
            "rows": rows, "version": plan.version, "area": plan.area_id,
            "name": plan.area_name, "method": plan.method, "locked": locked,
            "can_start": can_start, "can_upload": False, "issues": issues,
        }
