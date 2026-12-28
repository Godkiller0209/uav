# UAV SAR — hướng dẫn làm việc

## Mục tiêu và trạng thái

Phát triển theo từng bước từ hệ thống hiện có đến **Nonlinear Cross-Track Path Following**, MAVSDK Offboard và giao diện giám sát. Giữ GUI, planner và Mission đang dùng được; không viết lại phần đã hoàn thành.

- Branch mục tiêu: bam-quy-dao.
- Phase 0: audit đã xong. Sơ đồ, schema và giới hạn nằm trong docs/architecture_uav_control.md. App đầy đủ chưa được xác minh trong sandbox do QtWebEngine/OpenGL; Phase 4 GUI đã được người dùng kiểm tra và xác nhận riêng.
- Phase 1: hoàn thành theo xác nhận của người dùng trên SITL: Connect, telemetry Fresh, Disconnect → stale/source `UNKNOWN`, reconnect và Fresh trở lại.
- Phase 2: hoàn thành theo xác nhận của người dùng sau khi kiểm thử action trên PX4 SITL. Mock tests cũng đạt; không suy rộng thành xác nhận các chức năng ngoài phạm vi phase.
- Phase 3: hoàn thành theo xác nhận của người dùng: SITL GPS/NED/Fresh/source, Disconnect/source reset, reconnect và 11 coordinate tests đều đạt. PX4 vẫn báo `Yaw estimate error`; chưa kiểm thử bay và không Arm/Takeoff khi cảnh báo còn.
- Phase 4: hoàn thành theo xác nhận của người dùng sau khi kiểm tra GUI; adapter/validator nạp tuyến Polygonal Spiral theo area và giữ nguyên phương trình bậc nhất trong JSON hiện tại.
- Phase 5: HOÀN THÀNH theo xác nhận người dùng. NCTEF 2D offline cho một đường thẳng; Q/P/A/B hiển thị theo Descartes gốc O, t/n và vận tốc hiển thị `(x,y)=(East,North)`. Bản đồ vẽ AB đỏ nét đứt, t xanh dương, n xanh lá và V_d tím; luật NCTEF giữ nguyên. Người dùng xác nhận toàn bộ tiêu chí kiểm thử GUI và tự động đạt. Bộ 80 tests đã đạt trước cập nhật giao diện gần nhất; phiên này không chạy lại tests.
- Phase 6: Offboard đã được nghiệm thu trong luồng bám Phase 7 theo xác nhận SITL của người dùng; chưa có kiểm tra standalone riêng.
- Phase 7: hoàn thành theo xác nhận của người dùng trên PX4 SITL; NCTEF bám một đoạn bằng telemetry và Offboard.
- Phase 8: luồng bám nhiều line segment hoàn thành theo xác nhận SITL. Bổ sung `terminal_transition`, bo góc analytic và RTL tự động sau khi hoàn thành tuyến đã triển khai nhưng chưa nghiệm thu SITL.
- Phase 9: flight logging SQLite, metrics và trang Performance cho cả Waypoints Mission lẫn bám quỹ đạo đã triển khai; Waypoints có Pause/Resume/Stop · Hold. Đang chờ người dùng kiểm thử SITL.
- Phase 10: chưa bắt đầu. PX4 từng báo `Yaw estimate error`; luôn xem trạng thái preflight/failsafe trước mỗi lượt và không Arm/Takeoff nếu cảnh báo còn. Không thử UAV thật.

## Kiến trúc đang có

- main.py mở GUI.main_window.GPSMap; GUI có trang bản đồ và trang UAV.
- GUI.map_bridge.MapBridge nối bản đồ/QWebChannel với planner và JSON stores.
- Waypoints planner lấy mẫu line/cung từ Polygonal Spiral dùng chung; mission/mission_service.py đọc data/waypoints.json và tạo MAVSDK MissionPlan.
- trajectory_planning giữ Archimedean Spiral và Polygonal Inward Spiral. Giữ hai planner tách biệt.
- drone/drone_client.py quản lý MAVSDK trong QThread và asyncio loop riêng. drone/vehicle_state.py chuẩn hóa telemetry cho GUI.
- Planner Spiral dùng local XY: X=East, Y=North. Telemetry MAVSDK local position dùng NED: North, East, Down. `trajectory_planning/coordinate_transform.py` đổi các hệ này; adapter Phase 4 đổi XY sang N/E ngang và xác thực line/circular arc; NCTEF offline Phase 5 được dùng lại để bám tuyến qua Offboard ở Phase 7/8.
- `GUI.map_mission_bridge.MapMissionBridge` nạp và kiểm tra Polygonal Spiral theo area rồi dùng lại `UavPage`/`DroneClient` hiện có. Mission Waypoints và NCTEF/Offboard dùng chung hình học nhưng giữ hai luồng điều khiển riêng.

## Cách làm

