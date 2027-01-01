# M8 — Nhật ký và đo hiệu suất đội UAV

**Trạng thái** Đã triển khai, kiểm tra offline và chờ nghiệm thu PX4 SITL/Gazebo.

## Đã làm

- **Phân tích → Đội UAV** đọc lại lượt Waypoints và Bám quỹ đạo. Có tổng
  quan đội, bảng UAV, chi tiết vận tốc và sai lệch ngang, phân công theo
  phiên bản, mốc tái phân công và nhật ký sự kiện. Dùng **Làm mới** để đọc
  dữ liệu mới nhất. Tab **Chuyến bay đơn** hiển thị lịch sử Flight cũ.
- Dùng chung `data/flight_logs.db`. Hai bảng mới `fleet_runs` và
  `fleet_records` chứa lượt đội và các bản ghi có thời gian, UAV, nhóm,
  phiên bản tuyến và mã thực thi. Lượt tạo khi Start được sổ nhiệm vụ
  chấp nhận. Mốc đầu lịch sử Waypoints bao gồm Upload của phương án đã
  Start. Mỗi lần Start sau tái phân công có mã thực thi riêng trong cùng
  lượt đội. Mã experiment mặc định bằng mã lượt đội, sẵn cho phân nhóm
  thí nghiệm ở M9. Kịch bản đổi thành `recovery` khi có tái phân công.
- Ghi thông số riêng từng UAV, dữ liệu hình học, tiến độ có xác nhận, GPS,
  NED, pin, mode, thay đổi kết nối, cảnh báo PX4, lệnh và phản hồi worker.
  Ghi thời gian Hold, lập lại tuyến, chuẩn bị hoặc Upload, và Start.
  Các bản ghi ghi xuống SQLite theo lô trên luồng logger hiện có. Lượt
  dở khi đóng hoặc mở lại GUI được ghi gián đoạn.
- CSV UTF-8 có tiêu đề cột và định danh dùng để lọc. Mỗi dòng là một
  bản ghi. Cột `data_json` giữ chi tiết và dòng `metrics` cuối chứa tổng
  hợp của đúng snapshot đang mở. Lựa chọn footprint trên GUI được ghi
  trong metrics xuất ra.

## Cách tính và giới hạn số đo

| Chỉ số | Nguồn và cách tính |
|---|---|
| Quãng đường bay | Cộng khoảng cách ngang giữa các mẫu GPS mới, Fresh và đang bay. Bỏ qua khoảng đứt dữ liệu hoặc cặp mẫu cách nhau quá 2 giây. Tách chặng khi hai mẫu liên tiếp cùng pha đã biết. |
| Hoàn thành tuyến | Waypoints đếm số waypoint gốc đã xác nhận một lần. Bám liên tục hợp các phần đoạn thẳng đã xác nhận và các cung hoàn tất trên tuyến gốc. |
| RMS sai lệch ngang | Bám liên tục dùng tín hiệu bộ bám trong đoạn tìm kiếm. Waypoints tính từ GPS đến cạnh mục tiêu nếu biết cạnh và hình chiếu nằm trên cạnh. |
| Tải được giao | So sánh chiều dài từng UAV, độ chênh cực đại và độ lệch chuẩn theo phiên bản tuyến. Quãng đường tiếp cận được lưu riêng. |
| Độ phủ và chồng lấp | Ước tính bằng lưới trong polygon với footprint vuông trục Đông–Bắc tại mẫu GPS tìm kiếm. Độ chồng lấp là phần vùng quan sát bởi ít nhất hai UAV. Dùng cạnh footprint đã lưu của Waypoints hoặc nhập cạnh cùng đơn vị mét trong trang Phân tích. Lấy mẫu thưa hoặc mất dữ liệu làm thiếu phần quan sát. |
| Pin và năng lượng | Dùng telemetry pin còn mới. Điện năng là tích phân điện áp nhân dòng điện trong các khoảng có mẫu hợp lệ. Giá trị chỉ đại diện cho phần có quan sát. |
| Tái phân công và CPU | Dùng đồng hồ monotonic cho thời gian các bước. Wall time và CPU tiến trình được đo quanh thao tác lập lại tuyến. CPU bao gồm công việc đồng thời trong tiến trình. |
| Tải truyền thông | Đếm yêu cầu nhóm gửi tới worker, kích thước payload ứng dụng đã đo và số lần worker cập nhật setpoint qua SDK. Số byte MAVLink thực tế hiển thị thiếu dữ liệu vì chưa có đo ở đường truyền. |

