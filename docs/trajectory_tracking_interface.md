# Giao diện planner và trajectory tracker

Tài liệu này phân biệt hình học tuyến của planner với controller NCTEF. Phase
5 triển khai controller cho **một đường thẳng tham chiếu trong mặt phẳng NED**
và trang kiểm thử offline. Phase 7 nối cùng controller vào telemetry PX4 và
Offboard để bám một đoạn AB trên SITL; người dùng đã xác nhận Phase 7 hoàn thành
trên SITL. Phase 8 thêm giao diện Mission trên trang bản đồ chính để bám ordered
Polygonal Spiral segments; người dùng cũng xác nhận Phase 8 hoàn thành trên
SITL. Repository không commit log runtime hoặc số đo từng lượt; dữ liệu runtime
được lưu cục bộ trong `data/flight_logs.db`.

## NCTEF Phase 5

Package Python độc lập nằm trong `trajectory_tracking/`:

- `models/tracking_data.py`: `NEDPoint`, `TrackingInput`, `TrackingOutput` và
  `LineEquation`, dùng mét, m/s, radian và gain m⁻¹.
- `geometry/line_geometry.py`: đường thẳng vô hạn qua A/B, tangent/normal,
  heading, hình chiếu UAV lên đường và signed cross-track error.
- `controllers/nonlinear_cross_track.py`: luật NCTEF thuần Python.
- `services/tracking_service.py`: interface nhận mapping và trả kết quả hợp lệ
  hoặc lỗi có cấu trúc.

Vị trí đầu vào là `north_m/east_m`; không đưa altitude vào controller phẳng.
Điểm chiếu tính trên **đường thẳng vô hạn**, do đó tham số hình chiếu `s` có
thể nhỏ hơn 0 hoặc lớn hơn 1. Quy ước và công thức:

```text
d = B - A
L = hypot(d_N, d_E)                 # L phải lớn hơn ngưỡng tối thiểu
t = (d_N/L, d_E/L)
n = (-t_E, t_N)
G = A + ((P-A)·t)t
e_ct = (P-A)·n
chi_path = atan2(t_E, t_N)
delta_chi = -atan(k_e * e_ct)
chi_d = wrap_pi(chi_path + delta_chi)
v_N = V_ref*cos(chi_d)
v_E = V_ref*sin(chi_d)
v_D = 0
V_tangent = V_ref*cos(delta_chi)
V_normal = V_ref*sin(delta_chi)
```

Đường tổng quát lưu dưới dạng `normal_north*N + normal_east*E + constant = 0`,
nên không có ngoại lệ riêng cho đường đứng. Đường có độ dài bằng 0/quá nhỏ,
tọa độ không hữu hạn, tốc độ không dương và gain âm đều bị từ chối. Vận tốc
tangent/normal phân rã thành vector N/E cùng tổng với vận tốc mong muốn; tốc
độ ngang bằng `V_ref`.

## GUI kiểm thử offline

`GUI/tracking_test_page.py` mở trang **Bản đồ + Test thuật toán**. Trang dùng
`GUI/tracking_test_bridge.py` và `assets/tracking_test.html` /
`assets/tracking_test.js`. Bridge đổi điểm GPS click trên bản đồ sang local
NED bằng `trajectory_planning.coordinate_transform`; controller chỉ nhận N/E
theo mét. JavaScript không tính công thức điều khiển, chỉ nhập liệu, gọi
bridge và hiển thị phản hồi.

Chọn gốc O, vị trí UAV/P và hai điểm A/B trên bản đồ, hoặc chọn **Load Example**
(tự đặt O ở tâm bản đồ), rồi bấm **Run Algorithm**. Bản đồ hiển thị O/P/A/B/Q,
đường AB đỏ nét đứt, đoạn vuông góc P–Q, tangent xanh dương và normal xanh lá
bắt đầu ở Q, cùng vận tốc tổng hợp màu tím bắt đầu ở UAV. Hai thành phần vận
tốc tangent/normal chỉ hiện dưới dạng `(x,y)` trong bảng, không vẽ thành vector.
Tỷ lệ vẽ chỉ đổi chiều dài mũi tên V_d; không thay đổi vận tốc trong kết quả.
Đổi input sẽ xóa kết quả cũ.
**Reset Result** giữ các điểm đầu vào; các nút xóa UAV, A/B hoặc toàn bộ hoạt
động riêng.

