"""Review archived fleet runs and export the selected snapshot."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from flight_logging.fleet_metrics import export_fleet_csv, fleet_metrics
from .performance_analysis_page import TimeSeriesChart

METHOD_NAMES = {"waypoints": "Waypoints", "polygonal_spiral": "Bám quỹ đạo"}
EVENT_NAMES = {
    "run": "Mở lượt đội", "assignment": "Phân công", "plan_prepared": "Tuyến tái phân công",
    "command": "Gửi lệnh", "command_result": "Phản hồi lệnh", "recovery": "Tái phân công",
    "planner": "Tính tuyến mới", "vehicle_state": "Trạng thái UAV", "task": "Tiến độ nhóm",
    "finish": "Kết thúc lượt",
}
MISSING = "Thiếu dữ liệu"


def measure(value, unit=""):
    return f"{value:.2f} {unit}".strip() if value is not None else MISSING


def _read(store, run_id, footprint):
    archive = store.read_run(run_id)
    return archive, fleet_metrics(archive, footprint)


def _emit_result(signal, token, future):
    try:
        value, error = future.result(), ""
    except Exception as failure:
        value, error = None, str(failure)
    try:
        signal.emit(token, value, error)
    except RuntimeError:
        pass


class FleetAnalysisPage(QWidget):
    result_ready = pyqtSignal(int, object, str)

    def __init__(self, logger, parent=None):
        super().__init__(parent)
        self.logger = logger
        self.store = logger.fleet_database
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fleet-analysis")
        self._token = 0
        self._pending = None
        self._snapshot = None
        self.result_ready.connect(self._show_result, Qt.QueuedConnection)

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.runs = QComboBox()
        self.runs.setMinimumContentsLength(30)
        self.runs.currentIndexChanged.connect(self._load_selected)
        self.refresh_button = QPushButton("Làm mới")
        self.refresh_button.clicked.connect(self.refresh)
        self.export_button = QPushButton("Xuất CSV")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export)
        self.footprint = QDoubleSpinBox()
        self.footprint.setRange(0, 1000)
        self.footprint.setSpecialValueText("Footprint theo lượt")
        self.footprint.setSuffix(" m footprint")
        self.footprint.setToolTip("Cạnh footprint vuông ước tính. Để 0 để dùng cấu hình đã ghi trong lượt bay.")
        self.footprint.valueChanged.connect(self._load_selected)
        controls.addWidget(self.runs, 1)
        controls.addWidget(self.footprint)
        controls.addWidget(self.refresh_button)
        controls.addWidget(self.export_button)
        layout.addLayout(controls)
        self.log_error = QLabel()
        self.log_error.setWordWrap(True)
        self.log_error.setStyleSheet("color: #fda4af")
        self.log_error.hide()
        layout.addWidget(self.log_error)
        self.summary = QLabel("Chưa có lượt bay của đội.")
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.summary)
        tabs = QTabWidget()
        self.vehicles = self._table(("UAV", "Đã bay (m)", "Thời gian quan sát (s)", "RMS lệch ngang (m)",
                                     "Mẫu CTE", "Khoảng thiếu", "Pin đầu → cuối (%)", "Năng lượng (Wh)"))
        self.allocations = self._table(("Phiên bản", "UAV", "Nhóm", "Tuyến giao (m)", "Tiếp cận dự kiến (m)",
                                        "Chặng nối (m)",
                                        "Độ chênh tải (m)", "Cấu hình"))
        self.recovery = self._table(("Bắt đầu (s)", "Kết quả", "Hold (s)", "Chuẩn bị (s)",
                                     "Start (s)", "Tổng (s)"))
        self.events = self._table(("Thời gian (s)", "Sự kiện", "UAV", "Phiên bản", "Chi tiết"))
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        self.vehicle = QComboBox()
        self.vehicle.currentIndexChanged.connect(self._show_vehicle)
        self.vehicle_summary = QLabel()
        self.vehicle_summary.setWordWrap(True)
        self.speed_plot = TimeSeriesChart("Vận tốc ngang quan sát và tham chiếu", "m/s",
                                          (("Thực tế", "#10B981"), ("Tham chiếu", "#3B82F6")))
        self.cte_plot = TimeSeriesChart("Sai lệch ngang theo thời gian", "m",
                                        (("Sai lệch ngang", "#F59E0B"),))
        for widget in (self.vehicle, self.vehicle_summary, self.speed_plot, self.cte_plot):
            detail_layout.addWidget(widget)
        for table, title in ((self.vehicles, "UAV"), (detail, "Chi tiết UAV"), (self.allocations, "Phân công"),
                             (self.recovery, "Tái phân công"), (self.events, "Nhật ký")):
            tabs.addTab(table, title)
        layout.addWidget(tabs, 1)

    def _table(self, headings):
        table = QTableWidget(0, len(headings))
        table.setHorizontalHeaderLabels(headings)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        return table

    def refresh(self):
        self.log_error.setText(self.logger.last_fleet_error or "")
        self.log_error.setVisible(bool(self.logger.last_fleet_error))
        selected = self.runs.currentData()
        try:
            runs = self.store.list_runs()
        except Exception as error:
            self.summary.setText(f"Không đọc được nhật ký đội UAV. {error}")
            return
        self.runs.blockSignals(True)
        self.runs.clear()
        for run in runs:
            label = METHOD_NAMES.get(run["method"], run["method"])
            self.runs.addItem(f"{run['started_at_utc']} · {label} · {run['fleet_size']} UAV", run["run_id"])
        self.runs.setCurrentIndex(max(0, self.runs.findData(selected)))
        self.runs.blockSignals(False)
        self._load_selected()

    def _load_selected(self, *_):
        self._token += 1
        if self._pending:
            self._pending.cancel()
        run_id = self.runs.currentData()
        self._snapshot = None
        self.vehicle.clear()
        self.export_button.setEnabled(False)
        for table in (self.vehicles, self.allocations, self.recovery, self.events):
            table.setRowCount(0)
        if run_id is None:
            self.summary.setText("Chưa có lượt bay của đội. Bắt đầu Mission trên Bản đồ để ghi dữ liệu.")
            return
        self.summary.setText("Đang đọc nhật ký đội UAV…")
        self._pending = self._pool.submit(_read, self.store, run_id, self.footprint.value() or None)
        self._pending.add_done_callback(partial(_emit_result, self.result_ready, self._token))

    @staticmethod
    def _fill(table, rows):
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                table.setItem(i, j, item)

    def _show_result(self, token, result, error):
        if token != self._token:
            return
        if error:
            self.summary.setText(f"Không đọc được lượt bay đội. {error}")
            return
        self._snapshot = result
        archive, stats = result
        run = archive["summary"]
        coverage = stats["coverage_estimate"]
        footprint = (f"Độ phủ {measure(coverage['covered_percent'], '%')} · "
                     f"chồng lấp giữa UAV {measure(coverage['overlap_percent'], '%')} · "
                     f"ước tính footprint vuông {measure(coverage['footprint_side_m'], 'm')}, "
                     f"lưới {measure(coverage['grid_m'], 'm')}"
                     if coverage else "Độ phủ và chồng lấp · thiếu mô hình footprint hoặc GPS tìm kiếm.")
        self.summary.setText(
            f"{archive['metadata']['area_name']} · {run['status']} · "
            f"{run['fleet_size']} UAV · {run['scenario_id']}\n"
            f"Hoàn thành tuyến {measure(stats['completion_percent'], '%')} · "
            f"Quãng đường GPS quan sát {measure(stats['distance_m'], 'm')} · "
            f"Thời lượng lượt {measure(stats['duration_s'], 's')}\n{footprint}\n"
            f"Yêu cầu gửi tới worker {stats['command_requests']} · "
            f"Payload ứng dụng {measure(stats['application_payload_bytes'], 'byte')} "
            f"({stats['payload_size_sample_count']} yêu cầu có kích thước) · "
            f"MAVLink trên đường truyền · {MISSING}\n"
            f"Cập nhật setpoint qua SDK {measure(stats['offboard_setpoint_updates'])} · "
            f"Thời gian tính lại tuyến {measure(stats['planner_wall_s'], 's')} · "
            f"CPU tiến trình {measure(stats['planner_cpu_s'], 's')} · "
            f"Năng lượng quan sát {measure(stats['energy_wh_observed'], 'Wh')}"
        )
        self._fill(self.vehicles, [
            (vehicle, measure(data["distance_m"]), measure(data["observed_air_time_s"]),
             measure(data["cte_rms_m"]), data["cte_sample_count"], data["missing_intervals"],
             f"{measure(data['battery_start_percent'])} → {measure(data['battery_last_percent'])}",
             measure(data["energy_wh"]))
            for vehicle, data in stats["vehicles"].items()
        ])
        self._fill(self.allocations, [
            (rec["plan_version"][:8], rec["vehicle_id"], rec["data"]["route"]["group_index"],
             measure(rec["data"]["route"].get("flight_length_m", rec["data"]["route"]["path_length_m"])),
             measure(rec["data"]["route"].get("approach_distance_m")),
             measure(rec["data"]["route"].get("transit_length_m")),
             measure(stats["balance"][rec["plan_version"]]["spread_m"]),
             self._settings(rec["data"]["settings"]))
            for rec in archive["records"] if rec["kind"] == "assignment"
        ])
        self._fill(self.recovery, [
            (measure(row["elapsed_s"]), row.get("stage", "Đang chờ"),
             *(measure(row[key]) for key in ("hold_s", "prepare_s", "restart_s", "total_s")))
            for row in stats["recovery"]
        ])
        self._fill(self.events, [
            (measure(rec["elapsed_s"]), EVENT_NAMES[rec["kind"]], rec["vehicle_id"] or "—",
             (rec["plan_version"] or "—")[:8], self._details(rec["kind"], rec["data"]))
            for rec in archive["records"] if rec["kind"] in EVENT_NAMES
            and not (rec["kind"] == "task" and rec["data"]["event"] == "PROGRESS")
        ])
        self.vehicle.blockSignals(True)
        self.vehicle.clear()
        for vehicle in stats["vehicles"]:
            self.vehicle.addItem(vehicle)
        self.vehicle.blockSignals(False)
        self._show_vehicle()
        self.export_button.setEnabled(True)

    def _show_vehicle(self, *_):
        vehicle = self.vehicle.currentText()
        if self._snapshot is None or not vehicle:
            self.vehicle_summary.clear()
            self.speed_plot.set_series_data({})
            self.cte_plot.set_series_data({})
            return
        _, stats = self._snapshot
        detail = stats["vehicles"][vehicle]
        self.vehicle_summary.setText(
            f"Tiếp cận {measure(detail['phase_distance_m'].get('APPROACH'), 'm')} · "
            f"Tìm kiếm {measure(detail['phase_distance_m'].get('SEARCH'), 'm')} · "
            f"Chặng nối {measure(detail['phase_distance_m'].get('TRANSIT'), 'm')} · "
            f"Về Home {measure(detail['phase_distance_m'].get('RETURN'), 'm')} · "
            f"Khoảng thiếu giữa các mẫu Fresh {measure(detail['gap_s'], 's')}"
        )
        self.speed_plot.set_series_data({
            "Thực tế": detail["actual_speed_series"], "Tham chiếu": detail["desired_speed_series"],
        })
        self.cte_plot.set_series_data({"Sai lệch ngang": detail["cte_series"]})

    @staticmethod
    def _settings(data):
        return (f"{measure(data.get('altitude_agl_m'), 'm AGL')} · "
                f"{measure(data.get('speed_m_s'), 'm/s')} · {data.get('end_action', '—')}")

    @staticmethod
    def _details(kind, data):
        for key in ("message", "evidence", "reason", "action", "stage"):
            if data.get(key):
                return data[key]
        if kind == "planner":
            return f"{measure(data['wall_s'], 's')} · CPU {measure(data['cpu_s'], 's')}"
        if kind == "vehicle_state":
            return " · ".join(f"{key}={value}" for key, value in data.items() if value is not None)
        return data.get("status", "")

    def _export(self):
        if self._snapshot is None:
            return
        archive, metrics = self._snapshot
        default = f"fleet-{archive['summary']['run_id'][:8]}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Xuất nhật ký đội UAV", default, "CSV (*.csv)")
        if path:
            try:
                export_fleet_csv(path, archive, metrics)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Xuất CSV thất bại", str(error))

    def shutdown(self):
        self._token += 1
        self._pool.shutdown(wait=False, cancel_futures=True)
