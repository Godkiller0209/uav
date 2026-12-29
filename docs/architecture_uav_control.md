# Audit kiến trúc điều khiển UAV

**Phạm vi:** Audit PHASE 0 và trạng thái triển khai PHASE 1 của
`Ke_hoach_Codex_Nonlinear_Cross_Track_UAV.txt`.
**Branch audit:** `bam-quy-dao`, commit `5d0e855` (`GUI phien ban quy dao lien tuc 1.0`).
**Kết luận trạng thái:** planner, giao diện bản đồ, lưu trữ, MAVSDK telemetry,
các lệnh cơ bản và Mission waypoint đã có. Phase 1 bổ sung `VehicleState`,
local position/velocity NED, timestamp/freshness và hiển thị stale; người dùng
xác nhận Connect, Disconnect, reconnect và telemetry Fresh trên PX4 SITL.
Người dùng cũng xác nhận Phase 2 action/safety và Phase 3 coordinate/world
validation thành công trên SITL. PX4 từng báo `Yaw estimate error` trong ảnh
trước đó; cần kiểm tra trạng thái preflight thực tế trước mỗi lượt bay. Phase 5
có NCTEF offline cho một đường thẳng và đã được người dùng xác
nhận hoàn thành. Người dùng xác nhận Phase 7 bám một đoạn thẳng và Phase 8 bám
Polygonal Spiral nhiều segment hoàn thành trên PX4 SITL; Phase 6 Offboard được
kiểm tra trong tích hợp Phase 7. Không có log hay số đo từng lượt được lưu trong
repository.

Phase 9 ghi log và phân tích đã được triển khai trong source cho cả Waypoints
Mission và bám quỹ đạo: một file SQLite, ghi mẫu bằng queue, nhãn thuật toán,
metrics dùng chung và điều khiển Pause/Resume/Stop · Hold cho Mission Waypoints.
Người dùng chưa xác nhận qua một phiên SITL tương tác, nên phase chưa được
nghiệm thu.

Phần audit ghi nhận trạng thái nền trước khi sửa. Sơ đồ và bảng trạng thái được
cập nhật theo các phase đã triển khai; Phase 5 được người dùng nghiệm thu.
Phase 6 Offboard được xác nhận trong tích hợp Phase 7; người dùng đã nghiệm thu
Phase 7 và Phase 8 trên PX4 SITL. Không có log chi tiết từng tiêu chí SITL trong
repository.

## Luồng module hiện tại

```mermaid
flowchart LR
    Main[main.py / QApplication] --> Window[GUI.main_window.GPSMap]
    Window --> MapPage[GUI.map_page.MapPage]
    MapPage --> Bridge[GUI.map_bridge.MapBridge]
    MapPage --> MissionBridge[GUI.map_mission_bridge.MapMissionBridge]
    MapPage --> Web[assets/map.html + map.js]
    MissionBridge -->|route tracking commands| Drone
    MissionBridge -->|load by area_id| PolyStore[data/polygonal_spiral_trajectories.json]
    Window --> TrackingPage[GUI.tracking_test_page.TrackingTestPage]
    Window --> PerformancePage[GUI.performance_analysis_page.PerformanceAnalysisPage]
    Window --> FlightLogger[flight_logging.flight_logger.FlightLogger]
    FlightLogger --> FlightDB[(data/flight_logs.db)]
    PerformancePage -->|selected flight queries| FlightDB
    TrackingPage --> TrackingBridge[GUI.tracking_test_bridge.TrackingTestBridge]
    TrackingBridge -->|line tracking commands| Drone
    TrackingPage --> TrackingWeb[assets/tracking_test.html + tracking_test.js]
    TrackingBridge --> TrackingService[trajectory_tracking.TrackingService]
    TrackingService --> NCTEF[NonlinearCrossTrackController]
    TrackingBridge --> Coord[trajectory_planning.coordinate_transform]
    Bridge --> WaypointSampler[coverage_path_planning.polygonal_spiral_waypoints]
    Bridge --> Arch[trajectory_planning.coverage.archimedean_spiral]
    Bridge --> Poly[trajectory_planning.coverage.polygonal_spiral]
    Bridge --> Stores[data JSON stores]
    Window --> UavPage[GUI.uav_page.UavPage]
    Window --> FleetPage[GUI.fleet_page.FleetPage]
    Window --> Fleet[FleetManager: drone.fleet_manager]
    UavPage --> Drone[drone.drone_client.DroneClient]
    FleetPage --> Fleet
    Fleet -->|independent vehicle states| Drone
    Fleet -->|fleet snapshots| Bridge
    Bridge --> Partitioner[swarm.route_partition]
    Partitioner -->|per-UAV preview fragments| Web
    Drone --> TrackingService
    Drone -->|queued samples and lifecycle events| FlightLogger
    Drone --> OffboardService[drone.offboard_service.OffboardService]
    Window -->|shared DroneClient and telemetry| TrackingPage
    Drone --> Mavsdk[mavsdk.asyncio 4.0.6]
    Mavsdk --> PX4[PX4/SITL hoặc autopilot qua URI]
    Drone -->|telemetry_updated| UavPage
    UavPage -->|telemetry_updated| Window
    Window -->|cùng DroneClient và telemetry| TrackingPage
    Window -->|set_live_uav_telemetry| Bridge
    Bridge -->|QWebChannel signals| Web
    UavPage --> Mission[mission.mission_service]
    Mission --> Waypoints[data/waypoints.json]
    Mission --> Plan[MAVSDK MissionPlan]
    Plan --> Drone
```

