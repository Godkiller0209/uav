# UAV SAR — hướng dẫn làm việc

## Mục tiêu và trạng thái

Phát triển theo từng bước từ hệ thống hiện có đến **Nonlinear Cross-Track Path Following**, MAVSDK Offboard và giao diện giám sát. Giữ GUI, planner và Mission đang dùng được; không viết lại phần đã hoàn thành.

- Branch mục tiêu: bam-quy-dao.
- Phase 0: audit đã xong. Sơ đồ, schema và giới hạn nằm trong docs/architecture_uav_control.md. App đầy đủ chưa được xác minh trong sandbox do QtWebEngine/OpenGL; Phase 4 GUI đã được người dùng kiểm tra và xác nhận riêng.
- Phase 1: hoàn thành theo xác nhận của người dùng trên SITL: Connect, telemetry Fresh, Disconnect → stale/source `UNKNOWN`, reconnect và Fresh trở lại.
- Phase 2: hoàn thành theo xác nhận của người dùng sau khi kiểm thử action trên PX4 SITL. Mock tests cũng đạt; không suy rộng thành xác nhận các chức năng ngoài phạm vi phase.
- Phase 3: hoàn thành theo xác nhận của người dùng: SITL GPS/NED/Fresh/source, Disconnect/source reset, reconnect và 11 coordinate tests đều đạt. Trong giai đoạn đó PX4 báo `Yaw estimate error` nên chưa bay ở Phase 3; Phase 7 sau này đã được người dùng xác nhận hoàn thành trên SITL. Trạng thái preflight hiện tại cần kiểm tra riêng trước mỗi lượt.
- Phase 4: hoàn thành theo xác nhận của người dùng sau khi kiểm tra GUI; adapter/validator nạp tuyến Polygonal Spiral theo area và giữ nguyên phương trình bậc nhất trong JSON hiện tại.
- Phase 5: HOÀN THÀNH theo xác nhận người dùng. NCTEF 2D offline cho một đường thẳng; Q/P/A/B hiển thị theo Descartes gốc O, t/n và vận tốc hiển thị `(x,y)=(East,North)`. Bản đồ vẽ AB đỏ nét đứt, t xanh dương, n xanh lá và V_d tím; luật NCTEF giữ nguyên. Người dùng xác nhận toàn bộ tiêu chí kiểm thử GUI và tự động đạt. Bộ 80 tests đã đạt trước cập nhật giao diện gần nhất; phiên này không chạy lại tests.
- Phase 6: Offboard setpoint kết hợp được nghiệm thu trong tích hợp bám Phase 7 theo xác nhận người dùng; kiểm thử standalone riêng không được ghi nhận.
- Phase 7: HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG TRÊN PX4 SITL. NCTEF bám một đoạn AB bằng telemetry thật và Offboard; tab trong trang test là **Setup** và **UAV**. Kiểm tra cú pháp/bridge tĩnh đạt; người dùng xác nhận phase hoàn tất. Không ghi riêng log hoặc kết quả từng tiêu chí SITL.
- Phase 8: ĐÃ TRIỂN KHAI CODE TRÊN TRANG BẢN ĐỒ CHÍNH; chờ người dùng kiểm thử PX4 SITL. Tab **Khu vực** giữ thao tác planner; tab **Mission** kết nối UAV, telemetry, lệnh thủ công và bám các đoạn Polygonal Spiral đã lưu theo area. Khi Start, `DroneClient` tạo chặng NCTEF từ vị trí hiện tại tới điểm đầu tuyến rồi bám các đoạn JSON ở 10 Hz; chuyển sau hai mẫu endpoint liên tiếp trong 1.5 m, giữ turn limit 150° và không còn ngưỡng cross-track 25 m. Chặng tiếp cận chỉ tồn tại trong phiên, không sửa JSON. Chưa nghiệm thu bay nhiều đoạn.
- Phase 9–10: chưa bắt đầu.
- PX4 từng báo `Yaw estimate error`; trạng thái cảnh báo hiện tại không được xác nhận riêng trong lần nghiệm thu Phase 7. Kiểm tra PX4 preflight trước mỗi lượt; không Arm/Takeoff nếu cảnh báo còn. Không thử UAV thật.

