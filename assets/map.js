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
let routeStartPosition = null;
let routeStartSource = null;
let liveUavMarker = null;
let liveTrackSegments = [];
let liveTrackSessionActive = false;
let missionRouteData = null;
let missionTrackedRouteData = null;
let missionTrackingState = { state: 'IDLE', message: 'Chọn khu vực có tuyến Polygonal Spiral đã lưu.' };
let missionTelemetry = { connected: false, telemetry_stale: true };

const savedAreaLayer = L.layerGroup().addTo(map);
const draftLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const spiralLayer = L.layerGroup().addTo(map);
const polygonalSpiralLayer = L.layerGroup().addTo(map);
const waypointLayer = L.layerGroup().addTo(map);
const missionRouteLayer = L.layerGroup().addTo(map);
const missionWaypointLayer = L.layerGroup().addTo(map);
const liveTrackLayer = L.layerGroup().addTo(map);
const liveUavLayer = L.layerGroup().addTo(map);
const missionPreviewLayer = L.layerGroup().addTo(map);
const missionActiveSegmentLayer = L.layerGroup().addTo(map);

const countLabel = document.getElementById('area-count');
const areaList = document.getElementById('area-list');

const TRAJECTORY_DISPLAY_LAYERS = [
    routeLayer,
    waypointLayer,
    spiralLayer,
    polygonalSpiralLayer,
    missionRouteLayer,
    missionWaypointLayer,
    missionPreviewLayer,
    missionActiveSegmentLayer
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
    if (mapBridge && selectedAreaId) {
        mapBridge.load_polygonal_spiral(selectedAreaId);
    }
}

function loadMissionRoutePreview() {
    const trackingState = String((missionTrackingState && missionTrackingState.state) || 'IDLE').toUpperCase();
    if (missionTrackedRouteData
            && ['STARTING', 'ACTIVE', 'PAUSED', 'STOPPING'].includes(trackingState)) {
        return;
    }
    missionPreviewLayer.clearLayers();
    missionActiveSegmentLayer.clearLayers();
    missionRouteData = null;
    if (!missionBridge || !selectedAreaId) {
        renderMissionRouteSummary();
        return;
    }
    const requestedAreaId = selectedAreaId;
    missionBridge.load_route_for_area(requestedAreaId, routeJson => {
        if (requestedAreaId !== selectedAreaId) return;
        let route;
        try {
            route = JSON.parse(routeJson);
        } catch (error) {
            route = { is_valid: false, error: 'Không đọc được tuyến đã lưu.' };
        }
        missionRouteData = route.is_valid ? route : null;
        if (missionRouteData) {
            missionRouteData.segments.forEach(segment => {
                const color = segment.kind === 'transition' ? '#1565c0' : '#d32f2f';
                L.polyline(
                    [[segment.start.lat, segment.start.lon], [segment.end.lat, segment.end.lon]],
                    { color, weight: 3, opacity: 0.7, dashArray: '8, 7' }
                ).bindTooltip(
                    `${segment.kind === 'transition' ? 'Chuyển lớp' : 'Quét'} ${segment.index}`
                    + `<br>${segment.equation}`
                ).addTo(missionPreviewLayer);
            });
        }
        renderMissionRouteSummary(route);
        renderMissionTrackingState(missionTrackingState);
    });
}