### Entry point và điều hướng

- `main.py` tạo `QApplication`, tạo `GUI.main_window.GPSMap`, rồi chạy Qt
  event loop.
- `GPSMap` tạo `MapPage`, `UavPage`, `TrackingTestPage`,
  `PerformanceAnalysisPage`, `FleetPage` và `FleetManager`, giữ chúng trong
  `QStackedWidget`, và chuyển trang bằng thanh điều hướng. Một `FlightLogger`
  dùng chung được gắn vào cùng `DroneClient` đang dùng cho map/UAV.
- `MapPage` nạp `assets/map.html` vào `QWebEngineView`; `QWebChannel` đăng
  ký `MapBridge` thành object `mapBridge` cho JavaScript.
- `MapMissionBridge` là object `missionBridge` của cùng QWebChannel; nó đọc
  tuyến theo area ID, xác thực bằng adapter và chuyển lệnh tới `DroneClient` do
  `UavPage` sở hữu. Nó không tạo MAVSDK client/event loop mới.
- `TrackingTestPage` nạp bản đồ kiểm thử riêng và đăng ký
  `TrackingTestBridge` thành object `trackingTestBridge`. NCTEF dùng phép đổi
  GPS↔Local NED hiện có và package Python thuần. Panel Offboard chỉ chuyển yêu
  cầu tới `DroneClient` do `UavPage` sở hữu; trang không tạo kết nối MAVSDK mới.
- `UavPage` khởi tạo và start `DroneClient` ngay khi cửa sổ tạo trang UAV;
  chưa kết nối autopilot cho tới khi người dùng bấm Connect.

### Bản đồ và planner

- `GUI.map_bridge.MapBridge` nhận polygon JSON và tham số qua các Qt slots,
  kiểm tra dữ liệu, gọi planner/store rồi phát các signal như
  `coverage_path_ready` và `trajectory_ready`. M3 còn nhận snapshot của
  `FleetManager`, chọn tâm GPS của UAV Fresh có System ID hợp lệ, gọi
  `swarm.route_partition` và phát route partitions riêng cho map preview. Mỗi
  Generate gắn `route_id`/`route_version`, area ID, frame và khoảng chiều dài
  tích lũy vào metadata; preview chưa phải task điều khiển.
- Waypoints gọi cùng `create_inward_polygonal_spiral()` như continuous mode,
  xác thực tuyến, rồi `coverage_path_planning.polygonal_spiral_waypoints`
  lấy mẫu line/cung vào `coverage_path_planning.waypoint_store`.
- Archimedean đi qua `trajectory_planning.coverage.archimedean_spiral` và
  `archimedean_spiral_store`.
- Polygonal đi qua `trajectory_planning.coverage.polygonal_spiral` và
  `polygonal_spiral_store`.
- `assets/map.js` vẽ các segment analytic cùng các điểm waypoint đã lấy mẫu.
  Mission và continuous tracking là hai cách thực thi riêng trên cùng hình học:
  MissionPlan nhận danh sách GPS waypoint; NCTEF nhận line/cung analytic qua
  `MapMissionBridge`.

### UAV, telemetry và Mission

- `DroneClient` kế thừa `QThread`; `run()` tạo một asyncio event loop riêng
  và chạy `run_forever()`. Các public methods chuyển coroutine sang loop
  bằng `asyncio.run_coroutine_threadsafe()`.
- MAVSDK được nạp từ API native `mavsdk.asyncio`; phiên bản được kiểm tra ở
  runtime và ghim là `4.0.6` trong `requirements.txt`.
- `DroneClient` sở hữu connection, telemetry, action và mission plugins.
  `UavPage` nhận Qt signals rồi cập nhật nhãn, trạng thái nút và log.
- `mission.mission_service` đọc tuyến waypoint cuối cùng trong
  `data/waypoints.json`, xác thực rồi tạo `MissionPlan`. `DroneClient` xử
  lý create/upload/start/pause/resume trong asyncio loop.
