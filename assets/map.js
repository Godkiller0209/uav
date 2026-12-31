// Tạo bản đồ tại Hà Nội.
const map = L.map('map').setView(
    [21.0285, 105.8542],
    13
);


L.tileLayer(
    'https://api.maptiler.com/maps/streets-v4/{z}/{x}/{y}.png?key=sNoxlO0FAES8rFELADJ5',
    {
        maxZoom: 20,

        attribution:
            '&copy; MapTiler &copy; OpenStreetMap contributors'
    }
).addTo(map);

let areas = [];
let draftPoints = [];
let selectedAreaId = null;
let isDrawing = false;
let isChoosingUavPosition = false;
let isChoosingSpiralCenter = false;
let spiralCenter = null;
let uavPosition = null;
let uavMarker = null;
let mapBridge = null;
let missionBridge = null;
let liveUavTelemetry = { connected: false };
let liveFleetTelemetry = [];
let routeStartPosition = null;
let routeStartSource = null;
let previousTrajectoryAlgorithm = 'waypoints';
let waypointMissionWorkflow = null;
let fleetMissionBridge = null;
let fleetMissionState = {};
let savedWaypointRoutePreview = null;
let waypointRoutePreviewRequestId = 0;
let liveUavMarker = null;
const fleetUavMarkers = new Map();
const fleetMissionTelemetryCards = new Map();
const fleetTrackingProgressCards = new Map();
let fleetTrackingRenderKey = '';
const liveTrackSegments = new Map();
const liveTrackLabels = new Map();
let fleetLegendKey = '';
let routePartitionData = null;
let displayedPolygonalSpiral = null;
let missionRouteData = null;
let missionTrackedRouteData = null;
let missionTrackingState = { state: 'IDLE', message: 'Chọn khu vực có tuyến Polygonal Spiral đã lưu.' };
let missionTelemetry = { connected: false, telemetry_stale: true };
let missionActionFeedback = null;

const REFERENCE_TRAJECTORY_COLOR = '#F59E0B';
const UNASSIGNED_ROUTE_COLOR = '#DC2626';
const ACTUAL_UAV_TRACK_COLORS = {
    'uav-1': '#1E40AF',
    'uav-2': '#C2410C',
    'uav-3': '#6D28D9'
};
const LIVE_TRACK_CHUNK_POINTS = 256;
const EARTH_RADIUS_M = 6371000;

// Keep GPS tracks above all reference paths even when a route is redrawn.
map.createPane('liveTrackPane').style.zIndex = '450';

const savedAreaLayer = L.layerGroup().addTo(map);
const draftLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const spiralLayer = L.layerGroup().addTo(map);
const polygonalSpiralLayer = L.layerGroup().addTo(map);
const waypointLayer = L.layerGroup().addTo(map);
const fleetWaypointMarkers = new Map();
let displayedWaypointVersion = null;
const assignedRouteLayer = L.layerGroup().addTo(map);
const missionRouteLayer = L.layerGroup().addTo(map);
const missionWaypointLayer = L.layerGroup().addTo(map);
const liveTrackLayer = L.layerGroup().addTo(map);
const liveUavLayer = L.layerGroup().addTo(map);
const fleetUavLayer = L.layerGroup().addTo(map);
const missionPreviewLayer = L.layerGroup().addTo(map);

const countLabel = document.getElementById('area-count');
const areaList = document.getElementById('area-list');

const TRAJECTORY_DISPLAY_LAYERS = [
    routeLayer,
    waypointLayer,
    spiralLayer,
    polygonalSpiralLayer,
    missionRouteLayer,
    missionWaypointLayer,
    missionPreviewLayer
];

function setLayerGroupVisibility(layerGroup, visible) {
    if (visible && !map.hasLayer(layerGroup)) {
        layerGroup.addTo(map);
    } else if (!visible && map.hasLayer(layerGroup)) {
        map.removeLayer(layerGroup);
    }
}

function configureMapLayerControls() {
    const controls = [
        {
            id: 'show-area-shapes',
            layers: [savedAreaLayer, draftLayer]
        },
        {
            id: 'show-uav-track',
            layers: [liveTrackLayer]
        },
        {
            id: 'show-trajectories',
            layers: TRAJECTORY_DISPLAY_LAYERS
        },
        {
            id: 'show-assigned-routes',
            layers: [assignedRouteLayer]
        }
    ];
    controls.forEach(({ id, layers }) => {
        const checkbox = document.getElementById(id);
        if (!checkbox) return;
        checkbox.addEventListener('change', () => {
            layers.forEach(layer => setLayerGroupVisibility(layer, checkbox.checked));
        });
    });

    const clearTrackButton = document.getElementById('clear-uav-track');
    if (clearTrackButton) {
        clearTrackButton.addEventListener('click', clearLiveTrack);
    }
}

configureMapLayerControls();

window.invalidateMapSize = () => map.invalidateSize();

function getSelectedArea() {
    return areas.find(area => area.id === selectedAreaId) || null;
}

function loadSelectedPolygonalSpiral() {
    if (mapBridge && selectedAreaId
            && document.getElementById('trajectory-algorithm').value
                === 'polygonal_spiral') {
        mapBridge.load_polygonal_spiral(selectedAreaId);
    }
}

function loadMissionRoutePreview() {
    if (document.getElementById('trajectory-algorithm').value === 'waypoints') {
        missionPreviewLayer.clearLayers();
        missionRouteData = null;
        renderMissionRouteSummary();
        return;
    }
    const trackingState = String((missionTrackingState && missionTrackingState.state) || 'IDLE').toUpperCase();
    if (missionTrackedRouteData
            && ['STARTING', 'ACTIVE', 'PAUSED', 'STOPPING'].includes(trackingState)) {
        return;
    }
    missionPreviewLayer.clearLayers();
    missionRouteData = null;
    if (!missionBridge || !selectedAreaId) {
        renderMissionRouteSummary();
        return;
    }
    const requestedAreaId = selectedAreaId;
    missionBridge.load_route_for_area(requestedAreaId, routeJson => {
        if (requestedAreaId !== selectedAreaId
                || document.getElementById('trajectory-algorithm').value === 'waypoints') return;
        let route;
        try {
            route = JSON.parse(routeJson);
        } catch (error) {
            route = { is_valid: false, error: 'Không đọc được tuyến đã lưu.' };
        }
        missionRouteData = route.is_valid ? route : null;
        if (missionRouteData && !displayedPolygonalSpiral) {
            missionRouteData.segments.forEach(segment => {
                L.polyline(
                    pathSegmentLatLngs(segment, missionRouteData.local_frame_origin),
                    {
                        color: REFERENCE_TRAJECTORY_COLOR,
                        weight: 3,
                        opacity: 0.9,
                        dashArray: '8, 7'
                    }
                ).bindTooltip(
                    `${missionSegmentLabel(segment.kind)} ${segment.index}`
                    + `<br>${segment.equation}`
                ).addTo(missionPreviewLayer);
            });
        }
        renderMissionRouteSummary(route);
        renderMissionTrackingState(missionTrackingState);
    });
}

function missionSegmentLabel(kind) {
    if (kind === 'circular_arc') return 'Bo góc';
    if (kind === 'terminal_transition') return 'Vào trọng tâm';
    if (kind === 'transition') return 'Chuyển lớp';
    return 'Quét';
}

function renderMissionRouteSummary(route = missionRouteData) {
    const summary = document.getElementById('mission-route-summary');
    if (route && route.is_valid) {
        const curves = route.segments.filter(item => item.kind === 'circular_arc').length;
        const transitions = route.segments.filter(item => item.kind === 'transition').length;
        const centerTerminal = route.segments.filter(
            item => item.kind === 'terminal_transition'
        ).length;
        const centerWarning = route.has_center_terminal
            ? '' : ' Tuyến cũ chưa có đoạn vào trọng tâm; hãy tạo lại ở tab Khu vực.';
        summary.textContent = `${route.area_name}: ${route.segment_count} đoạn, `
            + `${curves} cung bo góc, ${transitions} đoạn chuyển lớp, `
            + `${centerTerminal} đoạn vào trọng tâm, `
            + `tổng ${route.path_length_m.toFixed(1)} m. `
            + 'Độ cao mục tiêu lấy từ ô độ cao bám quỹ đạo.' + centerWarning;
    } else if (route && route.error) {
        summary.textContent = route.error;
    } else {
        summary.textContent = selectedAreaId
            ? 'Đang kiểm tra tuyến Polygonal Spiral đã lưu…'
            : 'Chọn khu vực có quỹ đạo Polygonal Spiral đã lưu.';
    }
    updateMissionControls();
}

function renderMissionTrackingState(state) {
    missionTrackingState = state || { state: 'IDLE', message: 'Chưa chạy lượt bám.' };
    const progress = document.getElementById('mission-tracking-progress');
    const stateName = String(missionTrackingState.state || 'IDLE').toUpperCase();
    if (missionTrackedRouteData
            && ['STOPPED', 'COMPLETED', 'FAILED', 'FAULT', 'DISCONNECTED'].includes(stateName)) {
        missionTrackedRouteData = null;
        loadMissionRoutePreview();
    }
    renderMissionReadinessStatus();

    if (missionTrackingState.segment_count) {
        const index = Number(missionTrackingState.segment_index || 1);
        const count = Number(missionTrackingState.segment_count);
        const routeIndex = Number(missionTrackingState.route_segment_index);
        const routeCount = Number(missionTrackingState.route_segment_count);
        const isApproach = missionTrackingState.segment_type === 'approach';
        const crossTrack = Number(missionTrackingState.cross_track_error_m);
        const distance = Number(missionTrackingState.distance_to_endpoint_m);
        const progressLabel = isApproach
            ? `Tiếp cận · chặng ${index}/${count}`
            : Number.isInteger(routeIndex) && routeIndex > 0
                ? `Đoạn tuyến ${routeIndex}/${routeCount}`
                : `Đoạn ${index}/${count}`;
        progress.textContent = progressLabel
            + (!isApproach && missionTrackingState.segment_type
                ? ` · ${missionTrackingState.segment_type}` : '')
            + (Number.isFinite(crossTrack) ? ` · e_ct ${crossTrack.toFixed(2)} m` : '')
            + (Number.isFinite(distance) ? ` · tới đầu mút ${distance.toFixed(1)} m` : '');
    } else {
        if (stateName === 'IDLE') {
            progress.textContent = 'Chưa bắt đầu bám quỹ đạo Polygonal Spiral.';
        } else if (stateName === 'STOPPED') {
            progress.textContent = 'Lượt bám quỹ đạo Polygonal Spiral đã dừng theo yêu cầu.';
        } else if (stateName === 'COMPLETED') {
            progress.textContent = 'Đã hoàn tất bám quỹ đạo Polygonal Spiral.';
        } else {
            progress.textContent = missionTrackingState.message || 'Chưa chạy lượt bám quỹ đạo.';
        }
    }
    updateMissionControls();
}