1. Trước khi sửa, xem git status, đọc source và import/call sites liên quan. Xác nhận API/schema từ code thật.
2. Chỉ làm phase đang được yêu cầu. Trước khi sửa, báo ngắn phần hiện có, file dự kiến sửa/tạo và lý do.
3. Giữ GUI mỏng. MAVSDK coroutine, coordinate transform và thuật toán điều khiển không đặt trong widget.
4. Mở rộng module hiện có; không tạo package rỗng hoặc chức năng trùng. Kiểm tra requirements.txt trước khi thêm dependency.
5. Dùng đường dẫn dựa trên __file__. Không ghi credential hay tọa độ riêng lấy từ JSON runtime vào tài liệu/log/test cố định.
6. MAVSDK chạy trong worker loop hiện có; không block GUI và không tạo event loop thứ hai.
7. Mặc định chỉ offline hoặc SITL. Không kết nối hay gửi lệnh UAV thật. Arm/Takeoff chỉ xảy ra sau thao tác Start Mission tường minh và hộp thoại xác nhận; không tự bay khi mở ứng dụng. Chỉ làm Offboard từ Phase 6.
8. Sau phase, cập nhật trạng thái và báo cáo theo mục “Báo cáo sau mỗi phase”. Không tự bắt đầu phase kế tiếp nếu chưa được yêu cầu.

## Kế hoạch theo phase

### Phase 0 — Audit repository · ĐÃ XONG, có giới hạn runtime

**Đã làm:** đọc entry point, GUI bridge, planner, data stores, Mission, MAVSDK, schema và frame; ghi ở docs/architecture_uav_control.md.

**Bạn kiểm tra:** xem sơ đồ module, đường dẫn dữ liệu và danh sách việc còn thiếu trong báo cáo audit. App đầy đủ chưa chạy được trong sandbox; đây là giới hạn đã ghi, không phải xác nhận GUI chạy thành công.

### Phase 1 — PX4 SITL connection và telemetry · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã có:** connect/disconnect, timeout/reconnect, VehicleState có timestamp/freshness, telemetry GPS/độ cao, NED velocity, health, heading, battery và System ID; GUI nhận dữ liệu bằng Qt signals.

**Kết quả SITL:** người dùng xác nhận đã thử Connect và telemetry Fresh; Disconnect đưa trạng thái telemetry về stale, source về `UNKNOWN` và khóa action; reconnect hoạt động và telemetry Fresh trở lại. Phase này không yêu cầu bay theo tuyến.

**Đạt:** connect, telemetry, stale, disconnect/reconnect đã được người dùng xác nhận trên SITL. Không thử UAV thật.

### Phase 2 — Lệnh cơ bản và safety · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** thêm xác nhận SITL mặc định khóa ở GUI và kiểm tra lại trong DroneClient; stale/mất kết nối khóa action; Arm/Takeoff cần health, GPS và Home đạt; Disarm bị chặn trên không; Hold/Land chỉ nhận khi airborne; RTL cần Home và airborne; disconnect khi đang bay hiện cảnh báo. Takeoff dùng ActionAsync API có trong MAVSDK 4.0.6, giới hạn độ cao 1–20 m (mặc định 3 m). Bỏ ô tốc độ Takeoff vì API native không có set_maximum_speed; tốc độ do PX4 điều khiển.

**Kiểm tra tự động:** mock tests trong `tests/test_drone_actions.py` kiểm tra interlock, telemetry stale, Takeoff, health, Disarm, Hold, Land và RTL.

**Kết quả SITL:** người dùng xác nhận Phase 2 thành công. Chi tiết từng action không được ghi lại ở lượt xác nhận này; không tự bổ sung kết quả riêng cho từng bước. Không thử UAV thật.

### Phase 3 — Home SITL và coordinate conversion

**Đã triển khai:** `trajectory_planning/coordinate_transform.py` định nghĩa origin `SIM_HOME`, `VEHICLE_START`, `FIXED_MAP_ORIGIN`; chuyển WGS84 GPS↔local NED bằng phép chiếu equirectangular cục bộ; đổi ENU↔NED và planner XY (X=East, Y=North)↔NED. GPS altitude và origin dùng altitude tuyệt đối AMSL; NED Down dương hướng xuống. `VehicleState` có nhãn nguồn; UI hiển thị `UNKNOWN` hoặc `PX4_SITL` theo xác nhận SITL tường minh. Nhãn này là khai báo của người vận hành, không phải tự nhận dạng autopilot; REAL mode chưa được mở.

Gazebo Sim hiện đại lấy vị trí địa lý từ `<spherical_coordinates>` trong SDF world. Tạo `simulation/worlds/uav_sar_ho_guom.sdf` với WGS84/ENU, gốc 21.0285°N, 105.8542°E, elevation 10 m và khai báo các system plugins Physics, UserCommands, SceneBroadcaster, IMU, AirPressure, NavSat, Sensors theo world PX4 hiện có. Launcher chạy Gazebo server riêng với SDF này rồi chạy PX4 ở standalone mode; cách này cần thiết vì PX4 init dùng đường dẫn tuyệt đối trong `PX4_GZ_WORLDS` từ checkout của nó. World chỉ có mặt đất phẳng; tọa độ gốc đặt ở Hà Nội nhưng cảnh 3D không phải bản đồ Hà Nội. Người dùng đã chạy lại SITL sau khi sửa launcher và xác nhận telemetry.

**Kiểm thử tự động:** `tests/test_coordinate_transform.py` kiểm tra gốc (0,0), dấu Bắc/Đông/Down, round-trip, đổi ENU/NED, planner XY, origin modes, world georeference và các Gazebo systems cần cho tạo model/cảm biến.

