"""Record scoped fleet missions without touching the flight-control path."""

from collections import defaultdict
import math
import time

from .flight_database import utc_now_iso


TELEMETRY_FIELDS = (
    "system_id", "source_type", "connection_status", "identity_status", "connected",
    "telemetry_stale", "telemetry_age_s", "timestamp_utc", "gps_timestamp_utc",
    "lat", "lon", "relative_altitude_m", "absolute_altitude_m", "heading_deg",
    "position_north_m", "position_east_m", "position_down_m", "velocity_north_m_s",
    "velocity_east_m_s", "velocity_down_m_s", "battery_percent", "battery_voltage_v",
    "battery_current_a", "battery_timestamp_utc", "offboard_setpoint_updates", "armed", "in_air", "flight_mode",
    "px4_status_severity", "px4_status_text", "health_global_ok", "health_local_ok",
    "health_home_ok", "px4_preflight_ok", "px4_preflight_warning_pending",
)
TERMINAL_TASKS = {"COMPLETED", "INTERRUPTED", "UNKNOWN"}


def link_quality(state):
    if state.get("connected") is not True or state.get("connection_status") != "CONNECTED":
        return "DISCONNECTED"
    if state.get("identity_status") != "OK":
        return "IDENTITY_UNCONFIRMED"
    if state.get("telemetry_stale") is not False:
        return "STALE"
    return "FRESH"