function renderMissionReadinessStatus() {
    const panel = document.getElementById('mission-error');
    const telemetry = missionTelemetry || {};
    const trackingState = String(
        (missionTrackingState && missionTrackingState.state) || 'IDLE'
    ).toUpperCase();
    const connected = telemetry.connected === true;
    const fresh = connected && telemetry.telemetry_stale === false;
    const authorized = telemetry.sitl_control_authorized === true;
    const px4Severity = String(telemetry.px4_status_severity || '').toUpperCase();
    const px4Text = String(telemetry.px4_status_text || '').trim();
    const px4Levels = {
        INFO: 0, DEBUG: 0, NOTICE: 1, WARNING: 1, ERROR: 2,
        CRITICAL: 3, ALERT: 3, EMERGENCY: 3
    };
    const px4Level = Object.prototype.hasOwnProperty.call(px4Levels, px4Severity)
        ? px4Levels[px4Severity] : -1;
    const gpsFix = String(telemetry.gps_fix || '').toUpperCase();
    const gpsUnavailable = !gpsFix
        || ['NO_GPS', 'NO_FIX', 'UNKNOWN', 'NONE'].includes(gpsFix);
    let severity = 'info';
    let message;

    if (!connected) {
        severity = 'warning';
        message = 'Chưa kết nối UAV.';
    } else if (!fresh) {
        severity = 'error';
        message = 'Telemetry stale; chưa thể đánh giá độ sẵn sàng bay.';
    } else if (px4Level >= 3 && px4Text) {
        severity = 'critical';
        message = `PX4 ${px4Severity}: ${px4Text}`;
    } else if (trackingState === 'FAULT') {
        severity = 'critical';
        message = missionTrackingState.message || 'Lỗi nghiêm trọng khi bám quỹ đạo.';
    } else if (px4Level >= 2 && px4Text) {
        severity = 'error';
        message = `PX4 ${px4Severity}: ${px4Text}`;
    } else if (trackingState === 'RETURNING') {
        message = 'Đã hoàn tất tuyến tìm kiếm; UAV đang RTL về Home.';
    } else if (trackingState === 'RTH_COMPLETED') {
        message = 'UAV đã RTL về Home và hạ cánh.';
    } else if (!authorized) {
        severity = 'warning';
        message = 'Chưa xác nhận PX4 SITL; các lệnh điều khiển đang khóa.';
    } else if (trackingState === 'FAILED' || trackingState === 'ERROR') {
        severity = 'error';
        message = missionTrackingState.message || 'Lượt bám quỹ đạo gặp lỗi.';
    } else if (px4Level === 1 && px4Text) {
        severity = 'warning';
        message = `PX4 ${px4Severity} gần nhất: ${px4Text}`;
    } else if (telemetry.health_global_ok === false) {
        severity = 'warning';
        message = 'PX4 chưa xác nhận GPS/global position; chưa sẵn sàng bay.';
    } else if (telemetry.health_home_ok === false) {
        severity = 'warning';
        message = 'PX4 chưa xác nhận Home position; chưa sẵn sàng bay.';
    } else if (telemetry.health_local_ok === false) {
        severity = 'warning';
        message = 'Local position health chưa đạt; chưa sẵn sàng bám quỹ đạo.';
    } else if (gpsUnavailable || telemetry.health_global_ok !== true
            || telemetry.health_home_ok !== true || telemetry.health_local_ok !== true) {
        severity = 'warning';
        message = 'Đang chờ đủ GPS, Home và position health để đánh giá độ sẵn sàng.';
    } else if (missionActionFeedback) {
        severity = missionActionFeedback.severity;
        message = missionActionFeedback.message;
    } else if (trackingState === 'ACTIVE' && telemetry.flight_mode !== 'OFFBOARD') {
        severity = 'warning';
        message = 'Lượt bám đang hoạt động nhưng PX4 chưa báo mode OFFBOARD.';
    } else if (['STARTING', 'ACTIVE', 'PAUSED', 'STOPPING'].includes(trackingState)) {
        message = 'Không có lỗi PX4 mới; các điều kiện điều khiển quỹ đạo đạt.';
    } else if (telemetry.armed === true && telemetry.in_air === true) {
        message = 'Không phát hiện lỗi PX4; các điều kiện an toàn bay đạt.';
    } else {
        message = 'GPS, Home và position health đạt; sẵn sàng thử Arm/Takeoff thủ công.';
    }

    const panelClass = `severity-${severity}`;
    if (panel.className !== panelClass) panel.className = panelClass;
    if (panel.textContent !== message) panel.textContent = message;
}

function updateMissionTelemetry(telemetry) {
    missionTelemetry = telemetry || { connected: false };
    updateMissionControls();
    renderMissionReadinessStatus();
}

function setMissionReadinessMessage(message, severity) {
    const feedbackSeverity = String(severity || '').toLowerCase();
    if (feedbackSeverity === 'error' || feedbackSeverity === 'critical') {
        missionActionFeedback = {
            message: String(message || 'Lệnh điều khiển thất bại.'),
            severity: feedbackSeverity
        };
    } else {
        missionActionFeedback = null;
    }
    renderMissionReadinessStatus();
}

function updateMissionControls() {
    const telemetry = missionTelemetry || {};
    const gpsFix = String(telemetry.gps_fix || '').toUpperCase();
    const ready = telemetry.connected === true
        && telemetry.telemetry_stale === false
        && telemetry.sitl_control_authorized === true
        && telemetry.health_global_ok === true
        && telemetry.health_home_ok === true
        && telemetry.health_local_ok === true
        && Boolean(gpsFix)
        && !['NO_GPS', 'NO_FIX', 'UNKNOWN', 'NONE'].includes(gpsFix)
        && telemetry.armed === true
        && telemetry.in_air === true
        && telemetry.flight_mode !== 'MISSION'
        && !['CRITICAL', 'ALERT', 'EMERGENCY'].includes(
            String(telemetry.px4_status_severity || '').toUpperCase()
        );
    const state = String((missionTrackingState && missionTrackingState.state) || 'IDLE').toUpperCase();
    const fault = state === 'FAULT';
    const routeLocked = ['ACTIVE', 'STARTING', 'STOPPING', 'RETURNING'].includes(state);
    const routeReady = Boolean(
        missionRouteData && missionRouteData.is_valid
        && missionRouteData.has_center_terminal === true
    );
    const inputs = [
        'mission-tracking-altitude', 'mission-v-ref', 'mission-k-e'
    ];
    inputs.forEach(id => { document.getElementById(id).disabled = routeLocked; });
    document.getElementById('mission-start-tracking').disabled =
        !(ready && routeReady && !fault && !routeLocked);
    document.getElementById('mission-pause-tracking').disabled = state !== 'ACTIVE';
    document.getElementById('mission-resume-tracking').disabled = !(state === 'PAUSED' && ready);
    document.getElementById('mission-stop-tracking').disabled =
        !['ACTIVE', 'PAUSED', 'STARTING', 'FAULT'].includes(state);
}

function switchMapPanel(tab) {
    const areaSelected = tab === 'area';
    document.getElementById('area-tab').classList.toggle('active', areaSelected);
    document.getElementById('mission-tab').classList.toggle('active', !areaSelected);
    document.getElementById('area-tab').setAttribute('aria-selected', String(areaSelected));
    document.getElementById('mission-tab').setAttribute('aria-selected', String(!areaSelected));
    document.getElementById('map-panel-content').hidden = !areaSelected;
    document.getElementById('mission-panel').hidden = areaSelected;
    if (!areaSelected) updateMissionRouteMode();
}

function updateMissionRouteMode() {
    const algorithm = document.getElementById('trajectory-algorithm').value;
    const isWaypoints = algorithm === 'waypoints';
    const isPolygonal = algorithm === 'polygonal_spiral';
    document.getElementById('mission-route-waypoints').hidden = !(isWaypoints || isPolygonal);
    document.getElementById('mission-route-nctef').hidden = !isPolygonal;
    document.getElementById('mission-route-unavailable').hidden =
        isWaypoints || isPolygonal;
    renderFleetMission(fleetMissionState);
}

function renderFleetMission(state) {
    fleetMissionState = state || {};
    updateWaypointSurveyStyles();
    const method = document.getElementById('trajectory-algorithm').value;
    const continuous = method === 'polygonal_spiral';
    const version = continuous ? displayedPolygonalSpiral?.route_version
        : savedWaypointRoutePreview?.route_version;
    const sameRoute = state && state.area === selectedAreaId
        && state.method === method && (state.recovery || state.version === version)
        && (state.recovery || continuous || Math.abs(Number(document.getElementById('spacing').value) - state.footprint) <= 1e-6);
    const rows = state?.rows || [];
    if (!state.recovery && routePartitionData?.recovery && routePartitionData.algorithm === method
            && !isCurrentWaypointRecovery(routePartitionData)
            && !isCurrentSpiralRecovery(routePartitionData)
            && routePartitionData.area_id === selectedAreaId && !state.locked) {
        assignedRouteLayer.clearLayers();
        clearAssignmentLegend();
        routePartitionData = null;
    }
    const showRows = (sameRoute || state?.locked) && state?.method === method;
    document.getElementById('fleet-mission-title').textContent = continuous
        ? 'Bám quỹ đạo Polygonal Spiral · Đội UAV' : 'Waypoint Mission · Đội UAV';
    document.getElementById('fleet-tracking-note').hidden = !continuous;
    document.getElementById('fleet-plan-summary').textContent = showRows
        ? `${state.name} · ${rows.length} nhóm · Phiên bản ${state.version.slice(0, 8)}`
        : `Tạo tuyến ${continuous ? 'Xoắn ốc đa giác' : 'Waypoints'} ở Khu vực.`;
    document.getElementById('fleet-upload').hidden = continuous;
    document.getElementById('fleet-upload').disabled = !(sameRoute && state.can_upload);
    document.getElementById('fleet-start').disabled = !(sameRoute && state.can_start);
    const recoveryMessage = document.getElementById('fleet-recovery-message');
    recoveryMessage.textContent = state.recovery_status?.message || '';
    recoveryMessage.hidden = !recoveryMessage.textContent;
    document.getElementById('open-fleet-mission').hidden = !sameRoute;
    document.getElementById('mission-route-nctef').hidden = !continuous || !!state?.locked;
    const host = document.getElementById('fleet-mission-rows');
    if (continuous && showRows) {
        const key = JSON.stringify([
            state.version, state.issues,
            rows.map(({progress, segment, segment_type, cross_track_m, ...card}) => card)
        ]);
        if (key === fleetTrackingRenderKey) {
            rows.forEach(updateFleetTrackingProgress);
            return;
        }
        fleetTrackingRenderKey = key;
    } else {
        fleetTrackingRenderKey = '';
    }
    host.replaceChildren();
    fleetMissionTelemetryCards.clear();
    fleetTrackingProgressCards.clear();
    if (!showRows) return;
    const labels = {
        PENDING: 'Chờ phân công', ASSIGNED: 'Đã phân công', UPLOADING: 'Đang upload',
        UPLOADED: 'Đã upload', UPLOAD_ERROR: 'Upload thất bại', STARTING: 'Đang bắt đầu',
        RUNNING: 'Đang thực hiện', PAUSED: 'Tạm dừng', STOPPED: 'Đã dừng',
        INTERRUPTED: 'Gián đoạn', COMPLETED: 'Hoàn thành tuyến', UNKNOWN: 'Chưa rõ',
        HELD_FOR_REPLAN: 'Đang giữ vị trí', PREPARED: 'Tuyến mới hợp lệ', PREPARE_ERROR: 'Lỗi chuẩn bị',
    };
    for (const row of rows) {
        const card = document.createElement('article');
        card.className = 'fleet-mission-card';
        if (/^#[0-9a-f]{6}$/i.test(row.marker_color || '')) {
            card.style.setProperty('--vehicle-color', row.marker_color);
        }
        const title = document.createElement('strong');
        title.textContent = `${row.label} · Nhóm ${row.group}`;
        const status = document.createElement('span');
        status.textContent = labels[row.phase] || row.phase;
        card.append(title, status);
        const telemetry = {};
        for (const field of ['connection', 'mode', 'motion', 'readiness']) {
            telemetry[field] = document.createElement('small');
            telemetry[field].className = `fleet-card-${field}`;
            card.append(telemetry[field]);
        }
        fleetMissionTelemetryCards.set(row.vehicle, telemetry);
        if (continuous && row.settings) {
            const settings = document.createElement('small');
            const [altitude, speed, gain, endAction] = row.settings;
            const endLabel = {rtl: 'RTL về Home', land: 'Hạ cánh', hold: 'Giữ vị trí'}[endAction];
            settings.textContent = `${altitude} m AGL · V_ref ${speed} m/s · k_e ${gain} m⁻¹`;
            card.append(settings);
            if (endLabel) {
                const ending = document.createElement('small');
                ending.textContent = `Khi hoàn tất · ${endLabel}`;
                card.append(ending);
            }
        }
        if (row.total) {
            const progress = document.createElement('progress');
            const count = document.createElement('small');
            if (continuous) {
                progress.max = 1;
                fleetTrackingProgressCards.set(row.vehicle, {progress, count});
                updateFleetTrackingProgress(row);
            } else {
                progress.max = state.recovery ? 1 : row.total;
                progress.value = state.recovery ? row.progress ?? 0 : row.current;
                count.textContent = state.recovery
                    ? `${(100 * (row.progress ?? 0)).toFixed(1)}% tuyến tái phân công · ${row.current}/${row.total} waypoint`
                    : `${row.current}/${row.total} waypoint`;
                progress.setAttribute('aria-label', count.textContent);
            }
            card.append(progress, count);
        }
        if (row.message) {
            const detail = document.createElement('small');
            detail.textContent = row.message;
            card.append(detail);
        }
        if (row.readiness && row.readiness !== row.message) {
            const readiness = document.createElement('small');
            readiness.textContent = row.readiness;
            card.append(readiness);
        }
        if (['RUNNING', 'PAUSED', 'UNKNOWN'].includes(row.phase)) {
            const controls = document.createElement('div');
            controls.className = 'mission-action-grid';
            const actions = [['pause', 'Pause'], ['resume', 'Resume'], ['rth', 'RTH']];
            for (const [action, label] of actions) {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'control-button';
                button.textContent = label;
                button.disabled = !!row.pending || !row.controls
                    || (action === 'pause' && row.phase !== 'RUNNING')
                    || (action === 'resume' && row.phase !== 'PAUSED')
                    || (action === 'rth' && !row.in_air);
                button.addEventListener('click', () => {
                    fleetMissionBridge.control(method, row.vehicle, action, showFleetMissionMessage);
                });
                controls.append(button);
            }
            card.append(controls);
        }
        if (row.can_close) {
            const close = document.createElement('button');
            close.type = 'button';
            close.className = 'control-button';
            close.textContent = 'Đóng lượt chưa rõ';
            close.addEventListener('click', () => {
                fleetMissionBridge.control(method, row.vehicle, 'close_unknown', showFleetMissionMessage);
            });
            card.append(close);
        }
        host.append(card);
    }
    updateFleetMissionTelemetry();
    if (state.issues?.length && !state.locked) {
        const issues = document.createElement('div');
        issues.className = 'message';
        issues.textContent = state.issues.join(' · ');
        host.append(issues);
    }
}

