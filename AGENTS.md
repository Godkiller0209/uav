# UAV SAR — hướng dẫn làm việc

## Mục tiêu và trạng thái

Phát triển theo từng bước từ hệ thống hiện có đến **Nonlinear Cross-Track Path Following**, MAVSDK Offboard và giao diện giám sát. Giữ GUI, planner và Mission đang dùng được; không viết lại phần đã hoàn thành.

- Branch mục tiêu: bam-quy-dao.
- Phase 0: audit đã xong. Sơ đồ, schema và giới hạn nằm trong docs/architecture_uav_control.md. App đầy đủ chưa được xác minh trong sandbox do QtWebEngine/OpenGL; Phase 4 GUI đã được người dùng kiểm tra và xác nhận riêng.
- Phase 1: hoàn thành theo xác nhận của người dùng trên SITL: Connect, telemetry Fresh, Disconnect → stale/source `UNKNOWN`, reconnect và Fresh trở lại.
- Phase 2: hoàn thành theo xác nhận của người dùng sau khi kiểm thử action trên PX4 SITL. Mock tests cũng đạt; không suy rộng thành xác nhận các chức năng ngoài phạm vi phase.
- Phase 3: hoàn thành theo xác nhận của người dùng: SITL GPS/NED/Fresh/source, Disconnect/source reset, reconnect và 11 coordinate tests đều đạt. PX4 vẫn báo `Yaw estimate error`; chưa kiểm thử bay và không Arm/Takeoff khi cảnh báo còn.
- Phase 4: hoàn thành theo xác nhận của người dùng sau khi kiểm tra GUI; adapter/validator nạp tuyến Polygonal Spiral theo area và giữ nguyên phương trình bậc nhất trong JSON hiện tại.
- Phase 5–10: chưa bắt đầu.
- Lần kiểm tra gần nhất: người dùng xác nhận Phase 4 GUI hoạt động đúng; xem báo cáo Phase 4 cuối file. Phase 5 chưa bắt đầu. PX4 yaw preflight warning vẫn được theo dõi riêng, không thuộc nghiệm thu Phase 4.

## Kiến trúc đang có

- main.py mở GUI.main_window.GPSMap; GUI có trang bản đồ và trang UAV.
- GUI.map_bridge.MapBridge nối bản đồ/QWebChannel với planner và JSON stores.
- coverage_path_planning giữ Zigzag waypoint; mission/mission_service.py đọc data/waypoints.json và tạo MAVSDK MissionPlan.
- trajectory_planning giữ Archimedean Spiral và Polygonal Inward Spiral. Giữ hai planner tách biệt.
- drone/drone_client.py quản lý MAVSDK trong QThread và asyncio loop riêng. drone/vehicle_state.py chuẩn hóa telemetry cho GUI.
- Planner Spiral dùng local XY: X=East, Y=North. Telemetry MAVSDK local position dùng NED: North, East, Down. `trajectory_planning/coordinate_transform.py` có helper đổi các hệ này; adapter Phase 4 đổi XY sang N/E ngang, controller bám tuyến chưa có.
- Mission waypoint là chức năng riêng; preview Spiral hiện không phải MissionPlan và chưa chạy bằng Offboard.

## Cách làm

1. Trước khi sửa, xem git status, đọc source và import/call sites liên quan. Xác nhận API/schema từ code thật.
2. Chỉ làm phase đang được yêu cầu. Trước khi sửa, báo ngắn phần hiện có, file dự kiến sửa/tạo và lý do.
3. Giữ GUI mỏng. MAVSDK coroutine, coordinate transform và thuật toán điều khiển không đặt trong widget.
4. Mở rộng module hiện có; không tạo package rỗng hoặc chức năng trùng. Kiểm tra requirements.txt trước khi thêm dependency.
5. Dùng đường dẫn dựa trên __file__. Không ghi credential hay tọa độ riêng lấy từ JSON runtime vào tài liệu/log/test cố định.
6. MAVSDK chạy trong worker loop hiện có; không block GUI và không tạo event loop thứ hai.
7. Mặc định chỉ offline hoặc SITL. Không kết nối hay gửi lệnh UAV thật, không tự Arm/Takeoff. Chỉ làm Offboard từ Phase 6.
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

**Giới hạn có chủ ý:** PathSegment Phase 4 chỉ chứa hình học ngang. Down bằng 0 trong các vector displacement để biểu diễn đường ngang, không phải cao độ tuyệt đối. Phase 5 sẽ lấy độ cao mục tiêu từ ô `Độ cao Takeoff` trên trang UAV; Phase 4 không ghi độ cao vào JSON và không gửi tuyến qua MissionPlan/MAVSDK/Offboard.

