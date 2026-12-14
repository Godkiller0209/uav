# Giao diện dữ liệu planner và trajectory tracker

Đây là hợp đồng giữa planner và tracker. Phase 4 đã cài `PathSegment` hình
học trong `trajectory_planning.trajectory_adapter`; controller và tham chiếu
theo thời gian vẫn thuộc Phase 5 trở đi. Planner mô tả đường hình học; tracker
sau này sẽ so sánh vị trí đó với trạng thái ước lượng từ telemetry.

## PathSegment hiện có cho Polygonal Spiral

Adapter xác thực từng line trong
`data/polygonal_spiral_trajectories.json`, giữ nguyên equation nguồn và tạo
`PathSegment` trong bộ nhớ. Segment có thứ tự, loại (`boundary_scan` hoặc
`transition`), layer, điểm đầu/cuối, độ dài, tangent N/E và phương trình bậc
nhất. Planner dùng X=East/Y=North; adapter đổi thành NED ngang với North=Y,
East=X. Các thành phần Down bằng 0 ở đây chỉ là offset ngang; JSON chưa có
độ cao tuyến, nên không được xem chúng là cao độ bay. Theo yêu cầu người dùng,
controller Phase 5 phải lấy target altitude từ ô `Độ cao Takeoff` trên trang
UAV (độ cao trên mặt đất, cùng giá trị đã đặt cho Takeoff), không thêm cấu hình
độ cao độc lập.

Khi dựng tham chiếu 3D, phải giữ loại datum rõ ràng: với NED gốc tại Home/mặt
đất, `Down_target = -takeoff_altitude_m`; nếu chọn origin khác, tính Down từ
cao độ origin đã đo. Không dùng trực tiếp elevation của Gazebo hoặc AMSL làm
giá trị Takeoff. Độ cao thực tế để feedback lấy từ `relative_altitude_m`.

Equation nguồn vẫn nằm trong
`segments[].uav_relative_geometry.equation`: `y=m*x+b` hoặc `x=c` cho đoạn
đứng. Controller nên dùng vector đầu-cuối để tính cross-track, vì cách này
cũng xử lý được đoạn đứng; equation được giữ để kiểm tra, giải thích và hiển
thị.

Mỗi mẫu tham chiếu nên có dạng:

```python
{
    "time_s": 12.5,
    "position_m": {"x": 42.0, "y": 18.0, "z": 20.0},
    "velocity_m_s": {"x": 3.0, "y": 0.5, "z": 0.0},
    "acceleration_m_s2": {"x": 0.0, "y": -0.2, "z": 0.0},
    "heading_rad": 0.17,
}
```

- `time_s`: thời gian tương đối đơn điệu từ đầu segment/quỹ đạo.
- `position_m`: vị trí tham chiếu trong một local frame có gốc và phép chiếu
  được ghi metadata; với Polygonal Spiral, target altitude lấy từ ô Takeoff
  trên trang UAV và `z` phải tuân theo trục/dấu dọc của frame (ENU Up dương,
  NED Down dương) trước khi gửi bay.
- `velocity_m_s`, `acceleration_m_s2`: đạo hàm tham chiếu theo cùng frame.
- `heading_rad`: tùy chọn, suy ra từ vận tốc ngang khi tốc độ khác 0.

Planner không được phụ thuộc vào tracker. Tracker cần interface chung để có
thể thay Cascaded PID bằng Backstepping. Sau này có thể tách vòng position,
velocity và attitude/rate theo loại setpoint: Python gửi position/velocity/
acceleration ở Offboard; PX4 thường giữ các vòng ổn định attitude/rate và
actuator cấp thấp. Cần kiểm tra cụ thể loại setpoint mà MAVSDK/PX4 hỗ trợ trước
khi triển khai.

Các đoạn Spiral sau khi clip có thể rời nhau. Mỗi segment phải có thời gian
riêng hoặc cần một connector an toàn đã được planner xác minh; không được đặt
hai điểm cuối/đầu rời nhau thành hai mẫu liền kề cùng một timeline mà không
mô tả chuyển tiếp. Phiên bản planner hiện tại chỉ xuất vị trí XY/GPS từng
segment và chưa xuất các tham chiếu vận tốc, gia tốc, độ cao hay thời gian.