## Kiến trúc đang có

- main.py mở GUI.main_window.GPSMap; GUI có trang bản đồ và trang UAV.
- `GUI.map_bridge.MapBridge` nối bản đồ/QWebChannel với planner và JSON stores; `GUI.map_mission_bridge.MapMissionBridge` nạp tuyến Polygonal Spiral theo area và dùng lại `UavPage`/`DroneClient` hiện có cho bám tuyến SITL.
- coverage_path_planning giữ Zigzag waypoint; mission/mission_service.py đọc data/waypoints.json và tạo MAVSDK MissionPlan.
- trajectory_planning giữ Archimedean Spiral và Polygonal Inward Spiral. Giữ hai planner tách biệt.
- drone/drone_client.py quản lý MAVSDK trong QThread và asyncio loop riêng. drone/vehicle_state.py chuẩn hóa telemetry cho GUI.
- Planner Spiral dùng local XY: X=East, Y=North. Telemetry MAVSDK local position dùng NED: North, East, Down. `trajectory_planning/coordinate_transform.py` đổi các hệ này; adapter Phase 4 đổi XY sang N/E ngang; Phase 5 có NCTEF offline, Phase 7 dùng telemetry thật để bám một đoạn thẳng.
- Mission waypoint vẫn là chức năng riêng. Tab Mission trên trang bản đồ dùng Offboard bám các line Polygonal Spiral đã lưu; không chuyển tuyến đó thành MissionPlan.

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

**Đã làm:** thêm xác nhận SITL mặc định khóa ở GUI và kiểm tra lại trong DroneClient; stale/mất kết nối khóa action; Arm/Takeoff cần health, GPS và Home đạt; Disarm bị chặn trên không; Hold/Land chỉ nhận khi airborne; RTL cần Home và airborne; disconnect khi đang bay hiện cảnh báo. Takeoff dùng ActionAsync API có trong MAVSDK 4.0.6, giới hạn độ cao 1–100 m (mặc định 3 m). Bỏ ô tốc độ Takeoff vì API native không có set_maximum_speed; tốc độ do PX4 điều khiển.

**Kiểm tra tự động:** mock tests trong `tests/test_drone_actions.py` kiểm tra interlock, telemetry stale, Takeoff, health, Disarm, Hold, Land và RTL.

**Kết quả SITL:** người dùng xác nhận Phase 2 thành công. Chi tiết từng action không được ghi lại ở lượt xác nhận này; không tự bổ sung kết quả riêng cho từng bước. Không thử UAV thật.

### Phase 3 — Home SITL và coordinate conversion

**Đã triển khai:** `trajectory_planning/coordinate_transform.py` định nghĩa origin `SIM_HOME`, `VEHICLE_START`, `FIXED_MAP_ORIGIN`; chuyển WGS84 GPS↔local NED bằng phép chiếu equirectangular cục bộ; đổi ENU↔NED và planner XY (X=East, Y=North)↔NED. GPS altitude và origin dùng altitude tuyệt đối AMSL; NED Down dương hướng xuống. `VehicleState` có nhãn nguồn; UI hiển thị `UNKNOWN` hoặc `PX4_SITL` theo xác nhận SITL tường minh. Nhãn này là khai báo của người vận hành, không phải tự nhận dạng autopilot; REAL mode chưa được mở.

