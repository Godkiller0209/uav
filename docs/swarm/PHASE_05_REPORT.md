# M5 — Waypoint Mission nhiều UAV

**Trạng thái** Đã hoàn thành. Người dùng xác nhận nghiệm thu Waypoint Mission
nhiều UAV trên PX4 SITL/Gazebo ngày 2026-12-31.

## Đã làm

- Bản đồ có hai tab **Khu vực** và **Mission**. Khu vực đặt các thao tác tạo
  tuyến và kết quả ở trên, tùy chọn lớp bản đồ và tọa độ trong mục thu gọn.
- Tab Mission Waypoints hiển thị nhóm, phiên bản tuyến, từng UAV, upload,
  tiến độ waypoint và lỗi. Có nút **Upload** và **Bắt đầu** ngay cạnh bản đồ.
- **Đội UAV → Mission → Nhóm được giao** là nơi đặt độ cao AGL, tốc độ và hành
  động kết thúc riêng cho từng UAV. Điều khiển thủ công, URI kết nối và xác
  nhận SITL nằm trên trang Đội UAV.
- Upload kiểm tra tuyến, footprint, trạng thái đội và cấu hình. Coordinator
  ghi phân công nếu cần. Mỗi worker tạo và gửi MissionPlan riêng từ các
  waypoint gốc của nhóm. Start yêu cầu mọi UAV đã upload thành công và cấu
  hình còn khớp, sau đó mở hộp xác nhận.
- Worker tái sử dụng kiểm tra kết nối, System ID, telemetry, GPS, Home,
  preflight, failsafe, multicopter và trạng thái trên mặt đất. Lệnh bay chạy
  trên asyncio loop sẵn có của từng UAV. PX4 thực thi Waypoint Mission.
- Trước khi Arm cho lượt mới, worker đặt mục hiện tại về waypoint đầu và
  kiểm tra PX4 báo `0/tổng số waypoint`. Sau Start, chỉ ghi tiến độ khi
  telemetry xác nhận UAV đã rời mặt đất trong chế độ Mission.
- Nếu preflight đổi trạng thái trong lúc đặt lại waypoint đầu, worker chờ
  tối đa 4 giây ngay trước Arm. Nếu PX4 vẫn chưa đạt hoặc thiếu bản tin còn
  mới, worker báo nguyên nhân cho UAV đó và không gửi Arm.
- Pause, Resume và RTH làm việc theo từng UAV. Khi PX4 chấp nhận RTH, UAV
  bỏ tuyến, quay về Home và nhóm ghi **Gián đoạn**, giữ tiến độ đã xác nhận.
  Sự kiện gắn với mã lượt,
  nhóm và UAV. Tiến độ hết waypoint cần thêm xác nhận Mission đã hoàn tất.
  Mất quan sát chuyển nhóm sang **Chưa rõ**. Có thể đóng lượt gián đoạn sau
  khi kết nối lại và worker xác nhận UAV đã hạ cánh, Disarmed.
- Sau khi cả đội hoàn thành và telemetry xác nhận đã hạ cánh, Disarmed, có
  thể Generate và Upload phiên bản tuyến mới trong cùng phiên SITL kể cả khi
  PX4 còn hiển thị Mission hoặc RTL. Offboard và Termination vẫn chặn Upload.
- Bám quỹ đạo Polygonal Spiral đơn UAV 1 vẫn truy cập được trong tab Mission
  khi chọn thuật toán tương ứng. Bám quỹ đạo nhiều UAV thuộc M6.

## File đổi

- `swarm/waypoint_executor.py` tạo định nghĩa nhóm, điều phối lệnh và ghi sự
  kiện vào Coordinator.
- `drone/drone_client.py` bổ sung đường gửi lệnh có mã lượt cho Mission nhóm.
- `GUI/fleet_mission_bridge.py`, `GUI/main_window.py` và `GUI/map_bridge.py`
  nối tab Mission với executor và khóa sửa tuyến khi lượt còn hoạt động.
- `assets/map.html`, `assets/map.js` cập nhật hai tab bên phải bản đồ.
- `tests/test_waypoint_executor.py` kiểm tra routing, điều kiện Upload/Start,
  tiến độ, lệnh theo UAV và mất kết nối.

## Kiểm tra và kết quả

- Bộ kiểm tra offline có 118 bài đạt. Ca hai lượt liên tiếp cập nhật cả
  Fleet và Coordinator với trạng thái Disarmed/Mặt đất nhưng vẫn giữ nhãn
  Mission/RTL, sau đó xác nhận từng worker nhận Start cho phiên bản mới.
  Các ca hồi quy M5 xác nhận worker đặt
  lại waypoint đầu trước Arm, chặn Arm khi PX4 vẫn báo mục cũ, và không ghi
  Mission đang chạy nếu PX4 chuyển RTL khi UAV còn ở mặt đất.
- Kiểm tra Qt ngoài màn hình với WebEngine mô phỏng xác nhận bridge được
  đăng ký và Upload bị khóa khi chưa có tuyến. Lúc mở cửa sổ không UAV nào
  tự kết nối.
- Kiểm tra tĩnh ID của HTML và JavaScript và `git diff --check` đạt.
- Log SITL trước bản sửa ghi nhận UAV 2 và 3 chuyển trực tiếp sang RTL ở mục
  cuối khi Start. Worker đã được cập nhật để xác nhận waypoint đầu trước Arm.
- Kết quả nghiệm thu SITL được ghi theo xác nhận tổng thể của người dùng ngày
  2026-12-31. Các mục bên dưới dùng để kiểm thử lại khi cần.

## Checklist kiểm thử lại trên SITL

1. Mở đội SITL. Vào Đội UAV, kết nối và xác nhận SITL cho từng UAV.
   Kiểm tra GPS, Home, preflight và trạng thái Landed, Disarmed.
2. Đặt thông số từng nhóm trong Mission của từng UAV. Sang **Bản đồ → Khu
   vực**, chọn Waypoints và **Tạo tuyến**.
3. Mở **Mission** trên bản đồ và bấm **Upload**. Mỗi UAV phải báo **Đã
   upload** cho đúng nhóm. Kiểm tra Start vẫn khóa nếu một UAV mất kết nối
   hoặc đổi cấu hình sau upload.
4. Khi đủ điều kiện, bấm **Bắt đầu**, xem danh sách UAV và xác nhận. Đối
   chiếu từng marker đang bám nhóm của nó và số waypoint ở thẻ tương ứng.
5. Thử Pause/Resume của một UAV. Trong lượt riêng, bấm RTH trên thẻ một UAV,
   xác nhận chiếc đó bỏ tuyến, về Home và nhóm báo **Gián đoạn**. Kiểm tra
   các nhóm còn lại cập nhật độc lập trên Mission và Phân nhiệm vụ.
6. Kiểm tra hoàn tất tuyến và hành động kết thúc theo từng UAV. Thử mất kết
   nối trong một lượt riêng để xác nhận nhóm chuyển **Chưa rõ**.

## Giới hạn và mốc tiếp theo

Upload/Start qua các autopilot là các yêu cầu độc lập. Nếu một Start bị từ
chối sau khi các UAV khác đã bắt đầu, tiếp tục theo dõi từng UAV và dùng nút
RTH riêng khi cần. Kế hoạch chưa điều phối cất cánh và tránh va chạm giữa
các nhóm. Cần kiểm tra riêng các chặng tiếp cận, điểm ranh giới chung và đường
RTL khi nghiệm thu SITL. M6 phụ trách bám quỹ đạo liên tục nhiều UAV.