Phương trình AB trên GUI dùng hệ Descartes có gốc O do người dùng click trên
bản đồ: `x = East − East_O`, `y = North − North_O`; O có tọa độ `(0,0)`, còn
UAV/P và điểm chiếu Q được hiển thị theo tọa độ `(x,y)` tương đối với O.
Vector hiển thị dạng `(x,y)=(East,North)`; vector không tịnh tiến theo O. Đường
không đứng hiển thị `y = a*x + b`; đường đứng hiển thị `x = c` vì không thể biểu diễn bằng
slope-intercept. Phương trình tham số cũng dùng cùng gốc O. Hình học và
controller lõi vẫn dùng Local NED `(North, East)`; phép đổi trục/gốc này chỉ
dùng để hiển thị tọa độ và phương trình trong GUI.

Tab **Setup** giữ nguyên chức năng kiểm thử offline và không cần `DroneClient`,
MAVSDK, Arm hay Takeoff. Tab **UAV** dùng trong Phase 7 chia sẻ `DroneClient`
của trang UAV, yêu cầu xác nhận SITL và UAV đã Armed/In-air thủ công; tab này
dùng telemetry local NED làm feedback và gửi vận tốc ngang bằng MAVSDK Offboard.
Nó không tự Arm/Takeoff và không dùng Mission API.

## Bám nhiều đoạn Polygonal Spiral · Phase 8

Trang bản đồ chính có tab **Khu vực** giữ planner hiện tại và tab **Mission**.
`GUI/map_mission_bridge.py` nạp `data/polygonal_spiral_trajectories.json` theo
area ID, gọi adapter Phase 4 để xác thực trước khi hiển thị hoặc gửi route.
Trên map chính, toàn bộ quỹ đạo tham chiếu dùng Amber `#F59E0B` nét đứt; vệt
GPS thực tế dùng Emerald `#10B981` nét liền; marker UAV dùng Cyan `#06B6D4`
với vòng pulse 1.8 giây. Không có overlay riêng cho segment đang bám.

### Chế độ Waypoints Mission dùng cùng hình học

Trên trang Bản đồ, lựa chọn **Waypoints** dùng cùng planner Polygonal Spiral
Offset với chế độ NCTEF. Người dùng nhập cạnh `n` của vùng phủ camera hình
vuông; planner dùng `n` làm khoảng cách giữa các lớp offset và bộ lấy mẫu dùng
`n` làm khoảng cách waypoint tối đa dọc tuyến. Waypoints không bo góc. Bộ lấy
mẫu biến các đoạn line analytic thành GPS waypoint; các điểm được lưu
trong `data/waypoints.json`. Hình học nguồn được lưu cùng area trong
`data/polygonal_spiral_trajectories.json`, nên hai chế độ có cùng tuyến tham
chiếu. PX4 Mission API nhận danh sách waypoint rồi tự thực hiện Mission; chế
độ continuous vẫn dùng NCTEF 10 Hz và Offboard. Để hình học góc gấp trùng
nhau, đặt bán kính bo `R = 0` ở chế độ continuous.

Khi hoàn tất Waypoints Mission, đổi sang Polygonal Spiral chỉ sau khi telemetry
Fresh xác nhận UAV Disarmed và Landed. Việc đổi thuật toán xóa tuyến Waypoints
và vệt GPS khỏi map, xóa route khu vực hiện tại khỏi `data/waypoints.json` và
xóa quỹ đạo analytic của khu vực đó khỏi `data/polygonal_spiral_trajectories.json`.
Polygon tìm kiếm và flight log vẫn được giữ. Generate lại để tạo tuyến cho chế
độ đang chọn; nếu muốn chạy Waypoints sau đó, Generate Waypoints lại.

