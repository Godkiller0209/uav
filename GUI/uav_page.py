"""Trang quản lý một UAV, Telemetry thật và Mission MAVSDK."""

from copy import deepcopy
from datetime import datetime
import json
import math

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from drone.drone_client import (
    DEFAULT_CONNECTION_URI,
    MAX_MANUAL_TAKEOFF_ALTITUDE_M,
    TELEMETRY_STALE_TIMEOUT_S,
    DroneClient,
)
from drone.offboard_service import MAX_HORIZONTAL_SPEED_M_S
from mission.mission_service import (
    DEFAULT_ALTITUDE_M,
    DEFAULT_SPEED_M_S,
    MAX_RELATIVE_ALTITUDE_M,
    MAX_WAYPOINT_SPEED_M_S,
    apply_default_settings,
    load_latest_route,
    load_search_areas,
    mission_signature,
    validate_mission,
)


class UavPage(QWidget):
    """Bảng chi tiết của một UAV trong Đội UAV."""

    connection_state_changed = pyqtSignal(bool, str)
    telemetry_updated = pyqtSignal(dict)
    mission_workflow_changed = pyqtSignal(str)

    def __init__(self, parent=None, *, config=None, client=None,
                 single_uav_mission=True):
        super().__init__(parent)
        self.vehicle_label = config.label if config else "UAV 1"
        self.expected_system_id = config.expected_system_id if config else None
        self.default_connection_uri = (
            config.connection_uri if config else DEFAULT_CONNECTION_URI
        )
        self._owns_client = client is None
        self._single_uav_mission = single_uav_mission
        self.setObjectName("uavPage")
        self.setStyleSheet(
            "QWidget#uavPage { background: #0d1b2e; }"
            "QGroupBox { border: 1px solid #29415f; border-radius: 8px; "
            "margin-top: 10px; padding: 10px; font-weight: 700; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 10px; "
            "padding: 0 5px; }"
            "QLineEdit, QDoubleSpinBox, QComboBox { background: #0d1a2c; "
            "border: 1px solid #304969; border-radius: 5px; padding: 6px; }"
            "QListWidget, QPlainTextEdit { background: #0b1728; "
            "border: 1px solid #263d5c; border-radius: 6px; }"
            "QPushButton { background: #1a2d48; border: 1px solid #385474; "
            "border-radius: 6px; padding: 7px 10px; }"
            "QPushButton:hover:enabled { background: #233b5d; }"
            "QPushButton:disabled { color: #71839b; background: #142238; }"
        )

        self._connected = False
        self._connecting = False
        self._disconnecting = False
        self._sitl_control_confirmed = False
        self._telemetry_snapshot = {"connected": False}
        self._route_data = None
        self._mission_definition = None
        self._search_areas = []
        self._action_list_built = False
        self._mission_plan_ready = False
        self._mission_validated = False
        self._mission_uploaded = False
        self._uploaded_signature = None
        self._pending_plan_signature = None
        self._map_auto_start_pending = False
        self._map_auto_start_warnings = ()
        self._last_validation_warnings = ()
        self._mission_execution_active = False
        self._mission_execution_paused = False
        self._mission_start_pending = False
        self._current_card = None
        self._last_mission_workflow = None

        self._create_ui()
        self._connect_signals()

        self.drone_client = client if client is not None else DroneClient(self)
        self._connect_drone_signals()
        if self._owns_client:
            self.drone_client.start()
        self._refresh_controls()

    def _create_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        title = QLabel(f"{self.vehicle_label} · PX4 SITL")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        root.addWidget(title)
        root.addWidget(self._create_connection_group())

        self.readiness_label = QLabel("Chưa sẵn sàng nhận nhóm")
        self.readiness_label.setTextFormat(Qt.PlainText)
        self.readiness_label.setWordWrap(True)
        root.addWidget(self.readiness_label)

        tabs = QTabWidget()
        self.mission_setup = self._create_assignment_setup_group()
        tabs.addTab(self._scroll_panel(
            self._create_telemetry_group(), self._create_manual_controls_group(),
            self.mission_setup,
        ), "Giám sát và điều khiển")
        if self._single_uav_mission:
            tabs.addTab(
                self._scroll_panel(self._create_mission_group()), "Mission đơn UAV 1"
            )
        tabs.addTab(self._scroll_panel(self._create_log_group()), "Nhật ký")
        root.addWidget(tabs, 1)

    @staticmethod
    def _scroll_panel(*sections):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        for section in sections:
            layout.addWidget(section)
        layout.addStretch()
        scroll.setWidget(content)
        return scroll

    def _create_assignment_setup_group(self):
        group = QGroupBox("Mission · Cấu hình nhóm nhiệm vụ")
        layout = QFormLayout(group)
        self.assignment_summary = QLabel("Chưa có nhóm được giao. Tạo tuyến ở trang Bản đồ.")
        self.assignment_summary.setTextFormat(Qt.PlainText)
        self.assignment_summary.setWordWrap(True)
        layout.addRow(self.assignment_summary)

        self.assignment_method = QComboBox()
        self.assignment_method.addItem("Waypoints", "waypoints")
        self.assignment_method.addItem("Xoắn ốc đa giác offset", "polygonal_spiral")
        self.assignment_method.addItem("Archimedean Spiral", "archimedean_spiral")
        self.assignment_method.setEnabled(False)
        layout.addRow("Cấu hình cho", self.assignment_method)
        self.waypoint_group_settings = QWidget()
        waypoint_form = QFormLayout(self.waypoint_group_settings)
        waypoint_form.setContentsMargins(0, 0, 0, 0)
        self.waypoint_group_altitude = self._make_spin_box(
            1, MAX_RELATIVE_ALTITUDE_M, 3, 0.5
        )
        self.waypoint_group_speed = self._make_spin_box(
            0.5, MAX_WAYPOINT_SPEED_M_S, DEFAULT_SPEED_M_S, 0.5
        )
        self.waypoint_group_end_action = self._group_end_action_combo()
        waypoint_form.addRow("Độ cao nhiệm vụ AGL (m)", self.waypoint_group_altitude)
        waypoint_form.addRow("Tốc độ (m/s)", self.waypoint_group_speed)
        waypoint_form.addRow("Khi hoàn tất", self.waypoint_group_end_action)
        layout.addRow(self.waypoint_group_settings)

        self.spiral_group_settings = QWidget()
        spiral_form = QFormLayout(self.spiral_group_settings)
        spiral_form.setContentsMargins(0, 0, 0, 0)
        self.spiral_group_altitude = self._make_spin_box(1, 100, 3, 0.5)
        self.spiral_group_speed = self._make_spin_box(
            0.1, MAX_HORIZONTAL_SPEED_M_S, DEFAULT_SPEED_M_S, 0.1
        )
        self.spiral_group_gain = self._make_spin_box(0, 100, 0.3, 0.1)
        self.spiral_group_end_action = self._group_end_action_combo()
        spiral_form.addRow("Độ cao nhiệm vụ AGL (m)", self.spiral_group_altitude)
        spiral_form.addRow("Vận tốc tham chiếu V_ref (m/s)", self.spiral_group_speed)
        spiral_form.addRow("Hệ số k_e (m⁻¹)", self.spiral_group_gain)
        spiral_form.addRow("Khi hoàn tất", self.spiral_group_end_action)
        layout.addRow(self.spiral_group_settings)
        self.assignment_method.currentIndexChanged.connect(self._show_assignment_settings)
        self._show_assignment_settings()

        note = QLabel("Cấu hình áp dụng cho lượt tiếp theo. Bắt đầu nhiệm vụ ở trang Bản đồ.")
        note.setWordWrap(True)
        layout.addRow(note)
        return group

    @staticmethod
    def _group_end_action_combo():
        combo = QComboBox()
        combo.addItem("RTL về Home", "rtl")
        combo.addItem("Hạ cánh tại điểm cuối", "land")
        combo.addItem("Giữ vị trí tại điểm cuối", "hold")
        return combo

    def _show_assignment_settings(self):
        algorithm = self.assignment_method.currentData()
        self.waypoint_group_settings.setVisible(algorithm == "waypoints")
        self.spiral_group_settings.setVisible(algorithm == "polygonal_spiral")

    def set_assignment_algorithm(self, algorithm):
        index = self.assignment_method.findData(algorithm)
        if index >= 0:
            self.assignment_method.setCurrentIndex(index)

    def show_assignment(self, partition, group):
        algorithm = partition.get("algorithm")
        if self.assignment_method.currentData() == "archimedean_spiral":
            self.assignment_summary.setText("Archimedean Spiral hiện chỉ hỗ trợ xem trước trên Bản đồ.")
            return
        if not group:
            message = partition.get("assignment_error")
            if not message:
                message = (
                    "UAV này chưa có nhóm được giao." if partition else
                    "Chưa có nhóm được giao. Tạo tuyến ở trang Bản đồ."
                )
            self.assignment_summary.setText(message)
            return
        detail = (
            f"Waypoint {group['start_waypoint_id']} → {group['end_waypoint_id']}"
            if algorithm == "waypoints"
            else f"{len(group['segments'])} đoạn · thẳng {group['straight_length_m']:.1f} m"
        )
        self.assignment_summary.setText(
            f"{partition['area_name']} · Nhóm {group['group_index']} · {detail}\n"
            f"Tuyến tìm kiếm {group['path_length_m']:.1f} m · "
            f"Tiếp cận {group['approach_distance_m']:.1f} m"
        )

    def _create_connection_group(self):
        group = QGroupBox("Kết nối UAV")
        layout = QVBoxLayout(group)

        row = QHBoxLayout()
        row.addWidget(QLabel("Connection URI"))
        self.connection_uri_input = QLineEdit(self.default_connection_uri)
        self.connection_uri_input.setReadOnly(not self._single_uav_mission)
        self.connection_uri_input.setToolTip(
            "URI mặc định cho PX4 SITL. Có thể thay bằng URI MAVLink khác."
        )
        row.addWidget(self.connection_uri_input, 1)
        self.connect_button = QPushButton("Kết nối")
        self.disconnect_button = QPushButton("Ngắt kết nối")
        row.addWidget(self.connect_button)
        row.addWidget(self.disconnect_button)
        layout.addLayout(row)

        self.connection_status_label = QLabel("Disconnected · chưa có telemetry")
        self.connection_status_label.setWordWrap(True)
        self.connection_status_label.setStyleSheet("color: #ffcc80;")
        layout.addWidget(self.connection_status_label)
        return group

    def _create_telemetry_group(self):
        group = QGroupBox("Telemetry từ PX4 qua MAVSDK")
        grid = QGridLayout(group)
        self.telemetry_labels = {}
        fields = (
            ("Vị trí", "—"),
            ("Độ cao tương đối", "—"),
            ("Độ cao tuyệt đối", "—"),
            ("Nguồn vị trí", "UNKNOWN"),
            ("System ID", "—"),
            ("Local position NED", "—"),
            ("Velocity NED", "—"),
            ("Freshness telemetry", "Chưa nhận"),
            ("Ground speed", "—"),
            ("Pin", "—"),
            ("Trạng thái", "—"),
            ("Flight mode", "—"),
            ("GPS", "—"),
            ("Heading", "—"),
            ("Preflight PX4", "Chưa xác nhận"),
            ("PX4 status gần nhất", "—"),
        )
        for index, (name, initial_value) in enumerate(fields):
            row = index // 2
            column = (index % 2) * 2
            title = QLabel(f"{name}:")
            title.setStyleSheet("color: #9db0c9;")
            value = QLabel(initial_value)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setWordWrap(True)
            self.telemetry_labels[name] = value
            grid.addWidget(title, row, column)
            grid.addWidget(value, row, column + 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        return group

    def _create_manual_controls_group(self):
        group = QGroupBox("Điều khiển thủ công · chỉ thử trên SITL")
        layout = QVBoxLayout(group)

        self.sitl_control_checkbox = QCheckBox(
            "Tôi xác nhận kết nối hiện tại là PX4 SITL + Gazebo, không phải UAV thật"
        )
        self.sitl_control_checkbox.setToolTip(
            "Các lệnh điều khiển bị khóa đến khi xác nhận SITL và có telemetry mới. "
            "REAL mode chưa được hỗ trợ."
        )
        self.sitl_control_checkbox.setEnabled(False)
        layout.addWidget(self.sitl_control_checkbox)

        settings = QHBoxLayout()
        self.takeoff_altitude = self._make_spin_box(
            1, MAX_MANUAL_TAKEOFF_ALTITUDE_M, 3, 1
        )
        settings.addWidget(QLabel("Độ cao Takeoff (m)"))
        settings.addWidget(self.takeoff_altitude)
        settings.addStretch(1)
        layout.addLayout(settings)

        row = QHBoxLayout()
        self.arm_button = QPushButton("Arm")
        self.disarm_button = QPushButton("Disarm")
        self.takeoff_button = QPushButton("Takeoff")
        self.hold_button = QPushButton("Hold")
        self.rtl_button = QPushButton("RTL")
        self.land_button = QPushButton("Land")
        for button in (
                self.arm_button, self.disarm_button, self.takeoff_button,
                self.hold_button, self.rtl_button, self.land_button):
            row.addWidget(button)
        layout.addLayout(row)

        explanation = QLabel(
            "Hold yêu cầu PX4 chuyển sang giữ vị trí. Pause Mission dùng Mission API "
            "để tạm dừng tiến độ. RTL quay về Home; Land hạ cánh tại vị trí hiện tại. "
            "Độ cao Takeoff là độ cao trên mặt đất; tốc độ cất cánh do PX4 điều khiển."
        )
        explanation.setWordWrap(True)
        explanation.setStyleSheet("color: #9db0c9; font-size: 11px;")
        layout.addWidget(explanation)
        self.manual_result_label = QLabel()
        self.manual_result_label.setWordWrap(True)
        self.manual_result_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.manual_result_label)
        return group

    def _create_mission_group(self):
        group = QGroupBox("Mission từ data/waypoints.json")
        layout = QVBoxLayout(group)

        buttons = QHBoxLayout()
        self.load_mission_button = QPushButton("1 · Load Mission")
        self.build_actions_button = QPushButton("2 · Build actions")
        self.create_plan_button = QPushButton("3 · Create MissionPlan")
        self.validate_mission_button = QPushButton("4 · Validate")
        self.upload_mission_button = QPushButton("5 · Upload")
        self.execute_mission_button = QPushButton("6 · Action / Execute")
        self.execute_mission_button.setStyleSheet(
            "QPushButton { background: #a83232; border-color: #d45b5b; "
            "font-weight: 700; }"
        )
        for button in (
                self.load_mission_button, self.build_actions_button,
                self.create_plan_button, self.validate_mission_button,
                self.upload_mission_button, self.execute_mission_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        settings_group = QGroupBox("Cấu hình Mission đang làm việc")
        settings = QGridLayout(settings_group)
        self.default_altitude = self._make_spin_box(
            1, MAX_RELATIVE_ALTITUDE_M, DEFAULT_ALTITUDE_M, 1
        )
        self.default_speed = self._make_spin_box(
            0.5, MAX_WAYPOINT_SPEED_M_S, DEFAULT_SPEED_M_S, 0.5
        )
        self.max_start_distance = self._make_spin_box(10, 5000, 500, 50)
        self.end_action = QComboBox()
        self.end_action.addItem("RTL về Home và hạ cánh theo PX4", "rtl")
        self.end_action.addItem("Land tại vị trí hiện tại sau Mission", "land")
        self.end_action.addItem("Hold tại điểm kết thúc", "hold")
        self.apply_defaults_button = QPushButton("Áp dụng độ cao/tốc độ mặc định cho tất cả")

        settings.addWidget(QLabel("Độ cao mặc định (m)"), 0, 0)
        settings.addWidget(self.default_altitude, 0, 1)
        settings.addWidget(QLabel("Tốc độ mặc định (m/s)"), 0, 2)
        settings.addWidget(self.default_speed, 0, 3)
        settings.addWidget(QLabel("Cảnh báo khoảng cách WP đầu (m)"), 1, 0)
        settings.addWidget(self.max_start_distance, 1, 1)
        settings.addWidget(QLabel("Kết thúc Mission"), 1, 2)
        settings.addWidget(self.end_action, 1, 3)
        settings.addWidget(self.apply_defaults_button, 2, 0, 1, 4)
        layout.addWidget(settings_group)

        self.mission_source_label = QLabel("Chưa nạp tuyến waypoint.")
        self.mission_source_label.setWordWrap(True)
        self.mission_status_label = QLabel("Mission chưa được tạo.")
        self.mission_status_label.setWordWrap(True)
        self.mission_progress_label = QLabel("Tiến độ: —")
        self.mission_progress_bar = QProgressBar()
        self.mission_progress_bar.setRange(0, 100)
        self.mission_progress_bar.setValue(0)
        self.mission_upload_status_label = QLabel("Upload: chưa gửi lên PX4")
        layout.addWidget(self.mission_source_label)
        layout.addWidget(self.mission_status_label)
        layout.addWidget(self.mission_progress_label)
        layout.addWidget(self.mission_progress_bar)
        layout.addWidget(self.mission_upload_status_label)

        splitter = QSplitter(Qt.Horizontal)
        self.action_cards = QListWidget()
        self.action_cards.setMinimumHeight(245)
        self.action_cards.setMinimumWidth(280)
        self.action_cards.setToolTip(
            "Thứ tự hành động. Mission waypoint giữ đúng thứ tự trong JSON."
        )
        splitter.addWidget(self.action_cards)

        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(4, 0, 0, 0)
        self.card_title = QLabel("Chọn một card để xem cấu hình")
        self.card_title.setStyleSheet("font-size: 15px; font-weight: 700;")
        detail_layout.addWidget(self.card_title)
        self.card_description = QLabel(
            "Waypoint chỉ có lat/lon trong JSON; độ cao, tốc độ và tuỳ chọn bay "
            "được lưu trong cấu hình Mission hiện tại."
        )
        self.card_description.setWordWrap(True)
        self.card_description.setStyleSheet("color: #9db0c9;")
        detail_layout.addWidget(self.card_description)
        self.waypoint_form = QWidget()
        self.waypoint_form_layout = QFormLayout(self.waypoint_form)
        self.card_lat = self._make_spin_box(-90, 90, 0, 0.0000001)
        self.card_lat.setDecimals(7)
        self.card_lon = self._make_spin_box(-180, 180, 0, 0.0000001)
        self.card_lon.setDecimals(7)
        self.card_altitude = self._make_spin_box(
            1, MAX_RELATIVE_ALTITUDE_M, DEFAULT_ALTITUDE_M, 1
        )
        self.card_speed = self._make_spin_box(
            0.5, MAX_WAYPOINT_SPEED_M_S, DEFAULT_SPEED_M_S, 0.5
        )
        self.card_fly_through = QCheckBox("Bay xuyên qua, không dừng tại waypoint")
        self.card_yaw_enabled = QCheckBox("Đặt yaw (độ)")
        self.card_yaw = self._make_spin_box(-180, 180, 0, 5)
        self.save_waypoint_button = QPushButton("Lưu cấu hình waypoint vào Mission đang làm việc")
        self.waypoint_form_layout.addRow("Latitude", self.card_lat)
        self.waypoint_form_layout.addRow("Longitude", self.card_lon)
        self.waypoint_form_layout.addRow("Relative altitude (m)", self.card_altitude)
        self.waypoint_form_layout.addRow("Speed sau waypoint (m/s)", self.card_speed)
        self.waypoint_form_layout.addRow("", self.card_fly_through)
        self.waypoint_form_layout.addRow("", self.card_yaw_enabled)
        self.waypoint_form_layout.addRow("Yaw (độ)", self.card_yaw)
        self.waypoint_form_layout.addRow("", self.save_waypoint_button)
        self.waypoint_form.setVisible(False)
        detail_layout.addWidget(self.waypoint_form)
        detail_layout.addStretch(1)
        splitter.addWidget(details)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter)

        end_controls = QHBoxLayout()
        self.pause_mission_button = QPushButton("Pause Mission")
        self.resume_mission_button = QPushButton("Resume Mission")
        self.stop_mission_button = QPushButton("Stop · Hold")
        end_controls.addWidget(self.pause_mission_button)
        end_controls.addWidget(self.resume_mission_button)
        end_controls.addWidget(self.stop_mission_button)
        end_controls.addStretch(1)
        layout.addLayout(end_controls)

        self.validation_output = QPlainTextEdit()
        self.validation_output.setReadOnly(True)
        self.validation_output.setMaximumBlockCount(100)
        self.validation_output.setPlaceholderText(
            "Kết quả kiểm tra, cảnh báo waypoint và đoạn chuyển tiếp sẽ hiện ở đây."
        )
        self.validation_output.setMaximumHeight(120)
        layout.addWidget(self.validation_output)
        return group

    def _create_log_group(self):
        group = QGroupBox("Log sự kiện UAV / PX4")
        layout = QVBoxLayout(group)
        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(1000)
        self.log_output.setMaximumHeight(150)
        layout.addWidget(self.log_output)
        return group

    @staticmethod
    def _make_spin_box(minimum, maximum, value, step):
        spin_box = QDoubleSpinBox()
        spin_box.setRange(float(minimum), float(maximum))
        spin_box.setValue(float(value))
        spin_box.setSingleStep(float(step))
        spin_box.setDecimals(1 if step >= 0.1 else 7)
        return spin_box

    def _connect_signals(self):
        self.connect_button.clicked.connect(self._connect_uav)
        self.disconnect_button.clicked.connect(self.drone_disconnect)
        self.arm_button.clicked.connect(self._call_connected(
            lambda: self._confirm_and_call(
                f"Arm {self.vehicle_label}? Chỉ tiếp tục khi PX4 SITL/Gazebo đã sẵn sàng.",
                self.drone_client.arm if hasattr(self, "drone_client") else None,
            )
        ))
        self.disarm_button.clicked.connect(
            self._call_connected(self._confirm_disarm)
        )
        self.takeoff_button.clicked.connect(
            self._call_connected(self._confirm_takeoff)
        )
        self.hold_button.clicked.connect(self._call_connected(self._hold))
        self.rtl_button.clicked.connect(self._call_connected(self._confirm_rtl))
        self.land_button.clicked.connect(self._call_connected(self._confirm_land))
        self.sitl_control_checkbox.toggled.connect(
            self._on_sitl_control_confirmation_changed
        )

        if not self._single_uav_mission:
            return
        self.load_mission_button.clicked.connect(self._load_mission)
        self.build_actions_button.clicked.connect(self._build_actions)
        self.create_plan_button.clicked.connect(self._create_mission_plan)
        self.validate_mission_button.clicked.connect(self._validate_current_mission)
        self.upload_mission_button.clicked.connect(
            self._call_connected(self._upload_mission)
        )
        self.execute_mission_button.clicked.connect(
            self._call_connected(self._confirm_execute_mission)
        )
        self.apply_defaults_button.clicked.connect(self._apply_defaults_to_all)
        self.action_cards.currentItemChanged.connect(self._show_selected_card)
        self.save_waypoint_button.clicked.connect(self._save_selected_waypoint)
        self.card_yaw_enabled.toggled.connect(self.card_yaw.setEnabled)
        self.end_action.currentIndexChanged.connect(self._end_action_changed)

    def _connect_drone_signals(self):
        self.drone_client.connection_changed.connect(self._on_connection_changed)
        self.drone_client.telemetry_updated.connect(self._on_telemetry_updated)
        self.drone_client.log_message.connect(self._append_log)
        self.drone_client.operation_finished.connect(self._on_operation_finished)
        if not self._single_uav_mission:
            return
        self.drone_client.mission_progress.connect(self._on_mission_progress)
        self.drone_client.mission_state_changed.connect(self._on_mission_state)
        self.pause_mission_button.clicked.connect(
            lambda _checked=False: self.drone_client.pause_mission()
        )
        self.resume_mission_button.clicked.connect(
            lambda _checked=False: self.drone_client.resume_mission()
        )
        self.stop_mission_button.clicked.connect(
            lambda _checked=False: self.drone_client.stop_mission()
        )

    def _connect_uav(self):
        if self._connecting or self._connected or self._disconnecting:
            return
        self._connecting = True
        self.connection_status_label.setText("Đang kết nối MAVSDK tới PX4 SITL…")
        self._refresh_controls()
        self.drone_client.connect_drone(self.connection_uri_input.text())

    def connect_from_tracking(self, connection_uri):
        """Connect through the same UI state and DroneClient as this page."""
        if self._connected:
            return "UAV đã kết nối; dùng kết nối hiện tại."
        if self._connecting:
            return "Đang kết nối MAVSDK; hãy đợi trạng thái kết nối."
        if self._disconnecting:
            return "Đang ngắt kết nối; hãy đợi trước khi kết nối lại."
        self.connection_uri_input.setText(str(connection_uri or "").strip())
        self._connect_uav()
        return "Đã gửi yêu cầu kết nối qua MAVSDK worker hiện tại."

    def disconnect_from_tracking(self):
        """Disconnect the shared MAVSDK connection using the existing warning."""
        if not self._connected:
            return "UAV chưa kết nối."
        self.drone_disconnect()
        return "Đã gửi yêu cầu ngắt kết nối nếu xác nhận cảnh báo."

    def confirm_sitl_control_from_tracking(self, confirmed):
        """Synchronize the compact test panel with the existing SITL interlock."""
        confirmed = bool(confirmed)
        if confirmed and not self.sitl_control_checkbox.isEnabled():
            return "Cần kết nối và nhận telemetry Fresh trước khi xác nhận PX4 SITL."
        self.sitl_control_checkbox.setChecked(confirmed)
        return (
            "Đã xác nhận phiên PX4 SITL."
            if self._sitl_control_confirmed
            else "Điều khiển đã khóa; cần xác nhận PX4 SITL."
        )

    def tracking_takeoff_altitude_m(self):
        """Return the AGL target already configured for manual Takeoff."""
        return float(self.takeoff_altitude.value())

    def drone_disconnect(self):
        if self._disconnecting:
            return
        if self._connected and self._telemetry_snapshot.get("in_air"):
            answer = QMessageBox.warning(
                self,
                "UAV đang bay",
                f"Ngắt kết nối {self.vehicle_label} sẽ dừng telemetry. PX4 tiếp tục theo "
                "failsafe đã cấu hình; đây không phải lệnh dừng UAV. Bạn có chắc "
                "muốn ngắt kết nối không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        if self.sitl_control_checkbox.isChecked():
            self.sitl_control_checkbox.setChecked(False)
        self._disconnecting = True
        self.connection_status_label.setText("Đang ngắt kết nối…")
        self._refresh_controls()
        self.drone_client.disconnect_drone()

    def _on_sitl_control_confirmation_changed(self, confirmed):
        confirmed = bool(confirmed)
        if confirmed and not self._has_fresh_telemetry():
            self.sitl_control_checkbox.blockSignals(True)
            self.sitl_control_checkbox.setChecked(False)
            self.sitl_control_checkbox.blockSignals(False)
            self._append_log(
                "CONTROL BLOCKED — chờ kết nối và telemetry mới trước khi xác nhận SITL."
            )
            return

        self._sitl_control_confirmed = confirmed
        if hasattr(self, "drone_client"):
            self.drone_client.set_sitl_control_authorized(confirmed)
        self._append_log(
            "SITL CONTROL CONFIRMED — các lệnh chỉ được mở cho phiên kết nối này."
            if confirmed
            else "SITL CONTROL LOCKED — cần xác nhận lại sau khi kết nối lại."
        )
        self._refresh_controls()

    def _confirm_and_call(self, message, callback):
        if callback is None or not self._require_fresh_telemetry():
            return
        answer = QMessageBox.question(
            self,
            f"Xác nhận điều khiển {self.vehicle_label}",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self._require_sitl_control():
            callback()

    def _confirm_disarm(self):
        self._confirm_and_call(
            "Yêu cầu Disarm. Ứng dụng sẽ từ chối nếu Telemetry báo UAV đang bay.",
            self.drone_client.disarm,
        )

    def _confirm_takeoff(self):
        if not self._require_fresh_telemetry():
            return
        answer = QMessageBox.warning(
            self,
            "Xác nhận cất cánh SITL",
            f"Takeoff sẽ điều khiển {self.vehicle_label} cất cánh ngay. Hãy xác nhận môi trường "
            "đang là PX4 SITL + Gazebo, không phải UAV thật.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self._require_sitl_control():
            self.drone_client.takeoff(self.takeoff_altitude.value())

    def _hold(self):
        self.drone_client.hold()

    def _confirm_rtl(self):
        self._confirm_and_call(
            "Gửi RTL: UAV sẽ quay về Home theo chế độ và tham số PX4.",
            self.drone_client.return_to_launch,
        )

    def _confirm_land(self):
        self._confirm_and_call(
            "Gửi Land: UAV sẽ hạ cánh tại vị trí hiện tại.",
            self.drone_client.land,
        )

    def _call_connected(self, callback):
        return lambda: callback() if self._require_sitl_control() else None

    def _require_sitl_control(self):
        if not self._require_fresh_telemetry():
            return False
        if self._sitl_control_confirmed:
            return True
        self._append_log(
            "CONTROL BLOCKED — xác nhận PX4 SITL + Gazebo trước khi gửi lệnh."
        )
        return False

    def _on_connection_changed(self, connected, message):
        self._connected = bool(connected)
        self._connecting = bool(not connected and message.startswith("Đang kết nối"))
        if not self._connecting:
            self._disconnecting = False
        self.connection_status_label.setText(
            f"{'Connected' if connected else 'Disconnected'} · {message}"
        )
        self.connection_status_label.setStyleSheet(
            "color: #81c784;" if connected else "color: #ffcc80;"
        )
        self.connection_state_changed.emit(bool(connected), message)
        if not connected:
            if self.sitl_control_checkbox.isChecked():
                self.sitl_control_checkbox.setChecked(False)
            else:
                self._on_sitl_control_confirmation_changed(False)
            self._mission_uploaded = False
            self._uploaded_signature = None
            if self._single_uav_mission:
                self.mission_upload_status_label.setText(
                    "Upload: trạng thái không còn xác định sau khi ngắt kết nối"
                )
            snapshot = dict(self._telemetry_snapshot)
            snapshot["connected"] = False
            snapshot["telemetry_stale"] = True
            self._on_telemetry_updated(snapshot)
        else:
            # Đợi mẫu telemetry của phiên kết nối hiện tại; không hiển thị dữ
            # liệu từ phiên trước như một mẫu mới.
            self._on_telemetry_updated({
                "connected": True,
                "telemetry_stale": True,
                "timestamp_utc": None,
            })
        self._refresh_controls()

    def _on_telemetry_updated(self, snapshot):
        self._telemetry_snapshot = dict(snapshot)
        if (self.expected_system_id is not None
                and snapshot.get("system_id") != self.expected_system_id
                and self.sitl_control_checkbox.isChecked()):
            self.sitl_control_checkbox.setChecked(False)
        telemetry_fresh = (
            snapshot.get("connected") is True
            and snapshot.get("telemetry_stale") is False
        )
        flight_mode = str(snapshot.get("flight_mode") or "").upper()
        if self._mission_execution_active and telemetry_fresh:
            if (snapshot.get("armed") is True
                    or snapshot.get("in_air") is True
                    or flight_mode == "MISSION"):
                self._mission_start_pending = False
            elif (not self._mission_start_pending
                    and snapshot.get("in_air") is False
                    and snapshot.get("armed") is False):
                self._mission_execution_active = False
                self._mission_execution_paused = False
                if not self.mission_progress_label.text().startswith(
                        "Mission hoàn tất"):
                    self.mission_status_label.setText(
                        "Mission đã kết thúc · UAV đã hạ cánh và disarm."
                    )
                self._emit_mission_workflow_state()
        self.telemetry_updated.emit(dict(snapshot))
        if self.isVisible():
            self._render_telemetry(snapshot)
        self._refresh_controls()

    def showEvent(self, event):
        super().showEvent(event)
        self._render_telemetry(self._telemetry_snapshot)

    def _render_telemetry(self, snapshot):
        if snapshot.get("lat") is not None and snapshot.get("lon") is not None:
            position = f"{snapshot['lat']:.7f}, {snapshot['lon']:.7f}"
        else:
            position = "—"
        self.telemetry_labels["Vị trí"].setText(position)
        self.telemetry_labels["Độ cao tương đối"].setText(
            self._format_number(snapshot.get("relative_altitude_m"), "m")
        )
        self.telemetry_labels["Độ cao tuyệt đối"].setText(
            self._format_number(snapshot.get("absolute_altitude_m"), "m")
        )
        self.telemetry_labels["Nguồn vị trí"].setText(
            str(snapshot.get("source_type") or "UNKNOWN")
        )
        system_id = snapshot.get("system_id")
        self.telemetry_labels["System ID"].setText(
            str(system_id) if system_id is not None else "—"
        )
        self.telemetry_labels["Local position NED"].setText(
            self._format_ned(snapshot, "position", "m")
        )
        self.telemetry_labels["Velocity NED"].setText(
            self._format_ned(snapshot, "velocity", "m/s")
        )
        self.telemetry_labels["Freshness telemetry"].setText(
            self._format_telemetry_freshness(snapshot)
        )
        self.telemetry_labels["Ground speed"].setText(
            self._format_number(snapshot.get("ground_speed_m_s"), "m/s")
        )
        self.telemetry_labels["Pin"].setText(
            self._format_number(snapshot.get("battery_percent"), "%")
        )

        armed = snapshot.get("armed")
        in_air = snapshot.get("in_air")
        if armed is None or in_air is None:
            flight_state = "Chưa xác định"
        else:
            flight_state = f"{'Armed' if armed else 'Disarmed'} · "
            flight_state += "In Air" if in_air else "Landed"
        self.telemetry_labels["Trạng thái"].setText(flight_state)
        self.telemetry_labels["Flight mode"].setText(
            snapshot.get("flight_mode", "—")
        )
        gps_fix = snapshot.get("gps_fix")
        satellites = snapshot.get("gps_satellites")
        global_health = snapshot.get("health_global_ok")
        home_health = snapshot.get("health_home_ok")
        local_health = snapshot.get("health_local_ok")
        global_text = self._format_health_flag(global_health)
        home_text = self._format_health_flag(home_health)
        health_text = (
            f"global {global_text} · local {self._format_health_flag(local_health)}"
            f" · Home {home_text}"
        )
        self.telemetry_labels["GPS"].setText(
            f"{gps_fix or '—'} · {satellites if satellites is not None else '—'} "
            f"vệ tinh · {health_text}"
        )
        self.telemetry_labels["Heading"].setText(
            self._format_number(snapshot.get("heading_deg"), "°")
        )
        severity = snapshot.get("px4_status_severity")
        text = snapshot.get("px4_status_text")
        status_text = f"{severity}: {text}" if text else "—"
        preflight = snapshot.get("px4_preflight_ok")
        self.telemetry_labels["Preflight PX4"].setText(
            "Đạt ở chế độ hiện tại" if preflight is True else
            "Chưa đạt ở chế độ hiện tại" if preflight is False else "Chưa xác nhận"
        )
        self.telemetry_labels["PX4 status gần nhất"].setText(status_text)

    @staticmethod
    def _format_number(value, unit):
        if value is None:
            return "—"
        try:
            return f"{float(value):.1f} {unit}"
        except (TypeError, ValueError):
            return "—"

    @staticmethod
    def _format_health_flag(value):
        if value is True:
            return "OK"
        if value is False:
            return "chưa đạt"
        return "—"

    @classmethod
    def _format_ned(cls, snapshot, prefix, unit):
        axes = (("N", "north"), ("E", "east"), ("D", "down"))
        suffix = "m" if prefix == "position" else "m_s"
        values = [
            snapshot.get(f"{prefix}_{axis}_{suffix}")
            for _label, axis in axes
        ]
        if all(value is None for value in values):
            return "—"
        return " · ".join(
            f"{label} {cls._format_number(value, unit)}"
            for (label, _axis), value in zip(axes, values)
        )

    @staticmethod
    def _format_telemetry_freshness(snapshot):
        timestamp = snapshot.get("timestamp_utc")
        age = snapshot.get("telemetry_age_s")
        if not timestamp:
            return "Chưa nhận telemetry"
        age_text = UavPage._format_number(age, "s")
        freshness = "STALE" if snapshot.get("telemetry_stale", True) else "Fresh"
        return f"{freshness} · {age_text} · {timestamp}"

    def _has_fresh_telemetry(self):
        age = self._telemetry_snapshot.get("telemetry_age_s")
        return (
            self._connected
            and not self._disconnecting
            and (self.expected_system_id is None
                 or self._telemetry_snapshot.get("system_id") == self.expected_system_id)
            and not self._telemetry_snapshot.get("telemetry_stale", True)
            and age is not None
            and age <= TELEMETRY_STALE_TIMEOUT_S
        )

    def _require_fresh_telemetry(self):
        if self._has_fresh_telemetry():
            return True
        self._append_log(
            "CONTROL BLOCKED — chưa có telemetry NED mới trong "
            f"{TELEMETRY_STALE_TIMEOUT_S:g} giây gần nhất."
        )
        return False

    def _append_log(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_output.appendPlainText(f"[{timestamp}] {message}")

    def _on_operation_finished(self, name, success, message):
        if name == "Worker":
            self._connecting = False
            self._disconnecting = False
            self.connection_status_label.setText(message)
            self._refresh_controls()
            return
        if name in {"Arm", "Disarm", "Takeoff", "Hold", "RTL", "Land"}:
            self.manual_result_label.setText(f"{name} · {message}")
            self.manual_result_label.setStyleSheet(
                "color: #67e8a5;" if success else "color: #ff8a80;"
            )
        if not self._single_uav_mission:
            self._append_log(message)
            if not success:
                QMessageBox.warning(self, f"{self.vehicle_label} · {name} thất bại", message)
            return
        if name == "Create MissionPlan":
            signature_is_current = (
                success
                and self._pending_plan_signature == self._current_mission_signature()
            )
            self._mission_plan_ready = signature_is_current
            self._mission_validated = False
            self._mission_uploaded = False
            self._uploaded_signature = None
            self.mission_upload_status_label.setText(
                "MissionPlan đã tạo trong worker · chưa Upload"
                if signature_is_current
                else "MissionPlan chưa sẵn sàng cho cấu hình hiện tại"
            )
        if name == "Upload Mission":
            if success:
                current_signature = self._current_mission_signature()
                if current_signature == self._pending_upload_signature:
                    self._mission_uploaded = True
                    self._uploaded_signature = self._pending_upload_signature
                    self.mission_upload_status_label.setText(
                        f"Upload: thành công · "
                        f"{len(self._mission_definition['waypoints'])} "
                        "waypoint · UAV chưa cất cánh"
                    )
                else:
                    self._mission_uploaded = False
                    self._uploaded_signature = None
                    self.mission_upload_status_label.setText(
                        "PX4 đã nhận Mission cũ; cấu hình hiện tại đã đổi, cần Upload lại."
                    )
            else:
                self._mission_uploaded = False
                self._uploaded_signature = None
                self.mission_upload_status_label.setText(
                    f"Upload thất bại: {message}"
                )
        if name == "Action Mission" and not success:
            self._mission_execution_active = False
            self._mission_execution_paused = False
            self._mission_start_pending = False
            self.mission_status_label.setText(f"Không chạy Mission: {message}")
        if name == "Action Mission" and success:
            self._mission_execution_active = True
            self._mission_execution_paused = False
            self._mission_start_pending = False
            self.mission_status_label.setText(message)
        elif name == "Pause Mission" and success:
            self._mission_execution_active = True
            self._mission_execution_paused = True
            self.mission_status_label.setText(message)
        elif name == "Resume Mission" and success:
            self._mission_execution_active = True
            self._mission_execution_paused = False
            self.mission_status_label.setText(message)
        elif name == "Stop Mission" and success:
            self._mission_execution_active = False
            self._mission_execution_paused = False
            self._mission_start_pending = False
            self.mission_status_label.setText(message)
        if not success:
            QMessageBox.warning(self, f"{name} thất bại", message)
        else:
            self.mission_status_label.setText(message)
        self._refresh_controls()
        if name == "Create MissionPlan" and self._map_auto_start_pending:
            self._continue_map_auto_start_after_plan(success)
        elif name == "Upload Mission" and self._map_auto_start_pending:
            if success and self._mission_uploaded:
                if not self._start_uploaded_mission(already_confirmed=True):
                    self._cancel_map_auto_start(
                        "Điều kiện thay đổi sau Upload; Mission chưa được Start."
                    )
            else:
                self._cancel_map_auto_start(
                    f"Tự chuẩn bị Mission dừng ở bước Upload: {message}"
                )
        elif name == "Action Mission" and self._map_auto_start_pending:
            self._cancel_map_auto_start()

    def _on_mission_progress(self, current, total):
        self._mission_execution_active = total > 0 and current < total
        if total > 0 and current >= total:
            self._mission_execution_paused = False
            self._mission_start_pending = False
        if total <= 0:
            self.mission_progress_label.setText("Tiến độ: không có waypoint")
            self.mission_progress_bar.setValue(0)
            self._emit_mission_workflow_state()
            return
        progress = max(0, min(100, int(current * 100 / total)))
        self.mission_progress_bar.setValue(progress)
        if current >= total:
            self.mission_progress_label.setText(
                f"Mission hoàn tất · {total}/{total} waypoint"
            )
        else:
            current_waypoint = min(current + 1, total)
            self.mission_progress_label.setText(
                f"Đang hướng tới Waypoint {current_waypoint}/{total} "
                f"· PX4 progress {current}/{total}"
            )
        self._emit_mission_workflow_state()

    def _on_mission_state(self, message):
        message = str(message)
        self.mission_status_label.setText(message)
        if any(token in message for token in (
                "Mission hoàn tất", "Mission đã dừng", "đã kết thúc")):
            self._mission_execution_active = False
            self._mission_execution_paused = False
            self._mission_start_pending = False
        elif "Pause" in message:
            self._mission_execution_active = True
            self._mission_execution_paused = True
            self._mission_start_pending = False
        elif any(token in message for token in (
                "Mission đang chạy", "Start Mission", "Resume Mission")):
            self._mission_execution_active = True
            self._mission_execution_paused = False
            if "Start Mission" in message or "Resume Mission" in message:
                self._mission_start_pending = False
        self._emit_mission_workflow_state()

    def _load_mission(self, expected_area_id=None,
                      expected_camera_footprint_side_m=None):
        try:
            route_data = load_latest_route()
            if (route_data["source_route"].get("algorithm")
                    != "polygonal_spiral_waypoints"):
                raise ValueError(
                    "data/waypoints.json chưa chứa tuyến Waypoints từ "
                    "Polygonal Spiral. Hãy chọn Waypoints ở tab Khu vực "
                    "và bấm Generate để tạo tuyến mới."
                )
            if (expected_area_id is not None
                    and route_data["source_route"].get("area_ids")
                    != [str(expected_area_id)]):
                raise ValueError(
                    "Waypoint Mission trong data/waypoints.json thuộc khu vực "
                    "khác. Hãy chọn Waypoints và Generate cho khu vực đang chọn."
                )
            if expected_camera_footprint_side_m is not None:
                saved_footprint = self._route_camera_footprint_side_m(
                    route_data["source_route"]
                )
                expected_footprint = float(expected_camera_footprint_side_m)
                if (saved_footprint is None
                        or not math.isfinite(expected_footprint)
                        or abs(saved_footprint - expected_footprint) > 1e-6):
                    raise ValueError(
                        "Cạnh footprint hiện tại khác tuyến đã lưu. Hãy bấm "
                        "Generate Waypoints rồi Load lại trước khi chạy."
                    )
            mission_definition = apply_default_settings(
                route_data,
                self.default_altitude.value(),
                self.default_speed.value(),
            )
            mission_definition["end_action"] = self.end_action.currentData()
            mission_definition["max_start_distance_m"] = (
                self.max_start_distance.value()
            )
            self._search_areas = load_search_areas()
        except (OSError, TypeError, ValueError) as error:
            self.mission_status_label.setText(str(error))
            QMessageBox.warning(self, "Không thể Load Mission", str(error))
            self._append_log(f"LOAD MISSION FAILED — {error}")
            self._refresh_controls()
            return False

        self._route_data = route_data
        self._mission_definition = mission_definition
        self._action_list_built = False
        self._mission_plan_ready = False
        self._mission_validated = False
        self._mission_uploaded = False
        self._uploaded_signature = None
        self.mission_source_label.setText(
            f"Đã nạp tuyến mới nhất: {route_data['waypoint_count']} waypoint · "
            f"thuật toán {route_data['source_route'].get('algorithm', 'không rõ')} · "
            f"nguồn {route_data['source_path']} · không sửa file gốc."
        )
        self.mission_upload_status_label.setText("Upload: chưa gửi lên PX4")
        self.mission_status_label.setText(
            "Đã đọc tuyến GPS theo thứ tự JSON. Chưa tạo MissionPlan, chưa Upload."
        )
        self._populate_waypoint_cards(waypoints_only=True)
        self._send_mission_route_to_map()
        self.validation_output.clear()
        self._append_log(
            f"LOADED {route_data['waypoint_count']} waypoint từ tuyến mới nhất; "
            "tọa độ nguồn giữ nguyên."
        )
        self._refresh_controls()
        return True

    def load_mission_for_area(
            self, area_id, expected_camera_footprint_side_m=None):
        return self._load_mission(
            expected_area_id=str(area_id),
            expected_camera_footprint_side_m=expected_camera_footprint_side_m,
        )

    @staticmethod
    def _route_camera_footprint_side_m(source_route):
        value = source_route.get(
            "camera_footprint_side_m",
            source_route.get("coverage_spacing_m", source_route.get("spacing_m")),
        )
        try:
            footprint = float(value)
        except (TypeError, ValueError):
            return None
        return footprint if math.isfinite(footprint) and footprint > 0 else None

    def loaded_mission_matches_area(
            self, area_id, expected_camera_footprint_side_m=None):
        if not self._route_data:
            return False
        expected_ids = [str(area_id)]
        source_route = self._route_data["source_route"]
        if source_route.get("area_ids") != expected_ids:
            return False
        if expected_camera_footprint_side_m is None:
            return True
        saved_footprint = self._route_camera_footprint_side_m(source_route)
        try:
            expected_footprint = float(expected_camera_footprint_side_m)
        except (TypeError, ValueError):
            return False
        return (
            saved_footprint is not None
            and math.isfinite(expected_footprint)
            and abs(saved_footprint - expected_footprint) <= 1e-6
        )

    def clear_loaded_mission_for_area(self, area_id):
        """Drop the in-memory waypoint plan after its source route is removed."""
        if self._mission_start_pending:
            return "Start Mission đang được xử lý; chưa xóa Mission đang nạp."
        if self._mission_execution_active:
            if (not self._has_fresh_telemetry()
                    or self._telemetry_snapshot.get("armed") is not False
                    or self._telemetry_snapshot.get("in_air") is not False):
                return "Mission chưa kết thúc hoặc UAV chưa xác nhận Landed + Disarmed."

        source_route = (
            self._route_data.get("source_route", {})
            if isinstance(self._route_data, dict) else {}
        )
        if str(area_id) not in source_route.get("area_ids", []):
            return "Không có Mission Waypoints đang nạp cho khu vực này."

        self._route_data = None
        self._mission_definition = None
        self._action_list_built = False
        self._mission_plan_ready = False
        self._mission_validated = False
        self._mission_uploaded = False
        self._uploaded_signature = None
        self._pending_plan_signature = None
        self._last_validation_warnings = ()
        self._current_card = None
        self.action_cards.clear()
        self.validation_output.clear()
        self.mission_source_label.setText("Chưa nạp Mission Waypoints.")
        self.mission_upload_status_label.setText("Upload: chưa có tuyến Waypoints")
        self.mission_status_label.setText(
            "Đã xóa Mission Waypoints của khu vực khỏi giao diện."
        )
        self.mission_progress_label.setText("Tiến độ: —")
        self.mission_progress_bar.setValue(0)
        self._refresh_controls()
        return "Đã xóa Mission Waypoints đang nạp khỏi giao diện."

    def _populate_waypoint_cards(self, waypoints_only=False):
        self.action_cards.clear()
        if not self._mission_definition:
            return

        if not waypoints_only:
            self._add_card("Pre-flight Check", {"kind": "preflight"})
            self._add_card("Arm", {"kind": "arm"})
            self._add_card(
                "Start Mission / PX4 multicopter takeoff",
                {"kind": "mission_start"},
            )

        for index, point in enumerate(self._mission_definition["waypoints"]):
            self._add_card(
                f"Waypoint {index + 1} · {point['lat']:.7f}, {point['lon']:.7f}",
                {"kind": "waypoint", "index": index},
            )

        if not waypoints_only:
            self._add_card(
                f"End action · {self._end_action_label()}",
                {"kind": "end_action"},
            )

    def _add_card(self, title, payload):
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, payload)
        self.action_cards.addItem(item)

    def _build_actions(self):
        if not self._mission_definition:
            QMessageBox.information(self, "Mission", "Hãy Load Mission trước.")
            return
        self._mission_definition["end_action"] = self.end_action.currentData()
        self._mission_definition["max_start_distance_m"] = (
            self.max_start_distance.value()
        )
        self._populate_waypoint_cards(waypoints_only=False)
        self._action_list_built = True
        self._invalidate_mission_plan("Danh sách actions vừa được tạo.")
        self.action_cards.setCurrentRow(0)
        self.mission_status_label.setText(
            "Đã tạo thứ tự actions. Chưa tạo MAVSDK MissionPlan và chưa gửi lên PX4."
        )
        self._append_log(
            "BUILT action cards; Mission controls, MissionItems và end action được phân biệt."
        )
        self._refresh_controls()

    def _show_selected_card(self, current, previous):
        del previous
        if current is None:
            self._current_card = None
            self.card_title.setText("Chọn một card để xem cấu hình")
            self.card_description.setText("")
            self.waypoint_form.setVisible(False)
            return

        payload = current.data(Qt.UserRole) or {}
        self._current_card = payload
        kind = payload.get("kind")
        self.waypoint_form.setVisible(kind == "waypoint")

        if kind == "waypoint":
            index = payload["index"]
            point = self._mission_definition["waypoints"][index]
            self.card_title.setText(f"Waypoint {index + 1}")
            self.card_description.setText(
                "Card này cấu hình MissionItem. Thay đổi chỉ thuộc Mission đang làm việc; "
                "waypoints.json không bị ghi lại."
            )
            self.card_lat.setValue(point["lat"])
            self.card_lon.setValue(point["lon"])
            self.card_altitude.setValue(point["relative_altitude_m"])
            self.card_speed.setValue(point["speed_m_s"])
            self.card_fly_through.setChecked(point["is_fly_through"])
            yaw = point.get("yaw_deg")
            self.card_yaw_enabled.setChecked(yaw is not None)
            self.card_yaw.setEnabled(yaw is not None)
            if yaw is not None:
                self.card_yaw.setValue(yaw)
            return

        descriptions = {
            "preflight": (
                "Kiểm tra kết nối, GPS/global position, Home, trạng thái mặt đất, "
                "tọa độ, độ cao, khoảng cách và các cảnh báo tuyến."
            ),
            "arm": "Action API: Arm được gọi khi người dùng xác nhận chạy Mission.",
            "mission_start": (
                "Mission API: sau Arm, Start Mission. Với PX4 multicopter, PX4 tự "
                "thực hiện climb/takeoff theo Mission; độ cao của Waypoint 1 là "
                "độ cao mục tiêu ban đầu. Không tạo Takeoff MissionItem và không "
                "gửi Action.takeoff riêng."
            ),
            "end_action": (
                "RTL là thiết lập Mission/PX4 để quay về Home sau waypoint cuối; "
                "Land gọi Action.land tại điểm kết thúc; Hold gọi Action.hold. "
                "Chỉ chọn một cách kết thúc."
            ),
        }
        titles = {
            "preflight": "Pre-flight Check",
            "arm": "Arm · Action API",
            "mission_start": "Start Mission / PX4 multicopter takeoff",
            "end_action": f"End action · {self._end_action_label()}",
        }
        self.card_title.setText(titles.get(kind, "Mission action"))
        self.card_description.setText(descriptions.get(kind, ""))

    def _save_selected_waypoint(self):
        if (not self._mission_definition or not self._current_card
                or self._current_card.get("kind") != "waypoint"):
            return
        index = self._current_card["index"]
        point = self._mission_definition["waypoints"][index]
        point.update({
            "lat": self.card_lat.value(),
            "lon": self.card_lon.value(),
            "relative_altitude_m": self.card_altitude.value(),
            "speed_m_s": self.card_speed.value(),
            "is_fly_through": self.card_fly_through.isChecked(),
            "yaw_deg": self.card_yaw.value() if self.card_yaw_enabled.isChecked() else None,
        })
        item = self.action_cards.currentItem()
        item.setText(
            f"Waypoint {index + 1} · {point['lat']:.7f}, {point['lon']:.7f}"
        )
        self.card_yaw.setEnabled(self.card_yaw_enabled.isChecked())
        self._invalidate_mission_plan(
            f"Đã cập nhật cấu hình Waypoint {index + 1} trong Mission đang làm việc."
        )
        self._send_mission_route_to_map()
        self._append_log(
            f"EDITED Waypoint {index + 1} in working Mission; source JSON unchanged."
        )

    def _apply_defaults_to_all(self):
        if not self._mission_definition:
            QMessageBox.information(self, "Mission", "Hãy Load Mission trước.")
            return
        for point in self._mission_definition["waypoints"]:
            point["relative_altitude_m"] = self.default_altitude.value()
            point["speed_m_s"] = self.default_speed.value()
        self._invalidate_mission_plan("Đã áp dụng defaults cho toàn bộ waypoint.")
        self._send_mission_route_to_map()
        if self._action_list_built:
            self._populate_waypoint_cards(waypoints_only=False)
        self._append_log("APPLIED default altitude and speed to working Mission only.")

    def _end_action_changed(self, index):
        del index
        if self._mission_definition is None:
            return
        self._mission_definition["end_action"] = self.end_action.currentData()
        if self._action_list_built:
            self._populate_waypoint_cards(waypoints_only=False)
        self._invalidate_mission_plan("Hành động kết thúc Mission đã thay đổi.")

    def _create_mission_plan(self):
        if not self._mission_definition or not self._action_list_built:
            QMessageBox.information(
                self, "Create MissionPlan", "Hãy Load Mission và Build actions trước."
            )
            return
        self._sync_mission_settings()
        self._pending_plan_signature = self._current_mission_signature()
        self._mission_plan_ready = False
        self._mission_validated = False
        self._mission_uploaded = False
        self._uploaded_signature = None
        self.mission_upload_status_label.setText(
            "Đang tạo MAVSDK MissionPlan trong event loop nền…"
        )
        self.mission_status_label.setText(
            "Đang tạo MissionPlan trên máy này; thao tác này chưa gửi dữ liệu lên PX4."
        )
        self.drone_client.create_mission_plan(
            deepcopy(self._mission_definition), self._pending_plan_signature
        )
        self._refresh_controls()

    def _validate_current_mission(self):
        if not self._require_fresh_telemetry():
            return
        if not self._mission_definition or not self._action_list_built:
            QMessageBox.information(self, "Validate", "Hãy Load Mission và Build actions trước.")
            return
        self._sync_mission_settings()
        telemetry = self._telemetry_for_validation()
        errors, warnings = validate_mission(
            self._mission_definition, telemetry, self._search_areas
        )
        self._last_validation_warnings = tuple(warnings)
        lines = [
            f"Waypoint count: {len(self._mission_definition['waypoints'])}",
            f"End action: {self._end_action_label()}",
            f"Connection: {'Connected' if self._connected else 'Disconnected'}",
        ]
        lines.extend(f"ERROR · {item}" for item in errors)
        lines.extend(f"WARNING · {item}" for item in warnings)
        if not errors:
            lines.append("OK · Không phát hiện lỗi chặn theo các kiểm tra hiện có.")
        self.validation_output.setPlainText("\n".join(lines))
        self._mission_validated = not errors
        self._mission_uploaded = False
        self._uploaded_signature = None
        self.mission_upload_status_label.setText(
            "Upload: chưa gửi lên PX4 sau lần Validate mới nhất"
        )
        self.mission_status_label.setText(
            "Mission hợp lệ theo các kiểm tra hiện có. Cảnh báo cần xem trước Upload."
            if not errors else "Mission chưa hợp lệ; sửa lỗi trước khi Upload."
        )
        self._append_log(
            f"VALIDATED mission: {len(errors)} lỗi, {len(warnings)} cảnh báo."
        )
        self._refresh_controls()

    def _telemetry_for_validation(self):
        snapshot = dict(self._telemetry_snapshot)
        snapshot["connected"] = self._connected and bool(snapshot.get("connected"))
        snapshot["home"] = {
            "lat": snapshot.get("home_lat"),
            "lon": snapshot.get("home_lon"),
        }
        snapshot["position"] = {
            "lat": snapshot.get("lat"),
            "lon": snapshot.get("lon"),
        }
        return snapshot

    def _upload_mission(self, preconfirmed_warnings=False):
        if not self._require_fresh_telemetry():
            return False
        if not self._mission_plan_ready or not self._mission_validated:
            QMessageBox.information(
                self, "Upload Mission", "Tạo MissionPlan và Validate thành công trước."
            )
            return False
        if not self._source_route_is_current():
            self._invalidate_mission_plan(
                "data/waypoints.json đã đổi sau khi Load; hãy Load Mission mới."
            )
            QMessageBox.warning(
                self,
                "Tuyến nguồn đã đổi",
                "Tệp waypoint đã thay đổi sau khi nạp Mission. Hãy Load lại và kiểm tra "
                "tuyến mới trước khi Upload.",
            )
            return False
        errors, warnings = validate_mission(
            self._mission_definition,
            self._telemetry_for_validation(),
            self._search_areas,
        )
        if errors:
            self.validation_output.setPlainText(
                "\n".join(f"ERROR · {item}" for item in errors)
            )
            QMessageBox.warning(
                self, "Không thể Upload", "Trạng thái UAV/Mission đã thay đổi; Validate lại."
            )
            self._mission_validated = False
            self._refresh_controls()
            return False
        if warnings:
            if not preconfirmed_warnings:
                answer = QMessageBox.warning(
                    self,
                    "Cảnh báo tuyến Mission",
                    "\n\n".join(warnings)
                    + "\n\nUpload Mission lên PX4? UAV sẽ không tự Arm hoặc cất cánh.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return False
        if (preconfirmed_warnings
                and tuple(warnings) != self._map_auto_start_warnings):
            QMessageBox.warning(
                self,
                "Cảnh báo tuyến đã thay đổi",
                "Kết quả kiểm tra thay đổi trong lúc chuẩn bị Mission. "
                "Hãy xem cảnh báo rồi bấm Start lại.",
            )
            return False

        if not self._require_fresh_telemetry():
            return False

        self._pending_upload_signature = self._current_mission_signature()
        self._mission_uploaded = False
        self.mission_upload_status_label.setText("Upload: đang gửi MissionPlan lên PX4…")
        self.drone_client.upload_mission(
            deepcopy(self._mission_definition), self._pending_upload_signature
        )
        self._refresh_controls()
        return True

    def _confirm_execute_mission(self):
        self._start_uploaded_mission(already_confirmed=False)

    def _start_uploaded_mission(self, already_confirmed):
        if not self._require_fresh_telemetry():
            return False
        if not self._mission_uploaded:
            if not already_confirmed:
                QMessageBox.warning(
                    self,
                    "Mission chưa Upload",
                    "Không thể chạy Mission trước khi Upload thành công.",
                )
            return False
        if not self._source_route_is_current():
            self._mission_uploaded = False
            self._uploaded_signature = None
            self._refresh_controls()
            QMessageBox.warning(
                self,
                "Tuyến nguồn đã đổi",
                "data/waypoints.json đã thay đổi từ sau khi Mission được Load/Upload. "
                "Không chạy bản Mission cũ; hãy Load, kiểm tra và Upload lại.",
            )
            return False
        if not already_confirmed:
            answer = QMessageBox.warning(
                self,
                "Xác nhận Action Mission",
                f"Bắt đầu Mission {len(self._mission_definition['waypoints'])} waypoint?\n\n"
                "Ứng dụng sẽ kiểm tra kết nối, GPS, Home, health và trạng thái mặt đất; "
                "sau đó Arm và gọi Mission.start_mission(). PX4 multicopter tự cất cánh "
                "theo Mission. Chỉ thực hiện trong PX4 SITL + Gazebo.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return False
        if not self._require_fresh_telemetry():
            return False
        self.drone_client.start_mission(
            deepcopy(self._mission_definition),
            self._current_mission_signature(),
        )
        self._mission_execution_active = True
        self._mission_start_pending = True
        self._emit_mission_workflow_state()
        return True

    def start_loaded_mission_for_area(
            self, area_id, expected_camera_footprint_side_m=None):
        """Prepare, upload and start a loaded Waypoint Mission after one confirm."""
        if not self.loaded_mission_matches_area(
                area_id, expected_camera_footprint_side_m):
            return (
                "Mission chưa Load đúng khu vực hoặc cạnh footprint đã đổi. "
                "Hãy Generate Waypoints và Load lại trước."
            )
        if self._map_auto_start_pending:
            return "Mission đang được tự chuẩn bị; chờ trạng thái cập nhật."
        if not self._has_fresh_telemetry():
            return "Cần kết nối UAV và telemetry Fresh trước khi Start Mission."
        if not self._sitl_control_confirmed:
            return "Hãy xác nhận kết nối hiện tại là PX4 SITL trước khi Start."
        if self._telemetry_snapshot.get("in_air"):
            return "UAV đang trên không. Hãy RTL/Land và chờ trạng thái Landed trước."
        if self._mission_execution_active:
            return "Mission đang chạy hoặc đang tạm dừng. Hãy chờ Mission kết thúc."
        if not self._source_route_is_current():
            return "Tuyến waypoint đã đổi sau Load. Hãy Load lại trước khi Start."

        if not self._action_list_built:
            self._build_actions()
        self._mission_validated = False
        self._last_validation_warnings = ()
        self._validate_current_mission()
        if not self._mission_validated:
            return self.mission_status_label.text()

        warning_text = (
            "\n\nCảnh báo kiểm tra tuyến:\n• " + "\n• ".join(
                self._last_validation_warnings
            )
            if self._last_validation_warnings else ""
        )
        answer = QMessageBox.warning(
            self,
            "Xác nhận chạy Mission Waypoints",
            f"Bắt đầu Mission {len(self._mission_definition['waypoints'])} waypoint?"
            "\n\nỨng dụng sẽ tự Build, tạo MissionPlan, kiểm tra và Upload. "
            "Sau đó PX4 sẽ Arm, tự cất cánh và bay theo Mission. "
            "Yêu cầu PX4 SITL + Gazebo, UAV đang Landed và preflight đạt."
            f"{warning_text}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return "Đã hủy Start Mission."

        self._map_auto_start_pending = True
        self._map_auto_start_warnings = self._last_validation_warnings
        self.mission_status_label.setText(
            "Đang tự tạo MissionPlan; sau đó sẽ Validate, Upload và Start."
        )
        self._refresh_controls()
        self._create_mission_plan()
        return "Đang tự chuẩn bị MissionPlan, Upload rồi Start Mission."

    def _continue_map_auto_start_after_plan(self, succeeded):
        if not self._map_auto_start_pending:
            return
        if not succeeded or not self._mission_plan_ready:
            self._cancel_map_auto_start(
                "Không tạo được MissionPlan; UAV chưa được yêu cầu cất cánh."
            )
            return

        self._validate_current_mission()
        if not self._mission_validated:
            self._cancel_map_auto_start(
                "Validate sau khi tạo MissionPlan không đạt; UAV chưa cất cánh."
            )
            return
        if self._last_validation_warnings != self._map_auto_start_warnings:
            self._cancel_map_auto_start(
                "Cảnh báo tuyến đã thay đổi trong lúc chuẩn bị. Hãy xem Validate "
                "rồi bấm Start Mission lại."
            )
            QMessageBox.warning(
                self,
                "Cảnh báo tuyến đã thay đổi",
                self.mission_status_label.text(),
            )
            return
        if not self._upload_mission(preconfirmed_warnings=True):
            self._cancel_map_auto_start(
                "Tự chuẩn bị Mission dừng ở bước Upload; UAV chưa cất cánh."
            )

    def _cancel_map_auto_start(self, message=None):
        if not self._map_auto_start_pending:
            return
        self._map_auto_start_pending = False
        self._map_auto_start_warnings = ()
        if message:
            self.mission_status_label.setText(message)
        self._refresh_controls()

    def _sync_mission_settings(self):
        self._mission_definition["end_action"] = self.end_action.currentData()
        self._mission_definition["max_start_distance_m"] = (
            self.max_start_distance.value()
        )

    def _current_mission_signature(self):
        if self._mission_definition is None:
            return None
        self._sync_mission_settings()
        return mission_signature(self._mission_definition)

    def _source_route_is_current(self):
        if not self._route_data:
            return False
        try:
            latest = load_latest_route()
        except (OSError, TypeError, ValueError):
            return False
        return mission_signature(latest["source_route"]) == mission_signature(
            self._route_data["source_route"]
        )

    def _invalidate_mission_plan(self, message):
        self._mission_plan_ready = False
        self._mission_validated = False
        self._mission_uploaded = False
        self._uploaded_signature = None
        self.mission_upload_status_label.setText(
            "Mission thay đổi · cần Create MissionPlan, Validate và Upload lại"
        )
        if message:
            self.mission_status_label.setText(message)
        self._refresh_controls()

    def _send_mission_route_to_map(self):
        if not self._mission_definition:
            return
        parent_window = self.window()
        bridge = getattr(parent_window, "bridge", None)
        if bridge is not None:
            try:
                bridge.set_mission_route(self._mission_definition["waypoints"])
            except (TypeError, ValueError) as error:
                self._append_log(f"MAP MISSION ROUTE ERROR — {error}")

    def _end_action_label(self):
        labels = {
            "rtl": "RTL về Home",
            "land": "Land tại điểm kết thúc",
            "hold": "Hold tại điểm kết thúc",
        }
        if self._mission_definition:
            key = self._mission_definition.get(
                "end_action", self.end_action.currentData()
            )
        else:
            key = self.end_action.currentData()
        return labels.get(key, "chưa chọn")

    def _refresh_controls(self):
        connected = self._connected
        telemetry_ready = self._has_fresh_telemetry()
        control_ready = telemetry_ready and self._sitl_control_confirmed
        self.connect_button.setEnabled(
            not connected and not self._connecting and not self._disconnecting
        )
        self.disconnect_button.setEnabled(connected and not self._disconnecting)
        self.connection_uri_input.setEnabled(self.connect_button.isEnabled())
        self.sitl_control_checkbox.setEnabled(telemetry_ready)
        for button in (
                self.arm_button, self.disarm_button, self.takeoff_button,
                self.hold_button, self.rtl_button, self.land_button):
            button.setEnabled(control_ready)
        if not self._single_uav_mission:
            return
        self.pause_mission_button.setEnabled(
            control_ready and self._mission_execution_active
            and not self._mission_execution_paused
            and not self._mission_start_pending
        )
        self.resume_mission_button.setEnabled(
            control_ready and self._mission_execution_active
            and self._mission_execution_paused
        )
        self.stop_mission_button.setEnabled(
            control_ready and self._mission_execution_active
            and not self._mission_start_pending
        )

        loaded = self._mission_definition is not None
        self.build_actions_button.setEnabled(loaded)
        actions_built = loaded and self._action_list_built
        self.create_plan_button.setEnabled(actions_built)
        self.validate_mission_button.setEnabled(actions_built and telemetry_ready)
        self.upload_mission_button.setEnabled(
            self._mission_plan_ready and self._mission_validated and control_ready
        )
        self.execute_mission_button.setEnabled(
            self._mission_uploaded and control_ready
        )
        self.apply_defaults_button.setEnabled(loaded)
        self.save_waypoint_button.setEnabled(
            bool(self._current_card)
            and self._current_card.get("kind") == "waypoint"
        )
        self._emit_mission_workflow_state()

    def mission_workflow_snapshot(self):
        loaded = self._mission_definition is not None
        telemetry_ready = self._has_fresh_telemetry()
        in_air = bool(self._telemetry_snapshot.get("in_air"))
        start_block_reason = ""
        if not loaded:
            start_block_reason = "Load Mission Waypoints trước."
        elif self._map_auto_start_pending:
            start_block_reason = "Đang tự chuẩn bị Mission; hãy chờ."
        elif not telemetry_ready:
            start_block_reason = "Cần kết nối UAV và telemetry Fresh."
        elif not self._sitl_control_confirmed:
            start_block_reason = "Cần xác nhận PX4 SITL."
        elif in_air:
            start_block_reason = "UAV đang trên không; Mission chỉ Start khi Landed."
        elif self._mission_execution_active:
            start_block_reason = "Mission đang chạy hoặc đang tạm dừng."
        return {
            "loaded": loaded,
            "actions_built": bool(loaded and self._action_list_built),
            "plan_ready": self._mission_plan_ready,
            "validated": self._mission_validated,
            "uploaded": self._mission_uploaded,
            "execution_active": bool(self._mission_execution_active),
            "execution_paused": bool(self._mission_execution_paused),
            "execution_pending": bool(self._mission_start_pending),
            "in_air": in_air,
            "waypoint_count": (
                len(self._mission_definition["waypoints"]) if loaded else 0
            ),
            "loaded_camera_footprint_side_m": (
                self._route_camera_footprint_side_m(
                    self._route_data["source_route"]
                ) if self._route_data else None
            ),
            "source": self.mission_source_label.text(),
            "status": self.mission_status_label.text(),
            "upload_status": self.mission_upload_status_label.text(),
            "progress": self.mission_progress_label.text(),
            "progress_percent": self.mission_progress_bar.value(),
            "default_altitude_m": self.takeoff_altitude.value(),
            "default_speed_m_s": self.default_speed.value(),
            "max_start_distance_m": self.max_start_distance.value(),
            "end_action": self.end_action.currentData(),
            "start_block_reason": start_block_reason,
            "can_load": self.load_mission_button.isEnabled(),
            "can_build": self.build_actions_button.isEnabled(),
            "can_create_plan": self.create_plan_button.isEnabled(),
            "can_validate": self.validate_mission_button.isEnabled(),
            "can_upload": self.upload_mission_button.isEnabled(),
            "can_start": not bool(start_block_reason),
            "can_pause": bool(
                self._mission_execution_active
                and not self._mission_execution_paused
                and not self._mission_start_pending
                and telemetry_ready and self._sitl_control_confirmed
            ),
            "can_resume": bool(
                self._mission_execution_active
                and self._mission_execution_paused
                and telemetry_ready and self._sitl_control_confirmed
            ),
            "can_stop": bool(
                self._mission_execution_active
                and not self._mission_start_pending
                and telemetry_ready and self._sitl_control_confirmed
            ),
        }

    def _emit_mission_workflow_state(self):
        state = self.mission_workflow_snapshot()
        if state != self._last_mission_workflow:
            self._last_mission_workflow = state
            self.mission_workflow_changed.emit(json.dumps(state, ensure_ascii=False))

    def apply_map_mission_settings(
            self, altitude_m, speed_m_s, start_distance_m, end_action):
        self.default_altitude.setValue(float(altitude_m))
        self.default_speed.setValue(float(speed_m_s))
        self.max_start_distance.setValue(float(start_distance_m))
        index = self.end_action.findData(str(end_action))
        if index < 0:
            raise ValueError("Hành động kết thúc Mission không hợp lệ.")
        self.end_action.setCurrentIndex(index)
        if self._mission_definition is not None:
            self._apply_defaults_to_all()
            self._mission_definition["end_action"] = self.end_action.currentData()
            self._invalidate_mission_plan(
                "Đã áp dụng cấu hình Mission từ tab Bản đồ."
            )
        self._refresh_controls()

    def closeEvent(self, event):
        if self._owns_client and self.drone_client.isRunning():
            if self._connected and self._telemetry_snapshot.get("in_air"):
                answer = QMessageBox.warning(
                    self,
                    "UAV đang bay",
                    "Đóng ứng dụng sẽ ngắt kênh telemetry; PX4 sẽ tự xử lý theo failsafe "
                    "đã cấu hình. Bạn có chắc muốn đóng không?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    event.ignore()
                    return
            self.drone_client.stop_worker()
        event.accept()