function updateFleetTrackingProgress(row) {
    const card = fleetTrackingProgressCards.get(row.vehicle);
    if (!card) return;
    const segment = ['approach', 'recovery_transit'].includes(row.segment_type) ? 'Tiếp cận tuyến'
        : row.segment ? `Đoạn ${row.segment}/${row.total}` : `${row.total} đoạn`;
    const error = Number.isFinite(row.cross_track_m)
        ? ` · Lệch ngang ${row.cross_track_m.toFixed(2)} m` : '';
    const text = `${(100 * row.progress).toFixed(1)}% · ${segment}${error}`;
    card.progress.value = row.progress;
    if (card.count.textContent !== text) {
        card.count.textContent = text;
        card.progress.setAttribute('aria-label', text);
    }
}

function updateFleetMissionTelemetry() {
    for (const state of liveFleetTelemetry) {
        const card = fleetMissionTelemetryCards.get(state?.vehicle_id);
        if (!card) continue;
        const identified = state.identity_status === 'OK';
        const fresh = state.connected === true && identified && state.telemetry_stale === false;
        let connection = 'Chưa kết nối';
        if (state.connection_status === 'CONNECTING') connection = 'Đang kết nối';
        else if (state.identity_status === 'MISMATCH') connection = 'System ID không khớp';
        else if (state.connected && !identified) connection = 'Chờ xác thực System ID';
        else if (state.connected) connection = fresh ? 'Đã kết nối · Telemetry Fresh'
            : 'Đã kết nối · Telemetry cũ';
        updateFleetCardText(card.connection, connection);
        card.connection.classList.toggle('has-warning', !fresh);

        const mode = fresh ? [
            state.flight_mode,
            state.armed === true ? 'Armed' : state.armed === false ? 'Disarmed' : '',
            state.in_air === true ? 'Đang bay' : state.in_air === false ? 'Mặt đất' : ''
        ].filter(Boolean).join(' · ') : '';
        updateFleetCardText(card.mode, mode || 'Chế độ bay —');
        const altitude = fresh && Number.isFinite(state.relative_altitude_m)
            ? `${state.relative_altitude_m.toFixed(1)} m` : '—';
        const speed = fresh && Number.isFinite(state.ground_speed_m_s)
            ? `${state.ground_speed_m_s.toFixed(1)} m/s` : '—';
        updateFleetCardText(card.motion, `Cao tương đối ${altitude} · Tốc độ ngang ${speed}`);

        const issues = state.waypoint_readiness_issues;
        const ready = issues.length === 0;
        updateFleetCardText(card.readiness, ready ? 'Sẵn sàng nhận nhóm'
            : `Chưa sẵn sàng nhận nhóm · ${issues.join(' · ')}`);
        card.readiness.classList.toggle('is-ready', ready);
    }
}

function updateFleetCardText(element, text) {
    if (element.textContent !== text) element.textContent = text;
}

function showFleetMissionMessage(message) {
    document.getElementById('fleet-mission-message').textContent = message || '';
}

function requestFleetMission(action) {
    if (!fleetMissionBridge) return;
    fleetMissionBridge.request(
        document.getElementById('trajectory-algorithm').value,
        action, selectedAreaId || '', fleetMissionState.version || '',
        Number(document.getElementById('spacing').value), showFleetMissionMessage
    );
}

function saveAreas() {
    if (!mapBridge) {
        showMessage('Chưa kết nối được với ứng dụng Python.');
        return;
    }
    mapBridge.save_search_areas(JSON.stringify({
        schema_version: 1,
        areas: areas
    }));
}

function showMessage(message) {
    document.getElementById('message').textContent = message;
}

function clearDisplayedRoute() {
    routeLayer.clearLayers();
    waypointLayer.clearLayers();
    fleetWaypointMarkers.clear();
    displayedWaypointVersion = null;
    spiralLayer.clearLayers();
    polygonalSpiralLayer.clearLayers();
    assignedRouteLayer.clearLayers();
    routePartitionData = null;
    displayedPolygonalSpiral = null;
    clearAssignmentLegend();
    routeStartPosition = null;
    routeStartSource = null;
}

function isCurrentWaypointRecovery(partition, route = savedWaypointRoutePreview) {
    return partition?.recovery === true && partition.algorithm === 'waypoints'
        && document.getElementById('trajectory-algorithm').value === 'waypoints'
        && partition.area_id === selectedAreaId
        && partition.original_route_version === route?.route_version;
}

function isCurrentSpiralRecovery(partition, trajectory = displayedPolygonalSpiral) {
    return partition?.recovery === true && partition.algorithm === 'polygonal_spiral'
        && document.getElementById('trajectory-algorithm').value === 'polygonal_spiral'
        && partition.area_id === selectedAreaId
        && partition.original_route_version === trajectory?.route_version;
}

function renderRoutePartition(partition) {
    const isWaypoints = partition?.algorithm === 'waypoints';
    const isPolygonalSpiral = partition?.algorithm === 'polygonal_spiral';
    if (partition?.recovery && (partition.area_id !== selectedAreaId
            || document.getElementById('trajectory-algorithm').value !== partition.algorithm)) return;
    if (isWaypoints && partition.recovery && !isCurrentWaypointRecovery(partition)) return;
    if (isPolygonalSpiral && partition.recovery && !isCurrentSpiralRecovery(partition)) return;
    if (isWaypoints && !partition.recovery && (
        document.getElementById('trajectory-algorithm').value !== 'waypoints'
        || !waypointPreviewMatchesCurrentSettings(savedWaypointRoutePreview)
        || partition.route_version !== savedWaypointRoutePreview.route_version
    )) {
        return;
    }
    if (isPolygonalSpiral && !partition.recovery && (
        document.getElementById('trajectory-algorithm').value !== 'polygonal_spiral'
        || !displayedPolygonalSpiral
        || partition.area_id !== displayedPolygonalSpiral.area_id
        || partition.route_version !== displayedPolygonalSpiral.route_version
    )) {
        return;
    }
    assignedRouteLayer.clearLayers();
    routePartitionData = partition && typeof partition === 'object'
        ? partition : null;
    clearAssignmentLegend();
    if (!routePartitionData || !Array.isArray(routePartitionData.partitions)) {
        return;
    }

    const visibleParts = routePartitionData.partitions.filter(partitionPart =>
        Array.isArray(partitionPart.points)
        && partitionPart.points.length >= (isWaypoints && partition.recovery ? 1 : 2)
    );
    const hasAssignments = !partition.assignment_error
        && visibleParts.length > 0
        && visibleParts.length === partition.partitions.length;
    if (isWaypoints) {
        routeLayer.clearLayers();
        missionRouteLayer.clearLayers();
        if (partition.recovery) {
            missionWaypointLayer.clearLayers();
            missionPreviewLayer.clearLayers();
            spiralLayer.clearLayers();
            polygonalSpiralLayer.clearLayers();
            showFleetWaypointMarkers(savedWaypointRoutePreview);
        }
        if (!hasAssignments) {
            if (!partition.recovery) renderUnassignedWaypointLine(savedWaypointRoutePreview.waypoints);
            return;
        }
    }
    if (isPolygonalSpiral) {
        missionPreviewLayer.clearLayers();
        if (!hasAssignments) {
            renderUnassignedPolygonalSpiral(displayedPolygonalSpiral);
            return;
        }
        polygonalSpiralLayer.clearLayers();
    }
    visibleParts.forEach((part, index) => {
        const color = /^#[0-9a-f]{6}$/i.test(String(part.marker_color || ''))
            ? part.marker_color : '#64748B';
        const sections = part.search_sections || [[part.approach_start, ...part.points]];
        const lines = sections.map(section => section.map(point => [Number(point.lat), Number(point.lon)]));
        if (part.search_sections) {
            let start = [part.approach_start.lat, part.approach_start.lon];
            for (const line of lines) {
                L.polyline([start, line[0]], {color, opacity: 0.4, weight: 2, dashArray: '2, 8'})
                    .bindTooltip('Chặng tiếp cận').addTo(assignedRouteLayer);
                start = line[line.length - 1];
            }
        }
        L.polyline(lines, {
            color,
            weight: 2.8,
            opacity: 0.665,
            dashArray: '8, 9.1',
            lineCap: 'round',
            lineJoin: 'round'
        }).bindTooltip(
            `${part.label} · phần ${index + 1}/${visibleParts.length}`
            + `<br>${partition.recovery ? 'Tuyến mới ' : ''}`
            + `${Number(part.flight_length_m ?? part.path_length_m).toFixed(1)} m`
            + (routePartitionData.algorithm === 'waypoints'
                ? `<br>${String(part.start_waypoint_id)} → `
                    + `${String(part.end_waypoint_id)}`
                    + `<br>Tiếp cận ${Number(part.approach_distance_m).toFixed(1)} m`
                : (partition.recovery
                    ? `<br>Tìm kiếm ${Number(part.path_length_m).toFixed(1)} m`
                        + ` · Nối ${Number(part.transit_length_m).toFixed(1)} m`
                    : `<br>Đoạn thẳng ${Number(part.straight_length_m).toFixed(1)} m`)
                    + `<br>Tiếp cận ${Number(part.approach_distance_m).toFixed(1)} m`)
        ).addTo(assignedRouteLayer);
        addAssignmentLegendItem(`Tuyến ${part.label}`, color, true);
    });
}