**Kết quả SITL theo ảnh người dùng:** GPS `21.0284978, 105.8542009`, độ cao tuyệt đối `10.9 m`, tương đối `0.2 m`, local NED `N=-0.3, E=0.3, D=-1.7 m`; GPS `FIX_3D`, 10 vệ tinh, global/local/Home OK, telemetry Fresh và source `PX4_SITL`. Đây xác nhận luồng world→PX4→MAVSDK→GUI đang hoạt động.

**Kết quả bổ sung của người dùng:** đã xác nhận Disconnect đưa source về `UNKNOWN`/stale, reconnect trở lại Fresh, source giữ `UNKNOWN` cho đến khi xác nhận SITL rồi đổi thành `PX4_SITL`; 11 coordinate tests đều đạt. PX4 báo `Preflight Fail: Yaw estimate error`; đây là cảnh báo riêng về khả năng bay, không phủ định nghiệm thu coordinate telemetry. Không Arm/Takeoff khi còn cảnh báo.

**Các bước người dùng đã thực hiện trên SITL:**
1. Dừng phiên PX4/Gazebo cũ và chạy `bash scripts/start_sitl_ho_guom.sh /home/god/PX4-Autopilot`.
2. Kết nối GUI, xác nhận GPS gần 21.0285, 105.8542, telemetry Fresh, GPS/Home health đạt và source chuyển sang `PX4_SITL` sau xác nhận.
3. Disconnect, xác nhận telemetry stale, source trở về `UNKNOWN`, action bị khóa; reconnect và xác nhận Fresh trở lại.
4. Chạy `python -m unittest tests.test_coordinate_transform -v`; người dùng xác nhận 11 tests đạt.

**Đạt:** custom world khởi động, GPS/home SITL nằm quanh gốc đã khai báo, UI gắn nhãn PX4_SITL chỉ sau xác nhận, Disconnect/reconnect đổi source/freshness đúng, và kiểm thử chuyển hệ tọa độ đạt. Chưa dùng phép đổi này để điều khiển bay; Phase 4 mới nối quỹ đạo vào frame chung.

### Phase 4 — Nạp, kiểm tra và xem trước quỹ đạo · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã triển khai trong code:** `trajectory_planning/trajectory_adapter.py` kiểm tra schema, frame/origin, GPS↔local XY, equations bậc nhất, thứ tự/độ dài/tangent/continuity và tạo `PathSegment` ngang NED trong bộ nhớ. `polygonal_spiral_store.load_area_trajectory()` đọc record theo area ID. `MapBridge` kiểm tra trước khi lưu và nạp; bản đồ nạp tuyến đã lưu khi chọn area, hiển thị đường quét màu đỏ và transition màu xanh. JSON nguồn cùng `uav_relative_geometry.equation` không bị đổi. Unit tests adapter/store/bridge đã được thêm.

**Giới hạn có chủ ý:** PathSegment Phase 4 chỉ chứa hình học ngang. Down bằng 0 trong các vector displacement để biểu diễn đường ngang, không phải cao độ tuyệt đối. Phase 4 không ghi độ cao vào JSON và không gửi tuyến qua MissionPlan/MAVSDK/Offboard. Tích hợp bám tuyến 3D hiện dùng ô `Độ cao bám quỹ đạo AGL` riêng trong tab Mission.

**Người dùng đã kiểm tra GUI và xác nhận Phase 4 ổn.** Các thao tác nghiệm thu thuộc phase này là tạo/xem tuyến Polygonal Spiral, kiểm tra equation và nạp lại tuyến theo area. Không cần Gazebo và không gửi tuyến lên PX4.

**Đạt:** unit tests adapter/store/bridge đạt; người dùng xác nhận GUI Phase 4 hoạt động đúng. Phép đổi planner XY sang NED ngang dùng N=y/E=x; equations vẫn nằm trong schema/file hiện tại.

**Lưu trữ:** theo yêu cầu mới nhất của người dùng, giữ file/schema hiện tại `data/polygonal_spiral_trajectories.json`, một trajectory mỗi area trong collection hiện có. Không chuyển sang `data/trajectories/polygon_spiral/continuous_trajectories.json` và không migrate/xóa dữ liệu.

### Phase 5 — NCTEF trên một đường thẳng, offline

**Đã triển khai:** package Python độc lập `trajectory_tracking/` với models, hình học đường thẳng, controller NCTEF và service; trang **Bản đồ + Test thuật toán** nhận P/A/B từ map, gọi service qua bridge rồi vẽ kết quả. Controller dùng Local NED ngang (North/East), project lên đường thẳng vô hạn, từ chối đường zero-length và input không hợp lệ; không phụ thuộc Qt/MAVSDK. Công thức: `n=(-t_E,t_N)`, `e_ct=(P-A)·n`, `chi_path=atan2(t_E,t_N)`, `delta_chi=-atan(k_e·e_ct)`, `chi_d=wrap_pi(chi_path+delta_chi)`, `v_N=V_ref·cos(chi_d)`, `v_E=V_ref·sin(chi_d)`, `v_D=0`. Kiểm tra tổng vector tiếp tuyến/pháp tuyến bằng vận tốc mong muốn và tốc độ bằng `V_ref`.