function renderMissionRouteSummary(route = missionRouteData) {
    const summary = document.getElementById('mission-route-summary');
    if (route && route.is_valid) {
        const transitions = route.segments.filter(item => item.kind === 'transition').length;
        summary.textContent = `${route.area_name}: ${route.segment_count} đoạn thẳng, `
            + `${transitions} đoạn chuyển, tổng ${route.path_length_m.toFixed(1)} m. `
            + 'Độ cao mục tiêu lấy từ ô Takeoff trên trang UAV.';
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
    const errorPanel = document.getElementById('mission-error');
    const progress = document.getElementById('mission-tracking-progress');
    const stateName = String(missionTrackingState.state || 'IDLE').toUpperCase();
    if (missionTrackedRouteData
            && ['STOPPED', 'COMPLETED', 'FAILED', 'FAULT', 'DISCONNECTED'].includes(stateName)) {
        missionTrackedRouteData = null;
        loadMissionRoutePreview();
    }
    let severity = stateName === 'FAULT' || stateName === 'ERROR'
        ? 'critical'
        : ['FAILED', 'DISCONNECTED', 'CRITICAL', 'ALERT', 'EMERGENCY'].includes(stateName)
            ? 'error'
            : ['WARNING', 'PAUSED', 'STOPPING'].includes(stateName)
                ? 'warning'
                : ['ACTIVE', 'COMPLETED'].includes(stateName) ? 'info' : 'warning';
    let statusMessage = missionTrackingState.message || stateName;
    const telemetry = liveUavTelemetry || {};
    const px4Severity = String(telemetry.px4_status_severity || '').toUpperCase();
    const px4Text = telemetry.px4_status_text;
    const px4Levels = {
        INFO: 0, DEBUG: 0, NOTICE: 1, WARNING: 1, ERROR: 2,
        CRITICAL: 3, ALERT: 3, EMERGENCY: 3
    };
    const trackingLevels = { info: 0, warning: 1, error: 2, critical: 3 };
    const px4Level = Object.prototype.hasOwnProperty.call(px4Levels, px4Severity)
        ? px4Levels[px4Severity] : -1;
    const trackingLevel = Object.prototype.hasOwnProperty.call(trackingLevels, severity)
        ? trackingLevels[severity] : 0;
    if (px4Text && px4Level > 0
            && (px4Level > trackingLevel
                || (px4Level === trackingLevel
                    && !['FAILED', 'FAULT'].includes(stateName)))) {
        severity = px4Level >= 3 ? 'critical' : px4Level >= 2 ? 'error' : 'warning';
        statusMessage = `PX4 ${px4Severity}: ${px4Text}`;
    }
    errorPanel.className = `severity-${severity}`;
    errorPanel.textContent = statusMessage;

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
        if (['STARTING', 'ACTIVE', 'PAUSED', 'STOPPING'].includes(stateName)) {
            renderActiveRouteSegment(missionTrackingState);
        } else {
            missionActiveSegmentLayer.clearLayers();
        }
    } else {
        progress.textContent = missionTrackingState.message || 'Chưa chạy lượt bám.';
        if (['IDLE', 'STOPPED', 'COMPLETED', 'FAILED', 'FAULT'].includes(stateName)) {
            missionActiveSegmentLayer.clearLayers();
        }
    }
    updateMissionControls();
}

function renderActiveRouteSegment(trackingState) {
    missionActiveSegmentLayer.clearLayers();
    if (trackingState.segment_type === 'approach') {
        const start = trackingState.segment_start_gps;
        const end = trackingState.segment_end_gps;
        if (!start || !end
                || !Number.isFinite(Number(start.lat))
                || !Number.isFinite(Number(start.lon))
                || !Number.isFinite(Number(end.lat))
                || !Number.isFinite(Number(end.lon))) return;
        L.polyline(
            [[Number(start.lat), Number(start.lon)],
                [Number(end.lat), Number(end.lon)]],
            { color: '#ffca28', weight: 7, opacity: 0.95, dashArray: '10, 7' }
        ).bindTooltip('Đang tiếp cận điểm đầu tuyến').addTo(missionActiveSegmentLayer);
        return;
    }

    const routeData = missionTrackedRouteData || missionRouteData;
    const routeSegmentIndex = Number(trackingState.route_segment_index);
    const segmentIndex = Number.isInteger(routeSegmentIndex) && routeSegmentIndex > 0
        ? routeSegmentIndex : Number(trackingState.segment_index);
    const segment = routeData && routeData.segments
        ? routeData.segments[segmentIndex - 1] : null;
    if (!segment) return;
    L.polyline(
        [[segment.start.lat, segment.start.lon], [segment.end.lat, segment.end.lon]],
        { color: '#ffca28', weight: 7, opacity: 0.95, dashArray: '10, 7' }
    ).bindTooltip(`Đang bám đoạn ${segment.index}`).addTo(missionActiveSegmentLayer);
}

