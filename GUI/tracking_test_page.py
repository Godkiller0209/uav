"""NCTEF offline and SITL Offboard test map page."""

from pathlib import Path

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QVBoxLayout, QWidget
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineView

from .tracking_test_bridge import TrackingTestBridge


PROJECT_DIR = Path(__file__).resolve().parent.parent


class TrackingTestPage(QWidget):
    """Host map UI and route Offboard requests through UavPage's worker."""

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

    def set_drone_client(self, drone_client):
        self.bridge.set_drone_client(drone_client)

    def update_vehicle_state(self, snapshot):
        self.bridge.update_vehicle_state(snapshot)