Tab Mission đổi panel theo lựa chọn ở tab Khu vực. Waypoints cho phép cấu hình
độ cao AGL, tốc độ, ngưỡng cảnh báo khoảng cách waypoint đầu và hành động kết
thúc. Người dùng chỉ cần Load rồi Start; Start tự Build/Create Plan/Validate/
Upload, hỏi xác nhận, sau đó yêu cầu PX4 Arm, cất cánh và chạy Mission qua
`UavPage`/`DroneClient` hiện có. UAV cần ở mặt đất, telemetry Fresh và SITL
được xác nhận. Ngưỡng cách waypoint đầu chỉ phát cảnh báo để kiểm tra tuyến,
không tự chặn Start. Polygonal Spiral tiếp tục hiển thị điều khiển NCTEF/
Offboard. Tọa độ và thứ tự waypoint là rời rạc, nên sai số thực tế và
đường bay PX4 có thể khác continuous mode, nhất là khi khoảng cách lấy mẫu
lớn hoặc ở cung bo. Phần tích hợp mới chưa có kết quả nghiệm thu SITL.

`DroneClient.start_route_tracking()` nhận GPS endpoints theo thứ tự đã kiểm tra,
chiếu mỗi endpoint sang Local NED bằng GPS UAV và local position mới nhất lúc
Start. Nó không dùng NED offset cũ từ thời điểm sinh tuyến. Nếu vị trí hiện tại
cách điểm đầu tuyến hơn 1.5 m, phiên bám thêm một chặng tiếp cận thẳng từ GPS
hiện tại tới endpoint đầu tiên; chặng này chỉ tồn tại trong lượt bám, không
được ghi vào JSON và không có đường highlight riêng trên map. Khi tới điểm đầu,
controller chuyển sang các đoạn lưu.

NCTEF 10 Hz điều khiển segment hiện tại; endpoint được chấp nhận khi UAV trong
1.5 m hoặc đã qua endpoint với cross-track không quá 1.5 m, đủ hai chu kỳ liên
tiếp. Segment index chỉ tăng. Góc hướng giữa hai segment kế tiếp tối đa 150°.
Không còn ngưỡng cross-track 25 m để chặn Start hoặc dừng phiên; các safety
gate telemetry/SITL/Offboard vẫn giữ nguyên.

Planner có tùy chọn bo góc bằng các segment `circular_arc` analytic. JSON lưu
tâm, bán kính, góc đầu/góc quét và phương trình
`x(t)=cx+R cos(θ0+Δθt)`, `y(t)=cy+R sin(θ0+Δθt)`, `0≤t≤1`; không lưu mẫu rời
rạc. Tracker tìm điểm chiếu Q trên cung hữu hạn và tính e_ct theo pháp tuyến
được dựng từ tangent tại Q, sau đó dùng cùng NCTEF. Độ lớn vận tốc đặt bằng
`V_ref` trên cả line và cung; hướng vận tốc vẫn do tangent và sai lệch ngang
quyết định. Map lấy mẫu mỗi khoảng tối đa xấp xỉ 0.5 m chỉ để vẽ.

Phần bổ sung cho lớp offset cuối: thay vì quét khép kín, planner dừng đường bao tại
điểm N tìm bằng tia theo cùng quy tắc hình học dùng cho điểm chuyển lớp. Tia
tham chiếu được lấy từ cạnh lớp cuối và kéo từ trọng tâm ra biên. Sau đó planner
thêm một `terminal_transition` thẳng từ N tới trọng tâm diện tích của polygon
offset cuối. Adapter xác thực endpoint trọng tâm và điểm bắt đầu trên biên;
Mission bridge đưa segment cuối vào cùng danh sách route nên NCTEF bám nó theo
luật endpoint hiện có. Khi endpoint cuối được xác nhận, app dừng Offboard và
yêu cầu PX4 RTL về Home. Flight chuyển `RETURNING` và tiếp tục ghi telemetry
đến khi xác nhận hạ cánh rồi thành `RTH_COMPLETED`. Stop/Hold giữa tuyến vẫn
dừng bám và giữ vị trí. Tuyến được sinh trước thay đổi hình học vẫn xem trước
được nhưng cần tạo lại ở tab Khu vực trước khi Start.