class FleetArchive:
    def __init__(self, writer, *, clock=time.monotonic):
        self.writer = writer
        self.clock = clock
        self.run_id = None
        self.route_key = None
        self.started = 0.0
        self.contexts = {}
        self.plan_contexts = {}
        self.waypoint_numbers = {}
        self.end_actions = {}
        self.progress = {}
        self.tracking_phases = {}
        self.latest = {}
        self.last_samples = {}
        self.last_navigation = {}
        self.last_gps = {}
        self.last_battery = {}
        self.last_setpoints = {}
        self.last_task_status = {}
        self.commands = defaultdict(list)
        self.statuses = {}
        self.execution_states = {}
        self.recovery_stage = None
        self.recovery_no_remaining = False
        self.execution_ids = set()
        self.last_activity = 0.0

    def _record(self, kind, data, vehicle=None, context=None, when=None, stamp=None):
        if self.run_id is None:
            return
        task, version, execution = context or self.contexts.get(vehicle, (None, None, None))
        elapsed = max(0.0, (self.clock() if when is None else when) - self.started)
        self.writer.record_fleet((self.run_id, elapsed, stamp or utc_now_iso(), kind, vehicle,
                                  task, version, execution, data))

    def begin(self, plan, execution, settings):
        key = (plan.route_id, plan.original_route_version)
        if not plan.recovery or self.run_id is None or self.route_key != key:
            if self.run_id is not None:
                self.finish("INTERRUPTED", "Ứng dụng đã bắt đầu lượt bay đội khác.")
            self.run_id = execution.run_id
            self.route_key = key
            prepare = self.commands.get(plan.version, [])
            self.started = prepare[0][0] if prepare else self.clock()
            self.contexts.clear()
            self.plan_contexts.clear()
            self.waypoint_numbers.clear()
            self.end_actions.clear()
            self.progress.clear()
            self.tracking_phases.clear()
            self.last_samples.clear()
            self.last_navigation.clear()
            self.last_gps.clear()
            self.last_battery.clear()
            self.last_setpoints.clear()
            self.last_task_status.clear()
            self.method = plan.method
            self.statuses.clear()
            self.execution_states.clear()
            self.recovery_stage = None
            self.recovery_no_remaining = False
            self.execution_ids.clear()
            self._record("run", {
                "experiment_id": execution.run_id,
                "mission_id": plan.mission_id, "original_route_version": plan.original_route_version,
                "method": plan.method, "scenario_id": "nominal", "fleet_size": len(plan.tasks),
                "area_id": plan.area_id, "area_name": plan.area_name, "frame": plan.frame,
                "environment": "PX4_SITL",
            }, context=(None, plan.version, execution.run_id), when=self.started,
                stamp=prepare[0][1] if prepare else None)
        self.last_activity = self.clock()
        self.execution_ids.add(execution.run_id)
        self._record_plan(plan.version, plan.tasks.values(), execution.run_id, settings,
                          recovery=plan.recovery)
        self.statuses = {task.assigned_vehicle_id: task.status.value for task in plan.tasks.values()}
        for task in plan.tasks.values():
            vehicle = task.assigned_vehicle_id
            self.contexts[vehicle] = (task.task_id, plan.version, execution.run_id)
            self.end_actions[vehicle] = settings.get(vehicle, {}).get("end_action")
            if plan.method == "waypoints":
                self.waypoint_numbers[vehicle] = tuple(
                    task.waypoint_number(index) for index in range(len(task.route["points"]))
                )
            self.progress.pop(vehicle, None)
            self.tracking_phases.pop(vehicle, None)
            self.execution_states[vehicle] = "STARTING"
            self._record("counter_baseline", {
                "offboard_setpoint_updates": self.latest.get(vehicle, {}).get("offboard_setpoint_updates"),
            }, vehicle)

    def _record_plan(self, version, tasks, execution_id, settings, *, recovery):
        for task in tasks:
            vehicle = task.proposed_vehicle_id
            context = (task.task_id, version, execution_id)
            self.plan_contexts[version, vehicle] = context
            state = self.latest.get(vehicle, {})
            self._record("assignment", {
                "route": task.route, "settings": settings.get(vehicle, {}), "recovery": recovery,
                "system_id": state.get("system_id"),
            }, vehicle, context)
        for when, stamp, vehicle, kind, data in self.commands.pop(version, ()):
            self._record(kind, data, vehicle, self.plan_contexts.get((version, vehicle)), when, stamp)
        self.commands.clear()

    def replanned(self, execution_id, partition, wall_s, cpu_s, *, planned):
        previous_version = next((context[1] for context in self.contexts.values()
                                 if context[2] == execution_id), None)
        self._record("planner", {"wall_s": wall_s, "cpu_s": cpu_s, "produced_plan": bool(partition),
                                 "ok": planned},
                     context=(None, previous_version, execution_id))
        self.recovery_no_remaining = planned and partition is None
        if not partition or self.run_id is None:
            return
        version = partition["route_version"]
        self._record("plan_prepared", {
            "previous_version": partition["previous_version"],
            "excluded": partition["excluded"],
            "groups": partition["partitions"],
        }, context=(None, version, None))
        for group in partition["partitions"]:
            self.plan_contexts[version, group["vehicle_id"]] = (
                f"{partition['route_id']}/{version}/group-{group['group_index']}", version, None,
            )

    def command_sent(self, version, vehicle, action, payload_bytes=None):
        now = self.clock()
        data = {"action": action, "application_payload_bytes": payload_bytes}
        if self.run_id and (version, vehicle) in self.plan_contexts:
            self._record("command", data, vehicle, self.plan_contexts[version, vehicle], now)
        else:
            if version not in self.commands:
                self.commands.clear()
            self.commands[version].append((now, utc_now_iso(), vehicle, "command", data))

    def command_result(self, execution, vehicle, action, ok, message):
        context = self.contexts.get(vehicle)
        if not context or context[2] != execution:
            context = self.plan_contexts.get((execution, vehicle))
        data = {"action": action, "ok": ok, "message": message}
        if context and self.run_id:
            self.last_activity = self.clock()
            self._record("command_result", data, vehicle, context)
            if ok and action in {"start", "start_recovery", "resume"}:
                self.execution_states[vehicle] = "RUNNING"
            elif action in {"pause", "recovery_hold", "rth", "close_unknown"} and ok:
                self.execution_states[vehicle] = action.upper()
        elif execution in self.commands:
            self.commands[execution].append((self.clock(), utc_now_iso(), vehicle, "command_result", data))

    def recovery_event(self, event):
        data = {key: value for key, value in event.items() if key != "timestamp_utc"}
        if self.run_id and event["source_run_id"] in self.execution_ids:
            self.last_activity = self.clock()
            self.recovery_stage = event["stage"]
            self._record("recovery", data, context=(None, event.get("new_version"), event["source_run_id"]),
                         stamp=event["timestamp_utc"])

    def task_changed(self, plan, task, kind):
        vehicle = task.assigned_vehicle_id
        context = (task.task_id, plan.version, task.run_id)
        if not self.run_id or self.contexts.get(vehicle) != context:
            return
        self.progress[vehicle] = task.reached_waypoint_count
        self.statuses[vehicle] = task.status.value
        if kind == "STARTED":
            self.execution_states[vehicle] = "RUNNING"
        elif kind in TERMINAL_TASKS:
            self.execution_states[vehicle] = kind
        if kind != "PROGRESS":
            self.last_activity = self.clock()
        checkpoint = (task.status.value, task.reached_waypoint_count,
                      task.restart_index, task.confirmed_segment_fraction)
        if kind == "PROGRESS" and self.last_task_status.get(vehicle) == checkpoint:
            return
        self.last_task_status[vehicle] = checkpoint
        self._record("task", {
            "event": kind, "status": task.status.value, "progress": task.progress,
            "evidence": task.evidence, "reached_waypoint_count": task.reached_waypoint_count,
            "restart_index": task.restart_index, "confirmed_segment_fraction": task.confirmed_segment_fraction,
        }, vehicle, context)

    def tracking_sample(self, execution, vehicle, sample):
        context = self.contexts.get(vehicle)
        if not self.run_id or not context or context[2] != execution:
            return
        phase = {"approach": "APPROACH", "recovery_transit": "TRANSIT"}.get(sample.get("segment_type"), "SEARCH")
        self.tracking_phases[vehicle] = phase
        error = sample.get("cross_track_error_m")
        if phase == "SEARCH":
            self._record("tracking", {
                        "cross_track_error_m": error if isinstance(error, (float, int)) and math.isfinite(error) else None,
                        "segment_index": sample.get("route_segment_index"),
                        "desired_vn_m_s": sample.get("desired_velocity_north_m_s"),
                        "desired_ve_m_s": sample.get("desired_velocity_east_m_s")}, vehicle, context)

    def update_vehicle(self, vehicle, state):
        previous = self.latest.get(vehicle, {})
        self.latest[vehicle] = state
        if not self.run_id or vehicle not in self.contexts:
            return
        quality = link_quality(state)
        changes = {key: state.get(key) for key in (
            "flight_mode", "armed", "in_air", "px4_status_severity", "px4_status_text"
        ) if previous.get(key) != state.get(key)}
        if link_quality(previous) != quality:
            changes["quality"] = quality
        if changes:
            self._record("vehicle_state", changes, vehicle)
        stamp = state.get("timestamp_utc")
        gps_stamp = state.get("gps_timestamp_utc")
        battery_stamp = state.get("battery_timestamp_utc")
        setpoints = state.get("offboard_setpoint_updates")
        new_navigation = bool(stamp and stamp != self.last_navigation.get(vehicle))
        new_gps = bool(gps_stamp and gps_stamp != self.last_gps.get(vehicle))
        new_battery = bool(battery_stamp and battery_stamp != self.last_battery.get(vehicle))
        if quality == "FRESH" and not (
                new_navigation or new_gps or new_battery or changes
                or setpoints != self.last_setpoints.get(vehicle)):
            return
        if quality != "FRESH" and self.last_samples.get(vehicle) == quality and not changes:
            return
        self.last_samples[vehicle] = quality
        self.last_navigation[vehicle] = stamp
        self.last_gps[vehicle] = gps_stamp
        self.last_battery[vehicle] = battery_stamp
        self.last_setpoints[vehicle] = setpoints
        data = {key: state.get(key) for key in TELEMETRY_FIELDS}
        data.update(quality=quality, new_gps=new_gps, new_navigation=new_navigation,
                    reached_waypoint_count=self.progress.get(vehicle), phase=self._phase(vehicle, state))
        self._record("telemetry", data, vehicle)

    def _phase(self, vehicle, state):
        mode = state.get("flight_mode")
        if mode in {"RETURN_TO_LAUNCH", "RTL", "AUTO_RTL", "LAND"}:
            return "RETURN" if mode != "LAND" else "LANDING"
        if state.get("in_air") is not True:
            return "GROUND" if state.get("in_air") is False else None
        if mode == "MISSION" and self.method == "waypoints":
            if self.execution_states.get(vehicle) != "RUNNING":
                return None
            current = self.progress.get(vehicle, 0)
            points = self.waypoint_numbers[vehicle]
            if not current:
                return "APPROACH"
            if current >= len(points) or self.statuses.get(vehicle) == "COMPLETED":
                return None
            return "SEARCH" if points[current] == points[current - 1] + 1 else "TRANSIT"
        if mode == "OFFBOARD" and self.method == "polygonal_spiral":
            return (self.tracking_phases.get(vehicle)
                    if self.execution_states.get(vehicle) == "RUNNING" else None)
        return "HOLD" if mode == "HOLD" else None

    def poll(self, recovery_busy, recovery_failed=False):
        if (not self.run_id or recovery_busy or not self.statuses
                or not all(status in TERMINAL_TASKS for status in self.statuses.values())):
            return
        if self.clock() - self.last_activity < 2.0:
            return
        observed = True
        holding = False
        for vehicle in self.contexts:
            state = self.latest.get(vehicle, {})
            if link_quality(state) != "FRESH":
                observed = False
                continue
            if state.get("in_air") is False and state.get("armed") is False:
                continue
            if (self.statuses.get(vehicle) == "COMPLETED" and self.end_actions.get(vehicle) == "hold"
                    and state.get("in_air") is True and state.get("flight_mode") == "HOLD"):
                holding = True
                continue
            return
        complete = (not recovery_failed and all(status == "COMPLETED" for status in self.statuses.values()))
        if self.recovery_stage == "DONE" and not complete and not recovery_failed:
            complete = self.recovery_no_remaining
        self.finish("COMPLETED" if complete and observed else "INTERRUPTED",
                    "Một hoặc nhiều UAV kết thúc ở Hold." if holding else
                    "Đã kết thúc lượt quan sát đội UAV.")

    def finish(self, status, reason):
        if self.run_id:
            self._record("finish", {"status": status, "reason": reason})
        self.run_id = None
