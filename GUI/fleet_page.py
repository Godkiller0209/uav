"""Fleet overview and the detail panel for the selected UAV."""

import json
import math

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QStackedWidget,
    QVBoxLayout, QWidget,
)

from swarm.route_partition import waypoint_readiness_issues
from .uav_page import UavPage


class FleetVehicleCard(QWidget):
    """Show telemetry at a glance with a stable height for the vehicle list."""

    def __init__(self, config):
        super().__init__()
        self.setObjectName("fleetVehicleCard")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._color = config.marker_color
        self._warning_text = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 10, 9)
        layout.setSpacing(4)
        title_row = QHBoxLayout()
        title = self._label(config.label)
        title.setStyleSheet(
            f"background: transparent; color: {self._color};"
            " font-size: 14px; font-weight: 700;"
        )
        title_row.addWidget(title, 1)
        self.selection_label = self._label("Đang chọn")
        self.selection_label.setStyleSheet(
            "color: #edf4ff; background: #27415e; border-radius: 4px;"
            "padding: 2px 5px; font-size: 11px; font-weight: 700;"
        )
        badge_policy = self.selection_label.sizePolicy()
        badge_policy.setRetainSizeWhenHidden(True)
        self.selection_label.setSizePolicy(badge_policy)
        title_row.addWidget(self.selection_label)
        layout.addLayout(title_row)

        self.identity = self._label()
        self.connection = self._label()
        self.position = self._label()
        self.altitude_battery = self._label()
        self.flight = self._label()
        self.readiness = self._label()
        self.warning = self._label()
        # Reserve space for one line so temporary errors cannot shift the list.
        self.warning.setMinimumHeight(self.warning.fontMetrics().height())
        self.warning.setStyleSheet("background: transparent; color: #ff8a80;")
        for label in (
            self.identity, self.connection, self.position, self.altitude_battery,
            self.flight, self.readiness, self.warning,
        ):
            layout.addWidget(label)
        self.set_selected(False)

    @staticmethod
    def _label(text=""):
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setStyleSheet("background: transparent; color: #d6e4f5;")
        label.setMinimumHeight(label.fontMetrics().height())
        return label

    def set_selected(self, selected):
        # Keep the badge's space fixed when switching cards.
        self.selection_label.setVisible(selected)
        background = "#182f4b" if selected else "#0e1d30"
        outline = self._color if selected else "#29415f"
        self.setStyleSheet(
            f"QWidget#fleetVehicleCard {{ background: {background};"
            f" border: 1px solid {outline}; border-left: 4px solid {self._color};"
            " border-radius: 8px; }"
        )

    @staticmethod
    def _number(value, decimals=1):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            return "—"
        return f"{value:.{decimals}f}"

    def update_snapshot(self, snapshot, connection, issues):
        actual_id = snapshot.get("system_id")
        expected_id = snapshot["expected_system_id"]
        system = f"dự kiến {expected_id}" if actual_id is None else str(actual_id)
        if actual_id is not None and actual_id != expected_id:
            system += f" (dự kiến {expected_id})"
        self.identity.setText(f"System ID {system}")

        freshness = "Fresh" if snapshot.get("telemetry_stale") is False else "Stale"
        if snapshot.get("connected") is not True and snapshot.get("telemetry_age_s") is None:
            freshness = "Chưa có telemetry"
        elif snapshot.get("connected") is not True:
            freshness = "Stale"
        self.connection.setText(f"{connection} · {freshness}")
        lat = self._number(snapshot.get("lat"), 7)
        lon = self._number(snapshot.get("lon"), 7)
        self.position.setText(f"GPS {lat}, {lon}" if "—" not in (lat, lon) else "GPS —")
        altitude = self._number(snapshot.get("relative_altitude_m"))
        battery = self._number(snapshot.get("battery_percent"), 0)
        altitude = f"{altitude} m AGL" if altitude != "—" else altitude
        battery = f"{battery}%" if battery != "—" else battery
        self.altitude_battery.setText(f"Cao {altitude} · Pin {battery}")
        mode = snapshot.get("flight_mode") or "—"
        in_air = snapshot.get("in_air")
        flight_status = "Đang bay" if in_air is True else "Mặt đất" if in_air is False else "—"
        self.flight.setText(f"Mode {mode} · {flight_status}")
        readiness = "Chưa sẵn sàng nhận nhóm" if issues else "Sẵn sàng nhận nhóm"
        if self.readiness.text() != readiness:
            self.readiness.setText(readiness)
            color = "#ff8a80" if issues else "#67e8a5"
            self.readiness.setStyleSheet(
                f"background: transparent; color: {color}; font-weight: 700;"
            )

        # The detail panel shows all readiness reasons.
        warning = ""
        if issues and (snapshot.get("connected") is True
                         or snapshot.get("connection_status") in {"ERROR", "IDENTITY_MISMATCH"}):
            warning = next((issue for issue in issues if issue.startswith("PX4 ")), issues[0])
        if self._warning_text != warning:
            self._warning_text = warning
            self._update_warning()

    def _update_warning(self):
        self.warning.setText(self.warning.fontMetrics().elidedText(
            self._warning_text, Qt.ElideRight, max(0, self.width() - 22)
        ))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_warning()