Gazebo Sim hiện đại lấy vị trí địa lý từ `<spherical_coordinates>` trong SDF world. Tạo `simulation/worlds/uav_sar_ho_guom.sdf` với WGS84/ENU, gốc 21.0285°N, 105.8542°E, elevation 10 m và khai báo các system plugins Physics, UserCommands, SceneBroadcaster, IMU, AirPressure, NavSat, Sensors theo world PX4 hiện có. Launcher chạy Gazebo server riêng với SDF này rồi chạy PX4 ở standalone mode; cách này cần thiết vì PX4 init dùng đường dẫn tuyệt đối trong `PX4_GZ_WORLDS` từ checkout của nó. Cảnh Baylands hiện chỉ dùng visual, còn collision vật lý là mặt phẳng đất phẳng; GPS vẫn neo tại Hồ Gươm, không phải dữ liệu bản đồ Hà Nội. Người dùng đã chạy lại SITL sau khi sửa launcher và xác nhận telemetry.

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

**Giới hạn có chủ ý:** PathSegment Phase 4 chỉ chứa hình học ngang. Down bằng 0 trong các vector displacement để biểu diễn đường ngang, không phải cao độ tuyệt đối. Khi tích hợp bám tuyến 3D ở phase sau, độ cao mục tiêu lấy từ ô `Độ cao Takeoff` trên trang UAV; Phase 4 không ghi độ cao vào JSON và không gửi tuyến qua MissionPlan/MAVSDK/Offboard.

**Người dùng đã kiểm tra GUI và xác nhận Phase 4 ổn.** Các thao tác nghiệm thu thuộc phase này là tạo/xem tuyến Polygonal Spiral, kiểm tra equation và nạp lại tuyến theo area. Không cần Gazebo và không gửi tuyến lên PX4.

**Đạt:** unit tests adapter/store/bridge đạt; người dùng xác nhận GUI Phase 4 hoạt động đúng. Phép đổi planner XY sang NED ngang dùng N=y/E=x; equations vẫn nằm trong schema/file hiện tại.

**Lưu trữ:** theo yêu cầu mới nhất của người dùng, giữ file/schema hiện tại `data/polygonal_spiral_trajectories.json`, một trajectory mỗi area trong collection hiện có. Không chuyển sang `data/trajectories/polygon_spiral/continuous_trajectories.json` và không migrate/xóa dữ liệu.

### Phase 5 — NCTEF trên một đường thẳng, offline

**Đã triển khai:** package Python độc lập `trajectory_tracking/` với models, hình học đường thẳng, controller NCTEF và service; trang **Bản đồ + Test thuật toán** nhận P/A/B từ map, gọi service qua bridge rồi vẽ kết quả. Controller dùng Local NED ngang (North/East), project lên đường thẳng vô hạn, từ chối đường zero-length và input không hợp lệ; không phụ thuộc Qt/MAVSDK. Công thức: `n=(-t_E,t_N)`, `e_ct=(P-A)·n`, `chi_path=atan2(t_E,t_N)`, `delta_chi=-atan(k_e·e_ct)`, `chi_d=wrap_pi(chi_path+delta_chi)`, `v_N=V_ref·cos(chi_d)`, `v_E=V_ref·sin(chi_d)`, `v_D=0`. Kiểm tra tổng vector tiếp tuyến/pháp tuyến bằng vận tốc mong muốn và tốc độ bằng `V_ref`.

**Phạm vi hiện tại:** một đường tham chiếu và một lần tính controller. Chưa nối `PathSegment` polygonal nhiều đoạn, chưa có progress, giả lập chuyển động theo thời gian, feedback telemetry, Offboard hoặc lệnh bay. `v_D=0` là đầu ra NCTEF 2D; quy tắc độ cao Takeoff AGL được giữ cho phase tích hợp điều khiển dọc 3D sau này.

**Bạn kiểm thử:** mở GUI, chọn **Test NCTEF**, dùng **Load Example** hoặc chọn O/P/A/B, bấm **Run Algorithm**. Xác nhận bảng có Q, t/n, V_t·t, V_n·n, V_d theo `(x,y)=(East,North)` và góc hiệu chỉnh theo độ. Trên bản đồ chỉ có AB đỏ nét đứt, t xanh dương và n xanh lá đặt tại Q, V_d tím đặt tại UAV; không có mũi tên cho V_t/V_n. Đổi O để xác nhận Q đổi theo gốc nhưng vector components giữ nguyên. Xác nhận `|V_d|=V_ref`; tỷ lệ vẽ chỉ đổi chiều dài mũi tên. Kiểm tra A=B báo lỗi và đổi `V_ref`/`k_e` xóa kết quả cũ. Không cần Gazebo/PX4; không Arm/Takeoff.

