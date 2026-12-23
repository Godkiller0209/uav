# Giao diện planner và trajectory tracker

Tài liệu này phân biệt hình học tuyến của planner với controller NCTEF. Phase
5 triển khai controller cho **một đường thẳng tham chiếu trong mặt phẳng NED**
và trang kiểm thử offline. Phase 7 nối cùng controller vào telemetry PX4 và
Offboard để bám một đoạn AB trên SITL; người dùng đã xác nhận Phase 7 hoàn thành
trên SITL. Phase 8 thêm giao diện Mission trên trang bản đồ chính để bám ordered
Polygonal Spiral segments; người dùng cũng xác nhận Phase 8 hoàn thành trên
SITL. Repository không lưu log chi tiết hay số đo từng lượt.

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
MissionPlan waypoint vẫn là luồng riêng.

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
gate telemetry/SITL/Offboard vẫn giữ nguyên. Đoạn cuối kết thúc bằng Hold.

Độ cao mục tiêu vẫn lấy đúng giá trị `UavPage.takeoff_altitude` (AGL), được chốt
khi Start. `V_ref` tối đa là 5.0 m/s; Offboard thủ công vẫn giới hạn 1.0 m/s.
PX4 có thể áp giới hạn vận tốc cấu hình riêng. Các safety gates Phase 6/7 giữ nguyên;
không tự Arm/Takeoff, không bay khi Mission API đang chạy, và chỉ mở Offboard
sau khi operator xác nhận PX4 SITL. Giao diện chính dùng lại `UavPage` và một
`DroneClient`/async loop duy nhất.

**Trạng thái kiểm tra:** static checks Python/JavaScript/HTML và `git diff
--check` đã được ghi nhận khi triển khai. Người dùng hiện xác nhận đã kiểm thử
Phase 8 trên PX4 SITL và phase đạt; chi tiết từng tiêu chí/kết quả đo không được
lưu trong repository. Không có kết quả mới về unit/mock tests trong lần xác nhận.

## Tích hợp quỹ đạo trong các phase sau

Phase 4 adapter xác thực từng line trong
`data/polygonal_spiral_trajectories.json`, giữ nguyên equation nguồn và tạo
`PathSegment` trong bộ nhớ. Planner dùng X=East/Y=North; adapter đổi thành NED
ngang với North=Y, East=X. Down bằng 0 ở đây chỉ biểu diễn offset ngang. Phase 8
dùng GPS endpoint nguồn từ từng segment, rồi đổi sang local NED telemetry của
phiên bay hiện tại trước khi điều khiển.

Độ cao mục tiêu vẫn lấy đúng giá trị `UavPage.takeoff_altitude` (AGL), không
thêm ô cấu hình riêng và không dùng elevation/AMSL của Gazebo làm độ cao
Takeoff. MAVSDK Local NED có Down dương hướng xuống; Phase 7 đổi mục tiêu AGL
sang local Down theo `Down_target = current_down + current_relative_altitude
- target_altitude_agl`. Feedback độ cao thực tế lấy từ `relative_altitude_m`.
NCTEF Phase 5 đặt `v_D=0` và không điều khiển độ cao. Phase 7 giữ độ cao bằng
setpoint vị trí Down của Offboard trong khi NCTEF điều khiển chuyển động ngang.

Các segment sau khi clip có thể rời nhau. Không đặt endpoint rời nhau thành
hai mẫu liền kề trên timeline nếu chưa tạo/kiểm tra connector an toàn. Planner
hiện chỉ xuất hình học XY/GPS và chưa xuất tham chiếu vận tốc, gia tốc, độ cao
hoặc thời gian. Planner vẫn độc lập với tracker để sau này có thể thay luật
điều khiển mà không viết lại planner.