- Mission Mode đọc waypoint GPS trong `data/waypoints.json`; với tuyến mới,
  các điểm được lấy mẫu từ line/cung trong
  `polygonal_spiral_trajectories.json`. `DroneClient` upload MissionPlan và
  PX4 tự theo thứ tự Mission. Continuous mode đọc analytic segments và gửi
  vận tốc Offboard do NCTEF tính; nó không tạo MissionPlan.

## Dữ liệu quỹ đạo và frame tọa độ

Các file dữ liệu hiện có được đọc ở chế độ chỉ lấy schema/số lượng để tránh
đưa tọa độ khu vực riêng vào tài liệu. Lúc audit, `search_areas.json`,
`waypoints.json` và `polygonal_spiral_trajectories.json` đều có collection
rỗng; `data/trajectories.json` chưa tồn tại. Vì vậy schema dưới đây được xác
định từ serializer, validator và tests.

### Polygonal Spiral

File: `data/polygonal_spiral_trajectories.json`.

```json
{
  "schema_version": 1,
  "algorithm": "inward_polygonal_spiral",
  "areas": [
    {
      "area_id": "...",
      "area_name": "...",
      "coordinates": [{"lat": 0.0, "lon": 0.0}],
      "trajectory": null
    }
  ]
}
```

Mỗi area có tối đa một trajectory hiện hành. `sync_areas()` trong store thêm
area mới, loại area đã xóa, cập nhật tên; nếu hình học polygon đổi thì đặt
trajectory về `null`. `save_area_trajectory()` thay tuyến cho đúng area và
giữ các area khác. `clear_trajectories()` xóa trajectory của mọi area nhưng
giữ polygon records.

Object `trajectory` do `create_inward_polygonal_spiral()` sinh có các trường
chính:

- `algorithm="inward_polygonal_spiral"`, `area_type="convex_polygon"`,
  `projection="local_equirectangular"`.
- `local_frame_origin`: mean latitude/longitude của polygon đầu vào.
- `spacing_m`, `orientation`, `start_layer_index`, `start_vertex_index`,
  `start_point`.
- `layers`: mỗi lớp có index, vertices `{x_m, y_m, lat, lon}` và diện tích.
- `segments`: danh sách có thứ tự. Segment đường thẳng có index, `type` là
  `boundary_scan`, `transition` hoặc `terminal_transition`, layer index,
  start/end GPS và XY, line parameterization, `uav_relative_geometry`, tangent
  và `length_m`. Cung bo góc dùng `type="circular_arc"`, tâm, bán kính, góc đầu
  và góc quét trong `geometry`; `uav_relative_geometry.equation` giữ cùng các
  tham số theo gốc UAV. Phương trình là
  `x(t)=cx+R cos(θ0+Δθt)`, `y(t)=cy+R sin(θ0+Δθt)`, `0≤t≤1`; chiều dài chính
  xác là `R·|Δθ|`. JSON không lưu điểm lấy mẫu của cung.
- `smoothing_radius_m` là bán kính yêu cầu tối đa. Mỗi góc dùng
  `d=R·tan(|φ|/2)` để tìm tiếp điểm. Nếu d vượt 25% đoạn ngắn hơn, planner giảm
  d và bán kính thực để phần đường thẳng còn lại giữ ít nhất một nửa chiều dài
  ban đầu. Góc dưới 3° không cần bo; góc từ 170° bị bỏ qua và tính trong
  `smoothing_skipped_count`. `smoothing_curve_count` bằng số cung được tạo.
- Lớp offset cuối được quét theo đường bao mở từ điểm bắt đầu tới điểm `N_center`.
  Segment cuối `terminal_transition` đi từ N trên biên lớp cuối tới
  `terminal_center`, là trọng tâm diện tích tính bằng công thức shoelace trên
  các đỉnh của lớp offset cuối. `terminal_transition_details` lưu cạnh tia
  tham chiếu, giao điểm biên và góc đổi hướng. Các trường này không làm đổi
  schema collection bên ngoài; route cũ không có chúng vẫn đọc/xem trước được,
  nhưng Mission bridge yêu cầu tạo lại route trước khi Start.
- `uav_relative_geometry.equation` giữ phương trình từng đoạn trong frame
  UAV-relative: đường thẳng dùng `y = m*x + b` với X=East/Y=North hoặc `x = c`
  cho đoạn đứng; cung tròn dùng phương trình tham số analytic. Dữ liệu này
  được giữ nguyên khi load.
- `key_points`, `layer_start_points`, `transition_details`, `path_points`,
  `path_length_m`, `discontinuity_count`, `geometry_order`, `smoothed`,
  `smoothing_details` và `traversal_model`.