**Người dùng đã kiểm tra GUI và xác nhận Phase 4 ổn.** Các thao tác nghiệm thu thuộc phase này là tạo/xem tuyến Polygonal Spiral, kiểm tra equation và nạp lại tuyến theo area. Không cần Gazebo và không gửi tuyến lên PX4.

**Đạt:** unit tests adapter/store/bridge đạt; người dùng xác nhận GUI Phase 4 hoạt động đúng. Phép đổi planner XY sang NED ngang dùng N=y/E=x; equations vẫn nằm trong schema/file hiện tại.

**Lưu trữ:** theo yêu cầu mới nhất của người dùng, giữ file/schema hiện tại `data/polygonal_spiral_trajectories.json`, một trajectory mỗi area trong collection hiện có. Không chuyển sang `data/trajectories/polygon_spiral/continuous_trajectories.json` và không migrate/xóa dữ liệu.

### Phase 5 — Nonlinear Cross-Track offline

**Codex:** chỉ bám tuyến Polygonal Inward Spiral trong giai đoạn đầu; tái sử dụng `PathSegment` đã adapter từ các đoạn và equation trong store hiện tại. Độ cao mục tiêu phải lấy đúng giá trị đang chọn ở `UavPage.takeoff_altitude` (độ cao trên mặt đất), không tạo ô cấu hình độ cao riêng và không dùng elevation/AMSL của Gazebo làm độ cao tuyến. Khi chuyển sang NED, quy chiếu theo origin dọc đã chọn; nếu origin là mặt đất/Home thì `Down_target = -takeoff_altitude_m`, còn origin khác phải tính offset từ cao độ origin. Tạo progress và nonlinear cross-track controller Python thuần; mô phỏng vị trí giả, chưa gọi MAVSDK. Với t=(B-A)/||B-A||, n=(-t_E,t_N), dùng e_ct=(p-A)·n; chi_path=atan2(t_E,t_N); delta_chi=-atan(k_e·e_ct); chi_d=chi_path+delta_chi; vN=Vref·cos(chi_d); vE=Vref·sin(chi_d); vD=0 trong controller ngang. Có giới hạn vận tốc và kiểm tra quy ước dấu.

**Bạn kiểm thử:** chạy unit tests cho hướng Bắc/Đông/Nam/Tây, e_ct bằng 0 và hai phía đường, giới hạn vận tốc, progress/chuyển đoạn và kết thúc. Xem kết quả mô phỏng offline. Không cho UAV chạy controller ở phase này.

### Phase 6 — MAVSDK Offboard velocity trên SITL

**Codex:** gửi velocity NED liên tục trong worker hiện tại; gửi setpoint trước khi start; bảo đảm chỉ một sender; đặt tần số và giới hạn phù hợp PX4/MAVSDK; xử lý stop, stale, disconnect và lỗi bằng policy đã xác minh. Trước tiên thử velocity cố định, chưa ghép controller.

**Bạn kiểm thử:** trên SITL, thử vận tốc thấp theo từng trục, start/stop Offboard, telemetry loss và failsafe PX4. Xác nhận Stop không để setpoint cũ tiếp tục chạy. Không thử UAV thật.

### Phase 7 — Bám một đoạn thẳng

**Codex:** nối PositionProvider/VehicleState, coordinate frame, một PathSegment, controller và Offboard; thêm start/pause/stop cùng safety preconditions. Dùng SITL telemetry cho feedback, không dùng vị trí giả.

**Bạn kiểm thử:** trên SITL, chạy một đoạn ngắn ở tốc độ thấp; xác nhận UAV đi đúng hướng và cross-track giảm. Thử Stop và mất telemetry. Chỉ làm sau khi Phase 2–6 đạt.

### Phase 8 — Bám nhiều đoạn

**Codex:** tính along-track s=(p-A)·t; chỉ chuyển đoạn khi đã qua ngưỡng cuối và đủ gần endpoint; thêm hysteresis, kiểm tra góc chuyển và xử lý segment cuối. Dừng và báo lỗi nếu lệch quá ngưỡng hoặc đoạn kế tiếp không an toàn.

**Bạn kiểm thử:** chạy tuyến nhiều đoạn trên SITL; xác nhận segment không nhảy/đảo qua lại, kết thúc có Hold/Loiter theo policy, Stop và failsafe hoạt động.

### Phase 9 — GUI, log và metrics