Độ cao mục tiêu bám quỹ đạo lấy từ ô **Độ cao bám quỹ đạo AGL** trong tab
Mission, được chốt khi Start; giá trị độc lập với `UavPage.takeoff_altitude`,
là ô độ cao dành cho Takeoff thủ công. `V_ref` mặc định 2.5 m/s và tối đa là
5.0 m/s; Offboard thủ công vẫn giới hạn 1.0 m/s. Thẻ **Độ cao thực hiện nhiệm
vụ** hiển thị target của thuật toán đang chọn; telemetry **Độ cao tương đối**
hiển thị số đo hiện tại.
PX4 có thể áp giới hạn vận tốc cấu hình riêng. Các safety gates Phase 6/7 giữ nguyên;
không tự Arm/Takeoff, không bay khi Mission API đang chạy, và chỉ mở Offboard
sau khi operator xác nhận PX4 SITL. Giao diện chính dùng lại `UavPage` và một
`DroneClient`/async loop duy nhất.

**Trạng thái kiểm tra:** `py_compile` cho các module Python liên quan,
`git diff --check` và parse cú pháp `assets/map.js` bằng Qt QJSEngine đều đạt.
Không chạy unit tests trong lượt này; chưa có kết quả SITL. Người dùng đã nghiệm
thu luồng Phase 8 gốc trên PX4 SITL, nhưng phần bổ sung `terminal_transition`
và `circular_arc` chưa được nghiệm thu.

## Flight logging và Performance Analysis · Phase 9

Mỗi lần bám Polygonal Spiral hoặc Waypoints Mission được bắt đầu hợp lệ trên
trang Bản đồ tạo một Flight ID mới trong `data/flight_logs.db`. Bảng `flights`
có `algorithm` để phân biệt `trajectory_tracking` và `waypoints`; khi mở DB cũ,
ứng dụng tự thêm cột này và gán các flight cũ thành `trajectory_tracking`.
SQLite còn có `flight_samples` (timestamp UTC/elapsed time) và `flight_events`
(Start, Pause/Resume, RTL và kết thúc).

Samples chung lưu vị trí Local NED, vận tốc đặt/thực tế, speed, cross-track,
segment, progress, controller state và mission state. NCTEF lấy desired values
từ output controller; Waypoints lấy tốc độ đặt từ Mission config, còn actual
values đến từ PX4 telemetry. Với Waypoints, cross-track là khoảng cách có dấu
tới đoạn tuyến hiện do PX4 thực hiện, waypoint hiện tại là `segment_index`.
Chặng tiếp cận continuous route có `segment_index=NULL`, vì không thuộc các
segment đã lưu trong route.

`FlightLogger` nhận lệnh qua queue và ghi SQLite trên thread riêng, gom mẫu
theo batch; MAVSDK tracking loop chỉ đưa mẫu vào queue. Khi NCTEF hoạt động,
mẫu được phát khoảng 10 Hz. Performance Analysis poll khoảng 2 Hz, tải samples
tăng dần cho tab đang chọn, để lịch sử dài của các tab khác không bị nạp liên
tục. Database được khởi tạo từ đường dẫn dựa trên `__file__`, không dựa vào
thư mục terminal; SQLite connections được đóng sau mỗi operation.