Ô thiếu dữ liệu hiện rõ trên GUI và để trống khi xuất CSV. Chỉ số từ các
mẫu quan sát cần đọc cùng số khoảng telemetry thiếu. Footprint là mô hình
ước tính, còn phần trăm tuyến cho biết mức thực hiện nhiệm vụ theo tiến độ.

## File đổi

- `flight_logging/fleet_database.py`, `fleet_archive.py`, `fleet_metrics.py`
  và `flight_logger.py` lưu và đọc dữ liệu, tính metrics và xuất CSV.
- `swarm/mission_coordinator.py`, hai executor và `recovery_coordinator.py`
  cung cấp phiên bản tuyến, tiến độ, sự kiện và thời gian lập kế hoạch.
- `drone/drone_client.py`, `vehicle_state.py` và `offboard_service.py`
  cung cấp dấu thời gian GPS, số đo pin và bộ đếm cập nhật setpoint.
- `GUI/main_window.py`, `map_bridge.py`, `fleet_analysis_page.py` và
  `performance_analysis_page.py` nối dữ liệu và giao diện.
- `tests/test_fleet_archive.py` kiểm thử đường ghi đọc SQLite, cùng lượt
  qua hai phiên bản, hoàn thành tuyến, giữ lịch sử Flight, GPS gián đoạn,
  năng lượng, độ phủ, CTE và xuất CSV.

## Kết quả kiểm tra

- 152 bài kiểm tra offline đạt. Kiểm tra Qt ngoài màn hình đã đọc và hiển
  thị lượt từ cơ sở dữ liệu tạm. `git diff --check` đạt.
- Gazebo Transport trong workspace báo lỗi `getifaddrs` khi liệt kê topic.
  Nghiệm thu bay SITL đang chờ.

## Kiểm thử và tiêu chí đạt

1. Chạy ba UAV bằng launcher SITL hiện có. Kết nối cả ba và chạy một
   Mission Waypoints từ **Bản đồ → Mission**. Bấm **RTH** một UAV giữa lượt.
   Sau khi cả đội kết thúc, mở **Phân tích → Đội UAV** và bấm **Làm mới**.
2. Kiểm tra một lượt có đủ ba UAV và hiển thị hai phiên bản phân công. Trong
   tab **Tái phân công** và **Nhật ký**, đối chiếu các mốc Hold, Upload,
   Start và kết quả. Tab chi tiết cho xem quãng đường từng pha khi có dữ liệu.
3. Lặp lại với Bám quỹ đạo liên tục. Kiểm tra thuật toán, mã lượt, các mẫu CTE
   và số lần cập nhật setpoint nằm trong đúng hồ sơ. Nhập cùng một footprint
   nếu muốn đối chiếu độ phủ ước tính giữa hai phương pháp.
4. Kiểm thử mất telemetry trong SITL. Kiểm tra nhật ký ghi khoảng thiếu và
   đường tính quãng đường bỏ qua khoảng mất mẫu. Tải CSV, lọc theo mã lượt,
   UAV và phiên bản, đối chiếu số liệu với dòng tổng hợp cuối.
5. Mở lại GUI, chọn đúng lượt cũ và kiểm tra dữ liệu vẫn đọc được. M8 đạt
   khi hai thuật toán ghi đầy đủ theo kịch bản thử, các số đo truy xuất
   được và phần thiếu được thể hiện rõ.

M9 là mốc tiếp theo, dùng dữ liệu M8 để tổ chức các lượt thực nghiệm
so sánh trong điều kiện tương đương.