**Codex:** hoàn thiện load/validate/preview/start/pause/resume/stop; hiển thị nguồn vị trí, segment hiện tại, cross-track/along-track, desired/actual velocity, controller state và map trail. Ghi CSV có timestamp, source, vị trí/vận tốc, e_ct, segment và setpoint; tính RMS/max/mean error, completion và số lần chuyển đoạn. Cập nhật README.

**Bạn kiểm thử:** chạy workflow trên SITL, đối chiếu GUI/map với CSV; xác nhận metrics và trạng thái tracking/failsafe khớp dữ liệu.

### Phase 10 — Checklist sẵn sàng đánh giá UAV thật

**Codex:** sau khi SITL ổn định, viết checklist REAL về nguồn telemetry, origin/frame, giới hạn, interlock và failsafe. REAL không mặc định bật; không tự kết nối hay cất cánh.

**Bạn kiểm thử:** review checklist và xác nhận các điều kiện vận hành. Phase này chỉ chuẩn bị tài liệu; không bay UAV thật.

**Multi-UAV** là hướng phát triển sau, chưa thuộc các phase triển khai đơn UAV ở trên.

### Báo cáo triển khai Phase 4 · 2026-12-14 · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** tạo `trajectory_planning/trajectory_adapter.py` với `PathSegment` và validator cho Polygonal Spiral; thêm `load_area_trajectory()` vào store hiện có; `MapBridge` kiểm tra trước khi lưu và nạp tuyến theo area ID; bản đồ tự nạp tuyến đã lưu khi chọn area và tô đường quét đỏ/đường transition xanh. Equation `y=m*x+b`/`x=c` tiếp tục nằm trong `uav_relative_geometry.equation` của JSON hiện tại. Không sửa planner, không đổi đường dẫn store, không thêm Phase 5 controller hay lệnh bay.

**Frame:** adapter kiểm tra GPS/local XY/UAV-relative, thứ tự, độ dài, tangent, equation và continuity. Đổi `X=East, Y=North` thành NED ngang `North=Y, East=X`; Down=0 biểu thị offset ngang, không phải độ cao UAV. JSON không lưu độ cao; target Phase 5 lấy từ `UavPage.takeoff_altitude` và phải đổi sang NED theo origin dọc đã chọn.

**Kiểm tra tự động:** `.venv/bin/python -m unittest discover -s tests -v` đạt 62 tests, gồm adapter hợp lệ/lỗi, sai area, equation hỏng, dữ liệu không hữu hạn, tuyến đứt, store load đúng area và bridge nạp tuyến. `git diff --check` đạt. Node.js không có trong môi trường nên chưa chạy JS parser. Người dùng sau đó xác nhận đã kiểm tra GUI và Phase 4 ổn.

**Kết quả GUI:** người dùng xác nhận các kiểm tra Phase 4 đạt. Không có thêm chi tiết riêng từng thao tác trong lượt xác nhận; không suy rộng kết quả này sang controller hay bay SITL.

**Tiêu chí đạt:** unit tests đạt và người dùng xác nhận GUI Phase 4 ổn. Phase 4 hoàn thành; Phase 5 offline controller chưa bắt đầu.

## Quy ước dữ liệu cần giữ

- GPS là latitude/longitude theo độ; mọi altitude phải ghi rõ loại tham chiếu. Local NED dùng mét: North/East/Down; Down dương hướng xuống, Up = -Down.
- Độ cao mục tiêu khi bám Polygonal Spiral lấy từ ô `Độ cao Takeoff` trên trang UAV, đơn vị mét trên mặt đất; dùng cùng giá trị đã cấu hình để Takeoff. Đây không phải elevation của world hay altitude AMSL. Dùng `relative_altitude_m` làm phản hồi độ cao; khi đổi sang NED phải tính theo vertical origin và nhớ Down dương hướng xuống.
- Không coi X của Spiral là North: planner hiện dùng X=East, Y=North. Đổi sang NED phải hoán đổi đúng thành phần ngang; không suy ra Down khi chưa có altitude reference/target.
- Code hiện lưu Polygonal Spiral trong data/polygonal_spiral_trajectories.json; Archimedean trong data/trajectories.json; Zigzag/Mission trong data/waypoints.json. Chi tiết schema nằm trong docs/architecture_uav_control.md.
- Polygonal Spiral hiện nhận polygon lồi và lưu các đoạn thẳng; chưa có fillet/Entry/Return hay Offboard. Không thay thuật toán khi chỉ làm adapter/controller.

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