function clearAssignmentLegend() {
    const host = document.getElementById('assignment-legend-items');
    if (host) host.replaceChildren();
}

function addAssignmentLegendItem(label, color, dashed = false) {
    const host = document.getElementById('assignment-legend-items');
    if (!host) return;
    const row = document.createElement('div');
    row.className = 'map-legend-item assignment-legend-item';
    const symbol = document.createElement('span');
    symbol.className = 'map-legend-symbol assignment-legend-symbol';
    symbol.classList.toggle('assignment-legend-dashed', dashed);
    symbol.style.setProperty('--assignment-color', color);
    const caption = document.createElement('span');
    caption.textContent = label;
    row.append(symbol, caption);
    host.append(row);
}

function isFreshFleetVehicle(state) {
    return Boolean(
        state && state.connected === true
        && state.telemetry_stale === false
        && state.identity_status === 'OK'
        && typeof state.lat === 'number' && Number.isFinite(state.lat)
        && typeof state.lon === 'number' && Number.isFinite(state.lon)
        && Number(state.lat) >= -90 && Number(state.lat) <= 90
        && Number(state.lon) >= -180 && Number(state.lon) <= 180
    );
}

function updateLiveFleet(states) {
    const hadFreshOrigin = hasFreshRouteOrigin();
    liveFleetTelemetry = Array.isArray(states) ? states.slice() : [];
    const freshIds = new Set();
    const activeIds = new Set();
    liveFleetTelemetry.forEach(state => {
        if (!state || state.connected !== true) {
            return;
        }
        const lat = state.lat;
        const lon = state.lon;
        if (typeof lat !== 'number' || typeof lon !== 'number'
                || !Number.isFinite(lat) || !Number.isFinite(lon)
                || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
            return;
        }
        const vehicleId = String(state.vehicle_id || '');
        if (!vehicleId) return;
        const fresh = isFreshFleetVehicle(state);
        if (fresh) {
            freshIds.add(vehicleId);
            appendLiveTrackPoint(vehicleId, [lat, lon], state.label, state.marker_color);
        }
        if (vehicleId === 'uav-1' && fresh) {
            const oldMarker = fleetUavMarkers.get(vehicleId);
            if (oldMarker) {
                fleetUavLayer.removeLayer(oldMarker);
                fleetUavMarkers.delete(vehicleId);
            }
            return;
        }
        activeIds.add(vehicleId);
        const markerColor = /^#[0-9a-f]{6}$/i.test(String(state.marker_color || ''))
            ? state.marker_color : '#64748B';
        let marker = fleetUavMarkers.get(vehicleId);
        if (!marker) {
            marker = L.marker([lat, lon], {
                icon: createUavLocationIcon(markerColor),
                keyboard: false
            }).addTo(fleetUavLayer);
            fleetUavMarkers.set(vehicleId, marker);
        } else {
            moveMarkerIfChanged(marker, lat, lon);
        }
        const opacity = fresh ? 1 : 0.55;
        if (marker.options.opacity !== opacity) marker.setOpacity(opacity);
        updateMarkerTooltip(marker,
            `${String(state.label || vehicleId)} · `
            + `${fresh ? 'Telemetry Fresh' : (state.telemetry_stale
                ? 'Telemetry cũ' : 'System ID chưa xác thực')}`
        );
    });

    for (const vehicleId of liveTrackSegments.keys()) {
        if (!freshIds.has(vehicleId)) liveTrackSegments.delete(vehicleId);
    }
    [...fleetUavMarkers.entries()].forEach(([vehicleId, marker]) => {
        if (activeIds.has(vehicleId)) return;
        fleetUavLayer.removeLayer(marker);
        fleetUavMarkers.delete(vehicleId);
    });
    renderFleetLegend(liveFleetTelemetry.filter(state =>
        state && state.connected === true && state.vehicle_id !== 'uav-1'
        && typeof state.lat === 'number' && Number.isFinite(state.lat)
        && typeof state.lon === 'number' && Number.isFinite(state.lon)
    ));
    updateFleetMissionTelemetry();
    if (hadFreshOrigin !== hasFreshRouteOrigin()) updateStartPositionButton();
}

function renderFleetLegend(states) {
    const host = document.getElementById('fleet-legend-items');
    if (!host) return;
    const key = JSON.stringify(states.map(state =>
        [state.vehicle_id, state.label, state.marker_color]
    ));
    if (key === fleetLegendKey) return;
    fleetLegendKey = key;
    host.replaceChildren();
    states.forEach(state => {
        const color = /^#[0-9a-f]{6}$/i.test(String(state.marker_color || ''))
            ? state.marker_color : '#64748B';
        const row = document.createElement('div');
        row.className = 'map-legend-item fleet-legend-item';
        const symbol = document.createElement('span');
        symbol.className = 'map-legend-symbol fleet-legend-symbol';
        symbol.style.setProperty('--fleet-color', color);
        const caption = document.createElement('span');
        caption.textContent = `Vị trí ${String(state.label || state.vehicle_id)}`;
        row.append(symbol, caption);
        host.append(row);
    });
}

function hasFreshFleetPosition() {
    return liveFleetTelemetry.some(isFreshFleetVehicle);
}

function hasFreshRouteOrigin() {
    return hasFreshFleetPosition()
        || (liveFleetTelemetry.length === 0
            && hasValidLiveUavPosition(liveUavTelemetry));
}

function clearWaypointRoutePreviewLayers() {
    clearDisplayedRoute();
    missionRouteLayer.clearLayers();
    missionWaypointLayer.clearLayers();
    missionPreviewLayer.clearLayers();
    missionRouteData = null;
    if (mapBridge) mapBridge.clear_mission_route();
}

function waypointPreviewAreaId(route) {
    if (route && route.area_id) return String(route.area_id);
    const area = route && Array.isArray(route.areas) ? route.areas[0] : null;
    return area && area.area_id ? String(area.area_id) : '';
}

function waypointPreviewFootprint(route) {
    return Number(route.camera_footprint_side_m
        ?? route.coverage_spacing_m ?? route.spacing_m);
}

function waypointPreviewMatchesCurrentSettings(route) {
    if (!route || waypointPreviewAreaId(route) !== String(selectedAreaId || '')) {
        return false;
    }
    const savedFootprint = waypointPreviewFootprint(route);
    const currentFootprint = Number(document.getElementById('spacing').value);
    return Number.isFinite(savedFootprint)
        && Number.isFinite(currentFootprint)
        && Math.abs(savedFootprint - currentFootprint) <= 1e-6;
}

function renderUnassignedWaypointLine(waypoints) {
    L.polyline(waypoints.map(point => [Number(point.lat), Number(point.lon)]), {
        color: UNASSIGNED_ROUTE_COLOR,
        weight: 3,
        opacity: 0.9,
        dashArray: '8, 7'
    }).addTo(routeLayer);
    addAssignmentLegendItem('Waypoints chưa phân công', UNASSIGNED_ROUTE_COLOR, true);
}

function renderWaypointRoutePreview(route = savedWaypointRoutePreview) {
    if (document.getElementById('trajectory-algorithm').value !== 'waypoints') {
        return;
    }
    const previousPartition = routePartitionData;
    if (isCurrentWaypointRecovery(previousPartition, route)) return;
    clearWaypointRoutePreviewLayers();
    renderFleetMission(fleetMissionState);
    if (!route || waypointPreviewAreaId(route) !== String(selectedAreaId || '')) {
        return;
    }
    if (!waypointPreviewMatchesCurrentSettings(route)) {
        showMessage(
            `Footprint camera đã đổi. Đường Waypoints cũ được ẩn; dữ liệu vẫn giữ. `
            + 'Bấm Generate để tạo tuyến theo thông số mới.'
        );
        return;
    }

    const waypoints = Array.isArray(route.waypoints) ? route.waypoints : [];
    const start = route.start_position;
    if (!start || waypoints.length === 0) {
        showMessage('Tuyến Waypoints đã lưu thiếu vị trí bắt đầu hoặc waypoint.');
        return;
    }
    routeStartPosition = { lat: Number(start.lat), lon: Number(start.lon) };
    routeStartSource = route.start_source || 'saved';
    if (previousPartition?.algorithm === 'waypoints'
            && previousPartition.route_version === route.route_version) {
        renderRoutePartition(previousPartition);
    } else {
        renderUnassignedWaypointLine(waypoints);
    }
    showFleetWaypointMarkers(route);
    showMessage(
        `${waypoints.length} Waypoints · footprint camera `
        + `${waypointPreviewFootprint(route).toFixed(1)} m.`
    );
}

