# UAV SAR — hướng dẫn làm việc

## Mục tiêu và trạng thái

Phát triển theo từng bước từ hệ thống hiện có đến **Nonlinear Cross-Track Path Following**, MAVSDK Offboard và giao diện giám sát. Giữ GUI, planner và Mission đang dùng được; không viết lại phần đã hoàn thành.

- Branch mục tiêu: bam-quy-dao.
- Phase 0: audit đã xong. Sơ đồ, schema và giới hạn nằm trong docs/architecture_uav_control.md. App đầy đủ chưa được xác minh trong môi trường sandbox do QtWebEngine/OpenGL; không ghi là GUI runtime đã đạt.
- Phase 1: đang làm. Ảnh SITL xác nhận Connect và telemetry Fresh; còn thiếu kiểm tra Disconnect/reconnect và trạng thái stale khi ngắt.
- Phase 2: hoàn thành theo xác nhận của người dùng sau khi kiểm thử action trên PX4 SITL. Mock tests cũng đạt; không suy rộng thành xác nhận các chức năng ngoài phạm vi phase.
- Phase 3: đã triển khai coordinate conversion và Gazebo Sim world có gốc GPS Hồ Gươm; kiểm thử tự động offline đạt. Còn chờ người dùng chạy world trên checkout PX4 của họ.
- Phase 4–10: chưa bắt đầu.
- Lần kiểm tra gần nhất: xem báo cáo Phase 3 ở cuối file; Phase 1 vẫn chờ xác nhận disconnect/reconnect và telemetry stale sau khi ngắt.

## Kiến trúc đang có

- main.py mở GUI.main_window.GPSMap; GUI có trang bản đồ và trang UAV.
- GUI.map_bridge.MapBridge nối bản đồ/QWebChannel với planner và JSON stores.
- coverage_path_planning giữ Zigzag waypoint; mission/mission_service.py đọc data/waypoints.json và tạo MAVSDK MissionPlan.
- trajectory_planning giữ Archimedean Spiral và Polygonal Inward Spiral. Giữ hai planner tách biệt.
- drone/drone_client.py quản lý MAVSDK trong QThread và asyncio loop riêng. drone/vehicle_state.py chuẩn hóa telemetry cho GUI.
- Planner Spiral dùng local XY: X=East, Y=North. Telemetry MAVSDK local position dùng NED: North, East, Down. `trajectory_planning/coordinate_transform.py` đã có helper đổi các hệ này; chưa nối vào trajectory adapter hoặc controller bám tuyến.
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

### Phase 1 — PX4 SITL connection và telemetry · ĐANG LÀM

**Đã có:** connect/disconnect, timeout/reconnect, VehicleState có timestamp/freshness, telemetry GPS/độ cao, NED velocity, health, heading, battery và System ID; GUI nhận dữ liệu bằng Qt signals.

**Còn thiếu để kết thúc phase:** xác nhận các luồng trên với PX4 SITL/Gazebo thật; mock tests không thay thế bước này.

**Đã kiểm thử theo ảnh người dùng gửi:** kết nối PX4 SITL thành công; telemetry Fresh hiển thị GPS, local NED, vận tốc, pin, health và System ID. Chưa có bằng chứng Disconnect/reconnect hoặc stale sau khi ngắt.

**Bạn kiểm thử:**
1. Khởi động PX4 SITL/Gazebo bằng make px4_sitl gz_x500 từ source tree PX4.
2. Mở ứng dụng, kết nối URI mặc định udpin://0.0.0.0:14540.
3. Kiểm tra trạng thái kết nối và telemetry hiện dữ liệu, chuyển từ stale sang fresh. Nếu model đang di chuyển, xác nhận vị trí/vận tốc cập nhật.
4. Disconnect rồi Connect lại; xác nhận GUI không treo và trạng thái stale/ngắt kết nối hiển thị đúng.

**Đạt khi:** connect, telemetry, stale và reconnect được xác nhận trên SITL. Không cần bay theo tuyến ở phase này.

