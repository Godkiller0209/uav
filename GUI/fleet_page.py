"""Read-only fleet connection, telemetry, and map monitoring page."""

import json
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from PyQt5.QtWebEngineWidgets import QWebEngineView

from swarm.route_partition import waypoint_readiness_issues


PROJECT_DIR = Path(__file__).resolve().parent.parent


class FleetPage(QWidget):
    """Show one independent connection card and map marker per UAV."""

    def __init__(self, fleet_manager, parent=None):
        super().__init__(parent)
        self.setObjectName("fleetPage")
        self.fleet_manager = fleet_manager
        self._states = {
            state["vehicle_id"]: state
            for state in fleet_manager.fleet_snapshot()
        }
        self._cards = {}
        self._map_loaded = False

        self.setStyleSheet(
            "QWidget#fleetPage { background: #0d1b2e; }"
            "QGroupBox { border: 1px solid #29415f; border-radius: 8px; "
            "margin-top: 10px; padding: 9px; font-weight: 700; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; "
            "padding: 0 5px; }"
            "QPushButton { background: #1a2d48; border: 1px solid #385474; "
            "border-radius: 6px; padding: 7px 10px; }"
            "QPushButton:hover:enabled { background: #233b5d; }"
            "QPushButton:disabled { color: #71839b; background: #142238; }"
            "QLabel { color: #edf4ff; }"
        )

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        self.map_view = QWebEngineView(self)
        self.map_view.setObjectName("fleetMapView")
        self.map_view.loadFinished.connect(self._on_map_loaded)
        root.addWidget(self.map_view, 3)

        side_panel = QWidget(self)
        side_panel.setObjectName("fleetSidePanel")
        side_panel.setStyleSheet(
            "QWidget#fleetSidePanel { background: #11223a; "
            "border: 1px solid #263d5c; border-radius: 9px; }"
        )
        side_layout = QVBoxLayout(side_panel)
        side_layout.setContentsMargins(12, 12, 12, 12)
        side_layout.setSpacing(8)

        title = QLabel("Fleet · Giám sát đội UAV", side_panel)
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        side_layout.addWidget(title)
        subtitle = QLabel(
            "M2 · Kết nối và telemetry chỉ đọc · Không gửi lệnh bay",
            side_panel,
        )
        subtitle.setStyleSheet("color: #9db0c9; font-size: 11px;")
        side_layout.addWidget(subtitle)

        self.summary_label = QLabel(side_panel)
        self.summary_label.setWordWrap(True)
        side_layout.addWidget(self.summary_label)

        self.scroll_area = QScrollArea(side_panel)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.NoFrame)
        side_layout.addWidget(self.scroll_area, 1)

        self._cards_host = QWidget()
        cards_layout = QVBoxLayout(self._cards_host)
        cards_layout.setContentsMargins(2, 2, 2, 8)
        cards_layout.setSpacing(8)
        for config in fleet_manager.configs:
            card, fields = self._create_vehicle_card(config)
            self._cards[config.vehicle_id] = fields
            cards_layout.addWidget(card)
        cards_layout.addStretch(1)
        self.scroll_area.setWidget(self._cards_host)

        root.addWidget(side_panel, 2)

        fleet_manager.vehicle_state_changed.connect(self._on_vehicle_state)
        self._refresh_all()
        self.map_view.load(QUrl.fromLocalFile(
            str(PROJECT_DIR / "assets" / "fleet_map.html")
        ))

    def _create_vehicle_card(self, config):
        card = QGroupBox(config.label, self)
        card.setStyleSheet(
            "QGroupBox { border-left: 4px solid "
            f"{config.marker_color}; }}"
        )
        layout = QVBoxLayout(card)

        uri_label = QLabel(config.connection_uri, card)
        uri_label.setTextFormat(Qt.PlainText)
        uri_label.setStyleSheet("color: #9db0c9; font-size: 11px;")
        layout.addWidget(uri_label)

        status_label = QLabel("Chưa kết nối", card)
        status_label.setWordWrap(True)
        status_label.setTextFormat(Qt.PlainText)
        layout.addWidget(status_label)

        readiness_label = QLabel(card)
        readiness_label.setWordWrap(True)
        readiness_label.setTextFormat(Qt.PlainText)
        layout.addWidget(readiness_label)

        details = QFormLayout()
        details.setLabelAlignment(Qt.AlignLeft)
        value_labels = {}
        for key, caption in (
            ("system_id", "System ID"),
            ("gps", "GPS"),
            ("altitude", "Độ cao tương đối"),
            ("velocity", "Vận tốc NED"),
            ("heading", "Heading"),
            ("battery", "Pin"),
            ("flight", "Mode / trạng thái"),
            ("health", "GPS / health"),
            ("px4_status", "PX4 status gần nhất"),
            ("freshness", "Freshness"),
        ):
            label = QLabel("—", card)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet("font-weight: 400; color: #d4e0ef;")
            details.addRow(caption + ":", label)
            value_labels[key] = label
        layout.addLayout(details)

        actions = QHBoxLayout()
        connect_button = QPushButton("Kết nối", card)
        disconnect_button = QPushButton("Ngắt kết nối", card)
        # Mouse clicks should not move focus into the scrolling panel. Keep
        # Tab/Space navigation available for keyboard users.
        for button in (connect_button, disconnect_button):
            button.setFocusPolicy(Qt.TabFocus)
        connect_button.clicked.connect(
            lambda _checked=False, vehicle_id=config.vehicle_id:
                self.fleet_manager.connect_vehicle(vehicle_id)
        )
        disconnect_button.clicked.connect(
            lambda _checked=False, vehicle_id=config.vehicle_id:
                self._request_disconnect(vehicle_id)
        )
        actions.addWidget(connect_button)
        actions.addWidget(disconnect_button)
        layout.addLayout(actions)

        value_labels["status"] = status_label
        value_labels["readiness"] = readiness_label
        value_labels["card"] = card
        value_labels["connect_button"] = connect_button
        value_labels["disconnect_button"] = disconnect_button
        return card, value_labels

    def _request_disconnect(self, vehicle_id):
        snapshot = self.fleet_manager.snapshot_for(vehicle_id)
        if snapshot.get("in_air") is True:
            answer = QMessageBox.warning(
                self,
                "UAV đang bay",
                f"{snapshot.get('label', vehicle_id)} đang hoặc lần cuối được ghi "
                "nhận đang bay. Ngắt MAVSDK sẽ dừng giám sát và có thể kết thúc "
                "luồng điều khiển đang dùng chung client. Bạn có chắc muốn ngắt?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.fleet_manager.disconnect_vehicle(vehicle_id)

    @staticmethod
    def _number(value, digits=1, suffix=""):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "—"
        return f"{value:.{digits}f}{suffix}"

    @staticmethod
    def _vector(snapshot, north_key, east_key, down_key):
        north = FleetPage._number(snapshot.get(north_key), suffix=" m/s")
        east = FleetPage._number(snapshot.get(east_key), suffix=" m/s")
        down = FleetPage._number(snapshot.get(down_key), suffix=" m/s")
        if north == east == down == "—":
            return "—"
        return f"N {north} · E {east} · D {down}"

    def _on_vehicle_state(self, vehicle_id, snapshot):
        scrollbar = self.scroll_area.verticalScrollBar()
        scroll_top = scrollbar.value()
        anchor = next(
            (fields["card"] for fields in self._cards.values()
             if fields["card"].geometry().bottom() >= scroll_top),
            None,
        ) if scroll_top else None
        anchor_top = anchor.y() if anchor is not None else 0
        self._states[vehicle_id] = dict(snapshot)
        self._update_card(vehicle_id)
        self._update_summary()
        if anchor is not None:
            # Wrapped warnings can resize cards above the visible one.
            self._cards_host.layout().activate()
            scrollbar.setValue(scroll_top + anchor.y() - anchor_top)
        self._update_map()

    def _refresh_all(self):
        for vehicle_id in self._states:
            self._update_card(vehicle_id)
        self._update_summary()
        self._update_map()

    def _update_card(self, vehicle_id):
        fields = self._cards.get(vehicle_id)
        snapshot = self._states.get(vehicle_id)
        if fields is None or snapshot is None:
            return

        connection_status = snapshot.get("connection_status", "DISCONNECTED")
        connected = snapshot.get("connected") is True
        fresh = connected and snapshot.get("telemetry_stale") is False
        identity = snapshot.get("identity_status", "WAITING")
        expected_id = snapshot.get("expected_system_id")
        actual_id = snapshot.get("system_id")

        if connection_status == "IDENTITY_MISMATCH":
            status_text = snapshot.get("connection_message", "System ID không khớp.")
            status_color = "#ff7676"
        elif connection_status == "ERROR":
            status_text = snapshot.get("connection_message", "Kết nối lỗi.")
            status_color = "#ff7676"
        elif connection_status == "CONNECTING":
            status_text = snapshot.get("connection_message", "Đang kết nối…")
            status_color = "#fbbf24"
        elif connection_status == "DISCONNECTING":
            status_text = "Đang ngắt kết nối…"
            status_color = "#fbbf24"
        elif fresh and identity == "OK":
            status_text = "Kết nối · Telemetry Fresh · System ID đúng"
            status_color = "#67e8a5"
        elif connected:
            status_text = "Đã kết nối, đang chờ telemetry hoặc System ID"
            status_color = "#fbbf24"
        else:
            status_text = snapshot.get("connection_message", "Chưa kết nối UAV.")
            status_color = "#aab8ca"

        fields["status"].setText(status_text)
        status_style = f"color: {status_color}; font-weight: 700;"
        if fields["status"].styleSheet() != status_style:
            fields["status"].setStyleSheet(status_style)

        issues = waypoint_readiness_issues(snapshot)
        readiness = fields["readiness"]
        readiness.setText(
            "Chưa sẵn sàng nhận nhóm Waypoints · " + " · ".join(issues)
            if issues else "Sẵn sàng nhận nhóm Waypoints"
        )
        readiness_style = (
            "color: #ff7676; font-weight: 700;" if issues
            else "color: #67e8a5; font-weight: 700;"
        )
        if readiness.styleSheet() != readiness_style:
            readiness.setStyleSheet(readiness_style)

        if actual_id is None:
            system_id = f"chờ (dự kiến {expected_id})"
        elif identity == "MISMATCH":
            system_id = f"{actual_id} · sai, dự kiến {expected_id}"
        else:
            system_id = f"{actual_id} · đúng"
        fields["system_id"].setText(system_id)

        latitude = snapshot.get("lat")
        longitude = snapshot.get("lon")
        if isinstance(latitude, (int, float)) and isinstance(longitude, (int, float)):
            fields["gps"].setText(f"{latitude:.7f}, {longitude:.7f}")
        else:
            fields["gps"].setText("—")

        fields["altitude"].setText(
            self._number(snapshot.get("relative_altitude_m"), suffix=" m AGL")
        )
        fields["velocity"].setText(self._vector(
            snapshot, "velocity_north_m_s", "velocity_east_m_s",
            "velocity_down_m_s"
        ))
        fields["heading"].setText(
            self._number(snapshot.get("heading_deg"), suffix="°")
        )
        fields["battery"].setText(
            self._number(snapshot.get("battery_percent"), suffix="%")
        )

        armed = snapshot.get("armed")
        in_air = snapshot.get("in_air")
        flight_mode = snapshot.get("flight_mode") or "—"
        armed_text = "Armed" if armed is True else "Disarmed" if armed is False else "—"
        air_text = "In Air" if in_air is True else "Landed" if in_air is False else "—"
        fields["flight"].setText(f"{flight_mode} · {armed_text} · {air_text}")

        health_parts = []
        gps_fix = snapshot.get("gps_fix")
        satellites = snapshot.get("gps_satellites")
        if gps_fix:
            health_parts.append(str(gps_fix))
        if isinstance(satellites, int):
            health_parts.append(f"{satellites} vệ tinh")
        for caption, key in (
            ("Global", "health_global_ok"),
            ("Local", "health_local_ok"),
            ("Home", "health_home_ok"),
        ):
            value = snapshot.get(key)
            if value is not None:
                health_parts.append(
                    f"{caption} {'OK' if value else 'Chưa đạt'}"
                )
        fields["health"].setText(" · ".join(health_parts) if health_parts else "—")
        px4_status = snapshot.get("px4_status_text")
        px4_severity = snapshot.get("px4_status_severity")
        if px4_status:
            fields["px4_status"].setText(
                f"{px4_severity}: {px4_status}" if px4_severity else str(px4_status)
            )
        else:
            fields["px4_status"].setText("—")

        age = snapshot.get("telemetry_age_s")
        freshness = "Fresh" if fresh else (
            "Stale" if connected or age is not None else "Chưa nhận"
        )
        if isinstance(age, (int, float)):
            freshness += f" · {age:.1f} s"
        fields["freshness"].setText(freshness)
        button_states = {
            "connect_button": connection_status in {"DISCONNECTED", "ERROR"}
            and not connected,
            "disconnect_button": connected
            or connection_status in {"CONNECTING", "IDENTITY_MISMATCH"},
        }
        for name, enabled in button_states.items():
            button = fields[name]
            if not enabled and button.hasFocus():
                # Otherwise Qt may focus another card and scroll it into view.
                self.scroll_area.setFocus(Qt.OtherFocusReason)
            button.setEnabled(enabled)

    def _update_summary(self):
        states = tuple(self._states.values())
        total = len(states)
        connected = sum(state.get("connected") is True for state in states)
        fresh = sum(
            state.get("connected") is True
            and state.get("telemetry_stale") is False
            and state.get("identity_status") == "OK"
            for state in states
        )
        self.summary_label.setText(
            f"{connected}/{total} kết nối · {fresh}/{total} telemetry Fresh "
            "và System ID khớp"
        )

    def _on_map_loaded(self, success):
        self._map_loaded = bool(success)
        if self._map_loaded:
            self._update_map()

    def _update_map(self):
        if not self._map_loaded:
            return
        states_json = json.dumps(
            list(self._states.values()), ensure_ascii=False, allow_nan=False
        )
        self.map_view.page().runJavaScript(
            f"if (window.setFleetStates) window.setFleetStates({states_json});"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._map_loaded:
            self.map_view.page().runJavaScript(
                "if (window.invalidateFleetMapSize) window.invalidateFleetMapSize();"
            )
