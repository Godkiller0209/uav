# UAV SAR — hướng dẫn làm việc

## Trạng thái dự án

- **Giai đoạn 1 — hệ thống UAV đơn: HOÀN THÀNH.** Đây là baseline đang có trong repository; không lập lại tiến độ giai đoạn này trong các báo cáo đa UAV.
- **Giai đoạn 2 — hệ thống UAV bầy đàn: ĐANG TRIỂN KHAI THEO M0–M9.** M0–M7 đã hoàn thành theo xác nhận của người dùng. M8 đã triển khai và chờ nghiệm thu SITL.
- Mục tiêu trước mắt là ba PX4 SITL trong một Gazebo world; cấu hình phần mềm không được đóng cứng chỉ ba UAV.
- Chi tiết kiến trúc đa UAV và tiêu chí đầy đủ nằm trong [`docs/swarm/multi_uav_roadmap.md`](docs/swarm/multi_uav_roadmap.md). Báo cáo M0 và M1: [`docs/swarm/PHASE_00_PROJECT_ANALYSIS.md`](docs/swarm/PHASE_00_PROJECT_ANALYSIS.md), [`docs/swarm/PHASE_01_REPORT.md`](docs/swarm/PHASE_01_REPORT.md).

## Giai đoạn 2 — tiến trình M0–M9

| Mốc | Trạng thái | Mục tiêu và kết quả cần có |
|---|---|---|
| **M0 — Audit kiến trúc** | **HOÀN THÀNH** | Rà soát source, xác định chỗ đang giả định một UAV, phần có thể tái sử dụng và ranh giới giữa UI, MAVSDK, planner và executor. Báo cáo ở `docs/swarm/PHASE_00_PROJECT_ANALYSIS.md`. |
| **M1 — Ba UAV SITL** | **HOÀN THÀNH, người dùng nghiệm thu** | Launcher chạy ba PX4 x500 trong cùng Gazebo world, System ID 1–3 và URI 14540–14542; người dùng xác nhận model cùng mặt đường, telemetry Fresh/ID đúng, Ctrl+C dừng phiên và launcher đơn UAV vẫn chạy. |
| **M2 — Fleet Manager và UI giám sát** | **HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG** | Người dùng xác nhận trang Đội UAV hoạt động. Unit tests M2 đạt; chi tiết ở `docs/swarm/PHASE_02_REPORT.md`. |
| **M3 — Tuyến chung và chia nhiệm vụ** | **HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG** | Waypoints được chia tại waypoint gốc theo minimax chiều dài, sau đó gán UAV bằng tổng khoảng cách tiếp cận nhỏ nhất; Polygonal Spiral chia đều chiều dài đoạn thẳng, giữ nguyên cung và gán theo tổng khoảng cách tiếp cận. Bản đồ preview theo màu UAV. Chưa upload mission hay điều khiển bay. |
| **M4 — Task Ledger và Coordinator** | **HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG** | Tạo task/assignment/progress state machine tách khỏi GUI, MAVSDK và controller; phân biệt `COMPLETED`, `INTERRUPTED`, `UNKNOWN`; không coi mất kết nối là hoàn thành. |
| **M5 — Waypoint Mission nhiều UAV** | **HOÀN THÀNH, người dùng nghiệm thu SITL** | Giao MissionPlan riêng cho từng UAV, theo dõi Upload, Start, Pause, Resume, RTH và tiến độ, ghi kết quả vào sổ nhiệm vụ. |
| **M6 — Bám quỹ đạo liên tục nhiều UAV** | **HOÀN THÀNH, người dùng nghiệm thu SITL** | Mỗi UAV có tracker, controller, tiến độ và trạng thái Offboard riêng, tái sử dụng NCTEF và Offboard hiện có. |
| **M7 — Mô hình lỗi và tái phân công SITL** | **HOÀN THÀNH THEO XÁC NHẬN NGƯỜI DÙNG** | Sau lỗi hoặc RTH, xác nhận các UAV còn lại đã Hold, lập phiên bản tuyến mới và tự tiếp tục Waypoints hoặc Offboard. |
| **M8 — Logging và metrics đội** | **ĐÃ TRIỂN KHAI · CHỜ NGHIỆM THU SITL** | Ghi lượt đội, các phiên bản phân công, telemetry, sự kiện và metrics. Xem lại tại Phân tích, xuất CSV và thể hiện dữ liệu thiếu. |
| **M9 — Thực nghiệm và so sánh** | CHƯA BẮT ĐẦU | So sánh Waypoint Mission với continuous tracking trên cùng route và điều kiện; lưu cấu hình, kết quả, độ phân tán và giới hạn. |