Phase 4 thêm `trajectory_planning.trajectory_adapter`: nó đọc record theo area
ID từ store hiện tại, kiểm tra các biểu diễn GPS/local XY/UAV-relative và
phương trình, trọng tâm cuối, biên bắt đầu của đoạn vào tâm, rồi tạo
`PathSegment` chỉ trong bộ nhớ. Đổi planner XY sang NED ngang theo
`North=y`, `East=x`; `Down=0` biểu thị offset ngang, không phải
cao độ tuyệt đối. Target altitude được chọn riêng trong Mission theo chế độ
Waypoint hoặc continuous. Store vẫn là
`data/polygonal_spiral_trajectories.json`; M3 chỉ bổ sung metadata route/origin,
không đổi phương trình line/arc.

Trong local frame của polygon, công thức là phép chiếu equirectangular nhỏ:

```text
x_m = R * cos(lat0) * radians(lon - lon0)   # East
y_m = R * radians(lat - lat0)               # North
R = 6,371,000 m
```

`_project_polygon()` dùng mean lat/lon làm `(lat0, lon0)`; `_unproject_point()`
làm phép ngược. `uav_relative_frame` có origin GPS bằng vị trí được chọn khi
tạo tuyến (M3 dùng tâm metric của các UAV Fresh/System ID đúng hoặc điểm
offline), `x_axis="east"`, `y_axis="north"`, `units="m"`. Vì vậy
`uav_relative_geometry` lưu `x=East`, `y=North`; đường đứng lưu `x=c`, đường
khác lưu `y=m*x+b`, còn cung tròn dùng phương trình tham số analytic. Đây vẫn
là EN/local XY, chưa phải NED.

Để đưa một điểm ngang sang vector NED, thành phần North/East phải đổi thứ tự:
`N=y_m`, `E=x_m`. JSON không có altitude origin, altitude datum, `z/down`,
target altitude, thời gian, vận tốc hoặc gia tốc. Độ cao thực hiện nhiệm vụ
được chọn riêng ở tab Mission; không thể suy ra Down chỉ từ trajectory JSON và
cần đổi theo vertical origin đang dùng.

Trajectory ghi segments liên tiếp theo endpoints; tùy bán kính R, tuyến có
line và circular arc analytic. Lớp offset cuối có terminal transition vào
trọng tâm lớp đó. Vị trí được chọn làm origin để chọn đỉnh gần nhất ở layer
offset đầu tiên và ghi phương trình tương đối; chặng Entry từ vị trí UAV tới
`start_point` được tạo trong runtime, không nằm trong tuyến tìm kiếm gốc.

### Archimedean Spiral

File: `data/trajectories.json`; store ghi kết quả Archimedean mới nhất dưới
dạng một JSON object và gắn `area_id`/`area_name` tại bridge. Schema kết quả
gồm algorithm, `local_frame_origin`, center, spacing, initial radius,
radial growth, coverage metrics, path length, discontinuity count, projection
và `segments`. Mỗi segment là một danh sách điểm lấy mẫu `{x_m, y_m, lat,
lon}`; segment rời nhau được giữ tách biệt, không tự nối. Nó cũng dùng
local equirectangular với X East, Y North và không có altitude/time/velocity.

### Waypoint/Mission

File: `data/waypoints.json`, schema version 2:

- Root có `schema_version` và `routes`.
- Mỗi route lưu `area_ids`, metadata/ranges của từng area, algorithm,
  `spacing_m`, GPS `start_position` và danh sách `waypoints` GPS.
- Tuyến mới có `algorithm = polygonal_spiral_waypoints`; `spacing_m` là khoảng
  cách lấy mẫu waypoint. `camera_footprint_side_m` là cạnh vùng phủ hình vuông
  và đồng thời là `coverage_spacing_m` cùng khoảng waypoint; bo góc bằng 0.
  Metadata cũng ghi `camera_footprint_shape = square`, `path_length_m`,
  `start_source`, `origin_vehicle_ids`, `route_id`, `route_version` và frame.
  Với Waypoints, `path_length_m` là tổng polyline giữa các waypoint. Metadata
  khu vực giữ số lớp offset và khoảng waypoint tương ứng.
- Mission load lấy `routes[-1]`; settings làm việc thêm `relative_altitude_m`
  và `speed_m_s` (mặc định 20 m và 5 m/s), fly-through và yaw. Các thiết lập
  này không ghi ngược vào waypoint JSON nguồn.
- `MissionService` kiểm tra từng waypoint và tạo `MissionItem`/`MissionPlan`
  của MAVSDK 4.0.6. MissionPlan dùng lat/lon GPS cùng relative altitude,
  speed, yaw và acceptance radius; không có local-frame adapter.

