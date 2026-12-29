"""Cửa sổ chính và điều hướng giữa các trang của ứng dụng UAV SAR."""

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from flight_logging.flight_logger import FlightLogger
from .map_page import MapPage
from .performance_analysis_page import PerformanceAnalysisPage
from .tracking_test_page import TrackingTestPage
from .uav_page import UavPage
from .fleet_page import FleetPage
from drone.fleet_manager import FleetManager


class GPSMap(QWidget):
    """Khung ứng dụng gồm thanh điều hướng và các trang chức năng."""

    def __init__(self):
        super().__init__()

        self.setWindowTitle("UAV Search & Rescue")
        self.setMinimumSize(1050, 680)
        self.resize(1280, 820)
        self.setStyleSheet(
            "QWidget { background: #081322; color: #edf4ff; "
            "font-family: 'Segoe UI', Arial; }"
        )

        self.flight_logger = FlightLogger()
        self._create_pages()
        self._create_layout()
        self._connect_navigation()
        self.show_map_page()

    def _create_pages(self):
        self.map_page = MapPage(self)
        self.map_view = self.map_page.map_view
        self.bridge = self.map_page.bridge
        self.tracking_test_page = TrackingTestPage(self)
        self.uav_page = UavPage(self)
        self.fleet_manager = FleetManager(
            shared_clients={"uav-1": self.uav_page.drone_client}, parent=self
        )
        self.fleet_manager.fleet_state_changed.connect(
            self._publish_live_fleet_to_map
        )
        self.bridge.set_live_fleet_telemetry(
            self.fleet_manager.fleet_snapshot()
        )
        self.fleet_page = FleetPage(self.fleet_manager, self)
        self.uav_page.drone_client.set_flight_logger(self.flight_logger)
        self.performance_page = PerformanceAnalysisPage(self.flight_logger, self)
        self.tracking_test_page.set_uav_page(self.uav_page)
        self.map_page.set_uav_page(self.uav_page)
        self.uav_page.telemetry_updated.connect(
            self.tracking_test_page.update_vehicle_state
        )
        self.uav_page.connection_state_changed.connect(
            self._update_connection_header
        )
        self.uav_page.telemetry_updated.connect(
            self._publish_live_telemetry_to_map
        )

        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        self.pages.addWidget(self.map_page)
        self.pages.addWidget(self.uav_page)
        self.pages.addWidget(self.fleet_page)
        self.pages.addWidget(self.performance_page)
        self.pages.addWidget(self.tracking_test_page)

    def _create_layout(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        header = QWidget(self)
        header.setFixedHeight(54)
        header.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #0d1a2d, stop:1 #142743); "
            "border-bottom: 1px solid #29415f;"
        )
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(18, 0, 20, 0)
        brand = QLabel("🧭  UAV Search & Rescue")
        brand.setStyleSheet("font-size: 18px; font-weight: 700; border: 0;")
        self.connection_status = QLabel("●  Chưa kết nối UAV")
        self.connection_status.setStyleSheet(
            "color: #d6e3f5; font-size: 13px; border: 0;"
        )
        header_layout.addWidget(brand)
        header_layout.addStretch(1)
        header_layout.addWidget(self.connection_status)
        root_layout.addWidget(header)

        body = QWidget(self)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        sidebar = self._create_sidebar(body)
        body_layout.addWidget(sidebar)
        body_layout.addWidget(self.pages, 1)
        root_layout.addWidget(body, 1)

    def _create_sidebar(self, parent):
        sidebar = QWidget(parent)
        sidebar.setFixedWidth(100)
        sidebar.setStyleSheet(
            "background: #0e1d31; border-right: 1px solid #263d5c;"
        )

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(8, 14, 8, 12)
        layout.setSpacing(7)

        logo = QLabel("🚁\nUAV SAR")
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet(
            "color: #9db0c9; font-size: 13px; font-weight: 700; "
            "line-height: 1.3; border: 0; padding-bottom: 10px;"
        )
        layout.addWidget(logo)

        self.map_nav_button = self._make_nav_button("📍\nBản đồ", sidebar)
        self.uav_nav_button = self._make_nav_button("🚁\nUAV", sidebar)
        self.fleet_nav_button = self._make_nav_button("👥\nĐội UAV", sidebar)
        self.performance_nav_button = self._make_nav_button(
            "📊\nPhân tích", sidebar
        )
        self.tracking_test_nav_button = self._make_nav_button(
            "🧪\nTest NCTEF", sidebar
        )
        layout.addWidget(self.map_nav_button)
        layout.addWidget(self.uav_nav_button)
        layout.addWidget(self.fleet_nav_button)
        layout.addWidget(self.performance_nav_button)

        for label in (
            "▤\nKế hoạch",
            "👥\nPhân nhiệm vụ",
            "▥\nGiám sát",
            "▤\nNhật ký",
            "⚙\nCài đặt",
        ):
            future_button = self._make_nav_button(label, sidebar)
            future_button.setEnabled(False)
            future_button.setStyleSheet(
                "QPushButton { color: #71839b; background: transparent; "
                "border: 1px solid transparent; border-radius: 9px; "
                "font-size: 11px; padding: 7px 4px; }"
            )
            layout.addWidget(future_button)

        layout.addWidget(self.tracking_test_nav_button)
        layout.addStretch(1)
        return sidebar

    @staticmethod
    def _make_nav_button(text, parent):
        button = QPushButton(text, parent)
        button.setCheckable(True)
        button.setMinimumHeight(48)
        button.setStyleSheet(
            "QPushButton { color: #c5d2e4; background: transparent; "
            "border: 1px solid transparent; border-radius: 9px; "
            "font-size: 12px; padding: 7px 4px; }"
            "QPushButton:hover { background: #172a45; }"
            "QPushButton:checked { color: white; border-color: #1769d2; "
            "background: #1769d2; font-weight: 700; }"
        )
        return button

    def _connect_navigation(self):
        self.map_nav_button.clicked.connect(self.show_map_page)
        self.uav_nav_button.clicked.connect(self.show_uav_page)
        self.fleet_nav_button.clicked.connect(self.show_fleet_page)
        self.tracking_test_nav_button.clicked.connect(
            self.show_tracking_test_page
        )
        self.performance_nav_button.clicked.connect(self.show_performance_page)

    def show_map_page(self):
        self.pages.setCurrentWidget(self.map_page)
        self.map_nav_button.setChecked(True)
        self.uav_nav_button.setChecked(False)
        self.fleet_nav_button.setChecked(False)
        self.tracking_test_nav_button.setChecked(False)
        self.performance_nav_button.setChecked(False)
        QTimer.singleShot(
            100,
            lambda: self.map_view.page().runJavaScript(
                "if (window.invalidateMapSize) window.invalidateMapSize();"
            ),
        )

    def show_uav_page(self):
        self.pages.setCurrentWidget(self.uav_page)
        self.map_nav_button.setChecked(False)
        self.uav_nav_button.setChecked(True)
        self.fleet_nav_button.setChecked(False)
        self.tracking_test_nav_button.setChecked(False)
        self.performance_nav_button.setChecked(False)

    def show_tracking_test_page(self):
        self.pages.setCurrentWidget(self.tracking_test_page)
        self.map_nav_button.setChecked(False)
        self.uav_nav_button.setChecked(False)
        self.tracking_test_nav_button.setChecked(True)
        self.performance_nav_button.setChecked(False)
        self.fleet_nav_button.setChecked(False)
        QTimer.singleShot(
            100,
            lambda: self.tracking_test_page.map_view.page().runJavaScript(
                "if (window.invalidateMapSize) window.invalidateMapSize();"
            ),
        )

    def show_performance_page(self):
        self.pages.setCurrentWidget(self.performance_page)
        self.map_nav_button.setChecked(False)
        self.uav_nav_button.setChecked(False)
        self.tracking_test_nav_button.setChecked(False)
        self.performance_nav_button.setChecked(True)
        self.fleet_nav_button.setChecked(False)
        self.performance_page.refresh()

    def show_fleet_page(self):
        self.pages.setCurrentWidget(self.fleet_page)
        self.map_nav_button.setChecked(False)
        self.uav_nav_button.setChecked(False)
        self.fleet_nav_button.setChecked(True)
        self.tracking_test_nav_button.setChecked(False)
        self.performance_nav_button.setChecked(False)
        QTimer.singleShot(
            100,
            lambda: self.fleet_page.map_view.page().runJavaScript(
                "if (window.invalidateFleetMapSize) window.invalidateFleetMapSize();"
            ),
        )

    def _update_connection_header(self, connected, message):
        self.connection_status.setText(
            f"●  {'UAV kết nối' if connected else 'Chưa kết nối UAV'}"
        )
        self.connection_status.setToolTip(message)
        color = "#81c784" if connected else "#d6e3f5"
        self.connection_status.setStyleSheet(
            f"color: {color}; font-size: 13px; border: 0;"
        )

    def _publish_live_telemetry_to_map(self, snapshot):
        self.bridge.set_live_uav_telemetry(snapshot)

    def _publish_live_fleet_to_map(self, snapshots):
        self.bridge.set_live_fleet_telemetry(snapshots)

    def closeEvent(self, event):
        airborne = list(
            self.fleet_manager.connected_airborne_labels(exclude_vehicle_ids={"uav-1"})
        )
        telemetry = self.uav_page._telemetry_snapshot
        if telemetry.get("in_air") is True:
            airborne.insert(
                0,
                "UAV 1" if telemetry.get("connected") else
                "UAV 1 (lần cuối ghi nhận đang bay)",
            )
        if airborne:
            answer = QMessageBox.warning(
                self,
                "UAV đang bay",
                "Telemetry đang hoặc lần cuối ghi nhận các UAV này đang bay: "
                + ", ".join(airborne)
                + ". Đóng ứng dụng sẽ ngắt kênh giám sát; PX4 sẽ tự xử lý theo "
                "failsafe đã cấu hình. Bạn có chắc muốn đóng không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        if self.uav_page.drone_client.isRunning():
            self.uav_page.drone_client.stop_worker()
        self.fleet_manager.shutdown()
        self.flight_logger.close()
        event.accept()
