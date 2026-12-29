# Báo cáo M1 — Môi trường PX4 SITL ba UAV

**Trạng thái:** **ĐÃ NGHIỆM THU M1 TRÊN PX4 SITL/Gazebo THEO XÁC NHẬN NGƯỜI DÙNG.**

## Mục tiêu

Chạy nhiều PX4 SITL x500 trong một Gazebo world Hồ Gươm, với instance, model, System ID, MAVLink endpoint và vị trí spawn riêng. Launcher đơn UAV phải tiếp tục nguyên vẹn.

## Phân tích trước khi sửa

- Launcher hiện có `scripts/start_sitl_ho_guom.sh`: chạy Gazebo server standalone cho `simulation/worlds/uav_sar_ho_guom.sdf`, chờ clock/create service rồi gọi `make -C PX4_DIR px4_sitl gz_x500` cho một instance.
- PX4 checkout `/home/god/PX4-Autopilot` có build `build/px4_sitl_default/bin/px4`. Source `ROMFS/px4fmu_common/init.d-posix/rcS` gán `MAV_SYS_ID=px4_instance+1`.
- Checkout đang đọc có commit `99c40407ff` (2025-02-06); lệnh cục bộ `gz sim --versions` trả `7.9.0`. Launcher kiểm tra các dòng mapping cần thiết trước khi chạy, nên sẽ dừng nếu PX4 source khác cấu hình được audit.
- `px4-rc.mavlink` đặt UDP destination cho API/MAVSDK ở `14540+px4_instance`, local API port ở `14580+px4_instance` và GCS local port ở `18570+px4_instance`. Source đặt destination cố định cho instance trên 9, nên launcher giới hạn 10 instance để các MAVSDK endpoint vẫn riêng.
- `px4-rc.simulator` truyền instance vào `gz_bridge`; source `GZBridge` đặt model name dạng `<model>_<instance>`, ở đây `x500_0`, `x500_1`, …, đồng thời nâng pose Z lên 0.5 m nếu pose yêu cầu không cao hơn 0.
- `Tools/simulation/sitl_multiple_run.sh` của checkout dùng binary đa instance, `-i` và working directory riêng mỗi instance. Launcher mới dùng cơ chế đó và không gọi script Gazebo Classic.

## Giải pháp và file

- **Tạo/cập nhật** `scripts/start_sitl_swarm_ho_guom.sh`: khởi chạy world standalone, kiểm tra mapping source PX4 cho System ID/UDP, chạy 1–10 PX4 instance (mặc định 3), đặt các model cách nhau 6 m dọc trục Y theo hướng đường suy ra từ ảnh, cùng cao độ spawn 0.5 m. Có thể đổi trục bằng `SPAWN_AXIS=x|y`. Sau khi mỗi model xuất hiện, launcher chờ 3 giây để trọng lực đưa model xuống sàn trước khi tạo chiếc tiếp theo; sau model cuối cũng chờ đủ thời gian trước khi báo sẵn sàng.
- **Tạo/cập nhật** `simulation/configs/sitl_swarm_ho_guom.env`: mặc định 3 UAV, khoảng cách spawn 6 m theo trục Y, cao độ spawn 0.5 m, thời gian ổn định 3 giây và airframe `gz_x500`.
- **Không sửa** `scripts/start_sitl_ho_guom.sh` hoặc PX4 checkout.
- Log từng PX4 instance được ghi trong `PX4_DIR/build/px4_sitl_default/swarm_logs_<UTC>/` để xem lỗi startup.

## Luồng chạy

```mermaid
flowchart LR
    Launcher --> World[Gazebo world Hồ Gươm]
    Launcher --> P0[PX4 instance 0 / SYSID 1 / x500_0 / UDP 14540]
    Launcher --> P1[PX4 instance 1 / SYSID 2 / x500_1 / UDP 14541]
    Launcher --> P2[PX4 instance 2 / SYSID 3 / x500_2 / UDP 14542]
    P0 --> World
    P1 --> World
    P2 --> World
```

M1 chỉ dựng simulator. GUI hiện vẫn chỉ quản lý một `DroneClient`; để kiểm tra telemetry từng instance cần kết nối từng URI lần lượt. Chưa có điều phối, chia nhiệm vụ, Mission đồng thời hay Offboard đồng thời.

## Kiểm tra và giới hạn

- Đã đọc source PX4 cho instance ID, UDP ports, model naming và startup mechanism.
- Người dùng đã chạy checklist SITL và xác nhận đủ ba model cùng tồn tại, nằm trên mặt đường/cùng mặt sàn, ba endpoint cho telemetry Fresh với System ID tương ứng, `Ctrl+C` dừng phiên và launcher một UAV tiếp tục chạy được.
- Chưa chạy unit/mock tests cho launcher; nghiệm thu M1 dựa trên checklist tích hợp PX4 SITL/Gazebo người dùng vừa xác nhận.
- Sandbox hiện tại không cho `ss` mở netlink socket; launcher cần chạy trong terminal người dùng để kiểm tra UDP port thực tế.
- Nếu một Gazebo world hoặc process PX4 đang chạy, launcher dừng và yêu cầu người dùng tắt phiên cũ trước. Launcher không đóng các process ngoài phiên do chính nó tạo.
- World có Coast Water visual cần Gazebo Fuel/model cache theo cấu hình hiện tại; lỗi tải visual cần được phân biệt với lỗi PX4 multi-instance.

## Kết quả nghiệm thu SITL

Người dùng xác nhận các mục trong checklist đều đạt:

1. Launcher chạy ba UAV trong cùng world; ba model xuất hiện và ổn định trên mặt đường.
2. GUI kết nối lần lượt tới `udpin://0.0.0.0:14540`, `:14541`, `:14542`; telemetry Fresh và System ID khớp từng instance.
3. `Ctrl+C` dừng phiên do launcher tạo.
4. Launcher `scripts/start_sitl_ho_guom.sh` cho một UAV vẫn chạy được.

M1 chỉ xác nhận dựng môi trường và telemetry của ba instance. Chưa có Fleet Manager, hiển thị đồng thời ba UAV trên GUI, điều phối nhiệm vụ hoặc bay đồng thời.

## Tiêu chí đã đạt

Người dùng đã xác nhận ba model cùng tồn tại, từng URI trả telemetry Fresh với System ID đúng, `Ctrl+C` dừng đúng phiên do launcher tạo và launcher một UAV cũ vẫn chạy. M1 hoàn tất; M2 chưa bắt đầu.