function updateMissionTelemetry(telemetry) {
    telemetry = telemetry || { connected: false };
    missionTelemetry = telemetry;
    liveUavTelemetry = telemetry;
    const connected = telemetry.connected === true;
    const fresh = connected && telemetry.telemetry_stale === false;
    const authorized = Boolean(telemetry.sitl_control_authorized);
    const coordinate = Number.isFinite(telemetry.lat) && Number.isFinite(telemetry.lon)
        ? `${telemetry.lat.toFixed(7)}, ${telemetry.lon.toFixed(7)}` : '—';
    document.getElementById('mission-position').textContent = coordinate;
    document.getElementById('mission-altitude').textContent = Number.isFinite(telemetry.relative_altitude_m)
        ? `${telemetry.relative_altitude_m.toFixed(1)} m` : '—';
    document.getElementById('mission-flight-state').textContent =
        `${telemetry.armed === true ? 'Armed' : telemetry.armed === false ? 'Disarmed' : '—'} · `
        + `${telemetry.in_air === true ? 'In Air' : telemetry.in_air === false ? 'Landed' : '—'} · `
        + `${telemetry.flight_mode || '—'}`;
    document.getElementById('mission-freshness').textContent =
        `${fresh ? 'Fresh' : connected ? 'Stale' : 'Chưa kết nối'} · ${telemetry.source_type || 'UNKNOWN'}`;
    document.getElementById('mission-local-health').textContent =
        telemetry.health_local_ok === true ? 'OK' : telemetry.health_local_ok === false ? 'Chưa đạt' : '—';
    document.getElementById('mission-sitl-confirm').checked = authorized;
    document.getElementById('mission-sitl-confirm').disabled = !connected;
    document.getElementById('mission-connect').disabled = connected;
    document.getElementById('mission-disconnect').disabled = !connected;
    document.getElementById('mission-arm').disabled = !(connected && fresh && authorized);
    document.getElementById('mission-disarm').disabled = !(connected && fresh && authorized);
    document.getElementById('mission-takeoff').disabled = !(connected && fresh && authorized);
    document.getElementById('mission-hold').disabled = !(connected && fresh && authorized);
    document.getElementById('mission-rtl').disabled = !(connected && fresh && authorized);
    document.getElementById('mission-land').disabled = !(connected && fresh && authorized);

    if (!fresh) {
        setMissionReadinessMessage(connected ? 'Telemetry stale; lệnh điều khiển bị khóa.' : 'Chưa kết nối UAV.',
            connected ? 'error' : 'warning');
    } else if (!authorized) {
        setMissionReadinessMessage('Telemetry Fresh; xác nhận PX4 SITL để mở điều khiển.', 'warning');
    } else if (telemetry.px4_status_text) {
        const severity = String(telemetry.px4_status_severity || '').toUpperCase();
        const level = ['CRITICAL', 'ALERT', 'EMERGENCY'].includes(severity)
            ? 'critical' : ['ERROR'].includes(severity) ? 'error'
                : ['WARNING', 'NOTICE'].includes(severity) ? 'warning' : 'info';
        setMissionReadinessMessage(`${severity || 'PX4'}: ${telemetry.px4_status_text}`, level);
    } else {
        setMissionReadinessMessage('PX4 SITL đã kết nối; chưa có lỗi PX4 gần nhất.', 'info');
    }
    updateMissionControls();
    renderMissionTrackingState(missionTrackingState);
}

