"""WebChannel adapter for the team Waypoint Mission panel."""

import json

from PyQt5.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtWidgets import QMessageBox


class FleetMissionBridge(QObject):
    state_changed = pyqtSignal(str)

    def __init__(self, executor, window):
        super().__init__(window)
        self.executor = executor
        self.window = window
        self._last_state = ""
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(100)
        self._refresh_timer.timeout.connect(self._publish)
        executor.changed.connect(self.refresh)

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
        return json.dumps(self.executor.view(), ensure_ascii=False)

    @pyqtSlot(str, str, str, float, result=str)
    def request(self, action, area, version, footprint):
        try:
            if action == "upload":
                return self.executor.upload(area, version, footprint)
            if action == "start":
                plan = self.executor.check_start(area, version, footprint)
                labels = ", ".join(task.route["label"] for task in plan.tasks.values())
                answer = QMessageBox.question(
                    self.window, "Bắt đầu đội UAV PX4 SITL",
                    f"Khu vực {plan.area_name}\nUAV sẽ thực hiện Mission: {labels}\n"
                    "Xác nhận có thể cất cánh trong Gazebo.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer == QMessageBox.Yes:
                    return self.executor.start(area, version, footprint)
                return "Đã hủy bắt đầu Mission."
            raise ValueError("Thao tác không hợp lệ.")
        except (ValueError, RuntimeError) as error:
            return str(error)

    @pyqtSlot(str, str, result=str)
    def control(self, vehicle, action):
        try:
            if action == "close_unknown":
                answer = QMessageBox.question(
                    self.window, "Đóng lượt chưa rõ",
                    "Ghi nhận nhóm này bị gián đoạn và giữ tiến độ đã xác nhận?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return "Đã hủy thao tác."
            return self.executor.control(vehicle, action)
        except (ValueError, RuntimeError) as error:
            return str(error)