function fleetWaypointIcon(number, surveyed) {
    return L.divIcon({
        className: `waypoint-icon fleet-waypoint${surveyed ? ' waypoint-surveyed' : ''}`,
        html: `<span>${number}</span>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14]
    });
}

function showFleetWaypointMarkers(route) {
    if (displayedWaypointVersion !== route.route_version || !fleetWaypointMarkers.size) {
        waypointLayer.clearLayers();
        fleetWaypointMarkers.clear();
        displayedWaypointVersion = route.route_version;
        route.waypoints.forEach((point, index) => {
            const number = index + 1;
            const marker = L.marker([Number(point.lat), Number(point.lon)], {
                icon: fleetWaypointIcon(number, false)
            }).bindTooltip(`Waypoint ${number} · Chưa khảo sát`).addTo(waypointLayer);
            fleetWaypointMarkers.set(number, {marker, surveyed: false});
        });
    }
    updateWaypointSurveyStyles();
}

function updateWaypointSurveyStyles() {
    if (!fleetWaypointMarkers.size
            || fleetMissionState.original_route_version !== displayedWaypointVersion) return;
    for (const number of fleetMissionState.surveyed_waypoints || []) {
        const entry = fleetWaypointMarkers.get(number);
        if (!entry || entry.surveyed) continue;
        entry.surveyed = true;
        entry.marker.setIcon(fleetWaypointIcon(number, true));
        entry.marker.setTooltipContent(`Waypoint ${number} · Đã khảo sát`);
    }
}

function loadSavedWaypointRoutePreview(areaId = selectedAreaId) {
    if (!mapBridge || !areaId) {
        clearWaypointRoutePreviewLayers();
        return;
    }
    const requestId = ++waypointRoutePreviewRequestId;
    const requestedAreaId = String(areaId);
    mapBridge.load_waypoint_route_preview(requestedAreaId, routeJson => {
        if (requestId !== waypointRoutePreviewRequestId
                || requestedAreaId !== String(selectedAreaId || '')
                || document.getElementById('trajectory-algorithm').value !== 'waypoints') {
            return;
        }
        let route;
        try {
            route = JSON.parse(routeJson);
        } catch (error) {
            route = { is_valid: false, error: `Không đọc được tuyến Waypoints: ${error}` };
        }
        if (!route.is_valid) {
            savedWaypointRoutePreview = null;
            clearWaypointRoutePreviewLayers();
            renderFleetMission(fleetMissionState);
            if (!String(route.error || '').includes('Chưa có tuyến')) {
                showMessage(route.error || 'Không đọc được tuyến Waypoints đã lưu.');
            }
            return;
        }
        savedWaypointRoutePreview = route;
        mapBridge.latest_route_partition(partitionJson => {
            if (requestId !== waypointRoutePreviewRequestId) return;
            if (isCurrentWaypointRecovery(routePartitionData)) return;
            const partition = JSON.parse(partitionJson);
            if (isCurrentWaypointRecovery(partition)) {
                renderRoutePartition(partition);
            } else {
                renderWaypointRoutePreview(route);
            }
        });
    });
}

function refreshWaypointRoutePreview() {
    if (document.getElementById('trajectory-algorithm').value !== 'waypoints') {
        return;
    }
    if (savedWaypointRoutePreview
            && waypointPreviewAreaId(savedWaypointRoutePreview)
                === String(selectedAreaId || '')) {
        renderWaypointRoutePreview(savedWaypointRoutePreview);
    } else {
        loadSavedWaypointRoutePreview();
    }
}

function setSpiralCenter(latlng) {
    spiralCenter = {
        lat: Number(latlng.lat.toFixed(7)),
        lon: Number(latlng.lng.toFixed(7))
    };
    isChoosingSpiralCenter = false;
    document.getElementById('choose-spiral-center').classList.remove('mode-active');
    clearDisplayedRoute();
    L.circleMarker([spiralCenter.lat, spiralCenter.lon], {
        radius: 8,
        color: '#795000',
        weight: 3,
        fillColor: '#ffca28',
        fillOpacity: 1
    }).bindTooltip('Tâm Archimedean Spiral').addTo(spiralLayer);
    showMessage(
        `Đã chọn tâm Spiral: ${spiralCenter.lat}, ${spiralCenter.lon}. `
        + 'Bấm Generate Trajectory để tạo lại.'
    );
}

function renderArchimedeanTrajectory(trajectory) {
    if (trajectory.algorithm === 'inward_polygonal_spiral') {
        renderPolygonalSpiral(trajectory);
        return;
    }

    routeLayer.clearLayers();
    waypointLayer.clearLayers();
    spiralLayer.clearLayers();
    polygonalSpiralLayer.clearLayers();
    if (trajectory.center) {
        L.circleMarker([trajectory.center.lat, trajectory.center.lon], {
            radius: 8,
            color: '#795000',
            weight: 3,
            fillColor: '#ffca28',
            fillOpacity: 1
        }).bindTooltip('Tâm Archimedean Spiral').addTo(spiralLayer);
    }
    trajectory.segments.forEach((segment, index) => {
        const points = segment.map(point => [point.lat, point.lon]);
        L.polyline(points, {
            color: REFERENCE_TRAJECTORY_COLOR,
            weight: 4,
            opacity: 0.95,
            dashArray: '8, 7'
        }).bindTooltip(`Spiral segment ${index + 1}`).addTo(spiralLayer);
    });
    const ratio = trajectory.coverage_ratio === null
        ? 'chưa tính' : `${(trajectory.coverage_ratio * 100).toFixed(1)}%`;
    showMessage(
        `Archimedean Spiral · ${trajectory.area_name}: `
        + `${trajectory.segments.length} đoạn, đứt ${trajectory.discontinuity_count} lần, `
        + `dài ${trajectory.path_length_m.toFixed(1)} m, coverage ước lượng ${ratio}. `
        + 'Các đoạn rời nhau không được tự nối.'
    );
}

function renderPolygonalSpiral(trajectory) {
    if (isCurrentSpiralRecovery(routePartitionData, trajectory)) {
        displayedPolygonalSpiral = trajectory;
        return;
    }
    const keepWaypointMissionPreview =
        document.getElementById('trajectory-algorithm').value === 'waypoints';
    if (!keepWaypointMissionPreview) {
        routeLayer.clearLayers();
        waypointLayer.clearLayers();
        spiralLayer.clearLayers();
    }
    polygonalSpiralLayer.clearLayers();
    missionPreviewLayer.clearLayers();
    displayedPolygonalSpiral = trajectory;
    assignedRouteLayer.clearLayers();
    routePartitionData = null;
    clearAssignmentLegend();
    renderUnassignedPolygonalSpiral(trajectory);
    renderFleetMission(fleetMissionState);
    if (mapBridge && !keepWaypointMissionPreview) {
        mapBridge.latest_route_partition(partitionJson => {
            if (displayedPolygonalSpiral !== trajectory || isCurrentSpiralRecovery(routePartitionData)) return;
            const partition = JSON.parse(partitionJson);
            if (isCurrentSpiralRecovery(partition, trajectory)) renderRoutePartition(partition);
        });
    }

    const transitionCount = trajectory.segments.filter(
        segment => segment.type === 'transition'
    ).length;
    const centerTerminalCount = trajectory.segments.filter(
        segment => segment.type === 'terminal_transition'
    ).length;
    const curveCount = trajectory.segments.filter(
        segment => segment.type === 'circular_arc'
    ).length;
    const skippedSmoothing = Number(trajectory.smoothing_skipped_count || 0);
    showMessage(
        `Xoắn ốc đa giác · ${trajectory.area_name}: `
        + `${Math.max(0, trajectory.layers.length - 1)} lớp offset, `
        + `${trajectory.segments.length - curveCount} đoạn thẳng, `
        + `${curveCount} cung bo góc, `
        + `${transitionCount} đoạn chuyển lớp, `
        + `${centerTerminalCount} đoạn vào trọng tâm, `
        + `dài ${trajectory.path_length_m.toFixed(1)} m, `
        + `chiều ${trajectory.orientation}; `
        + `R yêu cầu ${Number(trajectory.smoothing_radius_m || 0).toFixed(1)} m; `
        + `${skippedSmoothing} góc không bo do giới hạn hình học.`
    );
}

function renderUnassignedPolygonalSpiral(trajectory) {
    polygonalSpiralLayer.clearLayers();
    addAssignmentLegendItem('Quỹ đạo chưa phân công', UNASSIGNED_ROUTE_COLOR, true);
    trajectory.segments.forEach(segment => {
        const segmentName = segment.type === 'terminal_transition'
            ? 'Đường vào trọng tâm'
            : segment.type === 'circular_arc'
                ? 'Cung bo góc'
                : segment.type === 'transition'
                    ? 'Đường chuyển lớp' : 'Đường quét cạnh';
        L.polyline(pathSegmentLatLngs(segment, trajectory.local_frame_origin), {
            color: UNASSIGNED_ROUTE_COLOR,
            weight: 2.5,
            opacity: 0.95,
            dashArray: '8, 7'
        }).bindTooltip(
            `${segmentName}<br>${formatUavRelativeEquation(segment)}`,
            { sticky: true }
        ).addTo(polygonalSpiralLayer);
    });
}

function pathSegmentLatLngs(segment, localFrameOrigin) {
    const kind = segment.type || segment.kind;
    if (kind !== 'circular_arc' || !segment.geometry
            || !segment.geometry.center || !localFrameOrigin) {
        return [[segment.start.lat, segment.start.lon], [segment.end.lat, segment.end.lon]];
    }

    const geometry = segment.geometry;
    const center = geometry.center;
    const radius = Number(geometry.radius_m);
    const thetaStart = Number(geometry.theta_start_rad);
    const thetaSweep = Number(geometry.theta_sweep_rad);
    const originLatRad = Number(localFrameOrigin.lat) * Math.PI / 180;
    const longitudeScale = Math.cos(originLatRad);
    const count = Math.max(8, Math.min(1600, Math.ceil(
        radius * Math.abs(thetaSweep) / 0.5
    )));
    const points = [];
    for (let index = 0; index <= count; index += 1) {
        const theta = thetaStart + thetaSweep * index / count;
        const east = Number(center.x_m) + radius * Math.cos(theta);
        const north = Number(center.y_m) + radius * Math.sin(theta);
        const lat = Number(localFrameOrigin.lat)
            + north / EARTH_RADIUS_M * 180 / Math.PI;
        const lon = Number(localFrameOrigin.lon)
            + east / (EARTH_RADIUS_M * longitudeScale) * 180 / Math.PI;
        points.push([lat, lon]);
    }
    return points;
}

function formatUavRelativeEquation(segment) {
    const relativeGeometry = segment.uav_relative_geometry;
    const equation = relativeGeometry && relativeGeometry.equation;
    if (!equation) {
        return 'Chưa có phương trình trong hệ tọa độ UAV; hãy tạo lại quỹ đạo.';
    }

    if (equation.form === 'vertical') {
        return `x = ${Number(equation.c_m).toFixed(2)} m`;
    }

    if (equation.form === 'circular_arc') {
        const center = equation.center_xy_m || [0, 0];
        const radius = Number(equation.radius_m).toFixed(2);
        const thetaStart = Number(equation.theta_start_rad).toFixed(3);
        const thetaSweep = Number(equation.theta_sweep_rad).toFixed(3);
        return `x(t)=${Number(center[0]).toFixed(2)}+${radius}cos(${thetaStart}+${thetaSweep}t); `
            + `y(t)=${Number(center[1]).toFixed(2)}+${radius}sin(${thetaStart}+${thetaSweep}t), 0≤t≤1`;
    }

    if (equation.form === 'slope_intercept') {
        const slopeValue = Number(equation.m);
        const slope = Number(slopeValue.toPrecision(6)).toString();
        const intercept = Number(equation.b_m);
        if (Math.abs(slopeValue) < 1e-12) {
            return `y = ${intercept.toFixed(2)} m`;
        }
        if (Math.abs(intercept) < 0.005) {
            return `y = ${slope}x`;
        }
        const sign = intercept < 0 ? '−' : '+';
        return `y = ${slope}x ${sign} ${Math.abs(intercept).toFixed(2)} m`;
    }

    return 'Không hỗ trợ dạng phương trình của đoạn này.';
}

function renderMissionRoute(waypoints) {
    missionRouteLayer.clearLayers();
    missionWaypointLayer.clearLayers();
    if (isCurrentWaypointRecovery(routePartitionData)
            || !Array.isArray(waypoints) || waypoints.length === 0) {
        return;
    }

    const hasWaypointPreview =
        document.getElementById('trajectory-algorithm').value === 'waypoints'
        && waypointLayer.getLayers().length > 0;
    if (!hasWaypointPreview) {
        const points = waypoints.map(point => [point.lat, point.lon]);
        L.polyline(points, {
            color: REFERENCE_TRAJECTORY_COLOR,
            weight: 4,
            opacity: 0.9,
            dashArray: '8, 7'
        }).addTo(missionRouteLayer);
    }

    waypoints.forEach((point, index) => {
        L.circleMarker([point.lat, point.lon], {
            radius: 5,
            color: '#92400E',
            weight: 2,
            fillColor: REFERENCE_TRAJECTORY_COLOR,
            fillOpacity: 1
        }).bindTooltip(`Mission Waypoint ${index + 1}`).addTo(missionWaypointLayer);
    });
}

function clearLiveUavMarker() {
    liveUavLayer.clearLayers();
    liveUavMarker = null;
}

function appendLiveTrackPoint(vehicleId, position, label, markerColor) {
    let segment = liveTrackSegments.get(vehicleId);
    if (segment && segment.last[0] === position[0] && segment.last[1] === position[1]) {
        return;
    }
    if (!segment || segment.pointCount >= LIVE_TRACK_CHUNK_POINTS) {
        // Leaflet reprojects the changed line. Bound its size and keep every
        // completed chunk on the map, sharing one endpoint with the next.
        const points = segment ? [segment.last, position] : [position];
        const name = label || vehicleId;
        const color = ACTUAL_UAV_TRACK_COLORS[vehicleId]
            || (/^#[0-9a-f]{6}$/i.test(markerColor || '') ? markerColor : '#64748B');
        const tooltip = document.createElement('span');
        tooltip.textContent = `Đường bay ${name} · GPS telemetry`;
        const line = L.polyline(points, {
            pane: 'liveTrackPane',
            color,
            weight: 2.6,
            opacity: 0.95
        }).bindTooltip(tooltip).addTo(liveTrackLayer);
        segment = { line, last: position, pointCount: points.length };
        liveTrackSegments.set(vehicleId, segment);
        if (!liveTrackLabels.has(vehicleId)) {
            liveTrackLabels.set(vehicleId, { name, color });
            renderLiveTrackLegend();
        }
    } else {
        segment.line.addLatLng(position);
        segment.pointCount += 1;
        segment.last = position;
    }
}

function renderLiveTrackLegend() {
    const host = document.getElementById('live-track-legend-items');
    host.replaceChildren();
    for (const {name, color} of liveTrackLabels.values()) {
        const row = document.createElement('div');
        row.className = 'map-legend-item';
        const symbol = document.createElement('span');
        symbol.className = 'map-legend-symbol map-legend-actual';
        symbol.style.setProperty('--track-color', color);
        const caption = document.createElement('span');
        caption.textContent = `Vệt bay ${name}`;
        row.append(symbol, caption);
        host.append(row);
    }
}

function resetLiveTrack() {
    liveTrackSegments.clear();
    liveTrackLabels.clear();
    liveTrackLayer.clearLayers();
    renderLiveTrackLegend();
}

function clearLiveTrack() {
    resetLiveTrack();
    showMessage('Đã xóa đường bay UAV đang hiển thị. Telemetry mới sẽ được ghi tiếp.');
}

function hasValidLiveUavPosition(telemetry) {
    return Boolean(
        telemetry
        && telemetry.connected === true
        && telemetry.telemetry_stale === false
        && Number.isFinite(telemetry.lat)
        && Number.isFinite(telemetry.lon)
        && telemetry.lat >= -90
        && telemetry.lat <= 90
        && telemetry.lon >= -180
        && telemetry.lon <= 180
    );
}

function moveMarkerIfChanged(marker, lat, lon) {
    const position = marker.getLatLng();
    if (position.lat !== lat || position.lng !== lon) marker.setLatLng([lat, lon]);
}

function updateMarkerTooltip(marker, text) {
    const tooltip = marker.getTooltip();
    if (!tooltip) marker.bindTooltip(text);
    else if (tooltip.getContent() !== text) marker.setTooltipContent(text);
}

function createUavLocationIcon(color = '#06B6D4') {
    return L.divIcon({
        className: 'uav-location-icon',
        html: `<span aria-hidden="true" style="--uav-color:${color};--uav-halo:${color}1a">
            <span class="uav-location-pulse"></span>
            <span class="uav-location-core"></span>
        </span>`,
        iconSize: [36, 36],
        iconAnchor: [18, 18],
        tooltipAnchor: [0, -18]
    });
}

function renderOfflineUavPosition() {
    if (hasFreshRouteOrigin() || !uavPosition) {
        if (uavMarker) {
            map.removeLayer(uavMarker);
            uavMarker = null;
        }
        return;
    }

    const position = [uavPosition.lat, uavPosition.lon];
    if (!uavMarker) {
        uavMarker = L.marker(position, { icon: createUavLocationIcon() })
            .bindTooltip('Điểm gốc giả lập (offline)').addTo(map);
    } else {
        moveMarkerIfChanged(uavMarker, position[0], position[1]);
    }
}

function updateStartPositionButton() {
    const button = document.getElementById('choose-uav-position');
    if (!button) {
        return;
    }

    if (hasFreshFleetPosition()) {
        isChoosingUavPosition = false;
        button.disabled = true;
        button.classList.remove('mode-active');
        button.textContent = '✓ Đang dùng tâm đội UAV';
        button.title = 'Generate dùng tâm GPS của các UAV có telemetry Fresh và System ID hợp lệ.';
        renderOfflineUavPosition();
        return;
    }

    if (liveFleetTelemetry.length === 0
            && hasValidLiveUavPosition(liveUavTelemetry)) {
        isChoosingUavPosition = false;
        button.disabled = true;
        button.classList.remove('mode-active');
        button.textContent = '✓ Đang dùng GPS UAV thật';
        button.title = 'Biểu tượng cyan nhấp nháy là vị trí GPS telemetry hiện tại; điểm offline đã chọn được giữ riêng.';
        renderOfflineUavPosition();
        return;
    }

    button.disabled = false;
    button.textContent = uavPosition
        ? '📍 Điểm gốc giả lập (offline) đã chọn'
        : '📍 Điểm gốc giả lập (offline)';
    button.title = liveUavTelemetry.connected
        ? 'Telemetry chưa Fresh. Biểu tượng cyan nhấp nháy là điểm offline đã chọn; chờ GPS hoặc chọn điểm mới.'
        : 'Chọn điểm offline để dùng làm gốc khi UAV chưa có GPS Telemetry Fresh.';
    renderOfflineUavPosition();
}

function updateLiveUav(telemetry) {
    const hadLivePosition = hasValidLiveUavPosition(liveUavTelemetry);
    const wasConnected = liveUavTelemetry.connected === true;
    liveUavTelemetry = telemetry && typeof telemetry === 'object'
        ? Object.assign({}, telemetry)
        : { connected: false };
    const hasLivePosition = hasValidLiveUavPosition(liveUavTelemetry);

    const hasFreshFleetOrigin = hasFreshFleetPosition();
    const hasUsableLiveOrigin = hasFreshFleetOrigin
        || (liveFleetTelemetry.length === 0 && hasLivePosition);
    if (!hadLivePosition && hasLivePosition && routeStartSource === 'manual'
            && hasUsableLiveOrigin) {
        clearDisplayedRoute();
    }

    if (hadLivePosition !== hasLivePosition
            || wasConnected !== (liveUavTelemetry.connected === true)) {
        updateStartPositionButton();
    }
    if (!hasLivePosition) {
        if (liveFleetTelemetry.length === 0) liveTrackSegments.delete('uav-1');
        if (liveUavMarker) clearLiveUavMarker();
        return;
    }

    const position = [liveUavTelemetry.lat, liveUavTelemetry.lon];
    if (liveFleetTelemetry.length === 0) appendLiveTrackPoint('uav-1', position, 'UAV 1');

    if (!liveUavMarker) {
        liveUavMarker = L.marker(position, {
            icon: createUavLocationIcon(),
            keyboard: false
        }).addTo(liveUavLayer);
    } else {
        moveMarkerIfChanged(liveUavMarker, position[0], position[1]);
    }

    const altitude = Number.isFinite(liveUavTelemetry.relative_altitude_m)
        ? `${liveUavTelemetry.relative_altitude_m.toFixed(1)} m` : '—';
    updateMarkerTooltip(liveUavMarker,
        `UAV 1 · GPS Telemetry Fresh<br>${liveUavTelemetry.lat.toFixed(7)}, `
        + `${liveUavTelemetry.lon.toFixed(7)}<br>Độ cao tương đối: ${altitude}`
    );
}

function setUavPosition(latlng) {
    uavPosition = {
        lat: Number(latlng.lat.toFixed(7)),
        lon: Number(latlng.lng.toFixed(7))
    };

    renderOfflineUavPosition();
    updateStartPositionButton();
    clearDisplayedRoute();
    if (mapBridge) {
        mapBridge.clear_saved_waypoints();
        mapBridge.clear_saved_polygonal_spirals();
    }

    showMessage(
        `Đã chọn điểm gốc giả lập: ${uavPosition.lat}, ${uavPosition.lon}. `
        + 'Bấm lại nút để thoát chế độ chọn.'
    );
}

function renderSavedAreas() {
    savedAreaLayer.clearLayers();
    while (areaList.firstChild) {
        areaList.removeChild(areaList.firstChild);
    }

    if (areas.length === 0) {
        areaList.add(new Option('Chưa có khu vực', ''));
        selectedAreaId = null;
    } else {
        areas.forEach(area => {
            const option = new Option(area.name, area.id);
            areaList.add(option);

            const isSelected = area.id === selectedAreaId;
            const polygon = L.polygon(
                area.coordinates.map(point => [point.lat, point.lon]),
                {
                    color: isSelected ? '#1769aa' : '#718096',
                    fillColor: isSelected ? '#1769aa' : '#718096',
                    fillOpacity: isSelected ? 0.28 : 0.12,
                    weight: isSelected ? 3 : 2
                }
            ).bindTooltip(area.name).addTo(savedAreaLayer);

            polygon.on('click', event => {
                L.DomEvent.stopPropagation(event.originalEvent);
                if (isChoosingSpiralCenter) {
                    setSpiralCenter(event.latlng);
                } else if (isChoosingUavPosition) {
                    setUavPosition(event.latlng);
                } else if (!isDrawing) {
                    selectArea(area.id);
                }
            });
        });
        areaList.value = selectedAreaId || '';
    }

    const selectedArea = getSelectedArea();
    document.getElementById('area-count').textContent =
        `${areas.length} khu vực${selectedArea ? ` | ${selectedArea.coordinates.length} điểm` : ''}`;
    document.getElementById('area-name').value = selectedArea
        ? selectedArea.name
        : '';
    document.getElementById('coordinate-list').textContent = selectedArea
        ? JSON.stringify(selectedArea.coordinates, null, 2)
        : 'Chọn một khu vực để xem tọa độ.';
}

function renderDraft() {
    draftLayer.clearLayers();
    clearDisplayedRoute();

    draftPoints.forEach((point, index) => {
        L.marker([point.lat, point.lon])
            .bindTooltip(`Điểm ${index + 1} của polygon mới`)
            .addTo(draftLayer);
    });

    if (draftPoints.length >= 3) {
        L.polygon(
            draftPoints.map(point => [point.lat, point.lon]),
            { color: '#f28c28', fillOpacity: 0.2, dashArray: '6, 6' }
        ).addTo(draftLayer);
    } else if (draftPoints.length === 2) {
        L.polyline(
            draftPoints.map(point => [point.lat, point.lon]),
            { color: '#f28c28', dashArray: '6, 6' }
        ).addTo(draftLayer);
    }

    countLabel.textContent = isDrawing
        ? `${areas.length} khu vực đã lưu | ${draftPoints.length} điểm đang vẽ`
        : `${areas.length} khu vực`;
}

function selectArea(areaId) {
    if (areaId !== selectedAreaId) {
        spiralCenter = null;
        clearDisplayedRoute();
    }
    selectedAreaId = areaId;
    renderSavedAreas();
    if (areaId) {
        showMessage(`Đang chọn ${getSelectedArea().name}.`);
        loadSelectedPolygonalSpiral();
    }
    loadMissionRoutePreview();
    if (document.getElementById('trajectory-algorithm').value === 'waypoints') {
        loadSavedWaypointRoutePreview(areaId);
    }
}

function startDrawing() {
    if (isDrawing && draftPoints.length > 0
            && !window.confirm('Bỏ polygon đang vẽ và bắt đầu polygon mới?')) {
        return;
    }
    isDrawing = true;
    draftPoints = [];
    renderDraft();
    showMessage('Click bản đồ để thêm điểm cho polygon mới.');
}

map.on('click', event => {
    if (fleetMissionState.locked) return;
    if (isChoosingSpiralCenter) {
        setSpiralCenter(event.latlng);
        return;
    }
    if (isChoosingUavPosition) {
        setUavPosition(event.latlng);
        return;
    }
    if (!isDrawing) {
        return;
    }

    draftPoints.push({
        lat: Number(event.latlng.lat.toFixed(7)),
        lon: Number(event.latlng.lng.toFixed(7))
    });
    renderDraft();
});

document.getElementById('undo-point').addEventListener('click', () => {
    if (!isDrawing) {
        showMessage('Nhấn “Vẽ đa giác mới” trước khi thêm hoặc xóa điểm.');
        return;
    }
    draftPoints.pop();
    renderDraft();
});

document.getElementById('new-area').addEventListener('click', startDrawing);

document.getElementById('choose-uav-position').addEventListener('click', event => {
    if (hasValidLiveUavPosition(liveUavTelemetry)) {
        showMessage('Đang có GPS Telemetry thật; điểm gốc ảo đã bị vô hiệu hóa.');
        return;
    }

    isChoosingUavPosition = !isChoosingUavPosition;
    event.currentTarget.classList.toggle('mode-active', isChoosingUavPosition);

    if (isChoosingUavPosition) {
        isChoosingSpiralCenter = false;
        document.getElementById('choose-spiral-center').classList.remove('mode-active');
        showMessage('Chế độ offline: click bản đồ để chọn điểm gốc giả lập màu xanh.');
    } else {
        showMessage('Đã thoát chế độ chọn điểm gốc giả lập.');
    }
});

document.getElementById('choose-spiral-center').addEventListener('click', event => {
    isChoosingSpiralCenter = !isChoosingSpiralCenter;
    event.currentTarget.classList.toggle('mode-active', isChoosingSpiralCenter);
    if (isChoosingSpiralCenter) {
        isChoosingUavPosition = false;
        document.getElementById('choose-uav-position').classList.remove('mode-active');
        showMessage('Click trong polygon đang chọn để đặt tâm Spiral.');
    } else {
        showMessage('Tâm hiện tại được giữ lại. Dùng nút “Dùng tâm Spiral tự động” để xóa lựa chọn này.');
    }
});

document.getElementById('automatic-spiral-center').addEventListener('click', () => {
    spiralCenter = null;
    isChoosingSpiralCenter = false;
    document.getElementById('choose-spiral-center').classList.remove('mode-active');
    clearDisplayedRoute();
    showMessage('Tâm xoắn sẽ do Python tự chọn bên trong polygon.');
});

document.getElementById('trajectory-algorithm').addEventListener('change', () => {
    const algorithm = document.getElementById('trajectory-algorithm').value;
    const priorAlgorithm = previousTrajectoryAlgorithm;
    const trackingState = String(
        (missionTrackingState && missionTrackingState.state) || 'IDLE'
    ).toUpperCase();
    const flightMode = String(missionTelemetry.flight_mode || '').toUpperCase();
    const telemetryFresh = missionTelemetry.connected === true
        && missionTelemetry.telemetry_stale === false;
    const confirmedOnGround = telemetryFresh
        && missionTelemetry.in_air === false
        && missionTelemetry.armed === false;
    const waypointStartPending = Boolean(
        waypointMissionWorkflow
        && waypointMissionWorkflow.execution_pending === true
    );
    const waypointMissionActive = waypointMissionWorkflow
        ? waypointMissionWorkflow.execution_active === true
        : flightMode === 'MISSION';
    const uavInAir = missionTelemetry.in_air === true;
    const trackingActive = ['ACTIVE', 'STARTING', 'STOPPING', 'PAUSED'].includes(
        trackingState
    ) || (trackingState === 'RETURNING' && !confirmedOnGround);
    if (fleetMissionState.locked || waypointStartPending || (!confirmedOnGround && (
        trackingActive || waypointMissionActive || uavInAir
    ))) {
        document.getElementById('trajectory-algorithm').value =
            previousTrajectoryAlgorithm;
        showMessage(
            'Chỉ đổi thuật toán khi Mission đã kết thúc và UAV đã hạ cánh.'
        );
        return;
    }
    previousTrajectoryAlgorithm = algorithm;
    const leavingWaypointsForPolygonal = (
        algorithm === 'polygonal_spiral'
        && priorAlgorithm === 'waypoints'
    );
    clearDisplayedRoute();
    if (leavingWaypointsForPolygonal) {
        missionRouteLayer.clearLayers();
        missionWaypointLayer.clearLayers();
        missionPreviewLayer.clearLayers();
        resetLiveTrack();
        missionRouteData = null;
        missionTrackedRouteData = null;
        savedWaypointRoutePreview = null;
        waypointRoutePreviewRequestId += 1;
    }
    if (mapBridge) {
        mapBridge.select_trajectory_algorithm(algorithm);
        mapBridge.clear_mission_route();
    }
    const isArchimedean = algorithm === 'archimedean_spiral';
    updateTrajectoryControls();
    updateMissionRouteMode();
    if (isArchimedean) {
        isChoosingUavPosition = false;
        document.getElementById('choose-uav-position').classList.remove('mode-active');
    } else {
        isChoosingSpiralCenter = false;
        document.getElementById('choose-spiral-center').classList.remove('mode-active');
    }
    if (isArchimedean && spiralCenter) {
        L.circleMarker([spiralCenter.lat, spiralCenter.lon], {
            radius: 8,
            color: '#795000',
            weight: 3,
            fillColor: '#ffca28',
            fillOpacity: 1
        }).bindTooltip('Tâm Archimedean Spiral').addTo(spiralLayer);
    }
    if (algorithm === 'waypoints' && selectedAreaId) {
        loadSavedWaypointRoutePreview(selectedAreaId);
    }
    const messages = {
        waypoints: 'Waypoints sẽ lấy mẫu cùng tuyến Polygonal Spiral, sau đó chạy bằng PX4 Mission API.',
        archimedean_spiral: 'Archimedean Spiral sẽ tạo quỹ đạo cho polygon đang chọn.',
        polygonal_spiral: 'Xoắn ốc đa giác sẽ offset polygon lồi từ ngoài vào trong.'
    };
    showMessage(messages[algorithm]);
});

function updateTrajectoryControls() {
    const algorithm = document.getElementById('trajectory-algorithm').value;
    const isWaypoints = algorithm === 'waypoints';
    const isArchimedean = algorithm === 'archimedean_spiral';
    const isPolygonalSpiral = algorithm === 'polygonal_spiral';
    const usesPolygonalGeometry = isWaypoints || isPolygonalSpiral;
    document.getElementById('spiral-options').hidden = !isArchimedean;
    document.getElementById('polygonal-options').hidden = !isPolygonalSpiral;
    document.getElementById('waypoint-options').hidden = !isWaypoints;
    document.getElementById('choose-uav-position').hidden = isArchimedean;
    const spacingInput = document.getElementById('spacing');
    spacingInput.min = isWaypoints ? '0.5' : '1';
    spacingInput.step = isWaypoints ? '0.5' : '1';
    document.getElementById('generate-path').textContent = isWaypoints
        ? '⚙ Generate'
        : '⚙ Generate Trajectory';
    const spacingLabel = document.getElementById('spacing-label');
    spacingLabel.textContent = isArchimedean
        ? 'Khoảng cách giữa các vòng xoắn (m)'
        : (isWaypoints
            ? 'Cạnh vùng phủ camera hình vuông n (m)'
            : (usesPolygonalGeometry
                ? 'Khoảng cách giữa hai lớp offset (m)'
                : 'Khoảng cách quét (m)'));
}

updateTrajectoryControls();

document.getElementById('spacing').addEventListener('input', () => {
    if (document.getElementById('trajectory-algorithm').value !== 'waypoints') {
        return;
    }
    refreshWaypointRoutePreview();
    renderFleetMission(fleetMissionState);
});

document.getElementById('cancel-drawing').addEventListener('click', () => {
    draftPoints = [];
    isDrawing = false;
    renderDraft();
    renderSavedAreas();
    showMessage('Đã hủy polygon đang vẽ.');
});

document.getElementById('finish-area').addEventListener('click', () => {
    if (!isDrawing || draftPoints.length < 3) {
        showMessage('Vẽ ít nhất 3 điểm trước khi hoàn thành polygon.');
        return;
    }
    if (!mapBridge) {
        showMessage('Chưa kết nối được với ứng dụng Python.');
        return;
    }

    const nextNumber = areas.length + 1;
    const newArea = {
        id: `area-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
        name: `Khu vực ${nextNumber}`,
        coordinates: draftPoints
    };
    spiralCenter = null;
    areas.push(newArea);
    selectedAreaId = newArea.id;
    draftPoints = [];
    isDrawing = false;
    renderDraft();
    renderSavedAreas();
    saveAreas();
});