### Phase 6 — MAVSDK Offboard giữ độ cao và điều khiển ngang trên SITL

**Đã triển khai trong code:** `drone/offboard_service.py` lấy `position_down_m` từ telemetry Fresh khi bấm Start, rồi prestream setpoint kết hợp 10 Hz trong 1.1 giây: vị trí N/E không khóa (`NaN`), vị trí Down khóa tại giá trị vừa đo, vận tốc N/E theo lệnh và vận tốc Down bằng 0. MAVSDK 4.0.6 tiếp tục phát setpoint kết hợp ở 20 Hz; watchdog kiểm tra safety/flight mode. Service hỗ trợ vận tốc tổng hợp đến 5.0 m/s cho controller bám đường; Offboard thủ công qua `DroneClient` vẫn giới hạn ở 1.0 m/s. Chỉ start khi SITL được xác nhận, telemetry Fresh, local position health OK, Armed + In-air, heading hợp lệ, không chạy Mission và PX4 không còn status mức CRITICAL/ALERT/EMERGENCY. Không tự Arm/Takeoff. Stop gọi `Offboard.stop()` (PX4 Hold); stale/disconnect, thu hồi xác nhận SITL, đóng ứng dụng và Hold/RTL/Land đều dừng Offboard trước khi chuyển mode. Nếu PX4 chưa xác nhận Stop/Hold, trạng thái FAULT khóa Start, cho phép thử Stop lại. Khi Stop đã đạt sau một lỗi safety, cần disconnect/reconnect trước khi thử Offboard lại.

Giao diện Phase 7 dùng trang **Test NCTEF** với tab **Setup** và **UAV**. Tab UAV gọi cùng `DroneClient` của `UavPage`, hiển thị telemetry và điều khiển kết nối/xác nhận SITL. Panel vận tốc cố định trước đây được thay bằng điều khiển bám AB; dịch vụ Phase 6 vẫn được dùng bên dưới. Không tạo kết nối MAVSDK hay event loop thứ hai.

**Nghiệm thu:** người dùng xác nhận Phase 7 hoàn thành trên PX4 SITL; vì vậy Offboard đã được kiểm tra trong luồng bám tích hợp. Không có xác nhận riêng về lượt thử Offboard thủ công/từng hướng, nên không ghi kết quả standalone cho Phase 6.

**Tiêu chí Phase 6 trong tích hợp:** xác nhận Start vào `OFFBOARD`, setpoint ngang làm UAV dịch chuyển, Down giữ tại mục tiêu AGL, Stop đưa PX4 về `HOLD`, và mất telemetry/xác nhận SITL làm sender dừng. Hướng dẫn thao tác nằm ở Phase 7 bên dưới.

### Phase 7 — Bám một đoạn thẳng

**Đã triển khai trong code:** tab **Test NCTEF** đổi thành **Setup** và **UAV**. Setup giữ các công cụ chọn O/A/B, phương trình và phép thử NCTEF offline; P chọn tay chỉ dùng offline. Tab UAV kết nối/ngắt kết nối và xác nhận SITL qua chính `UavPage`/`DroneClient` đang có, hiển thị freshness, nguồn, health, trạng thái bay, flight mode, GPS, NED, độ cao tương đối, Takeoff target và PX4 status. Bám đường dùng GPS A/B chuyển sang local NED theo GPS+NED telemetry tại thời điểm Start; O chỉ làm gốc Descartes để xem phương trình.

