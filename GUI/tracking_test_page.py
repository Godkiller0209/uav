"""Offline NCTEF map page with an isolated, read-only algorithm bridge."""

from pathlib import Path

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QVBoxLayout, QWidget
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineView

from .tracking_test_bridge import TrackingTestBridge


PROJECT_DIR = Path(__file__).resolve().parent.parent


class TrackingTestPage(QWidget):
    """Host the offline test map; it has no DroneClient or MAVSDK access."""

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
