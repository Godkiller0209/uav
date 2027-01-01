"""In-memory mission ledger for M4. Executors report explicit, scoped events."""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import math
from threading import RLock
from uuid import uuid4

from drone.flight_modes import TRACKING_GROUND_MODES, TRACKING_HOLD_MODES
from drone.vehicle_state import tracking_px4_issue
from .route_partition import waypoint_readiness_issues


def waypoint_ground_issue(state):
    if state.get("armed") is not False or state.get("in_air") is not False:
        return "UAV phải ở mặt đất và Disarmed."
    # PX4 can keep the Mission/RTL mode selected after landing and disarming.
    mode = state.get("flight_mode")
    if mode in {"OFFBOARD", "TERMINATION"}:
        return f"PX4 đang ở chế độ {mode}, chưa thể nạp hoặc bắt đầu Mission mới."
    return ""


def tracking_start_issue(state):
    if state.get("source_type") != "PX4_SITL":
        return "Xác nhận PX4 SITL trên trang Đội UAV."
    mode = state.get("flight_mode")
    armed, in_air = state.get("armed"), state.get("in_air")
    if armed is False and in_air is False:
        issue = waypoint_ground_issue(state)
        if issue:
            return issue
        if mode not in TRACKING_GROUND_MODES:
            return f"PX4 chưa ở chế độ phù hợp để chuẩn bị cất cánh ({mode or 'chưa rõ'})."
    elif armed is True and in_air is True:
        if mode not in TRACKING_HOLD_MODES:
            return f"Chờ UAV giữ vị trí trước khi mở Offboard (mode: {mode or 'chưa rõ'})."
    else:
        return "Cần UAV Disarmed ở mặt đất hoặc đang bay và giữ vị trí."
    return tracking_px4_issue(state, state.get("px4_preflight_ok"))


def airborne_replan_issue(state):
    if state.get("source_type") != "PX4_SITL":
        return "Cần xác nhận PX4 SITL."
    if (state.get("flight_mode") != "HOLD" or state.get("in_air") is not True
            or state.get("armed") is not True):
        return "Chờ PX4 xác nhận Hold khi đang bay."
    return tracking_px4_issue(state, state.get("px4_preflight_ok"))


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    INTERRUPTED = "INTERRUPTED"
    UNKNOWN = "UNKNOWN"


class EventKind(str, Enum):
    STARTED = "STARTED"
    PROGRESS = "PROGRESS"
    COMPLETED = "COMPLETED"
    INTERRUPTED = "INTERRUPTED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ExecutorEvent:
    run_id: str
    task_id: str
    vehicle_id: str
    sequence: int
    kind: EventKind
    progress: float | None = None
    evidence: str = ""
    restart_index: int | None = None
    reached_waypoint_count: int | None = None
    confirmed_segment_fraction: float | None = None


@dataclass
class SearchTask:
    task_id: str
    group_index: int
    proposed_vehicle_id: str
    route: dict
    assigned_vehicle_id: str | None = None
    status: TaskStatus = TaskStatus.PENDING
    run_id: str | None = None
    progress: float | None = None
    evidence: str = ""
    last_sequence: int = 0
    restart_index: int = 0
    reached_waypoint_count: int = 0
    confirmed_segment_fraction: float = 0.0

    def waypoint_number(self, index):
        return self.route["points"][index].get(
            "original_waypoint_index", self.route.get("waypoint_start_index", 1) + index,
        )

    def surveyed_waypoint_numbers(self):
        count = (len(self.route["points"]) if self.status is TaskStatus.COMPLETED
                 else self.reached_waypoint_count)
        return {self.waypoint_number(index) for index in range(count)}


@dataclass
class MissionPlan:
    mission_id: str
    route_id: str
    version: str
    area_id: str
    area_name: str
    method: str
    frame: dict
    tasks: dict[str, SearchTask]
    assignment_error: str = ""
    recovery: bool = False
    original_route_version: str = ""


@dataclass(frozen=True)
class MissionRun:
    run_id: str
    mission_id: str
    plan_version: str
    assignments: dict[str, str]  # task_id -> vehicle_id


@dataclass
class TaskLedger:
    plans: dict[tuple[str, str], MissionPlan] = field(default_factory=dict)
    runs: dict[str, MissionRun] = field(default_factory=dict)
    current_plan_key: tuple[str, str] | None = None
    recovery_events: list[dict] = field(default_factory=list)