`DroneClient` tính NCTEF 10 Hz từ vị trí local NED mới nhất và cập nhật vận tốc ngang N/E qua `OffboardService`; setpoint Down được đổi từ độ cao tương đối hiện tại sang mục tiêu AGL trong ô **Takeoff**, chốt tại Start cho hết lượt bám. `V_ref` và `k_e` ở Setup/UAV đồng bộ hai chiều; `V_ref` giới hạn 0.1–5.0 m/s, `k_e` không âm. Run Algorithm và bám SITL dùng cùng hai tham số. Map hiển thị UAV telemetry, Q, đường P–Q và vệt bay; panel hiển thị cross-track, along-track, khoảng cách tới B và vận tốc đặt. Khi UAV vào bán kính 1.5 m quanh B (hoặc qua B với cross-track nhỏ), controller dừng và yêu cầu PX4 Hold. Lượt chạy bị chặn nếu UAV đã ở phía sau B theo hướng A→B. Có **Pause · Hold**, **Resume** và **Stop · Hold**. Safety gates Phase 6 vẫn áp dụng; ứng dụng không tự Arm/Takeoff. Không chạy Mission đồng thời.

**Kiểm tra của Codex:** `py_compile` cho các module Python sửa đổi; parse JavaScript bằng Qt `QJSEngine`; đối chiếu 69 tham chiếu `byId` với HTML; `git diff --check` đều đạt. Không chạy unit/mock tests. **Kết quả SITL:** người dùng xác nhận Phase 7 hoàn tất; chi tiết từng bước/kết quả đo không được ghi lại.

**Tiêu chí nghiệm thu Phase 7 (người dùng đã xác nhận hoàn thành trên PX4 SITL):**

1. Khởi động Gazebo/PX4, kết nối ở tab **UAV**, xác nhận SITL và đợi telemetry Fresh/local position OK. Nếu PX4 còn `Yaw estimate error` hoặc cảnh báo preflight/failsafe, không Arm/Takeoff.
2. Arm và Takeoff thủ công ở trang **UAV** chính; dùng độ cao mong muốn ở ô Takeoff. Đợi UAV ổn định.
3. Tab **Setup**: chọn O, chọn hai điểm A/B tạo đoạn ngắn theo hướng bay mong muốn, sao cho B nằm phía trước UAV; xác nhận đoạn đỏ và phương trình đúng. O chỉ đổi hệ tọa độ hiển thị, không đổi hình học điều khiển.
4. Tab **UAV**: xác nhận mục tiêu AGL khớp ô Takeoff, đặt tốc độ ≤0.5 m/s cho lần đầu, nhấn **Bắt đầu bám đường**. Xác nhận Flight Mode `OFFBOARD`, UAV đi về đường AB, `|e_ct|` giảm, độ cao tiến tới/giữ mục tiêu và Q bám trên AB. Khi tới B, xác nhận state `COMPLETED` và mode `HOLD`.
5. Trên đoạn khác, thử Pause/Resume/Stop. Thử thu hồi xác nhận SITL hoặc disconnect khi đang bám; xác nhận vòng điều khiển dừng/ PX4 xử lý failsafe theo cấu hình.

Người dùng xác nhận Phase 7 hoàn thành. Các bước trên ghi lại tiêu chí của phase; không có log chi tiết riêng cho từng thao tác để đối chiếu. Không thử UAV thật.

### Phase 8 — Bám nhiều đoạn · ĐÃ TRIỂN KHAI CODE, CHỜ SITL

**Đã triển khai:** trang Bản đồ chính có tab **Khu vực** (giữ planner hiện tại) và tab **Mission**. Mission đọc `data/polygonal_spiral_trajectories.json` theo area ID, gọi adapter Phase 4 để xác thực schema/equations/continuity rồi xem trước từng đoạn quét và chuyển. Tab có Connect/Disconnect, xác nhận SITL, telemetry, trạng thái lỗi theo mức độ, Arm/Disarm/Takeoff/Hold/RTL/Land qua đúng handlers hiện tại của `UavPage`, cùng Start/Pause/Resume/Stop bám tuyến. MissionPlan `data/waypoints.json` vẫn tách riêng.