### M2 — Hoàn thành theo xác nhận người dùng

- `drone/fleet_manager.py` có cấu hình mặc định ba vehicle, kiểm tra ID/URI/System ID trùng, relay signal kèm vehicle ID và giữ state riêng. UAV 1 dùng chung `DroneClient` của trang UAV đơn để tránh hai MAVSDK listener tranh cổng UDP 14540; UAV 2 và 3 có worker/client riêng. Mở ứng dụng không tự kết nối.
- `GUI/fleet_page.py`, `assets/fleet_map.html` và `assets/fleet_map.js` thêm trang Đội UAV với Connect/Disconnect riêng, System ID dự kiến/thực tế, GPS, altitude tương đối, NED velocity, heading, pin, mode, Armed/In-air, health, PX4 status và freshness. Mỗi UAV có marker màu riêng; stale/disconnected hoặc System ID không khớp được tô xám.
- `GUI/main_window.py` thêm điều hướng và dừng các worker Fleet khi đóng ứng dụng. Nếu UAV đang bay hoặc lần cuối được ghi nhận đang bay, GUI hỏi trước khi đóng. Trang Fleet không có Arm/Takeoff/Mission/Offboard.
- `tests/test_fleet_manager.py`: 8 unit/mock tests đạt cho cấu hình, định tuyến, stale, mismatch, disconnect độc lập, shutdown và chia sẻ client UAV 1.
- Người dùng xác nhận trang Đội UAV hoạt động trên môi trường SITL. Không có log chi tiết từng thao tác trong lượt xác nhận; xem `docs/swarm/PHASE_02_REPORT.md`.
- Báo cáo và checklist M3 nằm trong `docs/swarm/PHASE_03_REPORT.md`.

### M3 — Tuyến chung và chia nhiệm vụ · ĐÃ NGHIỆM THU

- `swarm/route_partition.py` tính tâm GPS đội trong mặt phẳng equirectangular cục bộ. Waypoints được chia tại waypoint gốc theo minimax độ lệch chiều dài, tie-break bằng tổng độ lệch rồi chỉ số ranh giới trái nhất; waypoint ranh giới dùng chung và mỗi cạnh chỉ thuộc một nhóm. Nhóm được ghép với UAV bằng phương án một-một giảm nhỏ nhất tổng khoảng cách hiện tại tới waypoint đầu nhóm. UAV Waypoints cần Fresh, System ID đúng, GPS hợp lệ, Global/Local/Home health OK và preflight PX4 hiện tại đạt. K=0 hoặc không đủ cạnh dương không phát phân công một phần. Polygonal Spiral dùng cùng điều kiện UAV, chia đều chiều dài đoạn thẳng và gán nhóm theo tổng khoảng cách tiếp cận. Khi mốc trùng đầu cung, nhóm sau nhận nguyên cung.
- `GUI/map_bridge.py` nhận snapshot Fleet từ `FleetManager`. Tâm tuyến dùng vị trí GPS của UAV Fresh có System ID khớp; riêng Waypoints chỉ giao nhóm cho UAV có connection CONNECTED, Global/Local/Home health OK và preflight PX4 hiện tại đạt. Nếu không đủ UAV sẵn sàng hoặc không đủ cạnh dương, chỉ hiện tuyến chung và không tạo phân công một phần.
- Generate Waypoints hoặc Polygonal Spiral phát route partition riêng trong bộ nhớ. Waypoints cân bằng chiều dài theo tiêu chí minimax tại waypoint gốc; Polygonal Spiral chỉ tính các đoạn thẳng khi đặt mốc chia, giữ nguyên phương trình và miền tham số của các cung. Đoạn tiếp cận UAV và RTL không nằm trong chiều dài tìm kiếm được chia. Bộ chia không ghi đè tuyến chung; các file route hiện có vẫn được planner cập nhật theo hành vi Generate cũ.
- Preview có `route_id`, `route_version`, area ID, frame WGS84/local XY, khoảng chiều dài tích lũy và `partition_index` để các mốc Coordinator sau có thể tham chiếu phiên bản route mà không phải suy ra từ UI.
- `assets/map.js`/`assets/map.html` hiển thị marker UAV 2/3 theo marker color đã cấu hình và vẽ phần route từng UAV cùng màu, kèm legend/tooltip chiều dài. Tooltip Waypoints còn nêu waypoint đầu/cuối và khoảng cách tiếp cận. Checkbox riêng bật/tắt phân công. UAV 1 tiếp tục dùng marker telemetry cyan hiện tại. Kết nối/telemetry tự cập nhật marker; cần Generate lại để cập nhật tâm và phần chia sau khi đội hình đổi.
- Chỉ là tạo và xem trước phân công: chưa tạo Task Ledger, chưa upload MissionPlan, chưa Start Mission và chưa gửi Offboard.
- Kiểm tra offline gồm 24 bài kiểm tra telemetry, Fleet Manager và Waypoints đạt sau cập nhật preflight.
- Người dùng xác nhận M3 hoàn thành trong phạm vi chia tuyến, gán nhóm và xem trước. Báo cáo không có biên bản từng ca nghiệm thu.