class MissionCoordinator:
    """Own ledger writes and provide an adapter-facing execution boundary."""

    def __init__(self, flight_archive=None):
        self._lock = RLock()
        self._ledger = TaskLedger()
        self._fleet = {}
        self.flight_archive = flight_archive

    def stage_partition(self, partition):
        """Import an M3 plan atomically. Older plans and runs remain addressable."""
        with self._lock:
            if partition is None:
                self._ledger.current_plan_key = None
                return
            plan = self._make_plan(partition)
            key = (plan.route_id, plan.version)
            if key in self._ledger.plans:
                # Reopening a preview must not reset assignments or progress.
                if self._ledger.current_plan_key != key:
                    raise ValueError("Phiên bản kế hoạch đã cũ. Hãy Generate lại.")
                return
            self._ledger.plans[key] = plan
            self._ledger.current_plan_key = key

    @staticmethod
    def _make_plan(partition):
        route_id, version = partition["route_id"], partition["route_version"]
        method = partition["algorithm"]
        if (not isinstance(route_id, str) or not route_id.strip()
                or not isinstance(version, str) or not version.strip()
                or method not in ("waypoints", "polygonal_spiral")):
            raise ValueError("Tuyến M3 thiếu định danh hoặc phương thức hợp lệ.")
        groups = partition["partitions"]
        if not isinstance(groups, list):
            raise ValueError("Danh sách nhóm M3 không hợp lệ.")
        error = partition.get("assignment_error") or ""
        recovery = bool(partition.get("recovery"))
        if error and groups:
            raise ValueError("Kế hoạch có lỗi và chứa phân công một phần.")
        tasks = {}
        proposed = set()
        for group in groups:
            vehicle_id = group["vehicle_id"]
            index = group["group_index"]
            if (type(index) is not int or index < 1
                    or not isinstance(vehicle_id, str) or not vehicle_id):
                raise ValueError("Nhóm M3 thiếu chỉ số hoặc UAV hợp lệ.")
            task_id = f"{route_id}/{version}/group-{index}"
            if vehicle_id in proposed or task_id in tasks:
                raise ValueError("Kế hoạch có nhóm hoặc UAV được giao trùng.")
            geometry = group["points"] if method == "waypoints" else group["segments"]
            length = group["path_length_m"]
            single_recovery_waypoint = (
                recovery and method == "waypoints" and isinstance(geometry, list) and len(geometry) == 1
            )
            if (not isinstance(geometry, list)
                    or len(geometry) < (2 if method == "waypoints" and not recovery else 1)
                    or isinstance(length, bool) or not isinstance(length, (int, float))
                    or not math.isfinite(length) or length < 0
                    or (length == 0 and not single_recovery_waypoint)):
                raise ValueError(f"Hình học nhóm {index} không hợp lệ.")
            proposed.add(vehicle_id)
            tasks[task_id] = SearchTask(task_id, index, vehicle_id, deepcopy(group))

        return MissionPlan(
            mission_id=route_id, route_id=route_id, version=version,
            area_id=partition["area_id"], area_name=partition["area_name"],
            method=method, frame=deepcopy(partition["frame"]), tasks=tasks,
            assignment_error=error,
            recovery=recovery,
            original_route_version=partition.get("original_route_version", version),
        )

    def update_vehicle(self, snapshot):
        """A loss of observation can invalidate an active task, never finish it."""
        vehicle_id = snapshot["vehicle_id"]
        with self._lock:
            previous = self._fleet.get(vehicle_id)
            self._fleet[vehicle_id] = dict(snapshot)
            readiness_changed = (
                previous is None
                or waypoint_readiness_issues(previous) != waypoint_readiness_issues(snapshot)
            )
            observed = (
                snapshot.get("connected") is True
                and snapshot.get("connection_status") == "CONNECTED"
                and snapshot.get("telemetry_stale") is False
                and snapshot.get("identity_status") == "OK"
            )
            if observed or (previous is not None and all(
                previous.get(key) == snapshot.get(key) for key in (
                    "connected", "connection_status", "telemetry_stale", "identity_status",
                )
            )):
                return readiness_changed
            task_changed = False
            for plan in self._ledger.plans.values():
                for task in plan.tasks.values():
                    if (task.assigned_vehicle_id == vehicle_id
                            and task.run_id
                            and task.status in {TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS}):
                        task.status = TaskStatus.UNKNOWN
                        task.evidence = "Mất xác nhận kết nối, telemetry hoặc System ID."
                        if self.flight_archive:
                            self.flight_archive.task_changed(plan, task, "UNKNOWN")
                        task_changed = True
            return readiness_changed or task_changed

    def _current_plan(self):
        return self._ledger.plans.get(self._ledger.current_plan_key)

    def _readiness_issues(self, plan):
        if plan is None:
            return ["Tạo tuyến Waypoints hoặc Xoắn ốc đa giác ở trang Bản đồ."]
        if not plan.tasks:
            return [plan.assignment_error or "Kế hoạch chưa có nhóm được giao."]
        occupied = {
            task.assigned_vehicle_id
            for candidate in self._ledger.plans.values()
            for task in candidate.tasks.values()
            if task.run_id and task.status in {
                TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS, TaskStatus.UNKNOWN,
            }
        }
        issues = []
        for task in plan.tasks.values():
            vehicle_id = task.proposed_vehicle_id
            state = self._fleet.get(vehicle_id, {})
            label = state.get("label", vehicle_id)
            if vehicle_id in occupied:
                issues.append(f"{label} còn lượt chạy chưa kết thúc hoặc chưa xác định.")
            problems = waypoint_readiness_issues(state)
            if problems:
                issues.append(f"{label} · {' '.join(problems)}")
        return issues

    def assign_current_plan(self):
        """Accept all proposed groups together after rechecking live readiness."""
        with self._lock:
            plan = self._current_plan()
            issues = self._readiness_issues(plan)
            if issues:
                raise ValueError("\n".join(issues))
            if any(task.status is not TaskStatus.PENDING for task in plan.tasks.values()):
                raise ValueError("Kế hoạch này đã ghi phân công.")
            for task in plan.tasks.values():
                task.assigned_vehicle_id = task.proposed_vehicle_id
                task.status = TaskStatus.ASSIGNED

    def begin_run(self, settings=None):
        """Reserve the current plan for an executor. STARTED is confirmed separately."""
        with self._lock:
            plan = self._current_plan()
            issues = self._readiness_issues(plan)
            if issues:
                raise ValueError("\n".join(issues))
            if any(task.status is not TaskStatus.ASSIGNED or task.run_id
                   for task in plan.tasks.values()):
                raise ValueError("Cần một kế hoạch đã phân công và chưa chạy.")
            for task in plan.tasks.values():
                state = self._fleet[task.assigned_vehicle_id]
                if plan.recovery:
                    issue = airborne_replan_issue(state)
                elif plan.method == "waypoints":
                    issue = waypoint_ground_issue(state)
                else:
                    issue = tracking_start_issue(state)
                if issue:
                    raise ValueError(f"{task.route['label']} · {issue}")
            run = MissionRun(
                uuid4().hex, plan.mission_id, plan.version,
                {task.task_id: task.assigned_vehicle_id for task in plan.tasks.values()},
            )
            self._ledger.runs[run.run_id] = run
            for task in plan.tasks.values():
                task.run_id = run.run_id
            if self.flight_archive:
                self.flight_archive.begin(plan, run, settings or {})
            return deepcopy(run)

    def report(self, event: ExecutorEvent):
        """Apply a new event from the assigned executor. Ignore duplicate or old events."""
        with self._lock:
            run = self._ledger.runs.get(event.run_id)
            if not run or run.assignments.get(event.task_id) != event.vehicle_id:
                raise ValueError("Sự kiện không khớp lượt chạy, nhóm hoặc UAV.")
            plan = self._ledger.plans[(run.mission_id, run.plan_version)]
            task = plan.tasks[event.task_id]
            if type(event.sequence) is not int or event.sequence <= 0:
                raise ValueError("Số thứ tự sự kiện phải là số nguyên dương.")
            if event.sequence <= task.last_sequence:
                return False
            try:
                kind = EventKind(event.kind)
            except ValueError as error:
                raise ValueError("Loại sự kiện executor không hợp lệ.") from error
            status = task.status
            if kind is EventKind.STARTED and status is TaskStatus.ASSIGNED:
                new_status = TaskStatus.IN_PROGRESS
            elif kind is EventKind.PROGRESS and status is TaskStatus.IN_PROGRESS:
                new_status = status
            elif kind is EventKind.UNKNOWN and status in {TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS}:
                new_status = TaskStatus.UNKNOWN
            elif kind is EventKind.INTERRUPTED and status in {
                TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS, TaskStatus.UNKNOWN,
            }:
                new_status = TaskStatus.INTERRUPTED
            elif kind is EventKind.COMPLETED and status in {
                TaskStatus.IN_PROGRESS, TaskStatus.UNKNOWN,
            }:
                new_status = TaskStatus.COMPLETED
            else:
                raise ValueError(f"Không thể áp dụng {kind.value} khi nhóm ở {status.value}.")
            if kind in {EventKind.COMPLETED, EventKind.INTERRUPTED, EventKind.UNKNOWN} and (
                not isinstance(event.evidence, str) or not event.evidence.strip()
            ):
                raise ValueError("Sự kiện kết thúc hoặc mất xác nhận cần bằng chứng hoặc lý do.")
            progress = event.progress
            if progress is not None and (
                isinstance(progress, bool) or not isinstance(progress, (int, float))
                or not math.isfinite(progress) or not 0 <= progress <= 1
                or (task.progress is not None and progress < task.progress)
            ):
                raise ValueError("Tiến độ phải nằm trong [0, 1] và không được giảm.")
            if kind is EventKind.PROGRESS and progress is None:
                raise ValueError("Sự kiện tiến độ thiếu giá trị.")
            reached = event.reached_waypoint_count
            if reached is not None and (
                plan.method != "waypoints" or kind is not EventKind.PROGRESS
                or type(reached) is not int
                or not task.reached_waypoint_count <= reached < len(task.route["points"])
            ):
                raise ValueError("Số waypoint đã đến ngoài phạm vi nhóm.")
            fraction = event.confirmed_segment_fraction
            if fraction is not None and (
                plan.method != "polygonal_spiral" or event.restart_index is None
                or isinstance(fraction, bool) or not isinstance(fraction, (int, float))
                or not math.isfinite(fraction) or not 0 <= fraction <= 1
                or (event.restart_index == task.restart_index
                    and fraction < task.confirmed_segment_fraction)
            ):
                raise ValueError("Mốc tiến độ bên trong đoạn không hợp lệ.")
            if event.restart_index is not None:
                length = len(task.route["points"] if "segments" not in task.route
                             else task.route["segments"])
                limit = max(0, length - (1 if "segments" in task.route else 2))
                if (kind is not EventKind.PROGRESS or type(event.restart_index) is not int
                        or not task.restart_index <= event.restart_index <= limit):
                    raise ValueError("Mốc bay lại ngoài phạm vi nhóm.")
                if fraction is not None or event.restart_index != task.restart_index:
                    task.confirmed_segment_fraction = fraction or 0.0
                task.restart_index = event.restart_index
            if kind is EventKind.COMPLETED:
                task.progress = 1.0
                if plan.method == "waypoints":
                    task.reached_waypoint_count = len(task.route["points"])
            elif progress is not None:
                task.progress = progress
            if reached is not None:
                task.reached_waypoint_count = reached
            task.status = new_status
            if event.evidence:
                task.evidence = event.evidence
            task.last_sequence = event.sequence
            if self.flight_archive:
                self.flight_archive.task_changed(plan, task, kind.value)
            return True

    def record_recovery(self, event):
        with self._lock:
            self._ledger.recovery_events.append(deepcopy(event))
            if self.flight_archive:
                self.flight_archive.recovery_event(event)

    def recovery_history(self):
        with self._lock:
            return deepcopy(self._ledger.recovery_events)

    def surveyed_waypoints(self, route_id, original_route_version):
        """Collect confirmed arrivals across plans for one generated route."""
        with self._lock:
            surveyed = set()
            for plan in self._ledger.plans.values():
                if (plan.method != "waypoints" or plan.route_id != route_id
                        or plan.original_route_version != original_route_version):
                    continue
                for task in plan.tasks.values():
                    surveyed.update(task.surveyed_waypoint_numbers())
            return sorted(surveyed)

    def mark_recovery_unknown(self, run_id, task_id, vehicle, reason):
        with self._lock:
            run = self._ledger.runs.get(run_id)
            if not run or run.assignments.get(task_id) != vehicle:
                raise ValueError("Sự cố không khớp lượt chạy, nhóm hoặc UAV.")
            task = self._ledger.plans[(run.mission_id, run.plan_version)].tasks[task_id]
            if task.status in {TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS}:
                task.status = TaskStatus.UNKNOWN
                task.evidence = reason
                if self.flight_archive:
                    plan = self._ledger.plans[(run.mission_id, run.plan_version)]
                    self.flight_archive.task_changed(plan, task, "UNKNOWN")

    def snapshot(self, run_id=None):
        """Return a detached view of the current plan or a historical run."""
        with self._lock:
            if run_id is None:
                plan = self._current_plan()
            else:
                run = self._ledger.runs[run_id]
                plan = self._ledger.plans[(run.mission_id, run.plan_version)]
            counts = Counter(task.status.value for task in plan.tasks.values()) if plan else {}
            issues = self._readiness_issues(plan)
            return {
                "plan": deepcopy(plan),
                "counts": dict(counts),
                "issues": issues,
                "can_assign": bool(run_id is None and plan and plan.tasks and not issues
                                   and set(counts) == {TaskStatus.PENDING.value}),
            }