### Search areas

`data/search_areas.json` dùng schema version 1 với `areas[]`; mỗi area có
`id`, `name`, `coordinates[]` với `lat/lon`. Polygon là nguồn hình học cho
Waypoints, Archimedean và Polygonal planner.

## MAVSDK/runtime hiện có

- URI mặc định: `udpin://0.0.0.0:14540`; discovery timeout 15 giây.
- Telemetry stale timeout 5 giây. Khi heartbeat mất hoặc không có telemetry
  mới, client đánh dấu disconnected và phát trạng thái chưa rõ.
- Subscriptions hiện có: position, velocity NED, battery, armed, in-air,
  flight mode, GPS info, health, heading, home và PX4 status text.
- `drone.vehicle_state.VehicleState` chuẩn hóa dictionary signal hiện có; có
  timestamp UTC của mẫu điều hướng gần nhất, `telemetry_age_s` theo monotonic
  clock và cờ `telemetry_stale`.
- Worker event loop kiểm tra yêu cầu dừng mỗi 50 ms. Điều này cũng đảm bảo
  callback được gửi từ GUI qua `run_coroutine_threadsafe()` được xử lý khi
  selector đang chờ; không tạo asyncio loop thứ hai.
- MAVSDK `subscribe_position_velocity_ned()` cung cấp local position/velocity
  NED. Worker phát riêng N/E/D và vẫn tính `ground_speed_m_s` để tương thích.
  Nếu API combined không có, worker fallback sang `subscribe_velocity_ned()`.
- Freshness dựa trên mẫu position/velocity NED (hoặc velocity ở fallback),
  không dựa vào stream pin/status có thể tiếp tục cập nhật khi navigation đã
  mất. Telemetry stale quá 5 giây sẽ làm worker báo disconnected.
- Phase 6/7 dùng `OffboardAsync` trong `drone/offboard_service.py`, được tạo và
  gọi từ cùng worker/event loop `DroneClient`; không mở MAVSDK connection hay
  asyncio loop thứ hai. Runtime MAVSDK 4.0.6 dùng
  `TelemetryAsync.subscribe_position_velocity_ned()` và setpoint kết hợp
  `Offboard.set_position_velocity_ned(PositionNedYaw, VelocityNedYaw)`: N/E
  position để NaN, Down position giữ ở mục tiêu local NED, N/E velocity theo
  lệnh và Down velocity bằng 0. Lệnh Offboard trực tiếp Phase 6 chốt độ cao
  hiện tại; Phase 7 đổi độ cao AGL trong ô Takeoff sang Down theo local frame.
- `UavPage` có URI chỉnh sửa, telemetry, action buttons và Mission workflow.
  SITL confirmation của người vận hành bật action interlock và gắn nhãn nguồn
  `PX4_SITL`; ứng dụng không tự nhận dạng được SITL hay UAV thật. REAL mode chưa
  được hỗ trợ.
- Arm/Disarm/Takeoff/Hold/RTL/Land có kiểm tra trạng thái/health ở
  `DroneClient`; `UavPage` xác nhận một số hành động. Đây là logic điều khiển
  cơ bản, tách biệt với line tracking.

Dependency đang ghim trong `requirements.txt`: `mavsdk==4.0.6`, `PyQt5`,
`PyQtWebEngine`. Runtime audit thấy MAVSDK 4.0.6 và PyQt5 5.15.11. Chưa có
NumPy, PyYAML, pytest, pyproj, qasync hay SciPy. Thuật toán hình học hiện
dùng Python standard library; không có lý do audit để thêm dependency.

## Đối chiếu với kiến trúc trong kế hoạch