function setMissionReadinessMessage(message, severity) {
    const currentState = String((missionTrackingState && missionTrackingState.state) || 'IDLE').toUpperCase();
    if (!['ACTIVE', 'PAUSED', 'STARTING', 'STOPPING', 'COMPLETED', 'FAILED', 'FAULT'].includes(currentState)) {
        const panel = document.getElementById('mission-error');
        panel.className = `severity-${severity}`;
        panel.textContent = message;
    }
}

function updateMissionControls() {
    const telemetry = missionTelemetry || {};
    const ready = telemetry.connected === true
        && telemetry.telemetry_stale === false
        && telemetry.sitl_control_authorized === true
        && telemetry.health_local_ok === true
        && telemetry.armed === true
        && telemetry.in_air === true
        && !['CRITICAL', 'ALERT', 'EMERGENCY'].includes(
            String(telemetry.px4_status_severity || '').toUpperCase()
        );
    const state = String((missionTrackingState && missionTrackingState.state) || 'IDLE').toUpperCase();
    const fault = state === 'FAULT';
    const routeReady = Boolean(missionRouteData && missionRouteData.is_valid);
    const inputs = ['mission-v-ref', 'mission-k-e'];
    inputs.forEach(id => { document.getElementById(id).disabled = ['ACTIVE', 'STARTING', 'STOPPING'].includes(state); });
    document.getElementById('mission-start-tracking').disabled =
        !(ready && routeReady && !fault && !['ACTIVE', 'STARTING', 'STOPPING'].includes(state));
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
    spiralLayer.clearLayers();
    polygonalSpiralLayer.clearLayers();
    routeStartPosition = null;
    routeStartSource = null;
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
            color: '#e53935',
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
    routeLayer.clearLayers();
    waypointLayer.clearLayers();
    spiralLayer.clearLayers();
    polygonalSpiralLayer.clearLayers();

    trajectory.segments.forEach(segment => {
        const start = [segment.start.lat, segment.start.lon];
        const end = [segment.end.lat, segment.end.lon];
        const tooltipText = formatUavRelativeEquation(segment);
        const segmentName = segment.type === 'transition'
            ? 'Đường chuyển lớp' : 'Đường quét cạnh';
        const color = segment.type === 'transition' ? '#1565c0' : '#d32f2f';
        L.polyline([start, end], {
            color,
            weight: 2.5,
            opacity: 0.95,
            dashArray: '8, 7'
        }).bindTooltip(`${segmentName}<br>${tooltipText}`, { sticky: true })
            .addTo(polygonalSpiralLayer);
    });

    const transitionCount = trajectory.segments.filter(
        segment => segment.type === 'transition'
    ).length;
    showMessage(
        `Xoắn ốc đa giác · ${trajectory.area_name}: `
        + `${Math.max(0, trajectory.layers.length - 1)} lớp offset, `
        + `${trajectory.segments.length} đoạn thẳng, `
        + `${transitionCount} đoạn chuyển lớp, `
        + `dài ${trajectory.path_length_m.toFixed(1)} m, `
        + `chiều ${trajectory.orientation}. Quỹ đạo bậc 1, chưa làm mượt.`
    );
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
    if (!Array.isArray(waypoints) || waypoints.length === 0) {
        return;
    }

    const points = waypoints.map(point => [point.lat, point.lon]);
    L.polyline(points, {
        color: '#00acc1',
        weight: 4,
        opacity: 0.9,
        dashArray: '8, 7'
    }).addTo(missionRouteLayer);

    waypoints.forEach((point, index) => {
        L.circleMarker([point.lat, point.lon], {
            radius: 5,
            color: '#004d5a',
            weight: 2,
            fillColor: '#26c6da',
            fillOpacity: 1
        }).bindTooltip(`Mission Waypoint ${index + 1}`).addTo(missionWaypointLayer);
    });
}

function clearLiveUavMarker() {
    liveUavLayer.clearLayers();
    liveUavMarker = null;
}