Tab **Khu vực** có các công tắc hiển thị hình khu vực, đường quỹ đạo và đường bay UAV. Vệt GPS UAV màu xanh lá nét liền, `weight=2.6`; các lớp quỹ đạo planner/preview/active dùng nét đứt và giữ nguyên màu phân biệt. Giữ toàn bộ điểm đến khi người dùng chủ động xóa vệt. Nút xóa vệt không xóa dữ liệu tuyến đã lưu. Vệt được giữ khi telemetry ngắt; sau reconnect, điểm mới bắt đầu đoạn riêng để không vẽ đường nối qua khoảng mất tín hiệu.

`DroneClient.start_route_tracking()` đổi GPS endpoint sang Local NED theo GPS và local position của telemetry tại Start; không dùng trực tiếp NED cũ ghi trong JSON. Nếu UAV cách điểm đầu tuyến hơn 1.5 m, tạo chặng tiếp cận thẳng từ vị trí GPS hiện tại tới điểm đầu rồi mới vào các đoạn lưu. Chặng này chỉ nằm trong phiên bám và hiện nét vàng đứt trên map. NCTEF tính ở 10 Hz trên đoạn hiện tại; chỉ tăng segment index (không lùi) khi endpoint được chạm hoặc vượt với cross-track trong 1.5 m ở hai chu kỳ liên tiếp. Góc giữa tangent hai đoạn kế tiếp không được vượt 150°. Không còn ngưỡng cross-track 25 m; các safety gate telemetry/SITL/Offboard vẫn giữ nguyên. Dừng và yêu cầu PX4 Hold khi tới cuối. `V_ref` tối đa 5.0 m/s; target AGL chốt theo ô Takeoff lúc Start. Không tự Arm/Takeoff và chỉ dùng SITL đã xác nhận.

**Kiểm tra tĩnh đã chạy:** `py_compile` các module Python mới/sửa, Qt QJSEngine parse `assets/map.js`, đối chiếu ID HTML với các tham chiếu `getElementById`, và `git diff --check`. Không chạy unit/mock tests, không mở GUI tương tác, chưa chạy SITL.

**Bạn kiểm thử trên PX4 SITL:**

1. Tạo/lưu một Polygonal Inward Spiral cho polygon lồi. Trên tab **Khu vực**, xác nhận các đoạn đỏ (quét) và xanh (chuyển); mở **Mission**, kiểm tra area, số đoạn và tổng chiều dài khớp tuyến vừa tạo.
2. Kết nối PX4 SITL, đợi Fresh/local position OK, xác nhận SITL. Kiểm tra preflight; nếu PX4 hiện yaw estimate error hoặc cảnh báo preflight/failsafe, không Arm/Takeoff.
3. Arm và Takeoff thủ công bằng panel Mission hoặc trang UAV; độ cao lấy từ ô Takeoff hiện có. Đợi độ cao ổn định.
4. Bắt đầu với `V_ref ≤ 0.5 m/s`, tuyến ngắn và vị trí UAV cách điểm đầu tuyến rõ ràng hơn 1.5 m. Nhấn **Bắt đầu bám đường**; xác nhận mode `OFFBOARD`, chặng **Tiếp cận** nét vàng đứt đi tới điểm đầu, sau đó progress chuyển tuần tự qua các đoạn lưu, cross-track giảm khi vào tuyến và độ cao giữ quanh target AGL. Xác nhận các đoạn transition cũng được đi qua.
5. Thử **Pause · Hold**, **Resume**, rồi **Stop · Hold** trên tuyến an toàn. Có thể kiểm tra **Disarm** khi UAV đã hạ cánh; hệ thống phải chặn Disarm khi đang bay. Nếu tuyến hoàn tất, phải thấy `COMPLETED` và PX4 `HOLD`. Chỉ thử mất telemetry/disconnect nếu SITL có failsafe đã cấu hình và quan sát được; nếu Stop/Hold không được xác nhận thì không Start lại.

**Chưa đạt phase:** cần người dùng kiểm thử SITL; static checks không thay thế xác nhận bám nhiều đoạn thật. Không thử UAV thật.