**Phạm vi hiện tại:** một đường tham chiếu và một lần tính controller. Chưa nối `PathSegment` polygonal nhiều đoạn, chưa có progress, giả lập chuyển động theo thời gian, feedback telemetry, Offboard hoặc lệnh bay. `v_D=0` là đầu ra NCTEF 2D; ở luồng bay tích hợp, độ cao dọc được đặt riêng qua Mission.

**Bạn kiểm thử:** mở GUI, chọn **Test NCTEF**, dùng **Load Example** hoặc chọn O/P/A/B, bấm **Run Algorithm**. Xác nhận bảng có Q, t/n, V_t·t, V_n·n, V_d theo `(x,y)=(East,North)` và góc hiệu chỉnh theo độ. Trên bản đồ chỉ có AB đỏ nét đứt, t xanh dương và n xanh lá đặt tại Q, V_d tím đặt tại UAV; không có mũi tên cho V_t/V_n. Đổi O để xác nhận Q đổi theo gốc nhưng vector components giữ nguyên. Xác nhận `|V_d|=V_ref`; tỷ lệ vẽ chỉ đổi chiều dài mũi tên. Kiểm tra A=B báo lỗi và đổi `V_ref`/`k_e` xóa kết quả cũ. Không cần Gazebo/PX4; không Arm/Takeoff.

### Phase 6 — MAVSDK Offboard velocity trên SITL

**Đã triển khai trong code:** `drone/offboard_service.py` prestream velocity NED 10 Hz trong 1.1 giây, sau đó gọi Offboard start. MAVSDK 4.0.6 tiếp tục phát setpoint đã cấu hình ở 20 Hz; một watchdog kiểm tra safety/flight mode. Giới hạn: tốc độ ngang tổng hợp ≤1.0 m/s, Down trong ±0.5 m/s. Chỉ start khi SITL được xác nhận, telemetry Fresh, local position health OK, Armed + In-air, heading hợp lệ, không chạy Mission và PX4 không còn status mức CRITICAL/ALERT/EMERGENCY. Không tự Arm/Takeoff. Stop gọi `Offboard.stop()` (PX4 Hold); stale/disconnect, thu hồi xác nhận SITL, đóng ứng dụng và Hold/RTL/Land đều dừng Offboard trước khi chuyển mode. Nếu PX4 chưa xác nhận Stop/Hold, trạng thái FAULT khóa Start, cho phép thử Stop lại. Khi Stop đã đạt sau một lỗi safety, cần disconnect/reconnect trước khi thử Offboard lại.

Giao diện nằm trong trang **Test NCTEF**: nút **Test Offboard** chuyển panel bên phải; bản đồ vẫn hiện marker UAV từ GPS telemetry. Có input N/E/D, preset Bắc/Nam/Đông/Tây/lên/xuống, trạng thái health/freshness/armed/mode, **Start Offboard** và **Dừng Offboard · Hold**. Giao diện gọi cùng `DroneClient` của `UavPage` qua worker asyncio hiện có, không tạo kết nối hay event loop khác. NCTEF vẫn ở panel offline riêng.

**Chưa nghiệm thu:** chưa chạy unit/mock tests hoặc PX4 SITL sau triển khai; cần người dùng kiểm tra panel và thực hiện kiểm tra SITL bên dưới. Chưa đánh dấu Phase 6 hoàn thành.

**Bạn kiểm thử:** kết nối PX4 SITL ở trang UAV, xác nhận SITL, kiểm tra telemetry Fresh/local health đạt và PX4 không còn cảnh báo preflight/failsafe. Thử từng preset ở tốc độ thấp; Arm và Takeoff thủ công bằng các nút hiện có, rồi mở **Test Offboard** và Start. Xác nhận Flight Mode `OFFBOARD` và bản đồ di chuyển đúng hướng; bấm Stop, xác nhận mode về `HOLD` và vận tốc giảm về 0. Thử mất telemetry, thu hồi xác nhận SITL và disconnect; xác nhận sender dừng hoặc PX4 failsafe theo cấu hình. Không thử UAV thật.

### Phase 7 — Bám một đoạn thẳng

**Codex:** nối PositionProvider/VehicleState, coordinate frame, một PathSegment, controller và Offboard; thêm start/pause/stop cùng safety preconditions. Dùng SITL telemetry cho feedback, không dùng vị trí giả.

**Bạn kiểm thử:** trên SITL, chạy một đoạn ngắn ở tốc độ thấp; xác nhận UAV đi đúng hướng và cross-track giảm. Thử Stop và mất telemetry. Chỉ làm sau khi Phase 2–6 đạt.

### Phase 8 — Bám nhiều đoạn

**Đã hoàn thành theo xác nhận người dùng trên PX4 SITL:** tab Mission bám lần lượt các đoạn Polygonal Spiral đã lưu, có chặng tiếp cận, NCTEF, Pause/Resume/Stop. Kết quả xác nhận trước đây dùng Hold sau tuyến; code hiện yêu cầu PX4 RTL khi segment cuối hoàn tất và chờ telemetry xác nhận hạ cánh, thay đổi này chưa được xác nhận SITL. Không tự Arm/Takeoff; chỉ chạy khi SITL, telemetry và health đạt.