### Giao diện Đội UAV hiện tại

- Thanh điều hướng có một trang Đội UAV. Danh sách bên trái hiển thị trạng thái các UAV; bảng chi tiết bên phải có kết nối, giám sát, điều khiển thủ công, Mission và nhật ký. Theo dõi vị trí trên trang Bản đồ chính.
- Tab Mission hiển thị phân công và cho chỉnh thông số nháp riêng theo UAV trong phiên hiện tại. Quy trình Mission đơn nằm trong bảng UAV 1. Thực thi Waypoints nhiều UAV nằm ở tab Mission trên Bản đồ.

### M4 — Task Ledger và Mission Coordinator · ĐÃ NGHIỆM THU

- `swarm/mission_coordinator.py` nhận phiên bản phân nhóm M3 và giữ task, phân công, lượt chạy, tiến độ và xác nhận trong phiên. `GUI/task_ledger_page.py` mở mục **Phân nhiệm vụ**, cho xem kế hoạch và ghi phân công sau khi kiểm tra lại Fleet.
- Tiến độ từ executor phải khớp lượt, nhóm, UAV và thứ tự sự kiện. Mất quan sát chuyển lượt đang thực hiện sang `UNKNOWN`, giữ tiến độ đã nhận. Chỉ sự kiện hoàn thành có bằng chứng mới chuyển sang `COMPLETED`.
- 103 unit/mock tests đạt. Kiểm tra Qt ngoài màn hình đã đạt cho luồng ghi phân công. Người dùng xác nhận M4 hoàn thành ngày 2026-12-30 trong phạm vi sổ nhiệm vụ và ghi phân công trên GUI. Xem `docs/swarm/PHASE_04_REPORT.md`. M5 và M6 phụ trách thực thi nhiệm vụ nhiều UAV.

### M5 — Waypoint Mission nhiều UAV · ĐÃ NGHIỆM THU

- Bản đồ có tab Khu vực để tạo tuyến và tab Mission để Upload, Start và theo dõi đội. Độ cao, tốc độ, hành động kết thúc và xác nhận SITL nằm ở Đội UAV.
- `swarm/waypoint_executor.py` gửi lệnh có mã lượt tới worker từng UAV và cập nhật Coordinator. Phiên bản tuyến, footprint và cấu hình phải khớp lượt upload.
- Người dùng xác nhận hoàn thành M5 trên PX4 SITL/Gazebo ngày 2026-12-31. Xem kết quả kiểm tra và checklist ở `docs/swarm/PHASE_05_REPORT.md`.