| Năng lực | Trạng thái code hiện tại | Việc còn thiếu cho kế hoạch |
|---|---|---|
| GUI và điều hướng | `GPSMap`, `MapPage`, `UavPage`, Test NCTEF Setup/UAV và Performance Analysis; trang bản đồ có Khu vực/Mission với `MapMissionBridge` | Kiểm thử workflow Phase 9 trên PX4 SITL; không tạo một DroneClient thứ hai |
| Polygonal route | Planner, store theo area, map preview, adapter/validator hỗ trợ line và circular arc; Mission panel nạp tuyến đã lưu; người dùng xác nhận bám nhiều segment gốc trên SITL | Cung bo và terminal line đã triển khai, chờ kiểm thử SITL; Phase 9 SQLite/metrics chờ kiểm thử SITL; CSV export chưa thuộc scope hiện tại |
| Connection/telemetry | QThread + asyncio loop, MAVSDK 4.0.6, N/E/D, `VehicleState`, System ID, timestamp/stale, source label; người dùng xác nhận SITL lifecycle | Line tracking đã nối GPS A/B vào local NED và được nghiệm thu cùng Phase 7 trên SITL |
| Basic actions | Arm/disarm/takeoff/hold/RTL/land và mission actions; Phase 2 SITL được người dùng xác nhận | REAL mode chưa được hỗ trợ; interlock SITL là xác nhận của operator |
| Coordinate frame | `trajectory_planning.coordinate_transform`: WGS84↔local NED, ENU↔NED, planner XY↔NED và explicit origin modes; Phase 7/8 đổi GPS endpoint sang local NED từ GPS/NED telemetry hiện tại; target AGL được chốt lúc Start rồi quy đổi sang local Down; Mission map có độ cao bám Polygonal Spiral riêng, không dùng target Takeoff thủ công | Log N/E/D và vận tốc N/E/D cùng đơn vị NED; đối chiếu actual/desired trong workflow SITL Phase 9 |
| Mission waypoint | `data/waypoints.json` chứa điểm lấy mẫu từ cùng Polygonal Spiral; Load/validate/build/upload/start qua Mission API; độ cao waypoint AGL được cấu hình riêng; tốc độ Mission mặc định 2.5 m/s | PX4 Mission và NCTEF/Offboard giữ hai cơ chế điều khiển riêng để so sánh trên cùng hình học |
| Path following | Phase 5 NCTEF offline, Phase 7 bám AB và Phase 8 bám nhiều line segment được người dùng xác nhận; code hiện thêm NCTEF trên tangent cung, cùng độ lớn V_ref trên line/cung, chặng tiếp cận, NCTEF 10 Hz, endpoint debounce 2 mẫu, turn limit 150°, progress map, Pause/Resume/Stop | Cung bo/terminal line và Phase 9 logging chờ kiểm thử SITL; không thay luật NCTEF đã nghiệm thu trên line |
| Offboard | `drone/offboard_service.py`: prestream, setpoint kết hợp, MAVSDK output 20 Hz, watchdog, cap 5.0 m/s cho tracker, safety gates và Stop/Hold; Offboard thủ công trong `DroneClient` giữ cap 1.0 m/s | PX4 có thể áp thêm giới hạn cấu hình riêng; kiểm thử Offboard độc lập/từng hướng không được ghi nhận riêng |
| Tracking display/log | Phase 7/8 hiển thị tracking state; Phase 9 thêm `flight_logging/flight_database.py`, `flight_logger.py`, `performance_metrics.py`, `GUI/performance_analysis_page.py` và một SQLite store | SITL cần xác nhận RUNNING update, RTH-to-land lifecycle, metrics/charts, delete riêng và history recovery; Phase 9 chưa nghiệm thu |
| Multi-UAV | M0–M2 đã hoàn thành theo xác nhận người dùng; M3 có FleetManager snapshot bridge, tâm GPS đội và route preview chia theo chiều dài | Chờ người dùng kiểm tra M3 trên GUI; Task Ledger, upload nhiệm vụ và điều khiển nhiều UAV thuộc M4–M6. Roadmap và checklist ở [`docs/swarm/multi_uav_roadmap.md`](swarm/multi_uav_roadmap.md), [`docs/swarm/PHASE_03_REPORT.md`](swarm/PHASE_03_REPORT.md) |

Mô hình hiện tại dùng một `DroneClient` và một UAV; không có
`PositionProvider`, application coordinator hay flight safety manager độc lập.
`mission_service.py` là hàm đọc/validate/build MissionPlan, không điều phối
continuous tracking. Tài liệu `docs/trajectory_tracking_interface.md` mô tả
NCTEF hình học trên một line; Phase 8 tái sử dụng controller đó theo từng
segment. Reference theo thời gian (position/velocity/acceleration), smoothing
qua góc và CSV export chưa được triển khai.

## Roadmap đa UAV và hiện trạng M0–M3

Thiết kế đa UAV được ghi riêng trong [`docs/swarm/multi_uav_roadmap.md`](swarm/multi_uav_roadmap.md), theo các mốc M0–M9. M0–M2 đã được người dùng xác nhận hoàn thành. M3 đã có FleetManager snapshot bridge, route partitioner và preview trên map chính; chờ người dùng kiểm tra GUI. Chưa có Task Ledger/Coordinator, chưa upload nhiệm vụ cho nhiều UAV và chưa điều khiển bầy đàn. `DroneClient`, Mission và Offboard vẫn là các luồng độc lập theo client hiện tại.