**Bổ sung hiện tại, chưa nghiệm thu SITL:** lớp offset cuối được quét mở, dừng ở N rồi có `terminal_transition` từ N tới trọng tâm. Tham số R thêm các segment `circular_arc` tiếp tuyến với line ở góc phù hợp. R là bán kính yêu cầu tối đa; planner giảm R nếu đoạn ngắn để giữ tối thiểu nửa chiều dài line. Góc dưới 3° không cần bo; góc từ 170° bị bỏ qua. JSON lưu phương trình tham số analytic, không lưu mẫu cung. Adapter xác thực phương trình/continuity; map chỉ lấy mẫu cung để vẽ. Tracker tìm Q trên cung và áp dụng NCTEF theo tangent; độ lớn vận tốc đặt giữ bằng V_ref trên line và cung. Tuyến JSON cũ vẫn đọc/bám như trước nhưng cần Generate lại để có cung.

**Bạn kiểm thử phần bổ sung:** tạo lại Polygonal Spiral, xác nhận có cung bo giữa line phù hợp, tooltip hiện phương trình tham số, số cung/bán kính hợp lý; đồng thời xác nhận lớp cuối có một đoạn tới trọng tâm. Trên PX4 SITL, chạy với V_ref thấp; xác nhận UAV bám qua cung và đoạn cuối, sau đó tự RTL về Home, telemetry vẫn ghi trong trạng thái `RETURNING`, hạ cánh xong thành `RTH_COMPLETED`. Không Arm/Takeoff nếu PX4 báo preflight/failsafe; không thử UAV thật.

### Waypoints Mission để so sánh với bám liên tục · ĐÃ TRIỂN KHAI, CHƯA NGHIỆM THU SITL

Tab **Khu vực** đổi lựa chọn Zigzag thành **Waypoints**. Generate chạy cùng
`create_inward_polygonal_spiral()` với Polygonal Spiral Offset, lấy mẫu các
đoạn thẳng theo khoảng cách waypoint, lưu GPS points vào schema hiện tại
`data/waypoints.json`, đồng thời cập nhật analytic reference trong
`data/polygonal_spiral_trajectories.json`. Ở chế độ Waypoints, cạnh footprint
camera hình vuông được dùng đồng thời làm khoảng cách lớp và khoảng waypoint;
bo góc luôn tắt. Route ghi cạnh footprint, coverage spacing bằng cùng giá trị,
smoothing radius bằng 0, path length và nguồn điểm bắt đầu.

Tab **Mission** đổi panel theo thuật toán: Waypoints gọi workflow Mission của
`UavPage` và Mission API/PX4; Polygonal Spiral tiếp tục dùng NCTEF/Offboard. Ở
panel Waypoints, người dùng chỉ cần Load rồi Start; Start tự Build, tạo Plan,
Validate, Upload, hỏi xác nhận rồi yêu cầu PX4 Arm/cất cánh. Kết nối,
telemetry, cảnh báo và manual actions vẫn dùng cùng `DroneClient`. Chỉ cho
Load route mới có algorithm `polygonal_spiral_waypoints`; route Zigzag cũ
trong JSON cần Generate lại để tránh chạy tuyến khác hình học.

**Bạn kiểm thử:** tạo một polygon lồi, chọn Waypoints, nhập cạnh footprint
camera hình vuông rồi Generate; kiểm tra cùng giá trị được dùng cho spacing
lớp và khoảng waypoint, không có cung bo, marker bám đường line analytic,
điểm cuối vào trọng tâm lớp cuối. Trong Mission, chạy Load rồi Start trên PX4
SITL; xác nhận Start tự chạy Build/Plan/Validate/Upload trước khi PX4 Arm/cất
cánh. Sau khi Mission kết thúc và telemetry Fresh xác nhận Disarmed + Landed,
đổi sang Polygonal Spiral: bản đồ xóa tuyến Waypoints/vệt bay; `data/waypoints.json`
xóa route gắn với khu vực đang chọn và `data/polygonal_spiral_trajectories.json`
xóa trajectory của khu vực đó. Polygon tìm kiếm và flight log được giữ lại.
Generate lại để tạo quỹ đạo Polygonal Spiral; muốn chạy Waypoints lần nữa thì
Generate Waypoints lại. Đặt R = 0 nếu cần hình học góc gấp giống hệt Waypoints.
Mission mặc định kết thúc bằng RTL; Start có xác nhận và dùng workflow Mission
hiện có để Arm/cất cánh. Kiểm tra PX4 preflight trước khi xác nhận. Không thử
UAV thật.

### Phase 9 — GUI, log và metrics · ĐÃ TRIỂN KHAI, CHỜ KIỂM THỬ SITL

**Đã triển khai:** lưu flight, telemetry samples và events trong SQLite `data/flight_logs.db`. Writer ghi theo batch trên thread riêng. Bảng `flights` có cột `algorithm`; database cũ được migrate khi mở ứng dụng và các flight cũ mặc định là `trajectory_tracking`. Trang Phân tích gắn nhãn `Flight N (Waypoints)` hoặc `Flight N (Bám quỹ đạo)` và dùng cùng cơ chế xem/xóa, metrics, biểu đồ cho hai kiểu bay.