areaList.addEventListener('change', () => {
    if (fleetMissionState.locked) {
        areaList.value = selectedAreaId || '';
        return;
    }
    if (!isDrawing) {
        selectArea(areaList.value || null);
    }
});

document.getElementById('rename-area').addEventListener('click', () => {
    if (fleetMissionState.locked) {
        showMessage('Đội UAV đang thực hiện Mission hoặc chưa xác nhận kết thúc.');
        return;
    }
    const selectedArea = getSelectedArea();
    const newName = document.getElementById('area-name').value.trim();
    if (!selectedArea) {
        showMessage('Hãy chọn polygon cần đổi tên.');
        return;
    }
    if (!newName) {
        showMessage('Tên polygon không được để trống.');
        return;
    }
    selectedArea.name = newName;
    clearDisplayedRoute();
    renderSavedAreas();
    saveAreas();
});

document.getElementById('delete-area').addEventListener('click', () => {
    if (fleetMissionState.locked) {
        showMessage('Đội UAV đang thực hiện Mission hoặc chưa xác nhận kết thúc.');
        return;
    }
    const selectedArea = getSelectedArea();
    if (!selectedArea) {
        showMessage('Hãy chọn polygon cần xóa.');
        return;
    }
    if (!window.confirm(
            `Xóa ${selectedArea.name}? Các tuyến đã tạo cho khu vực sẽ bị xóa.`)) {
        return;
    }
    if (!mapBridge) {
        showMessage('Chưa kết nối được với ứng dụng Python.');
        return;
    }

    const deletedAreaId = selectedArea.id;
    spiralCenter = null;
    areas = areas.filter(area => area.id !== deletedAreaId);
    selectedAreaId = areas.length > 0 ? areas[0].id : null;
    clearDisplayedRoute();
    renderSavedAreas();
    saveAreas();
});

