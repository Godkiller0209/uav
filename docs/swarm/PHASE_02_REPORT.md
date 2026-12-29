# M2 — Fleet Manager và trang giám sát đội UAV

**Trạng thái:** Hoàn thành theo xác nhận của người dùng. Unit/mock tests đạt.
M2 không yêu cầu Arm, Takeoff hay bay.

## Đã làm

- Thêm `drone/fleet_manager.py` với cấu hình mặc định UAV 1–3, System ID 1–3,
  endpoint UDP 14540–14542 và màu marker riêng. Kiểm tra cấu hình trùng ID,
  nhãn, URI, màu và System ID trước khi tạo fleet.
- FleetManager quản lý state và relay signal riêng theo vehicle ID. Kết nối,
  telemetry, lỗi, freshness và disconnect của một UAV không cập nhật state UAV
  khác. System ID thực tế khác cấu hình được cảnh báo và khóa nút Connect lặp.
- UAV 1 dùng chung `DroneClient` hiện có trong trang UAV đơn để không tạo hai
  listener MAVSDK cùng dùng UDP 14540. UAV 2–3 có client/QThread/asyncio loop
  riêng. Fleet không tự kết nối khi mở GUI.
- Thêm trang **Đội UAV** trong sidebar. Mỗi thẻ có Connect/Disconnect và hiển
  thị System ID, GPS, độ cao tương đối AGL, vận tốc NED, heading, pin, mode,
  Armed/In-air, GPS/health, PX4 status và freshness.
- Thêm bản đồ Fleet với marker màu riêng và nhãn UAV. Marker chuyển xám khi
  telemetry stale, mất kết nối hoặc System ID không khớp; popup cho biết GPS,
  độ cao, System ID và freshness.
- Khi đóng ứng dụng, nếu telemetry đang hoặc lần cuối ghi nhận một UAV đang
  bay thì GUI hỏi trước khi ngắt các kênh giám sát. Trang Fleet không có nút
  Arm, Takeoff, Mission hay Offboard.

## File thay đổi

- Tạo `drone/fleet_manager.py`, `GUI/fleet_page.py`, `assets/fleet_map.html`,
  `assets/fleet_map.js` và `tests/test_fleet_manager.py`.
- Sửa `GUI/main_window.py`, `AGENTS.md`, `README.md` và
  `docs/swarm/multi_uav_roadmap.md`.

## Kiểm tra offline

Lệnh:

```bash
.venv/bin/python -m unittest tests.test_fleet_manager -v
.venv/bin/python -m py_compile drone/fleet_manager.py GUI/fleet_page.py GUI/main_window.py tests/test_fleet_manager.py
```

Kết quả: **8/8 unit/mock tests đạt**; `py_compile` thành công. Tests kiểm tra
cấu hình mặc định và cấu hình trùng, route signal đúng UAV, System ID mismatch,
disconnect cô lập, dừng worker và tái sử dụng client UAV 1. Đây chưa phải kết
quả kết nối SITL.

## Bạn kiểm thử trên PX4 SITL

1. Mở Terminal, dừng phiên SITL cũ nếu còn chạy, rồi chạy launcher M1:

   ```bash
   cd /home/god/uav_code
   bash scripts/start_sitl_swarm_ho_guom.sh /home/god/PX4-Autopilot
   ```

   Chờ launcher báo cả ba instance đã khởi động.

2. Mở terminal khác và chạy GUI:

   ```bash
   cd /home/god/uav_code
   source .venv/bin/activate
   python main.py
   ```

3. Mở **Đội UAV**, nhấn **Kết nối** lần lượt cho UAV 1, UAV 2 và UAV 3.
   Kiểm tra từng thẻ hiện `Fresh · System ID đúng`; ID lần lượt là 1, 2, 3.
   GPS phải gần nhau theo khu vực Hồ Gươm nhưng khác nhau theo vị trí spawn.
   Bản đồ phải có ba marker mang nhãn/màu khác nhau.

4. Nhấn **Ngắt kết nối** riêng UAV 2. Xác nhận thẻ UAV 2 chuyển sang
   disconnected/stale và marker chuyển xám; UAV 1 và UAV 3 vẫn Fresh, vị trí
   vẫn cập nhật. Kết nối lại UAV 2 và xác nhận Fresh trở lại.

5. Mở trang **UAV** để xác nhận luồng đơn UAV vẫn dùng được. UAV 1 dùng chung
   kết nối với Fleet nên không cần tạo listener thứ hai. Trong M2, chỉ kiểm tra
   kết nối/telemetry; không Arm hoặc Takeoff.

## Kết quả nghiệm thu người dùng

Người dùng xác nhận M2 hoạt động sau khi nhận quy trình kiểm thử SITL. Vì
không có log/ảnh chi tiết từng bước trong lượt xác nhận, tài liệu chỉ ghi nhận
M2 hoạt động theo xác nhận chung, không thêm số liệu SITL cụ thể.

## Tiêu chí nghiệm thu

- Ba slot kết nối đồng thời và báo đúng System ID/telemetry.
- Ba marker riêng hiện đúng vị trí; stale hoặc disconnect của một UAV không
  làm đổi telemetry/trạng thái hai UAV còn lại.
- Disconnect/reconnect từng UAV hoạt động độc lập.
- Trang UAV đơn vẫn dùng được và không có hai client cùng bind UDP 14540.
- Người dùng đã xác nhận M2 hoạt động; mốc được ghi nhận hoàn thành.

## Còn thiếu

Không có log chi tiết lượt SITL trong repository. M3 chưa bắt đầu.