function renderLiveTrack() {
    liveTrackLayer.clearLayers();
    liveTrackSegments.forEach(points => {
        if (points.length < 2) return;
        L.polyline(points, {
            color: '#43a047',
            weight: 2.6,
            opacity: 0.95
        }).bindTooltip('Đường bay UAV · GPS telemetry').addTo(liveTrackLayer);
    });
}

function clearLiveTrack() {
    liveTrackSegments = hasValidLiveUavPosition(liveUavTelemetry) ? [[]] : [];
    liveTrackSessionActive = hasValidLiveUavPosition(liveUavTelemetry);
    liveTrackLayer.clearLayers();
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

function renderOfflineUavPosition() {
    if (hasValidLiveUavPosition(liveUavTelemetry) || !uavPosition) {
        if (uavMarker) {
            map.removeLayer(uavMarker);
            uavMarker = null;
        }
        return;
    }

    const position = [uavPosition.lat, uavPosition.lon];
    if (!uavMarker) {
        uavMarker = L.circleMarker(position, {
            radius: 9,
            color: '#1b5e20',
            weight: 3,
            fillColor: '#43a047',
            fillOpacity: 1
        }).addTo(map);
    } else {
        uavMarker.setLatLng(position);
    }
    uavMarker.bindTooltip('Điểm gốc giả lập (offline)');
}

function updateStartPositionButton() {
    const button = document.getElementById('choose-uav-position');
    if (!button) {
        return;
    }

    if (hasValidLiveUavPosition(liveUavTelemetry)) {
        isChoosingUavPosition = false;
        button.disabled = true;
        button.classList.remove('mode-active');
        button.textContent = '✓ Đang dùng GPS UAV thật';
        button.title = 'Chấm xanh dương là GPS Telemetry Fresh; điểm offline đã chọn được giữ riêng.';
        renderOfflineUavPosition();
        return;
    }

    button.disabled = false;
    button.textContent = uavPosition
        ? '📍 Điểm gốc giả lập (offline) đã chọn'
        : '📍 Điểm gốc giả lập (offline)';
    button.title = liveUavTelemetry.connected
        ? 'Telemetry chưa Fresh. Chấm xanh lá là điểm offline đã chọn; chờ GPS hoặc chọn điểm mới.'
        : 'Chọn điểm offline để dùng làm gốc khi UAV chưa có GPS Telemetry Fresh.';
    renderOfflineUavPosition();
}

function updateLiveUav(telemetry) {
    const hadLivePosition = hasValidLiveUavPosition(liveUavTelemetry);
    liveUavTelemetry = telemetry && typeof telemetry === 'object'
        ? Object.assign({}, telemetry)
        : { connected: false };
    const hasLivePosition = hasValidLiveUavPosition(liveUavTelemetry);

    if (!hadLivePosition && hasLivePosition && routeStartSource === 'manual') {
        clearDisplayedRoute();
    }

    updateStartPositionButton();
    if (!hasLivePosition) {
        liveTrackSessionActive = false;
        clearLiveUavMarker();
        return;
    }

    if (!liveTrackSessionActive) {
        liveTrackSegments.push([]);
        liveTrackSessionActive = true;
    }

    const position = [liveUavTelemetry.lat, liveUavTelemetry.lon];
    const activeSegment = liveTrackSegments[liveTrackSegments.length - 1];
    const previous = activeSegment[activeSegment.length - 1];
    if (!previous || previous[0] !== position[0] || previous[1] !== position[1]) {
        activeSegment.push(position);
        renderLiveTrack();
    }

    if (!liveUavMarker) {
        liveUavMarker = L.circleMarker(position, {
            radius: 10,
            color: '#0d47a1',
            weight: 3,
            fillColor: '#42a5f5',
            fillOpacity: 1
        }).addTo(liveUavLayer);
    } else {
        liveUavMarker.setLatLng(position);
    }

    const altitude = Number.isFinite(liveUavTelemetry.relative_altitude_m)
        ? `${liveUavTelemetry.relative_altitude_m.toFixed(1)} m` : '—';
    liveUavMarker.bindTooltip(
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
    clearDisplayedRoute();
    const algorithm = document.getElementById('trajectory-algorithm').value;
    const isArchimedean = algorithm === 'archimedean_spiral';
    updateTrajectoryControls();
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
    const messages = {
        zigzag: 'Zigzag sẽ tạo waypoint cho tất cả polygon đã lưu.',
        archimedean_spiral: 'Archimedean Spiral sẽ tạo quỹ đạo cho polygon đang chọn.',
        polygonal_spiral: 'Xoắn ốc đa giác sẽ offset polygon lồi từ ngoài vào trong.'
    };
    showMessage(messages[algorithm]);
});

function updateTrajectoryControls() {
    const algorithm = document.getElementById('trajectory-algorithm').value;
    const isArchimedean = algorithm === 'archimedean_spiral';
    const isPolygonalSpiral = algorithm === 'polygonal_spiral';
    document.getElementById('spiral-options').hidden = !isArchimedean;
    document.getElementById('choose-uav-position').hidden = isArchimedean;
    document.querySelector('label[for="spacing"]').textContent = isArchimedean
        ? 'Khoảng cách giữa các vòng xoắn (m)'
        : (isPolygonalSpiral
            ? 'Khoảng cách giữa hai lớp offset (m)'
            : 'Khoảng cách giữa các làn Zigzag (m)');
}

updateTrajectoryControls();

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
    if (!isDrawing) {
        selectArea(areaList.value || null);
    }
});