`PerformanceAccumulator` tính RMS CTE, max absolute CTE và mean absolute CTE
trên các sample CTE hợp lệ; completion là tiến độ lớn nhất đã quan sát; segment
transitions chỉ đếm thay đổi giữa các segment route; duration lấy elapsed time
đến khi flight kết thúc. Time within tolerance dùng tỷ lệ khoảng thời gian có
CTE hợp lệ nằm trong ±1.5 m. Nếu chưa có đủ mẫu, card hiển thị `N/A`.

Trang `GUI/performance_analysis_page.py` có tab riêng từng Flight với nhãn
`Flight N (Waypoints)` hoặc `Flight N (Bám quỹ đạo)`, metric cards, biểu đồ
desired/actual speed và CTE với e=0/±1.5 m, tooltip, zoom và xóa Flight đã kết
thúc. Với Waypoints, tên biểu đồ CTE ghi rõ sai lệch đo tới đoạn waypoint hiện
tại. Xóa dùng SQLite foreign-key cascade cho đúng Flight, samples và events;
Flight RUNNING/PAUSED/RETURNING/LANDING bị chặn xóa. Khi app khởi động lại, các
record còn active được chuyển `INTERRUPTED` vì không thể khẳng định trạng thái
landing sau khi process đã dừng.

Khi operator yêu cầu RTL hoặc PX4 telemetry báo mode Return, flight chuyển
`RETURNING` và log tiếp tục nhận actual NED telemetry đến khi `in_air=False`;
chỉ khi đó mới kết thúc `RTH_COMPLETED`. Mất kết nối trước xác nhận landing
kết thúc flight với trạng thái `INTERRUPTED`, không được xem như RTH thành công.
Pause giữ flight ở
`PAUSED`; Resume trả lại `RUNNING`; Stop Waypoints gọi Mission Pause rồi PX4
Hold và kết thúc `STOPPED`. Hoàn tất Waypoints bằng RTL ghi trạng thái
`RETURNING` đến khi telemetry xác nhận hạ cánh rồi kết thúc `RTH_COMPLETED`.

**Tình trạng Phase 9:** source đã triển khai nhưng chưa có GUI/SITL acceptance
run. Dùng workflow ở README để xác nhận cập nhật live, RTH đến landing, tách
hai Flight, xóa riêng và giữ lịch sử sau khi mở lại ứng dụng.

## Tích hợp quỹ đạo trong các phase sau

Phase 4 adapter xác thực từng line trong
`data/polygonal_spiral_trajectories.json`, giữ nguyên equation nguồn và tạo
`PathSegment` trong bộ nhớ. Planner dùng X=East/Y=North; adapter đổi thành NED
ngang với North=Y, East=X. Down bằng 0 ở đây chỉ biểu diễn offset ngang. Phase 8
dùng GPS endpoint nguồn từ từng segment, rồi đổi sang local NED telemetry của
phiên bay hiện tại trước khi điều khiển.

Độ cao mục tiêu lấy từ ô **Độ cao bám quỹ đạo AGL** riêng trên Mission, không
dùng ô `UavPage.takeoff_altitude` dành cho Takeoff thủ công và không dùng
elevation/AMSL của Gazebo làm độ cao nhiệm vụ. MAVSDK Local NED có Down dương
hướng xuống; Phase 7 đổi mục tiêu AGL
sang local Down theo `Down_target = current_down + current_relative_altitude
- target_altitude_agl`. Feedback độ cao thực tế lấy từ `relative_altitude_m`.
NCTEF Phase 5 đặt `v_D=0` và không điều khiển độ cao. Phase 7 giữ độ cao bằng
setpoint vị trí Down của Offboard trong khi NCTEF điều khiển chuyển động ngang.

Các segment sau khi clip có thể rời nhau. Không đặt endpoint rời nhau thành
hai mẫu liền kề trên timeline nếu chưa tạo/kiểm tra connector an toàn. Planner
hiện chỉ xuất hình học XY/GPS và chưa xuất tham chiếu vận tốc, gia tốc, độ cao
hoặc thời gian. Planner vẫn độc lập với tracker để sau này có thể thay luật
điều khiển mà không viết lại planner.