class FleetPage(QWidget):
    def __init__(self, fleet_manager, parent=None):
        super().__init__(parent)
        self.fleet_manager = fleet_manager
        self._panels = {}
        self._items = {}
        self._trajectory_algorithm = "waypoints"
        self._route_partition = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)
        overview = QVBoxLayout()
        title = QLabel("Đội UAV")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        overview.addWidget(title)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        overview.addWidget(self.summary)
        self.vehicle_list = QListWidget()
        self.vehicle_list.setMinimumWidth(255)
        self.vehicle_list.setMaximumWidth(285)
        self.vehicle_list.setSpacing(4)
        self.vehicle_list.setStyleSheet(
            "QListWidget { background: #0b1728; border: 0; }"
            "QListWidget::item:selected { background: transparent; }"
        )
        overview.addWidget(self.vehicle_list, 1)
        root.addLayout(overview)

        self.details = QStackedWidget()
        root.addWidget(self.details, 1)
        for config in fleet_manager.configs:
            vehicle_id = config.vehicle_id
            panel = UavPage(
                config=config,
                client=fleet_manager.client_for(vehicle_id),
                single_uav_mission=vehicle_id == "uav-1",
            )
            self._panels[vehicle_id] = panel
            self.details.addWidget(panel)
            item = QListWidgetItem()
            card = FleetVehicleCard(config)
            item.setSizeHint(card.sizeHint())
            self.vehicle_list.addItem(item)
            self.vehicle_list.setItemWidget(item, card)
            self._items[vehicle_id] = (item, card)

        self.vehicle_list.currentItemChanged.connect(self._select_vehicle)
        self.vehicle_list.setCurrentRow(0)
        fleet_manager.vehicle_state_changed.connect(self._update_vehicle)
        fleet_manager.fleet_state_changed.connect(self._update_summary)
        snapshots = fleet_manager.fleet_snapshot()
        for snapshot in snapshots:
            self._update_vehicle(snapshot["vehicle_id"], snapshot)
        self._update_summary(snapshots)

    def panel_for(self, vehicle_id):
        return self._panels[vehicle_id]

    def showEvent(self, event):
        super().showEvent(event)
        snapshots = self.fleet_manager.fleet_snapshot()
        for snapshot in snapshots:
            self._update_vehicle(snapshot["vehicle_id"], snapshot)
        self._update_summary(snapshots)

    def _select_vehicle(self, current, previous):
        for item, selected in ((previous, False), (current, True)):
            if item is not None:
                card = self.vehicle_list.itemWidget(item)
                if card is not None:
                    card.set_selected(selected)
        if current is not None:
            self.details.setCurrentIndex(self.vehicle_list.row(current))

    def _update_vehicle(self, vehicle_id, snapshot):
        if not self.isVisible():
            return
        issues = waypoint_readiness_issues(snapshot)
        connected = snapshot.get("connected") is True
        status = snapshot.get("connection_status")
        if status == "CONNECTING":
            caption = "Đang kết nối"
        elif status == "DISCONNECTING":
            caption = "Đang ngắt kết nối"
        elif status in {"ERROR", "IDENTITY_MISMATCH"}:
            caption = "Lỗi kết nối"
        elif not connected:
            caption = "Chưa kết nối"
        else:
            caption = "Đã kết nối"

        item, card = self._items[vehicle_id]
        card.update_snapshot(snapshot, caption, issues)
        accessible_text = f"{snapshot['label']} · {caption} · {card.readiness.text()}"
        if item.data(Qt.AccessibleTextRole) != accessible_text:
            item.setData(Qt.AccessibleTextRole, accessible_text)
        tooltip = "\n".join(issues)
        if item.toolTip() != tooltip:
            item.setToolTip(tooltip)

        readiness = self.panel_for(vehicle_id).readiness_label
        detail = (
            "Chưa sẵn sàng nhận nhóm · " + " · ".join(issues)
            if issues else "Sẵn sàng nhận nhóm"
        )
        if readiness.text() != detail:
            readiness.setText(detail)
            readiness.setStyleSheet(
                "color: #ff8a80; font-weight: 700;" if issues
                else "color: #67e8a5; font-weight: 700;"
            )

    def _update_summary(self, snapshots):
        if not self.isVisible():
            return
        connected = sum(state.get("connected") is True for state in snapshots)
        ready = sum(not waypoint_readiness_issues(state) for state in snapshots)
        self.summary.setText(
            f"{connected}/{len(snapshots)} kết nối · {ready} sẵn sàng nhận nhóm"
        )

    def set_trajectory_algorithm(self, algorithm):
        self._trajectory_algorithm = algorithm
        self._show_route_partition()

    def update_route_partition(self, partition_json):
        self._route_partition = json.loads(partition_json) or {}
        self._show_route_partition()

    def _show_route_partition(self):
        partition = self._route_partition
        if partition.get("algorithm") != self._trajectory_algorithm:
            partition = {}
        groups = {group["vehicle_id"]: group for group in partition.get("partitions", [])}
        for vehicle_id, panel in self._panels.items():
            panel.set_assignment_algorithm(self._trajectory_algorithm)
            panel.show_assignment(partition, groups.get(vehicle_id))
