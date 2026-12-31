"""WebChannel adapter for both fleet mission methods."""

import json

from PyQt5.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtWidgets import QMessageBox


class FleetMissionBridge(QObject):
    state_changed = pyqtSignal(str)

    def __init__(self, executor, tracking, window):
        super().__init__(window)
        self.executor = executor
        self.tracking = tracking
        self.recovery = None
        self.window = window
        self._last_state = ""
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(100)
        self._refresh_timer.timeout.connect(self._publish)
        executor.changed.connect(self.refresh)
        tracking.changed.connect(self.refresh)

    def refresh(self):
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _publish(self):
        state = self.get_state()
        if state != self._last_state:
            self._last_state = state
            self.state_changed.emit(state)

    @pyqtSlot(result=str)
    def get_state(self):
        waypoint = self.executor.view()
        tracking = self.tracking.view()
        state = tracking if tracking["locked"] or (
            not waypoint["locked"] and tracking.get("method") == "polygonal_spiral"
        ) else waypoint
        if self.recovery is not None:
            state["recovery_status"] = self.recovery.view()
            if self.recovery.busy():
                state.update(locked=True, can_start=False, can_upload=False)
                for row in state.get("rows", []):
                    row.update(controls=False, can_close=False)
        return json.dumps(state, ensure_ascii=False, allow_nan=False)

    @pyqtSlot(str, str, str, str, float, result=str)
    def request(self, method, action, area, version, footprint):
        continuous = method == "polygonal_spiral"
        executor = self.tracking if continuous else self.executor
        try:
            if self.recovery is not None and self.recovery.busy():
                raise ValueError("Đang tái phân công đội UAV.")
            if not continuous and self.tracking.locked():
                raise ValueError("Đội còn lượt bám quỹ đạo chưa kết thúc.")
            if action == "upload" and method == "waypoints":
                return executor.upload(area, version, footprint)
            if action == "start":
                plan = executor.check_start(area, version, footprint)
                labels = ", ".join(task.route["label"] for task in plan.tasks.values())
                instruction = ("UAV ở mặt đất sẽ tự Arm và cất cánh. "
                               "Khi ổn định, UAV sẽ chuyển sang Offboard để bám tuyến."
                               if continuous else "Xác nhận có thể cất cánh trong Gazebo.")
                answer = QMessageBox.question(
                    self.window, "Bắt đầu đội UAV PX4 SITL",
                    f"Khu vực {plan.area_name}\nUAV thực hiện nhiệm vụ: {labels}\n{instruction}",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer == QMessageBox.Yes:
                    if not continuous and self.tracking.locked():
                        raise ValueError("Đội còn lượt bám quỹ đạo chưa kết thúc.")
                    return executor.start(area, version, footprint)
                return "Đã hủy bắt đầu Mission."
            raise ValueError("Thao tác không hợp lệ.")
        except (ValueError, RuntimeError) as error:
            return str(error)

    @pyqtSlot(str, str, str, result=str)
    def control(self, method, vehicle, action):
        try:
            if self.recovery is not None and self.recovery.busy():
                raise ValueError("Đang tái phân công. Điều khiển thủ công vẫn có ở trang Đội UAV.")
            if action == "close_unknown":
                answer = QMessageBox.question(
                    self.window, "Đóng lượt chưa rõ",
                    "Ghi nhận nhóm này bị gián đoạn và giữ tiến độ đã xác nhận?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return "Đã hủy thao tác."
            executor = self.tracking if method == "polygonal_spiral" else self.executor
            return executor.control(vehicle, action)
        except (ValueError, RuntimeError) as error:
            return str(error)