document.getElementById('generate-path').addEventListener('click', () => {
    if (fleetMissionState.locked) {
        showMessage('Đội UAV đang thực hiện Mission hoặc chưa xác nhận kết thúc.');
        return;
    }
    if (areas.length === 0) {
        showMessage('Hãy lưu ít nhất một polygon trước khi tạo tuyến.');
        return;
    }
    if (!mapBridge) {
        showMessage('Chưa kết nối được với ứng dụng Python.');
        return;
    }

    const algorithm = document.getElementById('trajectory-algorithm').value;
    const spacing = Number(document.getElementById('spacing').value);
    if (algorithm === 'waypoints') {
        const selectedArea = getSelectedArea();
        if (!selectedArea) {
            showMessage('Hãy chọn polygon cần tạo Mission Waypoints.');
            return;
        }
        if (!Number.isFinite(spacing) || spacing < 0.5 || spacing > 100) {
            showMessage(
                'Cạnh vùng phủ camera phải nằm trong khoảng 0.5–100 m.'
            );
            return;
        }
        mapBridge.generate_waypoint_route(
            JSON.stringify(selectedArea), spacing, JSON.stringify(uavPosition)
        );
        return;
    }

    if (algorithm === 'archimedean_spiral') {
        const selectedArea = getSelectedArea();
        if (!selectedArea) {
            showMessage('Hãy chọn polygon cần tạo Archimedean Spiral.');
            return;
        }
        const footprint = Number(document.getElementById('footprint-width').value);
        const initialRadius = Number(document.getElementById('initial-radius').value);
        if (!Number.isFinite(spacing) || spacing <= 0
                || !Number.isFinite(footprint) || footprint <= 0
                || !Number.isFinite(initialRadius) || initialRadius < 0) {
            showMessage('Spacing và footprint phải lớn hơn 0; bán kính ban đầu không âm.');
            return;
        }
        mapBridge.generate_archimedean_spiral(
            JSON.stringify(selectedArea), spacing, initialRadius,
            JSON.stringify(spiralCenter), footprint
        );
        return;
    }

    if (algorithm === 'polygonal_spiral') {
        const selectedArea = getSelectedArea();
        if (!selectedArea) {
            showMessage('Hãy chọn polygon cần tạo xoắn ốc đa giác.');
            return;
        }
        const smoothingRadius = Number(
            document.getElementById('smoothing-radius').value
        );
        if (!Number.isFinite(spacing) || spacing <= 0) {
            showMessage('Khoảng cách giữa các lớp offset phải lớn hơn 0.');
            return;
        }
        if (!Number.isFinite(smoothingRadius)
                || smoothingRadius < 0.1 || smoothingRadius > 50) {
            showMessage('Bán kính làm mượt phải nằm trong khoảng 0.1–50 m.');
            return;
        }

        mapBridge.generate_polygonal_spiral(
            JSON.stringify(selectedArea),
            spacing,
            smoothingRadius,
            JSON.stringify(uavPosition)
        );
        return;
    }

    showMessage(`Thuật toán không được hỗ trợ: ${algorithm}`);
});

