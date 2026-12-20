/* Map/setup UI; NCTEF and live tracking calculations stay in Python. */
(function () {
    'use strict';

    const MAP_ORIGIN = { lat: 21.0285, lon: 105.8542 };
    const MIN_REFERENCE_SPEED_M_S = 0.1;
    const MAX_REFERENCE_SPEED_M_S = 5.0;
    const COLORS = {
        origin: '#00bcd4', uav: '#e53935', a: '#43a047', b: '#8e24aa', g: '#fdd835',
        reference: '#d32f2f', crossTrack: '#eeeeee'
    };
    const map = L.map('map', { zoomControl: true }).setView(
        [MAP_ORIGIN.lat, MAP_ORIGIN.lon], 19
    );
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 22,
        attribution: '&copy; OpenStreetMap contributors'
    }).addTo(map);

    const baseLayer = L.layerGroup().addTo(map);
    const resultLayer = L.layerGroup().addTo(map);
    const liveUavLayer = L.layerGroup().addTo(map);
    const trackingLayer = L.layerGroup().addTo(map);
    const points = { uav: null, a: null, b: null };
    const cartesianPoints = { uav: null, a: null, b: null };
    const mapPoints = { origin: null, uav: null, a: null, b: null };
    const pointRequestIds = { uav: 0, a: 0, b: 0 };
    const cartesianRequestIds = { uav: 0, a: 0, b: 0 };
    let bridge = null;
    let vehicleState = {};
    let lineTrackingState = { state: 'IDLE' };
    let showingOffboardPanel = false;
    let liveUavMarker = null;
    let projectionMarker = null;
    let crossTrackLine = null;
    let trackingTrail = null;
    let trackingTrailPoints = [];
    let cartesianOrigin = null;
    let configuredTakeoffAltitude = 3.0;
    let targetTakeoffAltitude = 3.0;
    let trackingConnectionPending = false;
    let chooseMode = null;
    let segmentClickCount = 0;
    let revision = 0;
    let lineRequestId = 0;
    let lineDescriptionRequestId = 0;
    let originRequestId = 0;

    const byId = id => document.getElementById(id);
    const fieldIds = {
        uav: ['uav-x', 'uav-y'],
        a: ['a-x', 'a-y'],
        b: ['b-x', 'b-y']
    };

    window.invalidateMapSize = () => map.invalidateSize();

    new QWebChannel(qt.webChannelTransport, channel => {
        bridge = channel.objects.trackingTestBridge;
        bridge.set_map_origin(MAP_ORIGIN.lat, MAP_ORIGIN.lon);
        bridge.vehicle_state_changed.connect(renderVehicleStateJson);
        bridge.connection_state_changed.connect(renderConnectionState);
        bridge.offboard_action_finished.connect(renderOffboardAction);
        bridge.line_tracking_state_changed.connect(renderLineTrackingStateJson);
        bridge.takeoff_altitude_changed.connect(renderTakeoffAltitude);
        bridge.get_vehicle_state(renderVehicleStateJson);
        bridge.get_line_tracking_state(responseText => {
            const current = parseJson(responseText);
            if (current.state) renderLineTrackingState(current);
        });
        bridge.get_takeoff_altitude(renderTakeoffAltitude);
        updateControls();
        setStatus('Setup sẵn sàng. Chọn gốc O và đoạn AB; P chỉ dùng cho kiểm tra NCTEF offline.');
    });

    map.on('click', event => {
        if (!bridge || !chooseMode || showingOffboardPanel || lineRouteLocked()) return;
        const requestedMode = chooseMode;
        if (requestedMode === 'origin') {
            selectCartesianOrigin(event.latlng);
            return;
        }
        const key = requestedMode === 'uav'
            ? 'uav' : (segmentClickCount === 0 ? 'a' : 'b');
        mapPoints[key] = { lat: event.latlng.lat, lon: event.latlng.lng };
        points[key] = null;
        cartesianPoints[key] = null;
        cartesianRequestIds[key] += 1;
        writePointFields(key, null);
        const requestId = ++pointRequestIds[key];
        invalidateResult();
        renderBaseGeometry();
        updateLineDescription();
        updateControls();

        if (requestedMode === 'segment') {
            segmentClickCount += 1;
            if (segmentClickCount >= 2) {
                chooseMode = null;
                segmentClickCount = 0;
                byId('choose-segment').classList.remove('active');
                setStatus('Đã đặt A và B trên bản đồ; đang hoàn tất đổi tọa độ.');
                fitSelectedPoints();
            } else {
                setStatus('Đã đặt A trên bản đồ. Click lần nữa để đặt B.');
            }
        } else {
            chooseMode = null;
            byId('choose-uav').classList.remove('active');
            setStatus('Đã đặt vị trí UAV/P trên bản đồ; đang đổi sang hệ tọa độ đã chọn.');
        }

        bridge.project_gps_to_ned(event.latlng.lat, event.latlng.lng, responseText => {
            if (requestId !== pointRequestIds[key]) return;
            const response = parseJson(responseText);
            if (response.error) {
                mapPoints[key] = null;
                points[key] = null;
                cartesianPoints[key] = null;
                cartesianRequestIds[key] += 1;
                renderBaseGeometry();
                updateLineDescription();
                updateControls();
                setStatus(response.error, true);
                return;
            }
            points[key] = response;
            updateCartesianPoint(key);
            renderBaseGeometry();
            updateLineDescription();
            updateControls();
            if (points.uav && points.a && points.b) {
                setStatus(cartesianOrigin
                    ? 'Đã đặt P, A, B. Phương trình AB dùng gốc O đã chọn.'
                    : 'Đã đặt P, A, B. Chọn gốc O để hiển thị tọa độ và phương trình.');
            } else if (points.a && points.b) {
                setStatus('Đã có A và B; chọn vị trí UAV/P để chạy NCTEF.');
            } else if (points.uav) {
                setStatus('Đã cập nhật vị trí UAV/P.');
            }
        });
    });

    byId('choose-origin').addEventListener('click', () => {
        chooseMode = 'origin';
        segmentClickCount = 0;
        setActiveButton('choose-origin');
        setStatus('Click bản đồ để chọn gốc tọa độ Descartes O.');
    });

    byId('choose-uav').addEventListener('click', () => {
        chooseMode = 'uav';
        segmentClickCount = 0;
        setActiveButton('choose-uav');
        setStatus('Click bản đồ để chọn vị trí kiểm thử UAV/P.');
    });

    byId('choose-segment').addEventListener('click', () => {
        pointRequestIds.a += 1;
        pointRequestIds.b += 1;
        cartesianRequestIds.a += 1;
        cartesianRequestIds.b += 1;
        points.a = null;
        points.b = null;
        cartesianPoints.a = null;
        cartesianPoints.b = null;
        mapPoints.a = null;
        mapPoints.b = null;
        writePointFields('a', null);
        writePointFields('b', null);
        chooseMode = 'segment';
        segmentClickCount = 0;
        invalidateResult();
        setActiveButton('choose-segment');
        renderBaseGeometry();
        updateLineDescription();
        updateControls();
        setStatus('Click bản đồ để đặt A; click lần thứ hai để đặt B.');
    });

    function selectCartesianOrigin(latlng) {
        const requestId = ++originRequestId;
        mapPoints.origin = { lat: latlng.lat, lon: latlng.lng };
        cartesianOrigin = null;
        bridge.clear_cartesian_origin();
        Object.keys(cartesianRequestIds).forEach(key => {
            cartesianRequestIds[key] += 1;
            cartesianPoints[key] = null;
            writePointFields(key, null);
        });
        chooseMode = null;
        setActiveButton(null);
        invalidateResult();
        renderBaseGeometry();
        updateControls();
        setStatus('Đã đánh dấu O trên bản đồ; đang xác lập gốc tọa độ.');

        bridge.set_cartesian_origin_gps(
            latlng.lat, latlng.lng, responseText => {
                if (requestId !== originRequestId) return;
                const response = parseJson(responseText);
                if (response.error) {
                    mapPoints.origin = null;
                    renderBaseGeometry();
                    byId('origin-state').textContent = 'Gốc tọa độ O: chưa chọn';
                    updateLineDescription();
                    updateControls();
                    setStatus(response.error, true);
                    return;
                }
                cartesianOrigin = response;
                byId('origin-state').textContent =
                    'Đã chọn gốc O trên bản đồ · O = (0, 0) m';
                Object.keys(points).forEach(updateCartesianPoint);
                updateLineDescription();
                updateControls();
                fitSelectedPoints();
                setStatus('Đã xác lập gốc O. P, A, B và phương trình dùng hệ Descartes này.');
            }
        );
    }

    function clearCartesianOrigin() {
        originRequestId += 1;
        cartesianOrigin = null;
        mapPoints.origin = null;
        if (bridge) bridge.clear_cartesian_origin();
        chooseMode = null;
        segmentClickCount = 0;
        setActiveButton(null);
        Object.keys(cartesianRequestIds).forEach(key => {
            cartesianRequestIds[key] += 1;
            cartesianPoints[key] = null;
            writePointFields(key, null);
        });
        byId('origin-state').textContent = 'Gốc tọa độ O: chưa chọn';
        invalidateResult();
        renderBaseGeometry();
        updateLineDescription();
        updateControls();
        setStatus('Đã xóa gốc O; các marker P, A, B được giữ lại.');
    }

    function updateCartesianPoint(key) {
        const requestId = ++cartesianRequestIds[key];
        if (!bridge || !cartesianOrigin || !points[key]) {
            cartesianPoints[key] = null;
            writePointFields(key, null);
            updateControls();
            return;
        }
        bridge.ned_to_cartesian(
            points[key].north_m, points[key].east_m, responseText => {
                if (requestId !== cartesianRequestIds[key]) return;
                const response = parseJson(responseText);
                if (response.error) {
                    cartesianPoints[key] = null;
                    writePointFields(key, null);
                    setStatus(response.error, true);
                } else {
                    cartesianPoints[key] = response;
                    writePointFields(key, response);
                }
                updateControls();
            }
        );
    }

    byId('clear-uav').addEventListener('click', () => {
        pointRequestIds.uav += 1;
        cartesianRequestIds.uav += 1;
        points.uav = null;
        cartesianPoints.uav = null;
        mapPoints.uav = null;
        writePointFields('uav', null);
        invalidateResult();
        renderBaseGeometry();
        updateControls();
        setStatus('Đã xóa vị trí UAV/P; A và B được giữ lại.');
    });

    byId('clear-segment').addEventListener('click', () => {
        pointRequestIds.a += 1;
        pointRequestIds.b += 1;
        cartesianRequestIds.a += 1;
        cartesianRequestIds.b += 1;
        points.a = null;
        points.b = null;
        cartesianPoints.a = null;
        cartesianPoints.b = null;
        mapPoints.a = null;
        mapPoints.b = null;
        writePointFields('a', null);
        writePointFields('b', null);
        chooseMode = null;
        segmentClickCount = 0;
        setActiveButton(null);
        invalidateResult();
        renderBaseGeometry();
        updateLineDescription();
        updateControls();
        setStatus('Đã xóa A/B; vị trí UAV/P được giữ lại.');
    });

    byId('clear-origin').addEventListener('click', clearCartesianOrigin);

    byId('clear-all').addEventListener('click', () => {
        Object.keys(pointRequestIds).forEach(key => { pointRequestIds[key] += 1; });
        Object.keys(cartesianRequestIds).forEach(key => { cartesianRequestIds[key] += 1; });
        originRequestId += 1;
        points.uav = null;
        points.a = null;
        points.b = null;
        cartesianPoints.uav = null;
        cartesianPoints.a = null;
        cartesianPoints.b = null;
        cartesianOrigin = null;
        if (bridge) bridge.clear_cartesian_origin();
        byId('origin-state').textContent = 'Gốc tọa độ O: chưa chọn';
        Object.keys(fieldIds).forEach(key => writePointFields(key, null));
        mapPoints.origin = null;
        mapPoints.uav = null;
        mapPoints.a = null;
        mapPoints.b = null;
        chooseMode = null;
        segmentClickCount = 0;
        setActiveButton(null);
        invalidateResult();
        clearTrackingVisualization();
        renderBaseGeometry();
        updateLineDescription();
        updateControls();
        setStatus('Đã xóa toàn bộ điểm, gốc tọa độ, kết quả NCTEF và dấu vết/Q của lượt bám trước.');
    });

    byId('load-example').addEventListener('click', () => {
        if (!bridge) return;
        const requestId = ++originRequestId;
        Object.keys(pointRequestIds).forEach(key => {
            pointRequestIds[key] += 1;
            cartesianRequestIds[key] += 1;
            cartesianPoints[key] = null;
            writePointFields(key, null);
        });
        chooseMode = null;
        setActiveButton(null);
        cartesianOrigin = null;
        bridge.clear_cartesian_origin();
        byId('origin-state').textContent = 'Load Example đang đặt O tại gốc bản đồ…';
        invalidateResult();
        updateControls();
        bridge.set_cartesian_origin_gps(
            MAP_ORIGIN.lat, MAP_ORIGIN.lon, originText => {
                if (requestId !== originRequestId) return;
                const originResponse = parseJson(originText);
                if (originResponse.error) {
                    setStatus(originResponse.error, true);
                    return;
                }
                cartesianOrigin = originResponse;
                mapPoints.origin = { lat: MAP_ORIGIN.lat, lon: MAP_ORIGIN.lon };
                byId('origin-state').textContent =
                    'Load Example đặt O tại gốc bản đồ · O = (0, 0) m';
                bridge.load_example(responseText => {
                    const response = parseJson(responseText);
                    if (response.error) {
                        setStatus(response.error, true);
                        return;
                    }
                    points.uav = response.input.uav_position;
                    points.a = response.input.segment_start;
                    points.b = response.input.segment_end;
                    mapPoints.uav = response.map_points.uav_position;
                    mapPoints.a = response.map_points.segment_start;
                    mapPoints.b = response.map_points.segment_end;
                    setReferenceSpeed(response.input.reference_speed_m_s);
                    setCrossTrackGain(response.input.cross_track_gain_per_m);
                    chooseMode = null;
                    setActiveButton(null);
                    invalidateResult();
                    renderBaseGeometry();
                    updateLineDescription();
                    Object.keys(points).forEach(updateCartesianPoint);
                    updateControls();
                    fitSelectedPoints();
                    setStatus(`Đã nạp ví dụ NED P=(0,0), A=(-2,2), B=(2,4), V_ref=${fmt(numberValue('v-ref'))}, k_e=0.3. Tọa độ hiển thị theo gốc O.`);
                });
            }
        );
    });

    byId('mode-nctef').addEventListener('click', () => setPanelMode(false));
    byId('mode-offboard').addEventListener('click', () => setPanelMode(true));

    byId('tracking-connect').addEventListener('click', () => {
        if (!bridge) return;
        const uri = byId('tracking-connection-uri').value.trim();
        trackingConnectionPending = true;
        updateTrackingConnectionControls();
        bridge.request_connect(uri, message => {
            byId('tracking-connection-message').textContent = message;
        });
    });

    byId('tracking-disconnect').addEventListener('click', () => {
        if (!bridge) return;
        bridge.request_disconnect(message => {
            byId('tracking-connection-message').textContent = message;
        });
    });

    byId('tracking-sitl-confirm').addEventListener('change', event => {
        if (!bridge) return;
        bridge.confirm_sitl_control(event.target.checked, message => {
            byId('tracking-connection-message').textContent = message;
        });
    });

    byId('v-ref').addEventListener('input', () => syncReferenceSpeed('v-ref'));
    byId('tracking-speed').addEventListener('input', () => syncReferenceSpeed('tracking-speed'));
    byId('k-e').addEventListener('input', () => syncCrossTrackGain('k-e'));
    byId('tracking-gain').addEventListener('input', () => syncCrossTrackGain('tracking-gain'));

    byId('tracking-start').addEventListener('click', () => {
        if (!bridge || !trackingInputsAreValid() || !trackingVehicleReady()) return;
        const answer = window.confirm(
            `Bắt đầu bám đoạn AB bằng PX4 SITL ở ${fmt(numberValue('tracking-speed'))} m/s, `
            + `mục tiêu ${fmt(targetTakeoffAltitude)} m AGL? `
            + 'UAV phải được Arm và Takeoff thủ công; ứng dụng không tự làm hai việc này.'
        );
        if (!answer) return;
        const request = {
            a: {
                latitude_deg: mapPoints.a.lat,
                longitude_deg: mapPoints.a.lon
            },
            b: {
                latitude_deg: mapPoints.b.lat,
                longitude_deg: mapPoints.b.lon
            },
            reference_speed_m_s: numberValue('tracking-speed'),
            cross_track_gain_per_m: numberValue('k-e')
        };
        clearTrackingVisualization();
        bridge.request_start_line_tracking(JSON.stringify(request), message => {
            setTrackingStatus(message, false);
        });
    });

    byId('tracking-pause').addEventListener('click', () => {
        if (!bridge) return;
        bridge.request_pause_line_tracking(message => setTrackingStatus(message, false));
    });

    byId('tracking-resume').addEventListener('click', () => {
        if (!bridge) return;
        bridge.request_resume_line_tracking(message => setTrackingStatus(message, false));
    });

    byId('tracking-stop').addEventListener('click', () => {
        if (!bridge) return;
        bridge.request_stop_line_tracking(message => setTrackingStatus(message, false));
    });

    byId('run-algorithm').addEventListener('click', () => {
        if (!bridge || !inputsAreValid()) return;
        const requestRevision = revision;
        const request = {
            uav_position: points.uav,
            segment_start: points.a,
            segment_end: points.b,
            reference_speed_m_s: numberValue('v-ref'),
            cross_track_gain_per_m: numberValue('k-e')
        };
        bridge.run_algorithm(
            JSON.stringify(request), numberValue('velocity-scale'), responseText => {
                if (requestRevision !== revision) return;
                const response = parseJson(responseText);
                renderResult(response);
            }
        );
    });

    byId('reset-result').addEventListener('click', () => {
        invalidateResult();
        updateControls();
        setStatus('Đã reset kết quả; các đầu vào vẫn được giữ lại.');
    });

    ['velocity-scale'].forEach(id => {
        byId(id).addEventListener('input', () => {
            invalidateResult();
            updateControls();
            updateTrackingLineSummary();
        });
    });

    function renderBaseGeometry() {
        const currentLineRequestId = ++lineRequestId;
        baseLayer.clearLayers();
        resultLayer.clearLayers();
        let previewLine = null;
        if (mapPoints.a && mapPoints.b) {
            previewLine = L.polyline([mapPoints.a, mapPoints.b].map(toLatLng), {
                color: COLORS.reference, weight: 3, opacity: 0.65,
                dashArray: '5 5'
            }).bindTooltip('Đường AB · đang xác nhận hình học').addTo(baseLayer);
        }
        const pointMarkers = [];
        for (const key of ['origin', 'uav', 'a', 'b']) {
            if (mapPoints[key]) {
                pointMarkers.push(addPointMarker(key, mapPoints[key]));
            }
        }
        if (points.a && points.b && bridge) {
            bridge.describe_line(JSON.stringify({
                segment_start: points.a, segment_end: points.b
            }), responseText => {
                if (currentLineRequestId !== lineRequestId) return;
                const response = parseJson(responseText);
                if (response.is_valid) {
                    if (previewLine) baseLayer.removeLayer(previewLine);
                    L.polyline(response.line_map_points.map(toLatLng), {
                        color: COLORS.reference, weight: 3, opacity: 0.9,
                        dashArray: '5 5'
                    }).bindTooltip('Đoạn bám AB · điểm cuối B sẽ dừng và chuyển Hold')
                        .addTo(baseLayer);
                    pointMarkers.forEach(marker => marker.bringToFront());
                } else if (previewLine) {
                    baseLayer.removeLayer(previewLine);
                }
            });
        }
    }

    function setPanelMode(showOffboard) {
        showingOffboardPanel = Boolean(showOffboard);
        byId('nctef-panel').hidden = showingOffboardPanel;
        byId('offboard-panel').hidden = !showingOffboardPanel;
        byId('mode-nctef').classList.toggle('active', !showingOffboardPanel);
        byId('mode-offboard').classList.toggle('active', showingOffboardPanel);
        if (showingOffboardPanel) {
            chooseMode = null;
            segmentClickCount = 0;
            setActiveButton(null);
            setTrackingStatus(
                'Tab UAV đang mở. Chọn A/B ở tab Setup; click bản đồ đã tắt.', false
            );
            updateTrackingLineSummary();
            updateTrackingControls();
        }
        window.setTimeout(() => map.invalidateSize(), 50);
    }

    function renderVehicleStateJson(value) {
        const parsed = typeof value === 'string' ? parseJson(value) : value;
        if (!parsed || parsed.error) return;
        vehicleState = parsed;
        updateLiveUavMarker();
        updateTrackingTelemetryPanel();
        updateTrackingControls();
    }

    function updateLiveUavMarker() {
        if (!hasFiniteNumber(vehicleState.lat) || !hasFiniteNumber(vehicleState.lon)) {
            if (liveUavMarker) liveUavLayer.removeLayer(liveUavMarker);
            liveUavMarker = null;
            return;
        }
        const lat = Number(vehicleState.lat);
        const lon = Number(vehicleState.lon);
        if (!liveUavMarker) {
            liveUavMarker = L.circleMarker([lat, lon], {
                radius: 10, color: '#063746', weight: 3,
                fillColor: '#26c6da', fillOpacity: 1
            }).bindTooltip('UAV thực tế · telemetry PX4', {
                permanent: true, direction: 'bottom', className: 'map-label'
            }).addTo(liveUavLayer);
        } else {
            liveUavMarker.setLatLng([lat, lon]);
        }
    }

    function updateTrackingTelemetryPanel() {
        const state = vehicleState;
        byId('tracking-connected').textContent = state.connected ? 'Connected' : 'Disconnected';
        byId('tracking-freshness').textContent = state.telemetry_stale === false
            ? `Fresh · ${fmt(state.telemetry_age_s || 0)} s`
            : 'Stale / chưa nhận';
        byId('tracking-source').textContent = state.source_type || 'UNKNOWN';
        byId('tracking-flight-state').textContent =
            `${state.armed === true ? 'Armed' : (state.armed === false ? 'Disarmed' : '—')} / `
            + `${state.in_air === true ? 'In-air' : (state.in_air === false ? 'Landed' : '—')}`;
        byId('tracking-flight-mode').textContent = state.flight_mode || '—';
        byId('tracking-px4-status').textContent = state.px4_status_text
            ? `${state.px4_status_severity || 'INFO'}: ${state.px4_status_text}` : '—';
        byId('tracking-local-health').textContent =
            state.health_local_ok === true ? 'OK' : (state.health_local_ok === false ? 'Chưa đạt' : '—');
        byId('tracking-gps').textContent =
            `${optionalNumber(state.lat)}, ${optionalNumber(state.lon)}`;
        byId('tracking-altitude').textContent =
            `${optionalNumber(state.relative_altitude_m)} m AGL`;
        byId('tracking-position').textContent =
            `${optionalNumber(state.position_north_m)}, ${optionalNumber(state.position_east_m)}, `
            + `${optionalNumber(state.position_down_m)}`;
        byId('tracking-velocity').textContent =
            `${optionalNumber(state.velocity_north_m_s)}, ${optionalNumber(state.velocity_east_m_s)}, `
            + `${optionalNumber(state.velocity_down_m_s)}`;
        const sitlCheckbox = byId('tracking-sitl-confirm');
        sitlCheckbox.disabled = state.connected !== true;
        sitlCheckbox.checked = state.source_type === 'PX4_SITL';
        if (state.connected === true) trackingConnectionPending = false;
        updateTrackingConnectionControls();

        const readiness = [];
        if (!state.connected) readiness.push('chưa kết nối');
        if (state.telemetry_stale !== false) readiness.push('telemetry chưa Fresh');
        if (state.source_type !== 'PX4_SITL') readiness.push('chưa xác nhận PX4 SITL');
        if (state.armed !== true) readiness.push('UAV chưa Armed');
        if (state.in_air !== true) readiness.push('UAV chưa ở trên không');
        if (state.health_local_ok !== true) readiness.push('local position health chưa OK');
        if (!hasFiniteNumber(state.heading_deg)) readiness.push('chưa có heading');
        if (['CRITICAL', 'ALERT', 'EMERGENCY'].includes(
            String(state.px4_status_severity || '').toUpperCase()
        )) readiness.push(`PX4 ${state.px4_status_severity}: ${state.px4_status_text || 'cảnh báo'}`);
        if (state.flight_mode === 'MISSION' || state.flight_mode === 'TERMINATION') {
            readiness.push(`Flight Mode ${state.flight_mode} không được hỗ trợ`);
        }
        byId('tracking-readiness').textContent = readiness.length
            ? `Chưa sẵn sàng: ${readiness.join('; ')}.`
            : `Sẵn sàng bám trên SITL · mục tiêu ${fmt(targetTakeoffAltitude)} m AGL.`;
    }

    function renderConnectionState(connected, message) {
        trackingConnectionPending = !connected
            && String(message || '').startsWith('Đang kết nối');
        byId('tracking-connection-message').textContent = message || (
            connected ? 'Connected.' : 'Disconnected.'
        );
        updateTrackingConnectionControls();
    }

    function updateTrackingConnectionControls() {
        const connected = vehicleState.connected === true;
        byId('tracking-connect').disabled = connected || trackingConnectionPending;
        byId('tracking-disconnect').disabled = !connected;
    }

    function trackingVehicleReady() {
        return vehicleState.connected === true
            && vehicleState.telemetry_stale === false
            && vehicleState.source_type === 'PX4_SITL'
            && vehicleState.armed === true
            && vehicleState.in_air === true
            && vehicleState.health_local_ok === true
            && hasFiniteNumber(vehicleState.heading_deg)
            && !['CRITICAL', 'ALERT', 'EMERGENCY'].includes(
                String(vehicleState.px4_status_severity || '').toUpperCase()
            )
            && !['MISSION', 'TERMINATION'].includes(vehicleState.flight_mode);
    }

    function trackingInputsAreValid() {
        const speed = numberValue('tracking-speed');
        const gain = numberValue('k-e');
        if (!mapPoints.a || !mapPoints.b || !points.a || !points.b) return false;
        const length = Math.hypot(
            points.b.north_m - points.a.north_m,
            points.b.east_m - points.a.east_m
        );
        return length > 1e-6 && Number.isFinite(speed)
            && speed >= MIN_REFERENCE_SPEED_M_S
            && speed <= MAX_REFERENCE_SPEED_M_S
            && Number.isFinite(gain) && gain >= 0;
    }

    function updateTrackingControls() {
        const state = String(lineTrackingState.state || 'IDLE');
        const busy = ['STARTING', 'ACTIVE', 'STOPPING', 'FAULT'].includes(state);
        const routeLocked = lineRouteLocked();
        byId('tracking-start').disabled = !bridge || busy
            || !trackingVehicleReady() || !trackingInputsAreValid();
        byId('tracking-pause').disabled = state !== 'ACTIVE';
        byId('tracking-resume').disabled = state !== 'PAUSED'
            || !trackingVehicleReady();
        byId('tracking-stop').disabled = ![
            'ACTIVE', 'PAUSED', 'FAILED', 'FAULT'
        ].includes(state);
        byId('tracking-speed').disabled = routeLocked;
        byId('tracking-gain').disabled = routeLocked;
        [
            'choose-origin', 'choose-uav', 'choose-segment', 'clear-origin',
            'clear-uav', 'clear-segment', 'load-example', 'clear-all',
            'v-ref', 'k-e', 'velocity-scale', 'run-algorithm', 'reset-result'
        ].forEach(id => { byId(id).disabled = routeLocked; });
    }

    function lineRouteLocked() {
        return ['STARTING', 'ACTIVE', 'PAUSED', 'STOPPING', 'FAULT'].includes(
            String(lineTrackingState.state || 'IDLE')
        );
    }

    function renderTakeoffAltitude(value) {
        if (!hasFiniteNumber(value)) return;
        configuredTakeoffAltitude = Number(value);
        if (!lineRouteLocked()) targetTakeoffAltitude = configuredTakeoffAltitude;
        updateTakeoffTargetLabel();
        updateTrackingTelemetryPanel();
        updateTrackingControls();
    }

    function updateTakeoffTargetLabel() {
        const liveTarget = lineRouteLocked()
            ? ' · đã chốt cho lượt này' : '';
        byId('tracking-target-altitude').textContent =
            `${fmt(targetTakeoffAltitude)} m AGL${liveTarget}`;
    }

    function renderOffboardAction(name, succeeded, message) {
        setTrackingStatus(`${name}: ${message}`, !succeeded);
    }

    function renderLineTrackingStateJson(value) {
        const parsed = typeof value === 'string' ? parseJson(value) : value;
        if (!parsed || parsed.error) return;
        renderLineTrackingState(parsed);
    }

    function renderLineTrackingState(state) {
        lineTrackingState = state || { state: 'UNKNOWN' };
        const currentState = String(lineTrackingState.state || 'UNKNOWN');
        if (hasFiniteNumber(lineTrackingState.target_altitude_agl_m)) {
            targetTakeoffAltitude = Number(lineTrackingState.target_altitude_agl_m);
        } else if (!lineRouteLocked()) {
            targetTakeoffAltitude = configuredTakeoffAltitude;
        }
        updateTakeoffTargetLabel();
        const isError = ['FAILED', 'FAULT', 'RECOVERY_REQUIRED'].includes(currentState);
        setTrackingStatus(`${currentState}: ${lineTrackingState.message || ''}`, isError);
        if (hasFiniteNumber(lineTrackingState.cross_track_error_m)) {
            byId('tracking-ect').textContent = `${fmt(lineTrackingState.cross_track_error_m)} m`;
            byId('tracking-along').textContent =
                `${fmt(lineTrackingState.along_track_m)} / ${fmt(lineTrackingState.segment_length_m)} m`;
            byId('tracking-distance-end').textContent =
                `${fmt(lineTrackingState.distance_to_endpoint_m)} m`;
            byId('tracking-q').textContent =
                `${fmt(lineTrackingState.q_latitude_deg)}, ${fmt(lineTrackingState.q_longitude_deg)}`;
            byId('tracking-velocity-setpoint').textContent =
                `N ${fmt(lineTrackingState.desired_velocity_north_m_s)}, `
                + `E ${fmt(lineTrackingState.desired_velocity_east_m_s)}`;
            updateProjectionMarker(lineTrackingState);
        }
        updateTrackingControls();
    }

    function updateProjectionMarker(state) {
        if (!hasFiniteNumber(state.q_latitude_deg)
                || !hasFiniteNumber(state.q_longitude_deg)) return;
        const q = [Number(state.q_latitude_deg), Number(state.q_longitude_deg)];
        const p = hasFiniteNumber(vehicleState.lat) && hasFiniteNumber(vehicleState.lon)
            ? [Number(vehicleState.lat), Number(vehicleState.lon)] : null;
        if (!projectionMarker) {
            projectionMarker = L.circleMarker(q, {
                radius: 7, color: '#172a45', weight: 2,
                fillColor: COLORS.g, fillOpacity: 1
            }).bindTooltip('Q · Hình chiếu UAV lên đường').addTo(trackingLayer);
        } else {
            projectionMarker.setLatLng(q);
        }
        if (p) {
            if (!crossTrackLine) {
                crossTrackLine = L.polyline([p, q], {
                    color: COLORS.crossTrack, weight: 3, dashArray: '6 5'
                }).bindTooltip('Sai số cross-track P–Q').addTo(trackingLayer);
            } else {
                crossTrackLine.setLatLngs([p, q]);
            }
            if (String(state.state) === 'ACTIVE') {
                const last = trackingTrailPoints[trackingTrailPoints.length - 1];
                if (!last || map.distance(last, p) >= 0.25) {
                    trackingTrailPoints.push(p);
                    if (trackingTrailPoints.length > 300) trackingTrailPoints.shift();
                    if (!trackingTrail) {
                        trackingTrail = L.polyline(trackingTrailPoints, {
                            color: '#ff9800', weight: 2, opacity: 0.75
                        }).bindTooltip('Vệt bay trong lượt bám').addTo(trackingLayer);
                    } else {
                        trackingTrail.setLatLngs(trackingTrailPoints);
                    }
                }
            }
        }
    }

    function clearTrackingVisualization() {
        trackingLayer.clearLayers();
        projectionMarker = null;
        crossTrackLine = null;
        trackingTrail = null;
        trackingTrailPoints = [];
        ['tracking-ect', 'tracking-along', 'tracking-distance-end',
            'tracking-q', 'tracking-velocity-setpoint'].forEach(id => {
            byId(id).textContent = '—';
        });
    }

    function updateTrackingLineSummary() {
        const speed = numberValue('tracking-speed');
        const gain = numberValue('k-e');
        if (!mapPoints.a || !mapPoints.b || !points.a || !points.b) {
            byId('tracking-line-summary').textContent =
                'Chưa chọn đủ A và B trong tab Setup.';
            updateTrackingControls();
            return;
        }
        const length = Math.hypot(
            points.b.north_m - points.a.north_m,
            points.b.east_m - points.a.east_m
        );
        byId('tracking-line-summary').textContent =
            `A (${fmt(mapPoints.a.lat)}, ${fmt(mapPoints.a.lon)}) → `
            + `B (${fmt(mapPoints.b.lat)}, ${fmt(mapPoints.b.lon)}) · `
            + `${fmt(length)} m · O chỉ dùng hiển thị Descartes; `
            + `V_ref=${Number.isFinite(speed) ? fmt(speed) : '—'} m/s`;
        updateTrackingControls();
    }

    function setTrackingStatus(message, isError) {
        const status = byId('tracking-status');
        status.textContent = message;
        status.style.borderColor = isError ? '#c62828' : '#304969';
        status.style.color = isError ? '#ff8a80' : '#dce8f7';
    }

    function optionalNumber(value) {
        return hasFiniteNumber(value) ? fmt(value) : '—';
    }

    function hasFiniteNumber(value) {
        return value !== null && value !== undefined && value !== ''
            && Number.isFinite(Number(value));
    }

    function updateLineDescription() {
        const requestId = ++lineDescriptionRequestId;
        const fields = [
            'line-general', 'line-parametric', 'line-length', 'line-heading',
            'line-tangent', 'line-normal'
        ];
        if (!points.a || !points.b || !bridge) {
            byId(fields[0]).textContent = 'Phương trình tổng quát: —';
            byId(fields[1]).textContent = 'Phương trình tham số: —';
            byId(fields[2]).textContent = 'L = —';
            byId(fields[3]).textContent = 'Heading = —';
            byId(fields[4]).textContent = 't (x,y) = —';
            byId(fields[5]).textContent = 'n (x,y) = —';
            return;
        }
        const capturedRevision = revision;
        bridge.describe_line(JSON.stringify({
            segment_start: points.a,
            segment_end: points.b
        }), responseText => {
            if (requestId !== lineDescriptionRequestId
                    || capturedRevision !== revision) return;
            const response = parseJson(responseText);
            if (!response.is_valid) {
                byId('line-general').textContent = response.error_message || 'AB không hợp lệ';
                byId('line-parametric').textContent = 'Phương trình tham số: —';
                byId('line-length').textContent = 'L = —';
                byId('line-heading').textContent = 'Heading = —';
                byId('line-tangent').textContent = 't (x,y) = —';
                byId('line-normal').textContent = 'n (x,y) = —';
                return;
            }
            const eq = response.cartesian_equation;
            const tangent = response.path_tangent;
            const normal = response.path_normal;
            if (!eq) {
                byId('line-general').textContent =
                    'Phương trình tổng quát: chọn gốc tọa độ O trên bản đồ.';
                byId('line-parametric').textContent =
                    'Phương trình tham số sẽ hiển thị sau khi chọn gốc O.';
            } else {
                if (eq.form === 'vertical') {
                    byId('line-general').textContent =
                        `Phương trình tổng quát: x = ${fmt(eq.c_m)} m (đường thẳng đứng)`;
                } else {
                    const intercept = Number(eq.b_m);
                    const sign = intercept < 0 ? '−' : '+';
                    byId('line-general').textContent =
                        `Phương trình tổng quát: y = ${fmt(eq.a)}x ${sign} ${fmt(Math.abs(intercept))}`;
                }
                byId('line-parametric').textContent =
                    `x(s) = ${fmt(eq.start_x_m)} + s·${fmt(eq.direction_x_m)}; `
                    + `y(s) = ${fmt(eq.start_y_m)} + s·${fmt(eq.direction_y_m)}, s∈R`;
            }
            byId('line-length').textContent = `L = ${fmt(response.length_m)} m`;
            byId('line-heading').textContent =
                `Heading = ${fmt(toDegrees(response.path_heading_rad))}°`;
            byId('line-tangent').textContent =
                `t (x,y) = (${fmt(tangent.east_m)}, ${fmt(tangent.north_m)})`;
            byId('line-normal').textContent =
                `n (x,y) = (${fmt(normal.east_m)}, ${fmt(normal.north_m)})`;
            if (!baseLayer.getLayers().length) renderBaseGeometry();
        });
    }

    function renderResult(response) {
        const result = response.result || {};
        if (!result.is_valid) {
            resultLayer.clearLayers();
            resetResultFields();
            setStatus(result.error_message || 'Đầu vào không hợp lệ.', true);
            return;
        }
        const resultRevision = revision;
        const asCartesianVector = vector =>
            `(${fmt(vector.east_m)}, ${fmt(vector.north_m)})`;
        const q = result.projection_point_g;
        byId('result-g').textContent = 'Đang đổi sang hệ tọa độ gốc O…';
        bridge.ned_to_cartesian(q.north_m, q.east_m, responseText => {
            if (resultRevision !== revision) return;
            const cartesian = parseJson(responseText);
            byId('result-g').textContent = cartesian.error
                ? cartesian.error
                : `(${fmt(cartesian.x_m)}, ${fmt(cartesian.y_m)})`;
        });
        byId('result-distance').textContent = `${fmt(result.distance_uav_to_line_m)} m`;
        byId('result-ect').textContent = `${fmt(result.cross_track_error_m)} m`;
        byId('result-tangent').textContent = asCartesianVector(result.path_tangent);
        byId('result-normal').textContent = asCartesianVector(result.path_normal);
        byId('result-path-heading').textContent = `${fmt(toDegrees(result.path_heading_rad))}°`;
        byId('result-correction').textContent = `${fmt(toDegrees(result.correction_angle_rad))}°`;
        byId('result-heading').textContent = `${fmt(toDegrees(result.desired_heading_rad))}°`;
        byId('result-vt').textContent = asCartesianVector(result.velocity_tangent_vector);
        byId('result-vn').textContent = asCartesianVector(result.velocity_normal_vector);
        byId('result-vdesired').textContent =
            `(${fmt(result.velocity_east_m_s)}, ${fmt(result.velocity_north_m_s)})`;
        byId('result-vdown').textContent = `${fmt(result.velocity_down_m_s)} m/s`;
        byId('result-vmag').textContent = `${fmt(result.velocity_magnitude_m_s)} m/s`;
        drawResultGeometry(response.map_geometry);
        setStatus('NCTEF tính thành công trong Python. Kết quả chỉ là mô phỏng offline; không gửi lệnh bay.');
    }

    function drawResultGeometry(geometry) {
        resultLayer.clearLayers();
        if (!geometry) return;
        const g = geometry.points.g;
        const p = geometry.points.uav;
        if (geometry.reference_line) {
            L.polyline(geometry.reference_line.map(toLatLng), {
                color: COLORS.reference, weight: 2, opacity: 0.45, dashArray: '5 6'
            }).addTo(resultLayer);
        }
        L.polyline([p, g].map(toLatLng), {
            color: COLORS.crossTrack, weight: 3, dashArray: '7 6', opacity: 0.95
        }).bindTooltip('Sai số Cross-Track: đoạn P–Q vuông góc').addTo(resultLayer);
        addPointMarker('g', g, resultLayer);
        geometry.vectors.forEach(vector => drawVector(vector));
    }

    function drawVector(vector) {
        const options = {
            color: vector.color,
            weight: vector.label === 'V_d' ? 5 : 3,
            opacity: 0.95
        };
        if (vector.style === 'dash') options.dashArray = '6 5';
        const line = L.polyline([vector.start, vector.end].map(toLatLng), options)
            .bindTooltip(`${vector.description}: ${vector.label}`, { sticky: true })
            .addTo(resultLayer);
        const rotation = Number(vector.bearing_deg) - 90;
        const arrow = L.marker(toLatLng(vector.end), {
            interactive: false,
            icon: L.divIcon({
                className: '',
                html: `<span class="vector-arrow" style="color:${vector.color};transform:rotate(${rotation}deg)">➤</span>`,
                iconSize: [22, 22],
                iconAnchor: [11, 11]
            })
        }).addTo(resultLayer);
        return line || arrow;
    }

    function addPointMarker(key, point, layer = baseLayer) {
        const definition = {
            origin: ['O · Gốc Descartes', COLORS.origin],
            uav: ['P · UAV', COLORS.uav],
            a: ['A', COLORS.a],
            b: ['B', COLORS.b],
            g: ['Q · Điểm chiếu', COLORS.g]
        }[key];
        return L.circleMarker(toLatLng(point), {
            radius: key === 'uav' || key === 'origin' ? 8 : 7,
            color: '#172a45', weight: 2,
            fillColor: definition[1], fillOpacity: 1
        }).bindTooltip(definition[0], { permanent: true, direction: 'top', className: 'map-label' })
            .addTo(layer);
    }

    function fitSelectedPoints() {
        const selected = Object.values(mapPoints)
            .filter(Boolean)
            .map(toLatLng);
        if (selected.length >= 2) {
            map.fitBounds(L.latLngBounds(selected).pad(0.3), { maxZoom: 19 });
        }
    }

    function writePointFields(key, point) {
        const [xId, yId] = fieldIds[key];
        byId(xId).value = point ? fmt(point.x_m) : '—';
        byId(yId).value = point ? fmt(point.y_m) : '—';
    }

    function invalidateResult() {
        revision += 1;
        resultLayer.clearLayers();
        resetResultFields();
        updateLineDescription();
    }

    function resetResultFields() {
        [
            'result-g', 'result-distance', 'result-ect', 'result-tangent',
            'result-normal', 'result-path-heading', 'result-correction',
            'result-heading', 'result-vt', 'result-vn', 'result-vdesired',
            'result-vdown', 'result-vmag'
        ].forEach(id => { byId(id).textContent = '—'; });
    }

    function updateControls() {
        byId('run-algorithm').disabled = !bridge || !inputsAreValid();
        const missing = [
            !cartesianOrigin && 'gốc O',
            !cartesianPoints.uav && 'UAV/P',
            !cartesianPoints.a && 'A',
            !cartesianPoints.b && 'B'
        ].filter(Boolean);
        byId('input-state').textContent = missing.length
            ? `Thiếu ${missing.join(', ')}`
            : 'Đã có O, P, A, B';
        updateTrackingLineSummary();
    }

    function inputsAreValid() {
        if (!cartesianOrigin || !points.uav || !points.a || !points.b
                || !cartesianPoints.uav || !cartesianPoints.a || !cartesianPoints.b) {
            return false;
        }
        const speed = numberValue('v-ref');
        const gain = numberValue('k-e');
        const scale = numberValue('velocity-scale');
        return Number.isFinite(speed)
            && speed >= MIN_REFERENCE_SPEED_M_S
            && speed <= MAX_REFERENCE_SPEED_M_S
            && Number.isFinite(gain) && gain >= 0
            && Number.isFinite(scale) && scale > 0;
    }

    function numberValue(id) {
        const raw = byId(id).value.trim();
        if (!raw) return NaN;
        return Number(raw);
    }

    function syncReferenceSpeed(sourceId) {
        const targetId = sourceId === 'v-ref' ? 'tracking-speed' : 'v-ref';
        byId(targetId).value = byId(sourceId).value;
        invalidateResult();
        updateControls();
    }

    function syncCrossTrackGain(sourceId) {
        const targetId = sourceId === 'k-e' ? 'tracking-gain' : 'k-e';
        byId(targetId).value = byId(sourceId).value;
        invalidateResult();
        updateControls();
    }

    function setReferenceSpeed(value) {
        const numeric = Number(value);
        const speed = Number.isFinite(numeric)
            ? Math.min(MAX_REFERENCE_SPEED_M_S,
                Math.max(MIN_REFERENCE_SPEED_M_S, numeric))
            : 0.5;
        const display = String(Number(speed.toFixed(2)));
        byId('v-ref').value = display;
        byId('tracking-speed').value = display;
    }

    function setCrossTrackGain(value) {
        const numeric = Number(value);
        const display = Number.isFinite(numeric) && numeric >= 0
            ? String(Number(numeric.toFixed(4))) : '0.3';
        byId('k-e').value = display;
        byId('tracking-gain').value = display;
    }

    function setActiveButton(id) {
        ['choose-origin', 'choose-uav', 'choose-segment'].forEach(buttonId => {
            byId(buttonId).classList.toggle('active', buttonId === id);
        });
    }

    function setStatus(message, isError = false) {
        const status = byId('status');
        status.textContent = message;
        status.style.borderColor = isError ? '#c62828' : '#304969';
        status.style.color = isError ? '#ff8a80' : '#dce8f7';
    }

    function parseJson(value) {
        try { return JSON.parse(value); }
        catch (error) { return { error: `Phản hồi bridge không hợp lệ: ${error}` }; }
    }

    function toLatLng(point) {
        return [point.lat, point.lon];
    }

    function fmt(value) {
        return Number(value).toFixed(4);
    }

    function toDegrees(radians) {
        return Number(radians) * 180 / Math.PI;
    }
}());
