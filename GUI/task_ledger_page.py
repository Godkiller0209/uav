"""Review M3 assignments and the M4 task ledger."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from swarm.mission_coordinator import TaskStatus


STATUS_LABELS = {
    TaskStatus.PENDING: "Chờ phân công",
    TaskStatus.ASSIGNED: "Đã phân công",
    TaskStatus.IN_PROGRESS: "Đang thực hiện",
    TaskStatus.COMPLETED: "Hoàn thành",
    TaskStatus.INTERRUPTED: "Gián đoạn",
    TaskStatus.UNKNOWN: "Chưa rõ",
}


class TaskLedgerPage(QWidget):
    def __init__(self, coordinator, parent=None):
        super().__init__(parent)
        self.coordinator = coordinator
        self._visible_state = None
        self._refresh_needed = True
        self._error = ""
        self._can_review = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel("Phân nhiệm vụ")
        title.setStyleSheet("font-size: 21px; font-weight: 700;")
        layout.addWidget(title)
        self.plan_label = self._label()
        self.summary_label = self._label()
        self.feedback_label = self._label()
        self.assign_button = QPushButton("Ghi phân công")
        self.assign_button.clicked.connect(self._assign)
        layout.addWidget(self.plan_label)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.assign_button, 0, Qt.AlignLeft)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Nhóm", "UAV", "Tuyến tìm kiếm", "Trạng thái", "Tiến độ", "Xác nhận"]
        )
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.feedback_label)
        layout.addWidget(self._label("Sổ nhiệm vụ lưu trong phiên hiện tại."))

    @staticmethod
    def _label(text=""):
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        return label

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def notify_changed(self):
        self._refresh_needed = True
        if self.isVisible():
            self.refresh()

    def show_plan_error(self, message=""):
        self._error = message
        self._can_review = not message
        self.notify_changed()

    def _assign(self):
        try:
            self.coordinator.assign_current_plan()
        except ValueError as error:
            self._error = str(error)
        else:
            self._error = ""
        self.notify_changed()

    def refresh(self):
        if not self._refresh_needed:
            return
        self._refresh_needed = False
        state = self.coordinator.snapshot()
        plan = state["plan"]
        if state != self._visible_state:
            self._visible_state = state
            self._render_plan(plan, state["counts"])
        issues = self._error or "\n".join(state["issues"])
        self.feedback_label.setText(issues)
        self.feedback_label.setStyleSheet("color: #ff9c94;" if issues else "")
        self.assign_button.setEnabled(state["can_assign"] and self._can_review)

    def _render_plan(self, plan, counts):
        if plan is None:
            self.plan_label.setText("Chưa có kế hoạch từ Bản đồ")
            self.summary_label.clear()
            self.table.setRowCount(0)
            return
        method = "Waypoints" if plan.method == "waypoints" else "Xoắn ốc đa giác offset"
        self.plan_label.setText(f"{plan.area_name} · {method} · Phiên bản {plan.version[:8]}")
        self.plan_label.setToolTip(f"{plan.route_id}\n{plan.version}")
        self.summary_label.setText(
            " · ".join(
                f"{count} {STATUS_LABELS[TaskStatus(status)].lower()}"
                for status, count in counts.items()
            ) or "Chưa có nhóm"
        )
        self.table.setRowCount(len(plan.tasks))
        for row, task in enumerate(sorted(plan.tasks.values(), key=lambda t: t.group_index)):
            vehicle = task.route["label"]
            if not task.assigned_vehicle_id:
                vehicle += " (đề xuất)"
            values = (
                str(task.group_index), vehicle, f"{task.route['path_length_m']:.1f} m",
                STATUS_LABELS[task.status],
                f"{task.progress:.0%}" if task.progress is not None else "—",
                task.evidence or "—",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(row, column, item)