document.getElementById('area-tab').addEventListener('click', () => switchMapPanel('area'));
document.getElementById('mission-tab').addEventListener('click', () => switchMapPanel('mission'));

document.getElementById('open-fleet-mission').addEventListener('click', () => switchMapPanel('mission'));
document.getElementById('fleet-upload').addEventListener('click', () => requestFleetMission('upload'));
document.getElementById('fleet-start').addEventListener('click', () => requestFleetMission('start'));

document.getElementById('mission-start-tracking').addEventListener('click', () => {
    if (!missionBridge || !selectedAreaId
            || !missionRouteData || !missionRouteData.is_valid) return;
    const speed = Number(document.getElementById('mission-v-ref').value);
    const gain = Number(document.getElementById('mission-k-e').value);
    const targetAltitude = Number(
        document.getElementById('mission-tracking-altitude').value
    );
    if (!Number.isFinite(targetAltitude)
            || targetAltitude < 1 || targetAltitude > 100) {
        setMissionReadinessMessage(
            'Độ cao bám quỹ đạo phải nằm trong khoảng 1–100 m AGL.', 'warning'
        );
        return;
    }
    missionTrackedRouteData = missionRouteData;
    missionBridge.request_start_route(
        selectedAreaId, speed, gain, targetAltitude, response => {
        const message = String(response || 'Không nhận được phản hồi từ bridge Mission.');
        if (!message.startsWith('Đã gửi yêu cầu bám')) {
            missionTrackedRouteData = null;
            setMissionReadinessMessage(message, 'error');
        } else {
            setMissionReadinessMessage('', 'info');
        }
        }
    );
});

document.getElementById('mission-pause-tracking').addEventListener('click', () => {
    if (missionBridge) setMissionReadinessMessage(
        missionBridge.request_pause_tracking(), 'warning'
    );
});

document.getElementById('mission-resume-tracking').addEventListener('click', () => {
    if (missionBridge) setMissionReadinessMessage(
        missionBridge.request_resume_tracking(), 'info'
    );
});

document.getElementById('mission-stop-tracking').addEventListener('click', () => {
    if (missionBridge) setMissionReadinessMessage(
        missionBridge.request_stop_tracking(), 'warning'
    );
});

new QWebChannel(qt.webChannelTransport, channel => {
    mapBridge = channel.objects.mapBridge;
    mapBridge.status_changed.connect(message => {
        showMessage(message);
    });
    mapBridge.search_areas_loaded.connect(documentJson => {
        const searchAreasDocument = JSON.parse(documentJson);
        areas = searchAreasDocument.areas;
        selectedAreaId = areas.length > 0 ? areas[0].id : null;
        renderSavedAreas();

        if (areas.length > 0) {
            const allCoordinates = areas.flatMap(area => area.coordinates);
            const bounds = L.latLngBounds(
                allCoordinates.map(point => [point.lat, point.lon])
            );
            map.fitBounds(bounds, { padding: [20, 20], maxZoom: 16 });
            loadSelectedPolygonalSpiral();
        }
        loadMissionRoutePreview();
        if (document.getElementById('trajectory-algorithm').value === 'waypoints'
                && selectedAreaId) {
            loadSavedWaypointRoutePreview(selectedAreaId);
        }
    });
    mapBridge.search_areas_saved.connect(documentJson => {
        const searchAreasDocument = JSON.parse(documentJson);
        areas = searchAreasDocument.areas;
        renderSavedAreas();
        loadSelectedPolygonalSpiral();
        loadMissionRoutePreview();
        if (document.getElementById('trajectory-algorithm').value === 'waypoints'
                && selectedAreaId) {
            loadSavedWaypointRoutePreview(selectedAreaId);
        }
    });
    mapBridge.coverage_path_ready.connect(pathJson => {
        const coveragePath = JSON.parse(pathJson);
        if (coveragePath.algorithm === 'polygonal_spiral_waypoints') {
            waypointRoutePreviewRequestId += 1;
            savedWaypointRoutePreview = {
                is_valid: true,
                area_id: waypointPreviewAreaId(coveragePath)
                    || String(selectedAreaId || ''),
                areas: coveragePath.areas,
                algorithm: coveragePath.algorithm,
                spacing_m: coveragePath.spacing_m,
                camera_footprint_side_m: coveragePath.camera_footprint_side_m,
                start_position: coveragePath.start_position,
                start_source: coveragePath.start_source,
                route_version: coveragePath.route_version,
                waypoints: coveragePath.waypoints
            };
            if (document.getElementById('trajectory-algorithm').value === 'waypoints') {
                renderWaypointRoutePreview(savedWaypointRoutePreview);
            }
            renderFleetMission(fleetMissionState);
            return;
        }
        spiralLayer.clearLayers();
        routeStartPosition = coveragePath.start_position
            || (hasValidLiveUavPosition(liveUavTelemetry)
                ? { lat: liveUavTelemetry.lat, lon: liveUavTelemetry.lon }
                : uavPosition);
        routeStartSource = coveragePath.start_source
            || (hasValidLiveUavPosition(liveUavTelemetry) ? 'telemetry' : 'manual');
        routeLayer.clearLayers();
        waypointLayer.clearLayers();

        const routePoints = [routeStartPosition].concat(coveragePath.waypoints)
            .filter(Boolean)
            .map(point => [point.lat, point.lon]);
        L.polyline(routePoints, {
            color: REFERENCE_TRAJECTORY_COLOR,
            weight: 3,
            opacity: 0.9,
            dashArray: '8, 7'
        }).addTo(routeLayer);

        coveragePath.waypoints.forEach((point, index) => {
            const firstWaypointClass = index === 0 ? ' waypoint-first' : '';
            const icon = L.divIcon({
                className: `waypoint-icon${firstWaypointClass}`,
                html: `<span>${index + 1}</span>`,
                iconSize: [28, 28],
                iconAnchor: [14, 14]
            });
            L.marker([point.lat, point.lon], { icon })
                .bindTooltip(`Waypoint ${index + 1}`)
                .addTo(waypointLayer);
        });
    });
    mapBridge.trajectory_ready.connect(trajectoryJson => {
        const trajectory = JSON.parse(trajectoryJson);
        if (trajectory.algorithm === 'inward_polygonal_spiral'
                && (trajectory.area_id !== selectedAreaId
                    || document.getElementById('trajectory-algorithm').value
                        !== 'polygonal_spiral')) {
            return;
        }
        renderArchimedeanTrajectory(trajectory);
        if (trajectory.algorithm === 'inward_polygonal_spiral') {
            loadMissionRoutePreview();
        }
    });
    mapBridge.mission_route_changed.connect(routeJson => {
        renderMissionRoute(JSON.parse(routeJson));
    });
    mapBridge.live_uav_telemetry_changed.connect(telemetryJson => {
        updateLiveUav(JSON.parse(telemetryJson));
    });
    mapBridge.live_fleet_telemetry_changed.connect(fleetJson => {
        updateLiveFleet(JSON.parse(fleetJson));
    });
    mapBridge.route_partition_ready.connect(partitionJson => {
        renderRoutePartition(JSON.parse(partitionJson));
        renderFleetMission(fleetMissionState);
    });
    mapBridge.latest_mission_route(routeJson => {
        renderMissionRoute(JSON.parse(routeJson));
    });
    mapBridge.latest_live_uav_telemetry(telemetryJson => {
        updateLiveUav(JSON.parse(telemetryJson));
    });
    mapBridge.latest_live_fleet_telemetry(fleetJson => {
        updateLiveFleet(JSON.parse(fleetJson));
    });

    missionBridge = channel.objects.missionBridge;
    missionBridge.telemetry_changed.connect(telemetryJson => {
        updateMissionTelemetry(JSON.parse(telemetryJson));
    });
    missionBridge.tracking_state_changed.connect(stateJson => {
        renderMissionTrackingState(JSON.parse(stateJson));
    });
    missionBridge.action_finished.connect((name, succeeded, message) => {
        setMissionReadinessMessage(message, succeeded ? 'info' : 'error');
    });
    missionBridge.waypoint_workflow_changed.connect(stateJson => {
        waypointMissionWorkflow = JSON.parse(stateJson);
    });
    fleetMissionBridge = channel.objects.fleetMissionBridge;
    if (fleetMissionBridge) {
        fleetMissionBridge.state_changed.connect(state => renderFleetMission(JSON.parse(state)));
        fleetMissionBridge.get_state(state => renderFleetMission(JSON.parse(state)));
    }
    missionBridge.get_vehicle_state(stateJson => {
        try {
            updateMissionTelemetry(JSON.parse(stateJson));
        } catch (error) {
            setMissionReadinessMessage(
                `Không đọc được telemetry: ${error}`, 'warning'
            );
        }
    });
    missionBridge.get_tracking_state(stateJson => {
        try {
            renderMissionTrackingState(JSON.parse(stateJson));
        } catch (error) {
            setMissionReadinessMessage(
                `Không đọc được trạng thái bám tuyến: ${error}`, 'warning'
            );
        }
    });
    missionBridge.get_waypoint_workflow_state(state => {
        waypointMissionWorkflow = JSON.parse(state);
    });
    updateMissionRouteMode();
    switchMapPanel('area');
    mapBridge.select_trajectory_algorithm(document.getElementById('trajectory-algorithm').value);
    mapBridge.load_search_areas();
});