### Phase 2 — Lệnh cơ bản và safety · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** thêm xác nhận SITL mặc định khóa ở GUI và kiểm tra lại trong DroneClient; stale/mất kết nối khóa action; Arm/Takeoff cần health, GPS và Home đạt; Disarm bị chặn trên không; Hold/Land chỉ nhận khi airborne; RTL cần Home và airborne; disconnect khi đang bay hiện cảnh báo. Takeoff dùng ActionAsync API có trong MAVSDK 4.0.6, giới hạn độ cao 1–20 m (mặc định 3 m). Bỏ ô tốc độ Takeoff vì API native không có set_maximum_speed; tốc độ do PX4 điều khiển.

**Kiểm tra tự động:** mock tests trong `tests/test_drone_actions.py` kiểm tra interlock, telemetry stale, Takeoff, health, Disarm, Hold, Land và RTL.

**Kết quả SITL:** người dùng xác nhận Phase 2 thành công. Chi tiết từng action không được ghi lại ở lượt xác nhận này; không tự bổ sung kết quả riêng cho từng bước. Không thử UAV thật.

### Phase 3 — Home SITL và coordinate conversion

**Đã triển khai:** `trajectory_planning/coordinate_transform.py` định nghĩa origin `SIM_HOME`, `VEHICLE_START`, `FIXED_MAP_ORIGIN`; chuyển WGS84 GPS↔local NED bằng phép chiếu equirectangular cục bộ; đổi ENU↔NED và planner XY (X=East, Y=North)↔NED. GPS altitude và origin dùng altitude tuyệt đối AMSL; NED Down dương hướng xuống. `VehicleState` có nhãn nguồn; UI hiển thị `UNKNOWN` hoặc `PX4_SITL` theo xác nhận SITL tường minh. Nhãn này là khai báo của người vận hành, không phải tự nhận dạng autopilot; REAL mode chưa được mở.

Gazebo Sim hiện đại lấy vị trí địa lý từ `<spherical_coordinates>` trong SDF world. Tạo `simulation/worlds/uav_sar_ho_guom.sdf` với WGS84/ENU, gốc 21.0285°N, 105.8542°E, elevation 10 m và `scripts/start_sitl_ho_guom.sh` để nạp world riêng từ resource path. World chỉ có mặt đất phẳng; tọa độ gốc đặt ở Hà Nội nhưng cảnh 3D không phải bản đồ Hà Nội. PX4 checkout/version của người dùng không có trong workspace nên tích hợp Gazebo chưa được chạy ở đây.

**Kiểm thử tự động:** `tests/test_coordinate_transform.py` kiểm tra gốc (0,0), dấu Bắc/Đông/Down, round-trip, đổi ENU/NED, planner XY, origin modes và world georeference. Chi tiết cập nhật ở báo cáo Phase 3 cuối file.

**Bạn kiểm thử trên SITL:**
1. Dừng phiên PX4/Gazebo hiện tại.
2. Chạy `bash scripts/start_sitl_ho_guom.sh /path/to/PX4-Autopilot` với checkout PX4 Gazebo Sim hiện đại.
3. Mở ứng dụng, kết nối như thường lệ, xác nhận GPS gần 21.0285, 105.8542; độ cao tuyệt đối gần elevation 10 m (có thể lệch theo model/sensor). Xác nhận `Nguồn vị trí` đổi từ `UNKNOWN` sang `PX4_SITL` sau khi đánh dấu kết nối SITL.
4. Ngắt kết nối và xác nhận source trở về `UNKNOWN`. Chạy `python -m unittest tests.test_coordinate_transform -v` để xem kiểm thử offline.

**Đạt khi:** custom world khởi động, GPS/home SITL nằm quanh gốc đã khai báo, UI gắn nhãn PX4_SITL chỉ sau xác nhận, và kiểm thử chuyển hệ tọa độ đạt. Chưa dùng phép đổi này để điều khiển bay; Phase 4 mới nối quỹ đạo vào frame chung.

### Phase 4 — Nạp, kiểm tra và xem trước quỹ đạo

