"""Flight history, live metrics, and lightweight Qt-painted charts."""

from datetime import datetime
import math

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabBar,
    QToolButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from flight_logging.flight_database import ACTIVE_FLIGHT_STATUSES
from flight_logging.performance_metrics import PerformanceAccumulator


CHART_REFRESH_MS = 500
CHART_COLORS = {"Desired Velocity": "#3B82F6", "Actual Velocity": "#10B981"}
ERROR_COLOR = "#F59E0B"
TAB_DRAG_THRESHOLD_PX = 8


class DraggableTabBar(QTabBar):
    """Let the user pan a long flight tab strip with a horizontal drag."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_x = None
        self._last_x = None
        self._pressed_tab = -1
        self._dragging = False
        self._scroll_remainder = 0

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            tab_index = self.tabAt(event.pos())
            if tab_index >= 0:
                self._press_x = event.pos().x()
                self._last_x = self._press_x
                self._pressed_tab = tab_index
                self._dragging = False
                self._scroll_remainder = 0
                self.setCursor(Qt.OpenHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press_x is None
                or not (event.buttons() & Qt.LeftButton)):
            super().mouseMoveEvent(event)
            return

        current_x = event.pos().x()
        if (not self._dragging
                and abs(current_x - self._press_x) >= TAB_DRAG_THRESHOLD_PX):
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)

        if self._dragging:
            self._scroll_remainder += self._last_x - current_x
            self._last_x = current_x
            step_px = self._average_tab_width()
            while abs(self._scroll_remainder) >= step_px:
                direction = Qt.RightArrow if self._scroll_remainder > 0 else Qt.LeftArrow
                if not self._click_scroll_button(direction):
                    self._scroll_remainder = 0
                    break
                self._scroll_remainder -= (
                    step_px if self._scroll_remainder > 0 else -step_px
                )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._press_x is not None and event.button() == Qt.LeftButton:
            tab_index = self._pressed_tab
            was_dragging = self._dragging
            self._press_x = None
            self._last_x = None
            self._pressed_tab = -1
            self._dragging = False
            self._scroll_remainder = 0
            self.unsetCursor()
            if not was_dragging and tab_index >= 0:
                self.setCurrentIndex(tab_index)
                self.tabBarClicked.emit(tab_index)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _average_tab_width(self):
        if self.count() <= 0:
            return 120
        widths = [self.tabSizeHint(index).width() for index in range(self.count())]
        visible_widths = [width for width in widths if width > 0]
        if not visible_widths:
            return 120
        return max(80, int(sum(visible_widths) / len(visible_widths)))

    def _click_scroll_button(self, direction):
        target_name = (
            "scrollrightbutton" if direction == Qt.RightArrow
            else "scrollleftbutton"
        )
        for button in self.findChildren(QToolButton):
            name_matches = button.objectName().lower() == target_name
            if ((name_matches or button.arrowType() == direction)
                    and button.isVisible()):
                button.click()
                return True
        return False


class FlightTabWidget(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTabBar(DraggableTabBar(self))


class PerformanceAnalysisPage(QWidget):
    """History page; its SQLite reads run on the GUI thread, outside MAVSDK."""

    def __init__(self, flight_logger, parent=None):
        super().__init__(parent)
        self.setObjectName("performanceAnalysisPage")
        self._database = flight_logger.database
        self._tabs_by_id = {}

        self.setStyleSheet(
            "QWidget#performanceAnalysisPage { background: #0d1b2e; }"
            "QTabWidget::pane { border: 1px solid #2a4261; border-radius: 6px; }"
            "QTabBar::tab { background: #14243a; color: #cbd8e8; padding: 8px 13px; "
            "border: 1px solid #2a4261; border-radius: 5px 5px 0 0; }"
            "QTabBar::tab:selected { background: #1769d2; color: white; }"
            "QTabBar QToolButton { min-width: 32px; max-width: 32px; "
            "min-height: 32px; max-height: 32px; padding: 0px; }"
            "QTabBar QToolButton:hover { background: #233b5d; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("Performance Analysis · Phân tích hiệu suất")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.delete_button = QPushButton("Xóa chuyến bay")
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self._delete_selected_flight)
        header.addWidget(self.delete_button)
        root.addLayout(header)

        self.store_label = QLabel(
            f"Kho dữ liệu duy nhất: {self._database.path}"
        )
        self.store_label.setStyleSheet("color: #9db0c9; font-size: 11px;")
        self.store_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.store_label)

        self.tabs = FlightTabWidget(self)
        self.tabs.setTabsClosable(False)
        self.tabs.setMovable(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setToolTip(
            "Kéo ngang trên hàng tab để cuộn danh sách chuyến bay."
        )
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        self.empty_label = QLabel(
            "Chưa có chuyến bay. Chạy Mission Waypoints hoặc bám quỹ đạo "
            "Polygonal Spiral để tạo Flight đầu tiên."
        )
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setStyleSheet("color: #9db0c9; padding: 32px;")
        root.addWidget(self.empty_label)

        self._timer = QTimer(self)
        self._timer.setInterval(CHART_REFRESH_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def refresh(self):
        selected_before = self._selected_flight_id()
        try:
            summaries = self._database.list_flights()
        except Exception as error:
            self.empty_label.setText(f"Không đọc được flight_logs.db: {error}")
            self.empty_label.setVisible(self.tabs.count() == 0)
            return

        existing_ids = set(self._tabs_by_id)
        listed_ids = {int(row["flight_id"]) for row in summaries}
        newly_active_summary = next((
            item
            for item in summaries
            if (int(item["flight_id"]) not in existing_ids
                and item["status"] in ACTIVE_FLIGHT_STATUSES)
        ), None)
        for flight_id in existing_ids - listed_ids:
            self._remove_tab(flight_id)

        for summary in reversed(summaries):
            flight_id = int(summary["flight_id"])
            view = self._tabs_by_id.get(flight_id)
            if view is None:
                view = FlightView(summary, self._database, self)
                self._tabs_by_id[flight_id] = view
                self.tabs.addTab(view, _tab_text(summary))
                self._resize_tab_scroll_buttons()
            else:
                view.update_summary(summary)
                index = self.tabs.indexOf(view)
                title = _tab_text(summary)
                if index >= 0 and self.tabs.tabText(index) != title:
                    self.tabs.setTabText(index, title)

        if self.tabs.count() == 0:
            self.empty_label.setText(
                "Chưa có chuyến bay. Chạy Mission Waypoints hoặc bám quỹ đạo "
                "Polygonal Spiral để tạo Flight đầu tiên."
            )
        else:
            self.empty_label.setVisible(False)
            selected_view = self._tabs_by_id.get(selected_before)
            newly_active = (
                self._tabs_by_id.get(int(newly_active_summary["flight_id"]))
                if newly_active_summary is not None else None
            )
            if newly_active is not None:
                if self.tabs.currentWidget() is not newly_active:
                    self.tabs.setCurrentWidget(newly_active)
            elif selected_view is not None:
                if self.tabs.currentWidget() is not selected_view:
                    self.tabs.setCurrentWidget(selected_view)
            elif selected_before is None:
                newest_running = next((
                    self._tabs_by_id[int(item["flight_id"])]
                    for item in summaries
                    if item["status"] in ACTIVE_FLIGHT_STATUSES
                ), None)
                self.tabs.setCurrentWidget(newest_running or self.tabs.widget(0))

        selected = self._selected_view()
        self.delete_button.setEnabled(
            selected is not None
            and selected.summary.get("status") not in ACTIVE_FLIGHT_STATUSES
        )
        if selected is not None:
            selected.refresh_samples(force_reload=not selected.loaded)

    def _selected_flight_id(self):
        view = self.tabs.currentWidget()
        return view.flight_id if isinstance(view, FlightView) else None

    def _resize_tab_scroll_buttons(self):
        for button in self.tabs.tabBar().findChildren(QToolButton):
            button.setFixedSize(32, 32)

    def _selected_view(self):
        view = self.tabs.currentWidget()
        return view if isinstance(view, FlightView) else None

    def _on_tab_changed(self, _index):
        view = self._selected_view()
        if view is not None:
            view.refresh_samples(force_reload=not view.loaded)
        self.delete_button.setEnabled(
            view is not None
            and view.summary.get("status") not in ACTIVE_FLIGHT_STATUSES
        )

    def _delete_selected_flight(self):
        view = self._selected_view()
        if view is None:
            return
        answer = QMessageBox.question(
            self,
            "Xóa chuyến bay",
            f"Xóa {_flight_title(view.summary)} cùng toàn bộ mẫu và sự kiện khỏi file log?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            deleted = self._database.delete_flight(view.flight_id)
        except Exception as error:
            QMessageBox.warning(self, "Không thể xóa", str(error))
            return
        if deleted:
            self._remove_tab(view.flight_id)

    def _remove_tab(self, flight_id):
        view = self._tabs_by_id.pop(flight_id, None)
        if view is None:
            return
        index = self.tabs.indexOf(view)
        if index >= 0:
            self.tabs.removeTab(index)
        view.deleteLater()
        self.empty_label.setVisible(self.tabs.count() == 0)
        current = self._selected_view()
        self.delete_button.setEnabled(
            current is not None
            and current.summary.get("status") not in ACTIVE_FLIGHT_STATUSES
        )


class FlightView(QWidget):
    def __init__(self, summary, database, parent=None):
        super().__init__(parent)
        self._database = database
        self.flight_id = int(summary["flight_id"])
        self.summary = dict(summary)
        self.loaded = False
        self.last_sample_id = 0
        self.samples = []
        self.metrics = PerformanceAccumulator(
            summary.get("tolerance_m", 1.5) or 1.5
        )

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 12)
        layout.setSpacing(10)

        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            "background: #102039; border: 1px solid #29415f; border-radius: 7px; "
            "padding: 9px; color: #dce8f7;"
        )
        layout.addWidget(self.summary_label)

        self.mode_note = QLabel()
        self.mode_note.setWordWrap(True)
        self.mode_note.setStyleSheet("color: #9db0c9; font-size: 11px; padding: 2px 4px;")
        layout.addWidget(self.mode_note)

        self.cards = {}
        card_specs = (
            ("RMS cross-track", "—"),
            ("Max |cross-track|", "—"),
            ("Mean |cross-track|", "—"),
            ("Completion", "—"),
            ("Flight duration", "—"),
            ("Segment transitions", "—"),
            ("Time within tolerance", "—"),
        )
        card_grid = QGridLayout()
        card_grid.setSpacing(7)
        for index, (name, value) in enumerate(card_specs):
            card = QWidget()
            card.setStyleSheet(
                "background: #11223a; border: 1px solid #29415f; border-radius: 7px;"
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(9, 7, 9, 7)
            label = QLabel(name)
            label.setStyleSheet("color: #9db0c9; font-size: 11px; border: 0;")
            result = QLabel(value)
            result.setStyleSheet("font-size: 16px; font-weight: 700; border: 0;")
            card_layout.addWidget(label)
            card_layout.addWidget(result)
            self.cards[name] = result
            card_grid.addWidget(card, index // 4, index % 4)
        layout.addLayout(card_grid)

        self.velocity_chart = TimeSeriesChart(
            "Desired Velocity và Actual Velocity",
            "Speed (m/s)",
            [("Desired Velocity", CHART_COLORS["Desired Velocity"]),
             ("Actual Velocity", CHART_COLORS["Actual Velocity"])],
        )
        self.error_chart = TimeSeriesChart(
            "Cross-Track Error theo thời gian",
            "Cross-Track Error (m)",
            [("Cross-Track Error", ERROR_COLOR)],
            reference_lines=(
                (0.0, "e = 0", "#94a3b8"),
                (float(summary.get("tolerance_m") or 1.5), "+e_limit", "#ef4444"),
                (-float(summary.get("tolerance_m") or 1.5), "−e_limit", "#ef4444"),
            ),
        )
        layout.addWidget(self.velocity_chart)
        layout.addWidget(self.error_chart)
        scroll.setWidget(content)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)
        self.update_summary(summary)

    def update_summary(self, summary):
        self.summary = dict(summary)
        started = _format_timestamp(summary.get("started_at_utc"))
        ended = _format_timestamp(summary.get("ended_at_utc"))
        duration = summary.get("duration_s")
        if duration is None:
            duration = summary.get("latest_elapsed_s")
        duration_text = _format_duration(duration)
        end = f" · Kết thúc: {ended}" if ended else ""
        reason = summary.get("end_reason")
        reason_text = f" · {reason}" if reason else ""
        algorithm = str(summary.get("algorithm") or "trajectory_tracking")
        self.summary_label.setText(
            f"{_flight_title(summary)} · {summary.get('status', 'UNKNOWN')} · "
            f"Bắt đầu: {started}{end} · Thời lượng: {duration_text} · "
            f"Tuyến {float(summary.get('total_path_length_m') or 0.0):.1f} m, "
            f"{int(summary.get('segment_count') or 0)} segment{reason_text}"
        )
        self.mode_note.setText(
            "Sai lệch ngang đo tới đoạn waypoint đang hoạt động; tốc độ đặt "
            "lấy từ cấu hình Mission."
            if algorithm == "waypoints"
            else "Sai lệch ngang và vận tốc đặt được ghi từ bộ điều khiển NCTEF."
        )
        self.error_chart.title = (
            "Sai lệch ngang tới đoạn Waypoint hiện tại"
            if algorithm == "waypoints"
            else "Cross-Track Error theo thời gian"
        )
        self.velocity_chart.title = (
            "Tốc độ đặt Mission và tốc độ thực tế"
            if algorithm == "waypoints"
            else "Desired Velocity và Actual Velocity"
        )
        self.velocity_chart.update()
        self.error_chart.update()
        self._update_cards()

    def refresh_samples(self, force_reload=False):
        if force_reload:
            self.samples.clear()
            self.last_sample_id = 0
            self.metrics.reset()
            self.loaded = True
        if not self.loaded:
            return
        try:
            new_samples = self._database.get_samples(
                self.flight_id, self.last_sample_id
            )
        except Exception as error:
            self.summary_label.setText(
                f"Flight {self.flight_id} · Không đọc được mẫu log: {error}"
            )
            return
        if new_samples:
            self.samples.extend(new_samples)
            self.last_sample_id = int(new_samples[-1]["sample_id"])
            self.metrics.add_samples(new_samples)
            self._update_charts()
        self._update_cards()

    def _update_cards(self):
        values = {
            "RMS cross-track": _meters(self.metrics.rms_cross_track_error_m),
            "Max |cross-track|": _meters(self.metrics.maximum_absolute_error_m),
            "Mean |cross-track|": _meters(
                self.metrics.mean_absolute_cross_track_error_m
            ),
            "Completion": _percent(self.metrics.completion_percent),
            "Flight duration": _format_duration(
                self.summary.get("duration_s")
                if self.summary.get("duration_s") is not None
                else self.metrics.duration_s
            ),
            "Segment transitions": (
                str(self.metrics.segment_transitions)
                if self.metrics.sample_count else "N/A"
            ),
            "Time within tolerance": _percent(
                self.metrics.time_within_tolerance_percent
            ),
        }
        for name, value in values.items():
            self.cards[name].setText(value)

    def _update_charts(self):
        elapsed = [sample.get("elapsed_time_s") for sample in self.samples]
        self.velocity_chart.set_series_data({
            "Desired Velocity": list(zip(
                elapsed, (sample.get("desired_speed_m_s") for sample in self.samples)
            )),
            "Actual Velocity": list(zip(
                elapsed, (sample.get("actual_speed_m_s") for sample in self.samples)
            )),
        })
        self.error_chart.set_series_data({
            "Cross-Track Error": list(zip(
                elapsed,
                (sample.get("cross_track_error_m") for sample in self.samples),
            )),
        })


class TimeSeriesChart(QWidget):
    """Small dependency-free chart with hover readout and wheel zoom."""

    def __init__(self, title, y_label, series, reference_lines=(), parent=None):
        super().__init__(parent)
        self.title = title
        self.y_label = y_label
        self.series = list(series)
        self.reference_lines = tuple(reference_lines)
        self.data = {name: [] for name, _color in self.series}
        self.zoom = 1.0
        self.setMinimumHeight(230)
        self.setMouseTracking(True)
        self.setToolTip("Lăn con lăn chuột để phóng to hoặc thu nhỏ trục thời gian.")

    def set_series_data(self, data):
        self.data = {
            name: [(_float(x), _float(y)) for x, y in points]
            for name, points in data.items()
        }
        self.update()

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 1.0 / 1.2
        self.zoom = max(1.0, min(50.0, self.zoom * factor))
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        chart = self._chart_rect()
        x_min, x_max, y_min, y_max = self._ranges(chart)
        if chart.contains(event.pos()) and x_max > x_min and y_max > y_min:
            nearest = None
            for name, color in self.series:
                points = self.data.get(name, ())
                for point in points:
                    if (point[0] is None or point[1] is None
                            or point[0] < x_min or point[0] > x_max):
                        continue
                    point_x = _map_x(point[0], chart, x_min, x_max)
                    point_y = _map_y(point[1], chart, y_min, y_max)
                    distance = (
                        ((point_x - event.x()) / chart.width()) ** 2
                        + ((point_y - event.y()) / chart.height()) ** 2
                    )
                    candidate = (distance, name, point, color)
                    if nearest is None or candidate[0] < nearest[0]:
                        nearest = candidate
            if nearest is not None:
                _distance, name, point, _color = nearest
                self.setToolTip(
                    f"{name}\nElapsed: {point[0]:.2f} s\n"
                    f"{self.y_label}: {point[1]:.3f}"
                )
        super().mouseMoveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#101e31"))
        painter.setPen(QColor("#e6eef8"))
        painter.setFont(self.font())
        painter.drawText(12, 20, self.title)
        chart = self._chart_rect()
        x_min, x_max, y_min, y_max = self._ranges(chart)

        painter.save()
        painter.translate(13, chart.center().y())
        painter.rotate(-90)
        painter.setPen(QColor("#b9cbe1"))
        painter.drawText(
            QRectF(-chart.height() / 2.0, -10, chart.height(), 20),
            Qt.AlignCenter,
            self.y_label,
        )
        painter.restore()

        painter.setPen(QPen(QColor("#51657e"), 1))
        painter.drawRect(chart)
        for index in range(5):
            ratio = index / 4.0
            y = chart.bottom() - ratio * chart.height()
            value = y_min + ratio * (y_max - y_min)
            painter.setPen(QPen(QColor("#263b56"), 1))
            painter.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
            painter.setPen(QColor("#a9bad0"))
            painter.drawText(27, int(y + 4), f"{value:.2f}")
            x_value = x_min + ratio * (x_max - x_min)
            painter.drawText(
                int(chart.left() + ratio * chart.width() - 14),
                int(chart.bottom() + 17),
                f"{x_value:.0f}",
            )

        for value, label, color in self.reference_lines:
            if y_min <= value <= y_max:
                y = _map_y(value, chart, y_min, y_max)
                painter.setPen(QPen(QColor(color), 1, Qt.DashLine))
                painter.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
                painter.setPen(QColor(color))
                painter.drawText(int(chart.right() - 42), int(y - 3), label)

        legend_x = max(int(chart.left() + 8), int(chart.right() - 185))
        for name, color in self.series:
            y = 17 + self.series.index((name, color)) * 17
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(legend_x, y, legend_x + 17, y)
            painter.setPen(QColor("#dbe6f3"))
            painter.drawText(legend_x + 22, y + 4, name)

        has_data = False
        for name, color in self.series:
            path = QPainterPath()
            started = False
            points = self.data.get(name, ())
            stride = max(1, len(points) // max(1, int(chart.width())))
            for index, (x_value, y_value) in enumerate(points):
                if (x_value is None or y_value is None
                        or x_value < x_min or x_value > x_max):
                    started = False
                    continue
                if started and index % stride and index != len(points) - 1:
                    continue
                point = QPointF(
                    _map_x(x_value, chart, x_min, x_max),
                    _map_y(y_value, chart, y_min, y_max),
                )
                if started:
                    path.lineTo(point)
                else:
                    path.moveTo(point)
                    started = True
                has_data = True
            painter.setPen(QPen(QColor(color), 2))
            painter.drawPath(path)
        if not has_data:
            painter.setPen(QColor("#9db0c9"))
            painter.drawText(chart, Qt.AlignCenter, "Chưa có mẫu dữ liệu")

        painter.setPen(QColor("#b9cbe1"))
        painter.drawText(
            QRectF(chart.left(), chart.bottom() + 22, chart.width(), 18),
            Qt.AlignCenter,
            "Elapsed Time (s) · lăn chuột để zoom",
        )
        painter.end()

    def _chart_rect(self):
        return QRectF(70, 31, max(80, self.width() - 87), max(90, self.height() - 76))

    def _ranges(self, chart):
        points = [
            (x, y)
            for values in self.data.values()
            for x, y in values
            if x is not None and y is not None
        ]
        if not points:
            return 0.0, 10.0, -1.0, 1.0
        max_time = max(1.0, max(point[0] for point in points))
        visible = max(10.0, max_time / self.zoom)
        x_min = max(0.0, max_time - visible)
        x_max = max_time if max_time > x_min else x_min + 10.0
        visible_y = [y for x, y in points if x_min <= x <= x_max]
        visible_y.extend(
            value for value, _label, _color in self.reference_lines
        )
        if not visible_y:
            visible_y = [0.0]
        y_min = min(visible_y)
        y_max = max(visible_y)
        if math.isclose(y_min, y_max):
            padding = max(0.5, abs(y_min) * 0.1)
        else:
            padding = (y_max - y_min) * 0.12
        return x_min, x_max, y_min - padding, y_max + padding


def _tab_text(summary):
    status = str(summary.get("status") or "UNKNOWN")
    mark = "● " if status in ACTIVE_FLIGHT_STATUSES else ""
    return f"{mark}{_flight_title(summary)} · {status}"


def _flight_title(summary):
    algorithm = str(summary.get("algorithm") or "trajectory_tracking")
    mode = "Waypoints" if algorithm == "waypoints" else "Bám quỹ đạo"
    return f"Flight {int(summary['flight_id'])} ({mode})"


def _format_timestamp(value):
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return str(value)


def _format_duration(value):
    number = _float(value)
    if number is None:
        return "N/A"
    seconds = max(0, int(number))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _meters(value):
    return "N/A" if value is None else f"{value:.3f} m"


def _percent(value):
    return "N/A" if value is None else f"{value:.1f}%"


def _float(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _map_x(value, rect, minimum, maximum):
    return rect.left() + (value - minimum) / max(1e-12, maximum - minimum) * rect.width()


def _map_y(value, rect, minimum, maximum):
    return rect.bottom() - (value - minimum) / max(1e-12, maximum - minimum) * rect.height()
