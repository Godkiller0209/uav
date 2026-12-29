/* Read-only map markers for the configured UAV fleet. */
(function () {
    'use strict';

    const map = L.map('fleet-map', { zoomControl: true }).setView(
        [21.0285, 105.8542], 17
    );
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 22,
        attribution: '&copy; OpenStreetMap contributors'
    }).addTo(map);

    const markers = new Map();
    let initialFitComplete = false;

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, char => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        })[char]);
    }

    function hasPosition(state) {
        return Number.isFinite(state.lat) && Number.isFinite(state.lon);
    }

    function tooltipFor(state) {
        const altitude = Number.isFinite(state.relative_altitude_m)
            ? state.relative_altitude_m.toFixed(1) + ' m AGL' : '—';
        const systemId = state.system_id == null ? '—' : state.system_id;
        const freshness = state.connected && !state.telemetry_stale
            ? 'Fresh' : 'Stale / Disconnected';
        const identity = state.identity_status === 'MISMATCH'
            ? '<br><strong>System ID không khớp cấu hình</strong>' : '';
        return '<strong>' + escapeHtml(state.label) + '</strong>'
            + '<br>System ID: ' + escapeHtml(systemId)
            + '<br>GPS: ' + state.lat.toFixed(7) + ', ' + state.lon.toFixed(7)
            + '<br>Độ cao tương đối: ' + escapeHtml(altitude)
            + '<br>Telemetry: ' + escapeHtml(freshness) + identity;
    }

    function markerIcon(state, isFresh) {
        const color = isFresh ? state.marker_color : '#64748b';
        const staleClass = isFresh ? '' : ' stale';
        return L.divIcon({
            className: '',
            html: '<span class="fleet-marker' + staleClass
                + '" style="background:' + color + '">'
                + escapeHtml(state.label) + '</span>',
            iconSize: [58, 34],
            iconAnchor: [29, 17]
        });
    }

    function updateFleet(states) {
        if (!Array.isArray(states)) return;
        const positions = [];

        states.forEach(state => {
            if (!state || typeof state.vehicle_id !== 'string' || !hasPosition(state)) {
                return;
            }
            const position = [state.lat, state.lon];
            const isFresh = state.connected === true
                && state.telemetry_stale === false
                && state.identity_status !== 'MISMATCH';
            let marker = markers.get(state.vehicle_id);

            if (!marker) {
                marker = L.marker(position, { icon: markerIcon(state, isFresh) })
                    .addTo(map);
                markers.set(state.vehicle_id, marker);
            } else {
                marker.setLatLng(position);
                marker.setIcon(markerIcon(state, isFresh));
            }

            marker.bindTooltip(tooltipFor(state));
            positions.push(position);
        });

        if (!initialFitComplete && positions.length) {
            initialFitComplete = true;
            if (positions.length === 1) {
                map.setView(positions[0], 18);
            } else {
                map.fitBounds(positions, { padding: [35, 35], maxZoom: 19 });
            }
        }
    }

    window.setFleetStates = updateFleet;
    window.invalidateFleetMapSize = function () {
        map.invalidateSize({ pan: false });
    };
})();