### M6 — Bám quỹ đạo liên tục nhiều UAV · ĐÃ NGHIỆM THU

- Bản đồ → Mission chạy các nhóm Polygonal Spiral đã Generate. Đội UAV đặt độ cao nhiệm vụ AGL, V_ref và k_e riêng. Sau khi xác nhận Bắt đầu, UAV trên mặt đất tự Arm, Takeoff và chờ ổn định trước Offboard.
- `swarm/tracking_executor.py` điều phối tiến độ theo lượt, nhóm và UAV. Mỗi `DroneClient` tái sử dụng tracker NCTEF cùng Offboard riêng.
- 132 bài kiểm tra offline đạt. Người dùng xác nhận M6 hoàn thành trên PX4 SITL/Gazebo ngày 2026-12-31. Xem `docs/swarm/PHASE_06_REPORT.md`.

### M7 — Tái phân công SITL · ĐÃ NGHIỆM THU

- `swarm/recovery_coordinator.py` yêu cầu Hold, lập nhiệm vụ mới và cho đội tiếp tục sau lỗi hoặc RTH. Waypoints và Polygonal Spiral gom phần còn lại theo thứ tự gốc và tính chặng nối vào tải bay. Polygonal Spiral cắt đoạn thẳng theo mốc đã xác nhận, giữ nguyên cung, tách tiến độ tìm kiếm khỏi chặng nối. Bản đồ giữ vệt GPS và thay tuyến tham chiếu bằng nét đứt theo màu UAV được giao. Waypoint đã được xác nhận hiển thị màu xanh lá.
- Luồng chạy trên PX4 SITL/Gazebo và giữ các điều kiện xác nhận SITL, health, freshness, preflight, Hold và failsafe. Lịch sử phiên bản lưu trong bộ nhớ phiên.
- Waypoints loại điểm cả đội đã tới trên mọi phiên bản của cùng tuyến, giữ điểm đầu cạnh dở tới khi mục tiêu kế xác nhận. Polygonal Spiral nối thẳng qua khoảng đã quét trong cùng nhóm.
- 147 bài kiểm tra offline đạt. Người dùng xác nhận M7 hoàn thành. Xem `docs/swarm/PHASE_07_REPORT.md` để đối chiếu phạm vi xác nhận và checklist kiểm thử lại.

### M8 — Nhật ký và đo hiệu suất đội UAV

- `flight_logging/fleet_archive.py` ghi lượt đội qua Waypoints, Offboard và tái phân công. Dùng chung `data/flight_logs.db` qua SQLite writer hiện có. Mỗi lần tiếp tục sau tái phân công mang mã thực thi riêng.
- **Phân tích → Đội UAV** đọc lại lượt, xem chi tiết từng UAV và xuất CSV. 152 bài kiểm tra offline đạt. Chờ nghiệm thu trên Gazebo theo `docs/swarm/PHASE_08_REPORT.md`.

## Kiến trúc và baseline cần giữ

- `main.py` mở `GUI.main_window.GPSMap`. GUI có `MapPage`, `FleetPage`, `TrackingTestPage` và Performance page. `UavPage` là bảng chi tiết của từng UAV bên trong `FleetPage`.
- `FleetManager` sở hữu một client cho mỗi UAV. `FleetPage` dùng các client này cho từng bảng chi tiết; Bản đồ và Test NCTEF vẫn dùng chung bảng UAV 1. `DroneClient` kế thừa `QThread`, chạy asyncio loop riêng và phát Qt signals. `MapBridge` nhận telemetry UAV 1, snapshot Fleet và route partition preview; `MapMissionBridge` vẫn dùng client UAV 1.
- `drone/vehicle_state.py::VehicleState` là schema snapshot hiện có: connection/source/System ID, GPS, altitude, local NED, velocity, battery, GPS/health, heading, mode và telemetry freshness. Dùng schema này cho từng client thay vì tạo schema telemetry trùng.
- Route Polygonal Spiral analytic nằm trong `data/polygonal_spiral_trajectories.json`; Mission waypoints ở `data/waypoints.json`; khu vực ở `data/search_areas.json`; flight log đơn UAV hiện ở `data/flight_logs.db`.
- Planner dùng local XY với **X=East, Y=North**. MAVSDK local position là **NED: North, East, Down**. Dùng `trajectory_planning/coordinate_transform.py`; không đổi dấu hoặc tráo trục tùy tiện.
- Waypoint Mission dùng Mission API/PX4; continuous tracking dùng NCTEF + Offboard. Giữ hai executor riêng trong các mốc đa UAV.
- M1 launcher: `scripts/start_sitl_swarm_ho_guom.sh`; cấu hình ở `simulation/configs/sitl_swarm_ho_guom.env`. Mặc định ba instance, spawn dọc trục Y cách 6 m, cao độ ban đầu 0.5 m và chờ 3 giây cho mỗi model ổn định. M1 đã được nghiệm thu; không thay launcher đơn UAV khi không cần thiết.