### Phase 9 — GUI, log và metrics

**Codex:** bổ sung log CSV có timestamp, source, vị trí/vận tốc, e_ct, segment và setpoint; tính RMS/max/mean error, completion và số lần chuyển đoạn; hiển thị desired/actual velocity và cập nhật README theo workflow Phase 8 đã kiểm thử.

**Bạn kiểm thử:** chạy workflow trên SITL, đối chiếu GUI/map với CSV; xác nhận metrics và trạng thái tracking/failsafe khớp dữ liệu.

### Phase 10 — Checklist sẵn sàng đánh giá UAV thật

**Codex:** sau khi SITL ổn định, viết checklist REAL về nguồn telemetry, origin/frame, giới hạn, interlock và failsafe. REAL không mặc định bật; không tự kết nối hay cất cánh.

**Bạn kiểm thử:** review checklist và xác nhận các điều kiện vận hành. Phase này chỉ chuẩn bị tài liệu; không bay UAV thật.

**Multi-UAV** là hướng phát triển sau, chưa thuộc các phase triển khai đơn UAV ở trên.

### Báo cáo triển khai Phase 4 · 2026-12-14 · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** tạo `trajectory_planning/trajectory_adapter.py` với `PathSegment` và validator cho Polygonal Spiral; thêm `load_area_trajectory()` vào store hiện có; `MapBridge` kiểm tra trước khi lưu và nạp tuyến theo area ID; bản đồ tự nạp tuyến đã lưu khi chọn area và tô đường quét đỏ/đường transition xanh. Equation `y=m*x+b`/`x=c` tiếp tục nằm trong `uav_relative_geometry.equation` của JSON hiện tại. Không sửa planner, không đổi đường dẫn store, không thêm Phase 5 controller hay lệnh bay.

**Frame:** adapter kiểm tra GPS/local XY/UAV-relative, thứ tự, độ dài, tangent, equation và continuity. Đổi `X=East, Y=North` thành NED ngang `North=Y, East=X`; Down=0 biểu thị offset ngang, không phải độ cao UAV. JSON không lưu độ cao; khi thêm điều khiển dọc 3D, target AGL lấy từ `UavPage.takeoff_altitude` và đổi sang NED theo origin dọc đã chọn.

**Kiểm tra tự động:** `.venv/bin/python -m unittest discover -s tests -v` đạt 62 tests, gồm adapter hợp lệ/lỗi, sai area, equation hỏng, dữ liệu không hữu hạn, tuyến đứt, store load đúng area và bridge nạp tuyến. `git diff --check` đạt. Node.js không có trong môi trường nên chưa chạy JS parser. Người dùng sau đó xác nhận đã kiểm tra GUI và Phase 4 ổn.

**Kết quả GUI:** người dùng xác nhận các kiểm tra Phase 4 đạt. Không có thêm chi tiết riêng từng thao tác trong lượt xác nhận; không suy rộng kết quả này sang controller hay bay SITL.

**Tiêu chí đạt tại thời điểm kết thúc Phase 4:** unit tests đạt và người dùng xác nhận GUI Phase 4 ổn. Phase 5 sau đó được triển khai; xem báo cáo Phase 5 bên dưới.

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

### Báo cáo Phase 5 · triển khai 2026-12-14, nghiệm thu 2026-12-15 · HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG

**Đã làm:** tạo package Python độc lập `trajectory_tracking/` gồm model NED, line geometry, NCTEF controller và service. Thêm trang **Bản đồ + Test thuật toán** qua `GUI/tracking_test_page.py`, bridge offline `GUI/tracking_test_bridge.py` và assets `assets/tracking_test.html`/`assets/tracking_test.js`; thêm nút vào `GUI/main_window.py`. Click trên map được đổi GPS→NED qua helper hiện có. JS chỉ gọi bridge và vẽ, không chứa công thức điều khiển. Trang vẽ P/A/B, điểm chiếu Q, AB nét đứt, P–Q, tangent/normal và vận tốc tổng hợp; hai vector thành phần vận tốc chỉ có trong bảng. Không thêm dependency, không dùng DroneClient/MAVSDK, không sửa planner hay trajectory JSON.

