# M6 — Bám quỹ đạo liên tục nhiều UAV

**Trạng thái** Đã hoàn thành. Người dùng xác nhận nghiệm thu bám quỹ đạo
liên tục nhiều UAV trên PX4 SITL/Gazebo ngày 2026-12-31.

## Đã làm

- **Bản đồ → Mission** chạy các nhóm Polygonal Spiral đã Generate. Mỗi nhóm
  giữ đoạn thẳng, phần đoạn đã cắt và phương trình cung từ M3. Không dùng các
  điểm lấy mẫu để điều khiển.
- Mỗi worker đổi đầu mút và tâm cung GPS sang hệ NED riêng. Bộ NCTEF hiện có
  tính vận tốc ngang, còn Offboard giữ độ cao nhiệm vụ trên trục Down của UAV.
  Vòng bám cập nhật khoảng 10 Hz. Các worker dùng asyncio loop sẵn có.
- Khối **Mission** bên dưới **Điều khiển thủ công** ở trang Đội UAV cho chỉnh
  độ cao nhiệm vụ AGL, V_ref, k_e và hành động khi hoàn tất theo UAV. Lượt
  đang chạy dùng cấu hình đã chốt khi Start.
  Sau khi người vận hành xác nhận Bắt đầu, worker tự Arm và Takeoff nếu UAV
  đang Disarmed trên mặt đất. Worker chỉ vào Offboard sau khi PX4 báo giữ
  vị trí và telemetry xác nhận độ cao cùng vận tốc đã ổn định gần độ cao
  nhiệm vụ. UAV đã bay và giữ vị trí có thể vào Offboard trực tiếp. Điều
  kiện SITL, System ID, telemetry Fresh, health và preflight vẫn áp dụng.
  Cất cánh tự động yêu cầu PX4 giữ vị trí sau Takeoff
  (`COM_TAKEOFF_ACT=0`, giá trị mặc định của PX4 trong môi trường này).
- Tab Mission báo phần trăm theo chiều dài tìm kiếm, đoạn hiện tại và sai
  lệch ngang. Tiếp cận đầu nhóm chưa tính vào tiến độ. Pause giữ vị trí,
  Resume tiếp tục nhóm, còn RTH kết thúc nhóm dưới dạng gián đoạn.
  Sau khi tới điểm cuối nhóm, bộ bám dừng Offboard và yêu cầu PX4 RTL về
  Home (mặc định), hạ cánh hoặc giữ vị trí theo cấu hình của UAV.
- Sổ nhiệm vụ nhận trạng thái theo mã lượt, nhóm và UAV. Telemetry mất hoặc
  không còn đủ để xác nhận chuyển nhóm sang **Chưa rõ**, giữ tiến độ cuối.
  Khi đã xác nhận hạ cánh và Disarmed, người vận hành có thể đóng lượt
  chưa rõ. Lượt bám toàn tuyến của UAV 1 vẫn có trong mục thu gọn.
- Độ cao và setpoint được giám sát trong lượt. Nhật ký và metrics theo
  experiment cho cả đội thuộc M8.

## File thay đổi chính

- `swarm/tracking_executor.py`, `swarm/mission_coordinator.py` và
  `swarm/waypoint_executor.py` quản lý lượt, tiến độ và điều kiện chuyển
  giữa Waypoints và bám liên tục, kể cả sau khi đội đã hạ cánh.
- `drone/drone_client.py` và `drone/offboard_service.py` nối việc thực thi
  theo UAV, xác nhận chế độ Offboard, dừng setpoint và xử lý lỗi.
- `trajectory_planning/tracking_route.py` chuyển hình học giải tích sang
  payload worker. `GUI/fleet_mission_bridge.py`, `GUI/main_window.py`,
  `GUI/map_mission_bridge.py`, `GUI/uav_page.py`, `assets/map.html` và
  `assets/map.js` nối luồng vào GUI.
- `tests/test_tracking_executor.py` kiểm tra riêng bộ bám và luồng đội.

## Kiểm tra

- 132 bài kiểm tra offline đạt. Ca M6 kiểm tra gửi đúng nhóm và cấu hình,
  hệ NED riêng, cung cong, chuyển đoạn, ngưỡng điểm cuối đoạn ngắn, RTH,
  mất telemetry, khóa Start và thứ tự tự Arm, Takeoff, ổn định, Offboard.
- Kiểm tra Qt ngoài màn hình với WebEngine mô phỏng xác nhận đăng ký
  FleetMissionBridge và hiển thị dữ liệu của ba nhóm. Kiểm tra cú pháp
  JavaScript và liên kết ID HTML đạt.
- Kết quả SITL được ghi theo xác nhận nghiệm thu tổng thể của người dùng
  ngày 2026-12-31. Checklist bên dưới dùng để kiểm thử lại khi cần.

## Checklist kiểm thử lại trên SITL

1. Khởi động Gazebo/PX4 và GUI theo README. Kết nối và xác nhận SITL từng
   UAV. Kiểm tra System ID, telemetry Fresh, Home, local position và preflight.
2. Thử với một UAV trước. Đặt độ cao nhiệm vụ, V_ref và k_e trong Đội UAV.
   Tạo vùng lồi, chọn **Xoắn ốc đa giác offset**, đặt bán kính bo góc và
   **Generate**. Xác nhận có đường thẳng lẫn cung cong trong nhóm.
3. Giữ UAV Disarmed trên mặt đất. Trên **Bản đồ → Mission**, bấm **Bắt đầu**
   và xác nhận. Đạt khi UAV tự Arm, cất cánh đến độ cao nhiệm vụ, ổn định,
   chuyển sang Offboard, bám cả đoạn thẳng lẫn cung rồi RTH ở cuối nhóm.
4. Sau khi UAV hạ cánh và Disarm, lặp lại với cả ba UAV. Kiểm tra đúng màu
   tuyến, đúng UAV, đúng độ cao đã đặt và số liệu tiến độ/sai lệch riêng.
   Đối chiếu nhóm hoàn thành trong **Phân nhiệm vụ**.
5. Trong các lượt SITL riêng, thử Pause/Resume, RTH và mất
   telemetry ở một UAV. Kiểm tra điều khiển độc lập, kết quả Gián đoạn
   hoặc Chưa rõ phù hợp và giữ nguyên tiến độ đã xác nhận.
6. Mở mục **Bám toàn tuyến · UAV 1** hoặc trang **Test NCTEF** để xác nhận
   luồng đơn UAV vẫn hoạt động. Nếu thử lại Waypoints sau lượt M6, chờ cả
   đội hạ cánh và Disarm, rồi Generate phiên bản Waypoints mới.

## Giới hạn và mốc tiếp theo

Các lệnh Offboard được thực thi độc lập. Nếu một worker từ chối vào
Offboard, các UAV đã nhận lệnh có thể tiếp tục bám. Chặng tiếp cận và
chuyển đoạn phải qua giới hạn góc hiện có. M6 chưa điều phối tránh va chạm
hay tuyến RTH giữa các UAV. Nếu cất cánh được nhưng chưa xác nhận ổn định,
worker báo lỗi và chưa mở Offboard. Kiểm tra chế độ PX4 và dùng RTH hoặc
Land từ trang Đội UAV nếu cần. M7 là mốc tiếp theo, phụ trách mô hình lỗi
và tái phân công trên SITL.
