/* Offline map UI for the Python NCTEF package. No controller math lives here. */
(function () {
    'use strict';

    const MAP_ORIGIN = { lat: 21.0285, lon: 105.8542 };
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
    const points = { uav: null, a: null, b: null };
    const cartesianPoints = { uav: null, a: null, b: null };
    const mapPoints = { origin: null, uav: null, a: null, b: null };
    const pointRequestIds = { uav: 0, a: 0, b: 0 };
    const cartesianRequestIds = { uav: 0, a: 0, b: 0 };
    let bridge = null;
    let cartesianOrigin = null;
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
        updateControls();
        setStatus('Bản đồ sẵn sàng. Chọn gốc O, UAV/P và hai điểm A, B, hoặc dùng Load Example.');
    });

    map.on('click', event => {
        if (!bridge || !chooseMode) return;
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
        renderBaseGeometry();
        updateLineDescription();
        updateControls();
        setStatus('Đã xóa toàn bộ điểm, gốc tọa độ và kết quả.');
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
                    byId('v-ref').value = response.input.reference_speed_m_s;
                    byId('k-e').value = response.input.cross_track_gain_per_m;
                    chooseMode = null;
                    setActiveButton(null);
                    invalidateResult();
                    renderBaseGeometry();
                    updateLineDescription();
                    Object.keys(points).forEach(updateCartesianPoint);
                    updateControls();
                    fitSelectedPoints();
                    setStatus('Đã nạp ví dụ NED P=(0,0), A=(-2,2), B=(2,4), V_ref=3, k_e=0.3. Tọa độ hiển thị theo gốc O.');
                });
            }
        );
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

    ['v-ref', 'k-e', 'velocity-scale'].forEach(id => {
        byId(id).addEventListener('input', () => {
            invalidateResult();
            updateControls();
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
                    }).bindTooltip('Đường tham chiếu AB (đường thẳng vô hạn)')
                        .addTo(baseLayer);
                    pointMarkers.forEach(marker => marker.bringToFront());
                } else if (previewLine) {
                    baseLayer.removeLayer(previewLine);
                }
            });
        }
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
    }

    function inputsAreValid() {
        if (!cartesianOrigin || !points.uav || !points.a || !points.b
                || !cartesianPoints.uav || !cartesianPoints.a || !cartesianPoints.b) {
            return false;
        }
        const speed = numberValue('v-ref');
        const gain = numberValue('k-e');
        const scale = numberValue('velocity-scale');
        return Number.isFinite(speed) && speed > 0
            && Number.isFinite(gain) && gain >= 0
            && Number.isFinite(scale) && scale > 0;
    }

    function numberValue(id) {
        const raw = byId(id).value.trim();
        if (!raw) return NaN;
        return Number(raw);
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
