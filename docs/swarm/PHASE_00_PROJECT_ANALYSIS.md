# M0 — Audit kiến trúc hiện tại cho hệ thống đa UAV

**Trạng thái:** Hoàn thành. Người dùng xác nhận M0 đã đạt; nội dung dưới đây ghi lại các quan sát từ source hiện tại để làm mốc cho M2–M9.

## Kết luận chính

Ứng dụng hiện có các thành phần cần tái sử dụng cho đội UAV, nhưng các đường kết nối và hiển thị trực tiếp vẫn được dựng quanh một UAV. M1 đã bổ sung launcher PX4 SITL nhiều instance; nó chưa thêm quản lý đội trong GUI. Vì vậy M2 cần thêm lớp quản lý nhiều client và UI giám sát, không thay thế luồng single-client hiện có.

## Source đã rà soát

- `main.py` khởi tạo `GUI.main_window.GPSMap`.
- `GUI/main_window.py` tạo `MapPage`, `UavPage`, `TrackingTestPage` và trang phân tích. Hiện tại `UavPage` sở hữu một `DroneClient`; các trang bản đồ và test nhận telemetry/lệnh qua các bridge dùng lại client này.
- `drone/drone_client.py` là `QThread` có asyncio event loop riêng, quản lý một kết nối MAVSDK, telemetry, Mission và Offboard. Các Qt signal hiện không mang fleet ID vì chỉ có một client.
- `drone/vehicle_state.py` chuẩn hóa trạng thái kết nối, System ID, GPS, local NED, vận tốc, pin, health, flight mode và freshness. Có thể dùng snapshot này làm dữ liệu đầu vào cho từng vehicle card.
- `GUI/map_bridge.py` lưu và phát một snapshot `live_uav_telemetry`; `GUI/map_mission_bridge.py` nối trực tiếp tới `UavPage.drone_client`. Các đường này hiện giả định một marker và một UAV điều khiển.
- `trajectory_planning/coverage/polygonal_spiral.py` tạo hình học Polygonal Spiral; `trajectory_planning/trajectory_adapter.py` xác thực line/arc và chuyển planner XY sang NED ngang. `data/polygonal_spiral_trajectories.json` là tuyến analytic; `data/waypoints.json` là tuyến waypoint dùng cho Mission.
- Waypoint Mission qua `mission/mission_service.py` và MAVSDK Mission API; bám liên tục dùng NCTEF và Offboard. Đây là hai executor khác nhau và cần tiếp tục tách biệt khi mở rộng.
- `scripts/start_sitl_swarm_ho_guom.sh` đã được người dùng nghiệm thu: ba PX4/Gazebo instance dùng System ID 1–3 và UDP endpoint 14540–14542. Launcher không cung cấp Fleet Manager hoặc UI nhiều UAV.

## Ranh giới kiến trúc đề xuất

1. Tạo registry cấu hình đội: vehicle ID nội bộ, nhãn, expected System ID, connection URI và trạng thái cho phép kết nối.
2. `FleetManager` sở hữu một `DroneClient` độc lập cho mỗi vehicle. Mỗi client tiếp tục có worker loop riêng; FleetManager gắn nguồn vehicle ID khi chuyển signal lên GUI.
3. Tạo trang Fleet giám sát nhiều UAV, hiển thị trạng thái độc lập và marker riêng. Không đưa lệnh bay vào M2.
4. Các mốc sau dùng chung route và task model nhưng giữ executor Waypoint Mission và Continuous Tracking riêng.
5. Task Ledger/coordinator phải phân biệt `COMPLETED`, `INTERRUPTED` và `UNKNOWN`; mất kết nối không chứng minh UAV đã hạ cánh.

## Thứ tự các mốc

- **M0 — Audit:** hoàn thành.
- **M1 — Ba PX4 SITL trong Gazebo:** hoàn thành và được người dùng nghiệm thu.
- **M2 — Fleet Manager/UI giám sát:** chưa bắt đầu; là mốc kế tiếp.
- **M3–M9:** chưa bắt đầu; nội dung và tiêu chí nghiệm thu nằm trong `multi_uav_roadmap.md`.

## Giới hạn kiểm tra

Đây là audit source/kiến trúc, không phải kết quả bay hay kiểm thử điều phối. M1 đã được người dùng nghiệm thu riêng trên SITL. M2 cần kiểm thử mock trước, rồi kiểm tra ba kết nối SITL đồng thời; không cần Arm/Takeoff.