M1 đã thêm `scripts/start_sitl_swarm_ho_guom.sh` và `simulation/configs/sitl_swarm_ho_guom.env`; người dùng đã nghiệm thu launcher và ba telemetry endpoints. M2 thêm `drone/fleet_manager.py` cùng trang Đội UAV; M3 thêm `swarm/route_partition.py`, tâm đội và chia preview theo chiều dài. Waypoint Mission và NCTEF/Offboard vẫn là hai executor riêng; các mốc sau mới làm coordinator/execution. M3 chưa được kiểm tra thủ công trên GUI. Phase 9 đơn UAV vẫn chờ SITL.

## Danh sách file dự kiến theo phase

Các hàng Phase 1–3 ghi lại code đã triển khai. Các phase sau là dự kiến; ưu tiên
mở rộng module hiện tại và chỉ tạo service/data model khi có ranh giới trách
nhiệm rõ.

| Phase | Thành phần đã có | File dự kiến sửa/tạo và chức năng |
|---|---|---|
| 0 · Audit | README, AGENTS, main, GUI, planners, stores, mission, drone | **Tạo** `docs/architecture_uav_control.md` (file này): dependency graph, schema/frame, trạng thái và kế hoạch file. Không đổi code planner/control. |
| 1 · Connection/telemetry | QThread/event loop và MAVSDK 4.0.6 đã có | **Đã sửa** `drone/drone_client.py` để đọc System ID, phát local position/velocity NED, timestamp UTC, freshness và cleanup sau disconnect/stale. **Đã tạo** `drone/vehicle_state.py`. **Đã sửa** `GUI/uav_page.py` để hiện System ID/NED/freshness và khóa nút khi stale. Mock tests đạt; người dùng xác nhận Connect, Fresh, Disconnect/stale và reconnect trên SITL. Không thêm dependency. |
| 2 · Action/safety | Action handlers và một số health/in-air checks có trong `DroneClient` | **Đã sửa** `drone/drone_client.py`/`GUI/uav_page.py`: explicit SITL confirmation mặc định khóa, backend gate, block stale telemetry, disarm-in-air guard, preconditions cho Hold/Land/RTL/Takeoff, Takeoff dùng đúng native API và giới hạn 1–100 m. **Đã thêm** `tests/test_drone_actions.py`. Mock tests đạt; người dùng xác nhận Phase 2 thành công trên SITL. |
| 3 · Frame | Equirectangular EN helpers riêng của planner Archimedean | **Đã tạo** `trajectory_planning/coordinate_transform.py` với origin `SIM_HOME`/`VEHICLE_START`/`FIXED_MAP_ORIGIN`, WGS84↔local NED (altitude AMSL), ENU↔NED và planner XY↔NED; **đã thêm** `PositionSource` label và UI field; **đã tạo** `simulation/worlds/uav_sar_ho_guom.sdf` với Gazebo systems Physics/UserCommands/SceneBroadcaster/IMU/AirPressure/NavSat/Sensors, launcher `scripts/start_sitl_ho_guom.sh` (Gazebo standalone để tránh PX4 ghi đè đường dẫn world), và `tests/test_coordinate_transform.py`. Launcher kiểm tra world clock và service tạo entity. 53 unit tests và SITL world/GPS/NED/Fresh/source/disconnect/reconnect đã được người dùng xác nhận. |
| 4 · Trajectory adapter/validator | Polygonal store, ordered line segments và equation bậc nhất hiện có | **Hoàn thành theo xác nhận người dùng:** `trajectory_planning/trajectory_adapter.py` nạp theo area ID, kiểm tra schema/frame/độ dài/thứ tự/continuity/equation, tạo PathSegment NED ngang mà không sửa JSON gốc. `GUI/map_bridge.py`/`assets/map.js` load và preview record theo area. 62 unit tests đạt; người dùng xác nhận GUI Phase 4 ổn. Không route qua `MissionPlan`. |
| 5 · NCTEF offline | PathSegment Phase 4; input controller độc lập là điểm NED P/A/B | **Hoàn thành theo xác nhận người dùng:** `trajectory_tracking/{models,geometry,controllers,services}` cho hình học/NCTEF/service; `GUI/tracking_test_page.py`, `GUI/tracking_test_bridge.py`, `assets/tracking_test.html`/`tracking_test.js`; bảng hiển thị Q, t/n và vận tốc theo Cartesian; bản đồ hiển thị AB nét đứt, tangent/normal và V_d. Người dùng xác nhận tiêu chí GUI và tự động đều đạt. Chưa dùng PathSegment hay MAVSDK/Offboard. |
| 6 · Offboard | MAVSDK connection/async loop có; Offboard service đã triển khai | **Tích hợp được người dùng xác nhận trong nghiệm thu Phase 7 trên SITL:** `drone/offboard_service.py`; `DroneClient` prestream/start/stop/watchdog trong loop hiện có. Setpoint kết hợp giữ Local NED Down và điều khiển N/E; giới hạn service hiện là 5.0 m/s để hỗ trợ `V_ref`, còn lệnh Offboard thủ công giới hạn 1.0 m/s; SITL/Fresh/local health/Armed/In-air gates. Không có kết quả kiểm tra standalone riêng. |
| 7 · Một đoạn thẳng | Phase 5 NCTEF, Phase 6 Offboard, Phase 4 coordinate conversion | **Hoàn thành theo xác nhận người dùng trên PX4 SITL:** `DroneClient` chuyển A/B GPS sang local NED, chạy NCTEF feedback 10 Hz, endpoint capture/Stop và kiểm tra hướng A→B; `TrackingTestBridge` dùng chung DroneClient; `TrackingTestPage`, `UavPage`, `main_window.py` nối giao diện/setup/telemetry; `tracking_test.html`/`.js` có tab Setup/UAV, trạng thái, controls, Q/P–Q/vệt bay. Unit/mock tests không được chạy lại trong lượt triển khai; người dùng xác nhận nghiệm thu SITL, nhưng log chi tiết không được lưu. |
| 8 · Multi-segment | Phase 7 bám một line; route Polygonal Spiral có ordered segments trong JSON và adapter Phase 4 | **Luồng gốc hoàn thành theo xác nhận người dùng trên SITL.** Code hiện có cung analytic, `terminal_transition` và tự RTL sau endpoint cuối; ghi Flight `RETURNING` đến khi landing rồi `RTH_COMPLETED`. Các thay đổi bổ sung này chờ SITL. NCTEF 10 Hz, endpoint 1.5 m trong hai mẫu, turn limit 150°. MissionPlan vẫn riêng. |
| 9 · Flight log/metrics | Route tracking NCTEF, Waypoints Mission, MAVSDK telemetry, `GPSMap` navigation và SQLite-capable Python standard library | **Đã triển khai, chờ SITL:** `flight_logging/flight_database.py` sở hữu một DB `data/flight_logs.db` có `algorithm` và migrate DB cũ; `flight_logger.py` ghi queue/batch trên thread riêng; `performance_metrics.py` tính stats tăng dần. `drone/drone_client.py` ghi mẫu NED, speed, CTE, segment/progress/state cho NCTEF và Waypoints, ghi RTL/landing và Pause/Resume/Stop. `GUI/performance_analysis_page.py` hiển thị nhãn `Flight N (Waypoints)`/`Flight N (Bám quỹ đạo)`, metrics/charts/delete; map Mission có điều khiển Waypoints. README và interface doc ghi workflow. Chờ người dùng kiểm thử SITL; không tạo CSV per flight hoặc thay NCTEF. |
| 10 · REAL readiness | Chưa có REAL-mode interlock/checklist | **Tạo/cập nhật** checklist trong `docs/` và README; chỉ làm sau khi SITL phases đạt acceptance. Không bật REAL mặc định và không tự takeoff. |