**Codex:** đọc Polygonal Spiral JSON hiện có; viết adapter/validator sang PathSegment nếu cần. Kiểm tra schema, frame, origin, đơn vị, thứ tự, tọa độ hữu hạn, segment rỗng/nhảy bất thường và độ cao. Giữ nguyên planner và JSON nguồn; không chuyển sang MissionPlan.

**Bạn kiểm thử:** tạo Spiral trong GUI, nạp theo area, so sánh preview với bản đồ và xác nhận thứ tự/frame. Dùng dữ liệu lỗi để xác nhận validator báo nguyên nhân dễ hiểu. Chưa gửi tuyến lên PX4.

**Lưu trữ cần giữ đúng:** yêu cầu dự án là một file data/trajectories/polygon_spiral/continuous_trajectories.json, tối đa một tuyến mới nhất mỗi area; tạo lại thay tuyến cùng area, xóa area chỉ xóa mục của area đó, và gộp continuous_trajectory_*.json cũ khi đọc/ghi. Audit code hiện thấy store ở data/polygonal_spiral_trajectories.json. Đây là chênh lệch cần xử lý có tương thích dữ liệu trước khi tuyên bố store đạt yêu cầu; không xóa dữ liệu cũ khi chưa bảo toàn/migrate.

### Phase 5 — Nonlinear Cross-Track offline

**Codex:** tạo geometry segment, progress và controller Python thuần; mô phỏng vị trí giả, chưa gọi MAVSDK. Với t=(B-A)/||B-A||, n=(-t_E,t_N), dùng e_ct=(p-A)·n; chi_path=atan2(t_E,t_N); delta_chi=-atan(k_e·e_ct); chi_d=chi_path+delta_chi; vN=Vref·cos(chi_d); vE=Vref·sin(chi_d); vD=0. Có giới hạn vận tốc và kiểm tra quy ước dấu.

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

## Quy ước dữ liệu cần giữ

- GPS là latitude/longitude theo độ; mọi altitude phải ghi rõ loại tham chiếu. Local NED dùng mét: North/East/Down; Down dương hướng xuống, Up = -Down.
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

### Báo cáo thực thi Phase 3 · 2026-12-12

**Đã làm:** thêm `trajectory_planning/coordinate_transform.py`, `simulation/worlds/uav_sar_ho_guom.sdf` và `scripts/start_sitl_ho_guom.sh`; bổ sung `PositionSource`/nhãn nguồn vị trí vào `VehicleState`, `DroneClient` và telemetry GUI; cập nhật README và tài liệu kiến trúc. Không thêm dependency, không sửa planner/trajectory JSON và chưa viết code điều khiển.

**Kiểm tra offline:** `.venv/bin/python -m unittest discover -s tests -v` đạt 52 tests; `compileall`, `bash -n`, parse SDF XML và `git diff --check` đều đạt. Chưa chạy Gazebo/PX4 vì checkout PX4 không nằm trong workspace.

**Bạn kiểm thử SITL:** dừng phiên hiện tại; chạy `bash scripts/start_sitl_ho_guom.sh /path/to/PX4-Autopilot`; kết nối ứng dụng và xem GPS gần 21.0285, 105.8542 cùng độ cao tuyệt đối gần 10 m. Xác nhận `Nguồn vị trí` chỉ hiện `PX4_SITL` sau khi bật SITL confirmation và trở về `UNKNOWN` sau disconnect. Nếu world không khởi động hoặc GPS vẫn ở Zurich, gửi log PX4/Gazebo và phiên bản PX4 để điều chỉnh launcher/world.

**Tiêu chí đạt:** custom world chạy bằng Gazebo Sim, telemetry GPS/home gần origin đã khai báo, nhãn source đổi đúng theo xác nhận và disconnect; 52 unit tests offline vẫn đạt.

**Còn thiếu:** người dùng chạy tích hợp Gazebo Sim trên checkout PX4 của mình. Phase 1 vẫn còn kiểm tra disconnect/reconnect và stale telemetry; Phase 4 chưa bắt đầu.
