"""Setup and one-line tracking page for offline NCTEF and SITL control."""

from pathlib import Path

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QVBoxLayout, QWidget
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineView

from .tracking_test_bridge import TrackingTestBridge


PROJECT_DIR = Path(__file__).resolve().parent.parent


class TrackingTestPage(QWidget):
    """Host map UI and route tracking through UavPage's existing worker."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.map_view = QWebEngineView(self)
        self.bridge = TrackingTestBridge()
        self.channel = QWebChannel(self.map_view.page())
        self.channel.registerObject("trackingTestBridge", self.bridge)
        self.map_view.page().setWebChannel(self.channel)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.map_view)

        html_path = PROJECT_DIR / "assets" / "tracking_test.html"
        self.map_view.load(QUrl.fromLocalFile(str(html_path)))

    def set_uav_page(self, uav_page):
        self.bridge.set_uav_page(uav_page)
        uav_page.takeoff_altitude.valueChanged.connect(
            self.bridge.update_takeoff_altitude
        )
        self.bridge.update_takeoff_altitude(
            uav_page.tracking_takeoff_altitude_m()
        )

    def update_vehicle_state(self, snapshot):
        self.bridge.update_vehicle_state(snapshot)
