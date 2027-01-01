"""Hold the remaining SITL aircraft, plan again, then start a new scoped run."""

from datetime import datetime, timezone
import time

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from drone.vehicle_state import tracking_px4_issue
from .mission_coordinator import airborne_replan_issue
from .recovery_plan import build_recovery_partition
from .route_partition import waypoint_ready_fleet_vehicles, waypoint_readiness_issues


class RecoveryCoordinator(QObject):
    changed = pyqtSignal()
    partition_ready = pyqtSignal(object)

    def __init__(self, ledger, fleet, waypoint, tracking, parent=None):
        super().__init__(parent)
        self.ledger = ledger
        self.fleet = fleet
        self.waypoint = waypoint
        self.tracking = tracking
        self.executor = None
        self.run_id = None
        self.seen_failures = set()
        self.mode_changed_at = {}
        self.excluded = set()
        self.waiting = set()
        self.hold_sent = set()
        self.hold_errors = {}
        self.partition = None
        self.stage = "IDLE"
        self.message = ""
        self.deadline = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.tick)

    def start(self):
        self._timer.start()

    def shutdown(self):
        self._timer.stop()

    def busy(self):
        return self.stage in {"HOLDING", "PREPARING", "UPLOADING", "STARTING", "CONTAINING"}

    def view(self):
        return {"stage": self.stage, "message": self.message,
                "excluded": sorted(self.excluded), "busy": self.busy()}

    def reset_for_generated_plan(self, partition):
        if self.busy() or (partition and partition.get("recovery")):
            return
        self.stage, self.message = "IDLE", ""
        self.executor, self.run_id, self.partition = None, None, None
        self.excluded.clear()
        self.seen_failures.clear()
        self.mode_changed_at.clear()
        self.changed.emit()

    def _status(self, stage, message):
        self.stage, self.message = stage, message
        self.ledger.record_recovery({
            "source_run_id": self.run_id,
            "stage": stage, "message": message,
            "excluded": sorted(self.excluded),
            "new_version": self.partition["route_version"] if self.partition else None,
            "previous_load_spread_m": self.partition.get("previous_load_spread_m") if self.partition else None,
            "load_spread_m": self.partition.get("load_spread_m") if self.partition else None,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        })
        self.changed.emit()

    def _failed(self, message):
        self._status("FAILED", message)

    def tick(self):
        try:
            if self.stage in {"HOLDING", "CONTAINING"}:
                self._hold_team()
                return
            if self.stage in {"PREPARING", "UPLOADING", "STARTING"}:
                self._advance_new_run()
                return
            if self.stage != "FAILED":
                self._detect_failure()
        except (ValueError, RuntimeError, KeyError) as error:
            self._failed(f"Tái phân công dừng · {error}")

    def _detect_failure(self):
        plan = self.ledger.snapshot()["plan"]
        if plan is None:
            return
        for executor in (self.waypoint, self.tracking):
            run = executor.run
            if not run or not executor.plan:
                continue
            if plan.version != executor.plan.version or plan.route_id != executor.plan.route_id:
                continue
            if run.run_id != self.run_id:
                self.executor, self.run_id = executor, run.run_id
                self.seen_failures.clear()
                self.mode_changed_at.clear()
                if not executor.plan.recovery:
                    self.excluded.clear()
                    self.partition = None
                    if self.stage != "IDLE":
                        self._status("IDLE", "")
            readable_faults = {
                vehicle: self._reported_unavailable(self.fleet.snapshot_for(vehicle))
                for vehicle, job in executor.jobs.items()
                if job.phase in {"RUNNING", "PAUSED"} and not job.pending
                and vehicle not in self.seen_failures
            }
            new_failures = {
                vehicle for vehicle, job in executor.jobs.items()
                if job.phase in {"UNKNOWN", "STOPPED", "INTERRUPTED"} and not job.pending
                and vehicle not in self.seen_failures
            }
            if executor is self.waypoint:
                new_failures = {
                    vehicle for vehicle in new_failures
                    if self._waypoint_fault_confirmed(vehicle, executor.jobs[vehicle])
                }
                for vehicle, job in executor.jobs.items():
                    if self._waypoint_left_mission(vehicle, job):
                        new_failures.add(vehicle)
                        self._mark_unknown(executor, vehicle, job,
                                           "PX4 rời Mission khi tuyến chưa hoàn tất.")
            for vehicle, reason in readable_faults.items():
                if reason and vehicle not in self.seen_failures:
                    new_failures.add(vehicle)
                    self._mark_unknown(executor, vehicle, executor.jobs[vehicle], reason)
            if not new_failures:
                continue
            self.seen_failures.update(new_failures)
            self.excluded.update(new_failures)
            self.waiting = {
                vehicle for vehicle, job in executor.jobs.items()
                if vehicle not in self.excluded and job.phase in {"STARTING", "RUNNING", "PAUSED"}
            }
            self.partition = None
            self.hold_sent.clear()
            self.hold_errors.clear()
            self.deadline = time.monotonic() + 165.0
            reasons = " · ".join(
                f"{vehicle}: {readable_faults.get(vehicle) or executor.jobs[vehicle].message}"
                for vehicle in sorted(new_failures)
            )
            self._status("HOLDING", f"Đang giữ đội để tái phân công · {reasons}")
            return

    def _waypoint_fault_confirmed(self, vehicle, job):
        # MAVSDK may deliver the completion event just after the RTL mode update.
        if not job.message.startswith("PX4 đã rời Mission"):
            return True
        return time.monotonic() - self.mode_changed_at.setdefault(vehicle, time.monotonic()) >= 2.0

    def _mark_unknown(self, executor, vehicle, job, reason):
        if job.phase != "UNKNOWN":
            self.ledger.mark_recovery_unknown(executor.run.run_id, job.task_id, vehicle, reason)
            job.phase = "UNKNOWN"
        job.message = reason

    @staticmethod
    def _reported_unavailable(state):
        if state.get("armed") is False or state.get("in_air") is False:
            return "Telemetry xác nhận UAV đã dừng bay."
        issue = tracking_px4_issue(state, state.get("px4_preflight_ok"))
        if issue == "PX4 đang ở Failsafe/Termination.":
            return issue
        return ""

    def _waypoint_left_mission(self, vehicle, job):
        if (job.phase != "RUNNING" or job.pending
                or self.fleet.snapshot_for(vehicle).get("flight_mode") == "MISSION"):
            if job.phase != "UNKNOWN":
                self.mode_changed_at.pop(vehicle, None)
            return False
        return time.monotonic() - self.mode_changed_at.setdefault(vehicle, time.monotonic()) >= 2.0

    def _request_hold(self, vehicle, job):
        job.pending = "recovery_hold"
        self.hold_sent.add(vehicle)
        client = self.fleet.client_for(vehicle)
        if self.ledger.flight_archive:
            self.ledger.flight_archive.command_sent(self.executor.plan.version, vehicle, job.pending)
        if self.executor is self.waypoint:
            client.request_group_mission(self.executor.run.run_id, job.pending)
        else:
            client.request_group_tracking(self.executor.run.run_id, job.pending)

    def _hold_team(self):
        for vehicle in sorted(self.waiting):
            job = self.executor.jobs[vehicle]
            if job.phase in {"HELD_FOR_REPLAN", "COMPLETED"}:
                continue
            if job.pending:
                continue
            if job.phase in {"RUNNING", "PAUSED"} and vehicle not in self.hold_sent:
                self._request_hold(vehicle, job)
            else:
                self.hold_errors[vehicle] = job.message
        pending = any(self.executor.jobs[v].pending for v in self.waiting)
        if pending and time.monotonic() < self.deadline:
            return
        if pending or self.hold_errors:
            detail = " · ".join(f"{v}: {m}" for v, m in self.hold_errors.items())
            self._failed(f"Chưa xác nhận giữ vị trí cho cả đội. {detail}".strip())
            return
        if self.stage == "CONTAINING":
            self._failed("Một UAV chưa xác nhận tuyến mới. Các UAV khởi động được đã xác nhận Hold.")
            return
        states = [self.fleet.snapshot_for(v) for v in sorted(self.waiting)
                  if self.executor.jobs[v].phase == "HELD_FOR_REPLAN"]
        for state in states:
            issues = [*waypoint_readiness_issues(state), airborne_replan_issue(state)]
            if any(issues):
                raise ValueError(f"{state['vehicle_id']} · " + " · ".join(i for i in issues if i))
        source = self.ledger.snapshot(self.run_id)["plan"]
        surveyed = (self.ledger.surveyed_waypoints(source.route_id, source.original_route_version)
                    if source.method == "waypoints" else ())
        wall_start, cpu_start = time.monotonic(), time.process_time()
        partition = None
        planned = False
        try:
            partition = build_recovery_partition(source, waypoint_ready_fleet_vehicles(states),
                                                 self.excluded, self.message, surveyed_waypoints=surveyed)
            planned = True
        finally:
            if self.ledger.flight_archive:
                self.ledger.flight_archive.replanned(
                    self.run_id, partition, time.monotonic() - wall_start, time.process_time() - cpu_start,
                    planned=planned,
                )
        if partition is None:
            self._status("DONE", "Tuyến tìm kiếm đã hoàn tất.")
            return
        self.partition = partition
        self.ledger.stage_partition(partition)
        self.partition_ready.emit(partition)
        self._launch_recovery()

    def _arguments(self):
        return (self.partition["area_id"], self.partition["route_version"],
                self.partition["frame"].get("camera_footprint_side_m", 0.0))

    def _launch_recovery(self):
        if self.executor is self.waypoint:
            self._status("UPLOADING", "Đang Upload nhiệm vụ mới. Đội tiếp tục giữ vị trí.")
            self.waypoint.upload(*self._arguments(), recovery=True)
        else:
            self._status("PREPARING", "Đang kiểm tra geometry và Offboard cho tuyến mới.")
            self.tracking.prepare_recovery(*self._arguments())
        self.deadline = time.monotonic() + 45.0

    def _advance_new_run(self):
        jobs = self.executor.jobs
        if any(job.pending for job in jobs.values()):
            if time.monotonic() >= self.deadline:
                if self.stage == "STARTING":
                    self._contain_new_run()
                else:
                    self._failed("Hết thời gian chờ xác nhận PX4. Kiểm tra từng UAV.")
            return
        if self.stage == "UPLOADING":
            if not all(job.phase == "UPLOADED" for job in jobs.values()):
                detail = " · ".join(f"{v}: {j.message}" for v, j in jobs.items() if j.phase != "UPLOADED")
                self._failed(f"Upload tuyến mới thất bại · {detail}")
                return
            self.waypoint.start(*self._arguments(), recovery=True)
        elif self.stage == "PREPARING":
            if not all(job.phase == "PREPARED" for job in jobs.values()):
                detail = " · ".join(f"{v}: {j.message}" for v, j in jobs.items() if j.phase != "PREPARED")
                self._failed(f"Tuyến mới chưa qua kiểm tra · {detail}")
                return
            self.tracking.start(*self._arguments(), recovery=True)
        else:
            if all(job.phase in {"RUNNING", "COMPLETED"} for job in jobs.values()):
                unassigned = self.partition.get("unassigned_labels", [])
                hold_note = (" Tiếp tục Hold vì số nhóm hợp lệ ít hơn số UAV: " + ", ".join(unassigned) + "."
                             if unassigned else "")
                self._status("DONE", "Đội đã bắt đầu tuyến tái phân công. Chênh lệch tải "
                             f"trước {self.partition['previous_load_spread_m']:.1f} m, "
                             f"sau {self.partition['load_spread_m']:.1f} m." + hold_note)
                return
            self._contain_new_run()
            return
        self.deadline = time.monotonic() + 45.0
        self._status("STARTING", "Đang bắt đầu tuyến mới cho các UAV được phân công.")

    def _contain_new_run(self):
        self.run_id = self.executor.run.run_id
        self.waiting = {v for v, j in self.executor.jobs.items()
                        if j.pending or j.phase in {"RUNNING", "PAUSED"}}
        self.hold_sent.clear()
        self.hold_errors.clear()
        self.deadline = time.monotonic() + 45.0
        self._status("CONTAINING", "Một UAV chưa xác nhận tuyến mới. Đang giữ các UAV còn lại.")