Waypoints Mission ghi GPS-projected cross-track error tới leg PX4 đang chạy, chỉ số waypoint, tiến độ, tốc độ Mission đặt (mặc định 2.5 m/s) và tốc độ thực tế từ telemetry. Panel Polygonal Spiral có độ cao nhiệm vụ AGL riêng, độc lập với độ cao Takeoff thủ công; V_ref mặc định 2.5 m/s. Thẻ Mission hiển thị target altitude theo thuật toán được chọn. Pause/Resume dùng Mission API; Stop yêu cầu PX4 Pause rồi Hold và kết thúc flight log với `STOPPED`. RTL/land sau khi hoàn tất Mission tiếp tục được ghi cho tới khi telemetry xác nhận hạ cánh. Các nút điều khiển chỉ mở khi telemetry Fresh và xác nhận SITL còn hiệu lực.

**Bạn kiểm thử:** trên SITL, chạy một lượt Waypoints; xác nhận trang Phân tích có tab `Flight N (Waypoints)`, số liệu/biểu đồ cập nhật và trạng thái kết thúc đúng. Khi đang bay, thử Pause rồi Resume và kiểm tra trạng thái cùng vận tốc; thử Stop · Hold trên lượt riêng và xác nhận Mission dừng, PX4 giữ vị trí, flight thành `STOPPED`. Sau đó chạy một lượt bám quỹ đạo và xác nhận tab `Flight N (Bám quỹ đạo)` vẫn hoạt động. Xóa riêng từng flight rồi mở lại GUI để xác nhận lịch sử còn lại được giữ. Không thử UAV thật.

### Phase 10 — Checklist sẵn sàng đánh giá UAV thật

**Codex:** sau khi SITL ổn định, viết checklist REAL về nguồn telemetry, origin/frame, giới hạn, interlock và failsafe. REAL không mặc định bật; không tự kết nối hay cất cánh.

**Bạn kiểm thử:** review checklist và xác nhận các điều kiện vận hành. Phase này chỉ chuẩn bị tài liệu; không bay UAV thật.

**Multi-UAV** là hướng phát triển sau, chưa thuộc các phase triển khai đơn UAV ở trên.

### Báo cáo triển khai Phase 4 · 2026-12-14 · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** tạo `trajectory_planning/trajectory_adapter.py` với `PathSegment` và validator cho Polygonal Spiral; thêm `load_area_trajectory()` vào store hiện có; `MapBridge` kiểm tra trước khi lưu và nạp tuyến theo area ID; bản đồ tự nạp tuyến đã lưu khi chọn area và tô đường quét đỏ/đường transition xanh. Equation `y=m*x+b`/`x=c` tiếp tục nằm trong `uav_relative_geometry.equation` của JSON hiện tại. Không sửa planner, không đổi đường dẫn store, không thêm Phase 5 controller hay lệnh bay.

**Frame:** adapter kiểm tra GPS/local XY/UAV-relative, thứ tự, độ dài, tangent, equation và continuity. Đổi `X=East, Y=North` thành NED ngang `North=Y, East=X`; Down=0 biểu thị offset ngang, không phải độ cao UAV. JSON không lưu độ cao; luồng bám 3D lấy target AGL từ cấu hình nhiệm vụ trên Mission và đổi sang NED theo origin dọc đã chọn.

**Kiểm tra tự động:** `.venv/bin/python -m unittest discover -s tests -v` đạt 62 tests, gồm adapter hợp lệ/lỗi, sai area, equation hỏng, dữ liệu không hữu hạn, tuyến đứt, store load đúng area và bridge nạp tuyến. `git diff --check` đạt. Node.js không có trong môi trường nên chưa chạy JS parser. Người dùng sau đó xác nhận đã kiểm tra GUI và Phase 4 ổn.

**Kết quả GUI:** người dùng xác nhận các kiểm tra Phase 4 đạt. Không có thêm chi tiết riêng từng thao tác trong lượt xác nhận; không suy rộng kết quả này sang controller hay bay SITL.

**Tiêu chí đạt tại thời điểm kết thúc Phase 4:** unit tests đạt và người dùng xác nhận GUI Phase 4 ổn. Phase 5 sau đó được triển khai; xem báo cáo Phase 5 bên dưới.

## Quy ước dữ liệu cần giữ

- GPS là latitude/longitude theo độ; mọi altitude phải ghi rõ loại tham chiếu. Local NED dùng mét: North/East/Down; Down dương hướng xuống, Up = -Down.
- Độ cao mục tiêu khi bám Polygonal Spiral lấy từ ô `Độ cao bám quỹ đạo AGL` trong tab Mission; giá trị này độc lập với ô `Độ cao Takeoff` trên trang UAV, vốn dành cho Takeoff thủ công. Cả hai là độ cao trên mặt đất, không phải elevation của world hay altitude AMSL. Dùng `relative_altitude_m` làm phản hồi độ cao; khi đổi sang NED phải tính theo vertical origin và nhớ Down dương hướng xuống.
- Không coi X của Spiral là North: planner hiện dùng X=East, Y=North. Đổi sang NED phải hoán đổi đúng thành phần ngang; không suy ra Down khi chưa có altitude reference/target.
- Code hiện lưu Polygonal Spiral trong data/polygonal_spiral_trajectories.json; Archimedean trong data/trajectories.json; waypoint Mission lấy mẫu trong data/waypoints.json. Chi tiết schema nằm trong docs/architecture_uav_control.md.
- Polygonal Spiral nhận polygon lồi, lưu line cùng tùy chọn circular fillet và terminal transition; Entry từ vị trí UAV là segment runtime, Return không thuộc planner tuyến tìm kiếm. Không thay thuật toán nền khi chỉ làm adapter/controller.