## Quy tắc triển khai

1. Chỉ làm mốc đang được yêu cầu. Không tự chuyển sang mốc kế tiếp.
2. Trước khi sửa, xem `git status`, đọc source và call sites liên quan, xác nhận API/schema từ code thật.
3. Giữ GUI mỏng. MAVSDK coroutine, coordinate transform và thuật toán điều khiển ở module riêng.
4. Không tạo package rỗng/chức năng trùng; kiểm tra `requirements.txt` trước khi thêm dependency. Dùng đường dẫn dựa trên `__file__`.
5. MAVSDK phải tiếp tục chạy trong worker loop hiện có; không block GUI và không tạo event loop thứ hai cho cùng client.
6. Chỉ làm offline hoặc PX4 SITL/Gazebo. Không kết nối hay gửi lệnh UAV thật. Không tự kết nối, Arm hoặc Takeoff khi mở ứng dụng. Điều khiển thủ công từng UAV dùng xác nhận SITL, System ID khớp và telemetry Fresh.
7. Không bỏ hoặc nới health, freshness, preflight, SITL confirmation và failsafe để làm kiểm thử qua.
8. Không ghi credential hoặc tọa độ riêng lấy từ JSON runtime vào tài liệu/log/test cố định.

## Quy ước dữ liệu và độ cao

- GPS latitude/longitude dùng độ. Altitude phải ghi rõ mốc tham chiếu. Local NED dùng mét; Down dương hướng xuống, Up = `-Down`.
- Polygonal Spiral planner dùng X=East, Y=North. Đổi sang NED ngang thành North=Y, East=X.
- Độ cao mission AGL và độ cao Takeoff thủ công là hai cấu hình riêng. Khi bay mission/tracking, dùng đúng độ cao nhiệm vụ; khi đổi sang NED phải xét vertical origin và Down dương hướng xuống.
- Không tự suy ra độ cao từ dữ liệu quỹ đạo ngang. JSON quỹ đạo không tự trở thành altitude AMSL.
- Giữ schema/path store đang dùng; không migrate/xóa dữ liệu nếu không nằm trong yêu cầu của mốc hiện tại.

## Kiểm tra và báo cáo sau mỗi M

- Tách rõ unit/mock, kiểm tra tĩnh và SITL; không gọi kiểm thử offline là nghiệm thu SITL.
- Không đánh dấu mốc hoàn thành khi thiếu bằng chứng tương ứng. Nếu người dùng nghiệm thu trên SITL, ghi đúng phạm vi được xác nhận, không mở rộng kết luận.
- Báo cáo sau mỗi M gồm: **đã làm**, **file đổi**, **kiểm tra và kết quả**, **bạn cần kiểm thử**, **tiêu chí đạt**, **còn thiếu/rủi ro** và **mốc tiếp theo**.
- Lệnh môi trường đã dùng: tạo `.venv` bằng `python -m venv .venv`, cài `python -m pip install -r requirements.txt`, chạy GUI `python main.py`. Test suite tổng quát: `python -m unittest discover -s tests -v`; chỉ chạy khi được yêu cầu kiểm thử hoặc khi mốc hiện tại cần kiểm tra theo kế hoạch.