document.getElementById('rename-area').addEventListener('click', () => {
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
        if (!Number.isFinite(spacing) || spacing <= 0) {
            showMessage('Khoảng cách giữa các lớp offset phải lớn hơn 0.');
            return;
        }

        mapBridge.latest_live_uav_telemetry(telemetryJson => {
            let telemetry;
            try {
                telemetry = JSON.parse(telemetryJson);
            } catch (error) {
                showMessage(`Không đọc được GPS Telemetry UAV: ${error}`);
                return;
            }

            updateLiveUav(telemetry);
            const startPosition = hasValidLiveUavPosition(telemetry)
                ? { lat: telemetry.lat, lon: telemetry.lon }
                : uavPosition;
            if (!startPosition) {
                showMessage(
                    'Chưa có GPS UAV thật. Hãy kết nối UAV hoặc chọn điểm gốc giả lập offline.'
                );
                return;
            }
            mapBridge.generate_polygonal_spiral(
                JSON.stringify(selectedArea),
                spacing,
                JSON.stringify(uavPosition)
            );
        });
        return;
    }

    mapBridge.latest_live_uav_telemetry(telemetryJson => {
        let telemetry;
        try {
            telemetry = JSON.parse(telemetryJson);
        } catch (error) {
            showMessage(`Không đọc được GPS Telemetry UAV: ${error}`);
            return;
        }

        updateLiveUav(telemetry);
        const startPosition = hasValidLiveUavPosition(telemetry)
            ? { lat: telemetry.lat, lon: telemetry.lon }
            : uavPosition;
        if (!startPosition) {
            showMessage(
                'Chưa có GPS UAV thật. Hãy kết nối UAV hoặc chọn điểm gốc giả lập offline.'
            );
            return;
        }

        mapBridge.generate_coverage_path(
            JSON.stringify(areas),
            spacing,
            JSON.stringify(uavPosition)
        );
    });
});

document.getElementById('area-tab').addEventListener('click', () => switchMapPanel('area'));
document.getElementById('mission-tab').addEventListener('click', () => switchMapPanel('mission'));

document.getElementById('mission-connect').addEventListener('click', () => {
    if (!missionBridge) return;
    setMissionReadinessMessage(
        missionBridge.request_connect(document.getElementById('mission-connection-uri').value),
        'warning'
    );
});