## Môi trường và kiểm tra

- Môi trường đã kiểm tra: Python 3.10.12, MAVSDK 4.0.6, PyQt5 5.15.11, PyQtWebEngine 5.15.7. requirements.txt đang dùng PyQt5, PyQtWebEngine và mavsdk==4.0.6.
- Tạo môi trường: python -m venv .venv; bật Linux/macOS bằng source .venv/bin/activate; cài bằng python -m pip install -r requirements.txt; chạy python main.py. PowerShell: .venv\Scripts\Activate.ps1.
- Chạy unit tests: `python -m unittest discover -s tests -v`; số test gần nhất được cập nhật sau mỗi phase.
- PX4 version chưa được xác định trong audit; lệnh px4 chưa có trên PATH. Các phase offline không cần Gazebo; phase SITL yêu cầu người dùng khởi động PX4/Gazebo riêng.

## Báo cáo sau mỗi phase

Khi phase kết thúc, báo cáo ngắn theo các mục:

1. **Đã làm:** chức năng và file đã đổi.
2. **Kiểm tra:** lệnh và kết quả; nêu rõ test offline/mock hay tích hợp SITL.
3. **Bạn kiểm thử:** lệnh và thao tác GUI cụ thể.
4. **Tiêu chí đạt:** dấu hiệu quan sát được để xác nhận thành công.
5. **Còn thiếu:** giới hạn và phase kế tiếp.

Không đánh dấu phase hoàn thành nếu chưa có kết quả kiểm tra tương ứng. Nếu cần thao tác của người dùng, hoàn tất code và kiểm tra tự động trước rồi nêu chính xác thao tác còn thiếu.

### Báo cáo thực thi Phase 3 · 2026-12-14

**Đã làm:** thêm `trajectory_planning/coordinate_transform.py`, `simulation/worlds/uav_sar_ho_guom.sdf` và `scripts/start_sitl_ho_guom.sh`; bổ sung `PositionSource`/nhãn nguồn vị trí vào `VehicleState`, `DroneClient` và telemetry GUI; cập nhật README và tài liệu kiến trúc. Không thêm dependency, không sửa planner/trajectory JSON và chưa viết code điều khiển.

**Kiểm tra:** `.venv/bin/python -m unittest discover -s tests -v` đạt 53 tests; người dùng xác nhận riêng 11 coordinate tests đều đạt. `bash -n`, parse SDF XML, mock launcher (clock + create service, resource paths, cleanup) và `git diff --check` đều đạt. Người dùng cũng xác nhận SITL GPS/NED Fresh và toàn bộ kiểm tra ngắt/kết nối lại.

**Kết quả người dùng xác nhận:** script khởi chạy được; GPS/Home gần 21.0285, 105.8542, telemetry Fresh; Disconnect chuyển source về `UNKNOWN`/stale và khóa action; reconnect hoạt động, source chỉ thành `PX4_SITL` sau xác nhận; 11 coordinate tests đạt.

**Tiêu chí đạt:** custom world chạy bằng Gazebo Sim, telemetry GPS/home gần origin đã khai báo, nhãn source đổi đúng theo xác nhận và disconnect; 53 unit tests offline vẫn đạt. Người dùng xác nhận toàn bộ các mục này.

**Còn thiếu tại thời điểm kết thúc Phase 3:** không còn hạng mục Phase 3. Phase 4 sau đó được triển khai và người dùng xác nhận GUI đạt; xem báo cáo Phase 4 bên trên. Preflight yaw estimate error cần được xử lý riêng trước bất kỳ lần bay SITL nào.

### Sửa lỗi khởi chạy world tùy chỉnh · 2026-12-14

Người dùng báo `gz_bridge` timeout. Đọc source PX4 checkout `/home/god/PX4-Autopilot`: init script source `build/.../gz_env.sh`, đặt `PX4_GZ_WORLDS` về `PX4-Autopilot/Tools/simulation/gz/worlds`, rồi nạp world bằng đường dẫn tuyệt đối `${PX4_GZ_WORLDS}/${PX4_GZ_WORLD}.sdf`. Vì file Hồ Gươm nằm trong repository dự án, chỉ thêm nó vào `GZ_SIM_RESOURCE_PATH` không đủ; Gazebo được gọi với SDF không tồn tại, nên world service không xuất hiện và bridge timeout. Cảnh báo Wayland/Qt riêng không giải thích việc thiếu world.

Launcher được sửa để chạy `gz sim -s` trực tiếp với file SDF dự án, chờ topic clock của world xuất hiện, tùy chọn mở GUI, rồi khởi chạy PX4 với `PX4_GZ_STANDALONE=1`. Resource path chứa world dự án và model assets từ PX4; PX4 checkout không bị sửa. Mock binaries xác nhận thứ tự khởi chạy, biến môi trường và cleanup; cần chạy lại với Gazebo/PX4 thật để xác nhận tích hợp.