**Quy ước:** controller nhận tọa độ NED ngang `(North, East)` mét, đường tổng quát xử lý cả phương ngang/đứng/chéo, projection lên đường thẳng vô hạn, e_ct có dấu theo `n=(-t_E,t_N)`. Dùng `delta_chi=-atan(k_e·e_ct)` không chia `V_ref`, wrap heading, phân rã vector kiểm tra đúng tổng và `v_D=0`. GUI cho chọn gốc O trên bản đồ rồi hiển thị `x=East−East_O`, `y=North−North_O`; phương trình là `y=a*x+b` hoặc `x=c` nếu đường đứng. NCTEF vẫn dùng NED và không phụ thuộc gốc hiển thị. Tốc độ phải dương; gain không âm; A/B trùng hoặc gần trùng và dữ liệu không hữu hạn bị từ chối. Quy tắc target altitude lấy từ `UavPage.takeoff_altitude` (AGL) vẫn áp dụng khi tích hợp điều khiển dọc 3D ở phase sau.

**Kiểm tra:** ban đầu `.venv/bin/python -m unittest discover -s tests -v` đạt **80 tests**, gồm 18 test cho line geometry, controller, service và bridge. Sau cập nhật giao diện, `py_compile`, parse JavaScript bằng QJSEngine và `git diff --check` đạt; unit tests không được chạy lại trong phiên đó. Người dùng sau đó xác nhận toàn bộ tiêu chí nghiệm thu, gồm kiểm tra tự động và GUI, đều đạt; không có log hoặc số lượng test mới trong xác nhận.

**Kết quả người dùng xác nhận:** bảng Q, t/n, V_t·t, V_n·n, V_d và góc hiệu chỉnh đúng; bản đồ chỉ vẽ AB đỏ nét đứt, tangent/normal tại Q và V_d tại UAV; vector thành phần không bị vẽ. Kiểm tra đổi O, dấu e_ct, `|V_d|=V_ref`, tỷ lệ vẽ, đổi tham số, reset kết quả và invalid segment đều đạt. Không cần Gazebo/PX4 và không gửi lệnh UAV.

**Tiêu chí nghiệm thu:** ví dụ mặc định tính được; P ở hai phía đường cho dấu e_ct trái dấu và correction hướng về đường; `|V_d|=V_ref`; vector thành phần cộng lại thành vector mong muốn; tọa độ/phương trình dùng cùng trục x=East/y=North; đổi O chỉ dịch hệ tọa độ; input không để lại kết quả cũ; invalid segment báo lỗi. Người dùng xác nhận toàn bộ tiêu chí và unit tests đều đạt; Phase 5 hoàn thành.

**Giới hạn của Phase 5:** controller offline xử lý một đường tại một thời điểm. Phase 7 sau đó đã thêm telemetry feedback và Offboard cho một đoạn thẳng; vẫn chưa bám Polygonal Spiral nhiều đoạn. Progress/đổi segment và log/metrics nằm ở Phase 8–9.

**Cập nhật giao diện tọa độ:** GUI cho click chọn O; controller inputs giữ NED nội bộ, còn P/A/B/Q hiển thị theo `x=East−East_O`, `y=North−North_O`. Người dùng xác nhận đổi O, phương trình và tọa độ hiển thị đúng.

**Cập nhật bảng và bản đồ:** giữ nguyên luật NCTEF. Bảng hiển thị Q theo gốc O; t/n, V_t·t, V_n·n và V_d theo `(x,y)=(East,North)`. Bản đồ chỉ vẽ AB đỏ nét đứt, tangent xanh dương và normal xanh lá từ Q, cùng V_d tím từ UAV; không vẽ vector thành phần vận tốc. Người dùng xác nhận các tiêu chí này cùng toàn bộ tiêu chí Phase 5 đều đạt.