## Xác minh Phase 0 và giới hạn

- Branch/commit được xác nhận ở đầu tài liệu; working tree sạch trước audit.
- Runtime versions được đọc từ `.venv`: MAVSDK 4.0.6, PyQt5 5.15.11.
- Đã thử khởi động `main.py` trong Qt offscreen để không phát lệnh bay. QtWebEngine
  dừng trước khi GUI vào event loop do sandbox/OpenGL context của môi trường
  chạy (`Operation not permitted`); do đó chưa thể xác nhận ứng dụng đầy đủ
  chạy tương tác. Một smoke test riêng của `UavPage` offscreen đã đạt.
- Phase 1: mock telemetry/lifecycle tests đạt; người dùng xác nhận Connect,
  telemetry Fresh, Disconnect/stale và reconnect trên SITL.
- Phase 2: mock action/safety tests và kiểm tra offline đạt; người dùng xác nhận
  action Phase 2 thành công trên PX4 SITL.
- Phase 3: 11 coordinate tests cùng full suite 53 tests đạt; script shell,
  SDF XML và mock launcher đạt. Người dùng xác nhận GPS gần gốc Hồ Gươm,
  NED/GPS 3D/health/Fresh, source confirmation, Disconnect/stale/source reset
  và reconnect trên SITL. PX4 có `Preflight Fail: Yaw estimate error`; không
  thử bay và cần xử lý riêng trước kiểm tra điều khiển bay.
- Phase 0 không sửa planner/store/GUI/drone. Phase 1 chỉ sửa worker và trang
  UAV; không sửa planner, trajectory JSON/store, coordinate frame hay
  MissionPlan. GUI offscreen vẫn bị giới hạn QtWebEngine/OpenGL như đã ghi ở
  trên.