document.getElementById('mission-disconnect').addEventListener('click', () => {
    if (!missionBridge) return;
    setMissionReadinessMessage(missionBridge.request_disconnect(), 'warning');
});

document.getElementById('mission-sitl-confirm').addEventListener('change', event => {
    if (!missionBridge) return;
    setMissionReadinessMessage(
        missionBridge.confirm_sitl_control(event.target.checked),
        event.target.checked ? 'info' : 'warning'
    );
});

['arm', 'disarm', 'takeoff', 'hold', 'rtl', 'land'].forEach(action => {
    document.getElementById(`mission-${action}`).addEventListener('click', () => {
        if (!missionBridge) return;
        setMissionReadinessMessage(
            missionBridge.request_manual_action(action), 'warning'
        );
    });
});

document.getElementById('mission-start-tracking').addEventListener('click', () => {
    if (!missionBridge || !selectedAreaId
            || !missionRouteData || !missionRouteData.is_valid) return;
    const speed = Number(document.getElementById('mission-v-ref').value);
    const gain = Number(document.getElementById('mission-k-e').value);
    missionTrackedRouteData = missionRouteData;
    missionBridge.request_start_route(selectedAreaId, speed, gain, response => {
        const message = String(response || 'Không nhận được phản hồi từ bridge Mission.');
        if (!message.startsWith('Đã gửi yêu cầu bám')) {
            missionTrackedRouteData = null;
            setMissionReadinessMessage(message, 'error');
        }
    });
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
        const document = JSON.parse(documentJson);
        areas = document.areas;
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
    });
    mapBridge.search_areas_saved.connect(documentJson => {
        const document = JSON.parse(documentJson);
        areas = document.areas;
        renderSavedAreas();
        loadSelectedPolygonalSpiral();
        loadMissionRoutePreview();
    });
    mapBridge.coverage_path_ready.connect(pathJson => {
        const coveragePath = JSON.parse(pathJson);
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
            color: '#d32f2f',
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
                && trajectory.area_id !== selectedAreaId) {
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
    mapBridge.latest_mission_route(routeJson => {
        renderMissionRoute(JSON.parse(routeJson));
    });
    mapBridge.latest_live_uav_telemetry(telemetryJson => {
        updateLiveUav(JSON.parse(telemetryJson));
    });

    missionBridge = channel.objects.missionBridge;
    missionBridge.telemetry_changed.connect(telemetryJson => {
        const telemetry = JSON.parse(telemetryJson);
        updateLiveUav(telemetry);
        updateMissionTelemetry(telemetry);
    });
    missionBridge.tracking_state_changed.connect(stateJson => {
        renderMissionTrackingState(JSON.parse(stateJson));
    });
    missionBridge.action_finished.connect((name, succeeded, message) => {
        if (!succeeded) {
            const severity = /hold|stop/i.test(message) ? 'critical' : 'error';
            setMissionReadinessMessage(`${name}: ${message}`, severity);
        } else {
            setMissionReadinessMessage(message, 'info');
        }
    });
    missionBridge.takeoff_altitude_changed.connect(altitude => {
        document.getElementById('mission-takeoff-target').textContent =
            `${Number(altitude).toFixed(1)} m AGL`;
    });
    missionBridge.connection_changed.connect((connected, message) => {
        setMissionReadinessMessage(
            `${connected ? 'Kết nối' : 'Ngắt kết nối'}: ${message}`,
            connected ? 'info' : 'warning'
        );
    });
    try {
        updateMissionTelemetry(JSON.parse(missionBridge.get_vehicle_state()));
        renderMissionTrackingState(JSON.parse(missionBridge.get_tracking_state()));
        document.getElementById('mission-takeoff-target').textContent =
            `${Number(missionBridge.get_takeoff_altitude()).toFixed(1)} m AGL`;
    } catch (error) {
        setMissionReadinessMessage('Chưa khởi tạo kết nối UAV.', 'warning');
    }
    switchMapPanel('area');
    mapBridge.load_search_areas();
});