Người dùng kiểm tra và ban đầu chỉ thấy `/world/uav_sar_ho_guom/clock`. Đối chiếu `simulation/worlds/uav_sar_ho_guom.sdf` với `Tools/simulation/gz/worlds/default.sdf` cho thấy world dự án thiếu các world system plugins; vì vậy world clock có nhưng không có NavSat/Sensors và dịch vụ `/world/uav_sar_ho_guom/create` để PX4 spawn model. Đã bổ sung các plugin từ world PX4 và sửa launcher đợi cả clock lẫn create service trước khi chạy PX4. Người dùng sau đó xác nhận topic sensor, GPS/NED Fresh, disconnect/reconnect và coordinate tests đều đạt. Mock/unit checks đạt; yaw preflight warning còn là vấn đề riêng trước khi bay.

### Báo cáo Phase 5 · triển khai 2026-12-14, nghiệm thu 2026-12-15 · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** tạo package Python độc lập `trajectory_tracking/` gồm model NED, line geometry, NCTEF controller và service. Thêm trang **Bản đồ + Test thuật toán** qua `GUI/tracking_test_page.py`, bridge offline `GUI/tracking_test_bridge.py` và assets `assets/tracking_test.html`/`assets/tracking_test.js`; thêm nút vào `GUI/main_window.py`. Click trên map được đổi GPS→NED qua helper hiện có. JS chỉ gọi bridge và vẽ, không chứa công thức điều khiển. Trang vẽ P/A/B, điểm chiếu Q, AB nét đứt, P–Q, tangent/normal và vận tốc tổng hợp; hai vector thành phần vận tốc chỉ có trong bảng. Không thêm dependency, không dùng DroneClient/MAVSDK, không sửa planner hay trajectory JSON.

**Quy ước:** controller nhận tọa độ NED ngang `(North, East)` mét, đường tổng quát xử lý cả phương ngang/đứng/chéo, projection lên đường thẳng vô hạn, e_ct có dấu theo `n=(-t_E,t_N)`. Dùng `delta_chi=-atan(k_e·e_ct)` không chia `V_ref`, wrap heading, phân rã vector kiểm tra đúng tổng và `v_D=0`. GUI cho chọn gốc O trên bản đồ rồi hiển thị `x=East−East_O`, `y=North−North_O`; phương trình là `y=a*x+b` hoặc `x=c` nếu đường đứng. NCTEF vẫn dùng NED và không phụ thuộc gốc hiển thị. Tốc độ phải dương; gain không âm; A/B trùng hoặc gần trùng và dữ liệu không hữu hạn bị từ chối. Quy tắc target altitude lấy từ `UavPage.takeoff_altitude` (AGL) vẫn áp dụng khi tích hợp điều khiển dọc 3D ở phase sau.

**Kiểm tra:** ban đầu `.venv/bin/python -m unittest discover -s tests -v` đạt **80 tests**, gồm 18 test cho line geometry, controller, service và bridge. Sau cập nhật giao diện, `py_compile`, parse JavaScript bằng QJSEngine và `git diff --check` đạt; unit tests không được chạy lại trong phiên đó. Người dùng sau đó xác nhận toàn bộ tiêu chí nghiệm thu, gồm kiểm tra tự động và GUI, đều đạt; không có log hoặc số lượng test mới trong xác nhận.

**Kết quả người dùng xác nhận:** bảng Q, t/n, V_t·t, V_n·n, V_d và góc hiệu chỉnh đúng; bản đồ chỉ vẽ AB đỏ nét đứt, tangent/normal tại Q và V_d tại UAV; vector thành phần không bị vẽ. Kiểm tra đổi O, dấu e_ct, `|V_d|=V_ref`, tỷ lệ vẽ, đổi tham số, reset kết quả và invalid segment đều đạt. Không cần Gazebo/PX4 và không gửi lệnh UAV.

**Tiêu chí nghiệm thu:** ví dụ mặc định tính được; P ở hai phía đường cho dấu e_ct trái dấu và correction hướng về đường; `|V_d|=V_ref`; vector thành phần cộng lại thành vector mong muốn; tọa độ/phương trình dùng cùng trục x=East/y=North; đổi O chỉ dịch hệ tọa độ; input không để lại kết quả cũ; invalid segment báo lỗi. Người dùng xác nhận toàn bộ tiêu chí và unit tests đều đạt; Phase 5 hoàn thành.

**Giới hạn còn lại:** controller hiện xử lý một đường mỗi lần, chưa bám Polygonal Spiral nhiều đoạn, chưa có progress/mô phỏng theo thời gian/telemetry/Offboard. Các mục này thuộc Phase 6 trở đi.

**Cập nhật giao diện tọa độ:** GUI cho click chọn O; controller inputs giữ NED nội bộ, còn P/A/B/Q hiển thị theo `x=East−East_O`, `y=North−North_O`. Người dùng xác nhận đổi O, phương trình và tọa độ hiển thị đúng.

**Cập nhật bảng và bản đồ:** giữ nguyên luật NCTEF. Bảng hiển thị Q theo gốc O; t/n, V_t·t, V_n·n và V_d theo `(x,y)=(East,North)`. Bản đồ chỉ vẽ AB đỏ nét đứt, tangent xanh dương và normal xanh lá từ Q, cùng V_d tím từ UAV; không vẽ vector thành phần vận tốc. Người dùng xác nhận các tiêu chí này cùng toàn bộ tiêu chí Phase 5 đều đạt.
