# Roadmap điều phối đa UAV và so sánh phương thức bay

**Nguồn yêu cầu:** `YÊU CẦU PHÁT TRIỂN HỆ THỐNG ĐIỀU PHỐI ĐA UAV TÌM KIẾM KHU VỰC VÀ SO SÁNH HAI PHƯƠNG PHÁP BAY` do người dùng cung cấp ngày 2026-12-28.

**Trạng thái** M0–M6 đã hoàn thành theo xác nhận của người dùng. Các mốc dưới đây được gọi là **M0–M9** theo tài liệu yêu cầu đa UAV.

## Mục tiêu và phạm vi

Mở rộng hệ thống điều khiển một UAV hiện tại thành trạm điều phối đội UAV, trước mắt cấu hình ba UAV PX4 SITL trong cùng Gazebo world và không đóng cứng số lượng ba. Người dùng tạo một tuyến tham chiếu cho khu vực; hệ thống chia tuyến thành phần việc, giao cho UAV, theo dõi tiến độ và ghi dữ liệu để so sánh hai cách thực thi:

1. **Waypoint Mission:** trạm gửi MissionPlan cho từng UAV; PX4 tự thực thi. Vòng lặp NCTEF không tham gia điều khiển trong chế độ này.
2. **Continuous Trajectory Tracking:** từng UAV bám phần tuyến analytic được giao bằng NCTEF hiện có và MAVSDK Offboard.

Roadmap cũng nghiên cứu cách xác định phần việc chưa xong và lập kế hoạch phân công lại khi một UAV gặp sự cố. Mọi triển khai và bay trong roadmap này giới hạn ở PX4 SITL/Gazebo; không điều khiển UAV thật.

## Nguyên tắc không được phá vỡ

- Giữ nguyên luồng một UAV đang hoạt động; launcher một UAV và trang UAV hiện có tiếp tục dùng được.
- Số lượng UAV cấu hình được. Mỗi UAV có ID nội bộ, MAVLink System ID, endpoint, trạng thái kết nối, telemetry, điều khiển và log riêng.
- Mọi lệnh phải định danh rõ UAV đích. Không chia sẻ hoặc ghi đè trạng thái điều khiển/telemetry giữa các UAV.
- Tuyến tìm kiếm gốc là dữ liệu tham chiếu dùng chung và không bị sửa khi chia nhiệm vụ. Chia theo chiều dài hình học làm đại lượng chính; bảo toàn thứ tự và line/arc analytic. Không chia chỉ theo số segment hay waypoint.
- Waypoint Mission và NCTEF/Offboard là hai executor riêng dùng chung mô hình nhiệm vụ. Không đưa NCTEF vào Waypoint Mission và không đổi công thức NCTEF nếu chưa có lỗi được tái hiện, kiểm thử và báo cáo.
- Chỉ đánh dấu task hoàn tất khi có bằng chứng từ executor/telemetry. Mất kết nối không đồng nghĩa UAV đã hạ cánh; tiến độ không xác định phải được giữ là `UNKNOWN` hoặc trạng thái tương đương.
- Không bỏ qua preflight, health, freshness, SITL confirmation hay failsafe. Không tự động giao lại phần việc đang bay trước khi cơ chế đó có thiết kế an toàn và kiểm thử riêng.
- Tách rõ kết quả unit/offline, mock và SITL. Không báo cáo một kết quả giả lập offline như kết quả bay.

## Kiến trúc đích

```mermaid
flowchart TD
    UI[GUI: khu vực, đội UAV, nhiệm vụ, giám sát] --> Planning[Planner và shared route]
    Planning --> Partition[Bộ chia theo chiều dài]
    Partition --> Coordinator[Mission Coordinator và Task Ledger]
    Fleet[Fleet Manager: N DroneClient độc lập] --> Coordinator
    Coordinator --> WExec[Waypoint Mission executor]
    Coordinator --> TExec[Continuous trajectory executor]
    WExec --> Fleet
    TExec --> Fleet
    Fleet --> PX4[PX4 SITL instances trong Gazebo]
    Fleet --> Logs[Flight/team logs]
    Coordinator --> Logs
    Logs --> Metrics[Metrics, CSV và so sánh thực nghiệm]
```

Đây là kiến trúc mục tiêu, chưa phải sơ đồ những module đã tồn tại. Các ranh giới dự kiến:

- **UI:** khu vực, danh sách UAV, phân công, tiến độ, cảnh báo và xem trước phân chia.
- **Trajectory planning:** tuyến gốc, line/arc, chiều dài, waypoint sampling và partition.
- **Fleet management:** cấu hình UAV, registry, mỗi DroneClient và state độc lập.
- **Mission coordination:** SearchMission, SearchTask, assignment, phiên bản kế hoạch, tiến độ và trạng thái đội.
- **Execution:** adapter Waypoint Mission và adapter Continuous Tracking riêng.
- **Logging/evaluation:** định danh experiment/run/vehicle/mission/task, event, samples, metrics, CSV và báo cáo.

Tên file/class trong kế hoạch là gợi ý; ở mỗi mốc cần đọc call sites và mở rộng kiến trúc thật thay vì tạo bản sao chức năng.

## Các mốc triển khai và cổng nghiệm thu

### M0 — Audit code và chốt kiến trúc

Đọc source hiện tại, tests, data schema, launcher và phiên bản PX4/Gazebo/MAVSDK. Lập sơ đồ luồng Waypoint Mission và NCTEF/Offboard; xác định chỗ đang giả định một UAV, các giới hạn simulator, rủi ro và cách giữ tương thích đơn UAV.

**Đầu ra:** [`docs/swarm/PHASE_00_PROJECT_ANALYSIS.md`](PHASE_00_PROJECT_ANALYSIS.md), gồm source đã rà soát, ranh giới kiến trúc, phần cần tái dùng, rủi ro và trạng thái M1.

**Trạng thái:** Hoàn thành theo xác nhận người dùng. Báo cáo phân biệt phần đã có, phần cần xây cho đội và các giới hạn kiểm tra; M0 không thay đổi code điều khiển/safety.

### M1 — Môi trường SITL ba UAV

Phân tích launcher hiện tại rồi tạo launcher nhiều UAV riêng. Dùng một Gazebo world, nhiều PX4 process/model độc lập, System ID và MAVLink endpoint không xung đột, vị trí spawn tách biệt; thêm kiểm tra khởi động, dừng và dọn process. Xác minh port mapping từ đúng phiên bản cài đặt thay vì mặc định port dự kiến. Giữ launcher đơn UAV nguyên vẹn.

**Đã triển khai và nghiệm thu SITL theo xác nhận người dùng:** `scripts/start_sitl_swarm_ho_guom.sh` và `simulation/configs/sitl_swarm_ho_guom.env`. Launcher mặc định ba UAV, nhận số lượng cấu hình qua đối số thứ hai hoặc `UAV_COUNT`; checkout PX4 hiện tại giới hạn 10 instance có port MAVSDK đích riêng. Launcher kiểm tra PX4 source mapping cho System ID/UDP, đặt spawn cách nhau 6 m dọc trục Y theo hướng đường, cùng cao độ 0.5 m mặc định. Có thể đổi trục bằng `SPAWN_AXIS=x|y`. Sau khi Gazebo nhận mỗi model, launcher chờ 3 giây cho model ổn định trên sàn rồi mới tạo chiếc tiếp theo. Người dùng xác nhận ba model trên mặt đường, telemetry Fresh/System ID đúng qua ba endpoint, `Ctrl+C` dừng đúng phiên và launcher đơn UAV vẫn chạy.

**Đạt:** checklist SITL tại `docs/swarm/PHASE_01_REPORT.md` đã được người dùng xác nhận. M1 hoàn tất; chi tiết M2 được cập nhật ở phần dưới.

### M2 — Fleet Manager và UI giám sát

M2 tập trung vào **kết nối đồng thời và giám sát**, chưa giao hoặc cho UAV bay nhiệm vụ. Dựa trên `DroneClient` hiện tại (mỗi instance là một QThread có asyncio loop riêng) và `VehicleState`, có một MAVSDK client/session riêng cho từng UAV cùng vehicle ID/nhãn, endpoint UDP và System ID dự kiến. UAV 1 có thể được chia sẻ giữa trang UAV đơn và Fleet; tuyệt đối không tạo hai listener cùng bind một endpoint. Telemetry, freshness, lỗi và vòng đời connect/disconnect phải giữ đúng UAV nguồn.

**Đã triển khai:**

1. `drone/fleet_manager.py` định nghĩa ba cấu hình mặc định (System ID 1–3; endpoint 14540–14542), chặn ID/URI/System ID trùng và định tuyến telemetry/connection/log theo vehicle ID. Mỗi xe có state độc lập.
2. UAV 1 dùng chung `DroneClient` của `UavPage`; UAV 2–3 được tạo client/QThread/asyncio loop riêng. Cách này tránh hai listener MAVSDK cùng bind UDP 14540 và giữ workflow UAV đơn hiện tại. FleetManager chỉ dừng các client do nó sở hữu; client dùng chung được `UavPage` dừng.
3. `GUI/fleet_page.py`, `assets/fleet_map.html` và `assets/fleet_map.js` thêm trang Đội UAV. Mỗi thẻ có Connect/Disconnect, tình trạng kết nối/freshness/System ID, GPS, độ cao tương đối, vận tốc NED, heading, pin, mode, Armed/In-air, health và PX4 status. Bản đồ tô marker theo UAV; marker chuyển xám nếu stale, disconnect hoặc ID sai.
4. `GUI/main_window.py` thêm trang và điều hướng. Không tự kết nối; trang Fleet không có Arm/Takeoff/Mission/Offboard. Khi đóng ứng dụng, GUI hỏi nếu bất kỳ UAV nào đang hoặc lần cuối được telemetry ghi nhận đang bay, rồi dừng các worker.
5. `tests/test_fleet_manager.py` có 8 unit/mock tests: cấu hình mặc định, trùng cấu hình, định tuyến, stale, ID mismatch, cô lập disconnect/reconnect, shutdown và tránh listener trùng cho UAV 1. Tất cả đạt offline.

**Nghiệm thu:** người dùng xác nhận M2 hoạt động sau khi nhận quy trình kiểm thử SITL. Không có log chi tiết từng bước trong repository; không ghi nhận thêm số liệu cụ thể.

**Đã đạt theo xác nhận người dùng:** trang Đội UAV hoạt động. Các tiêu chí thiết kế gồm kết nối đồng thời ba UAV, System ID/marker đúng, ngắt một UAV không ảnh hưởng hai UAV còn lại và giữ trang UAV đơn hoạt động. M2 không yêu cầu Arm, Takeoff hay bay.

### M3 — Shared route và chia nhiệm vụ

Chuẩn hóa biểu diễn tuyến gốc, phiên bản, area ID, frame, chiều dài và segment line/arc. Chia theo chiều dài tuyến (mục tiêu gần L/N), bảo toàn geometry/order và dữ liệu gốc. Sinh waypoint từ cùng tuyến tham chiếu để hai executor có hình học tương đương. Phân biệt chiều dài tuyến giao với quãng đường thực tế gồm tiếp cận/trở về. Cho xem trước màu và chiều dài từng phần.

**Đã triển khai phần preview:** Waypoints được chia tại waypoint gốc, chọn ranh giới theo minimax độ lệch chiều dài nhóm, rồi tie-break bằng tổng độ lệch và bộ chỉ số ranh giới trái nhất. Waypoint biên dùng chung; mỗi cạnh gốc xuất hiện đúng một lần. Các nhóm được gán cho UAV bằng hoán vị toàn cục có tổng khoảng cách tiếp cận nhỏ nhất tới waypoint đầu nhóm; tie-break ổn định theo ID UAV và thứ tự nhóm. UAV Waypoints cần Fresh, System ID đúng, GPS hợp lệ, Global/Local/Home health OK và preflight PX4 hiện tại đạt. K=0 hoặc thiếu cạnh dương để chia đủ K nhóm tạo lỗi rõ ràng, không phát phân công một phần. Polygonal Spiral chia đều chiều dài đoạn thẳng, giữ nguyên mỗi cung và giao cung ngay tại mốc cho nhóm sau. Các nhóm được gán theo tổng khoảng cách tiếp cận nhỏ nhất với cùng điều kiện chọn UAV. Preview có route ID/version, frame, chiều dài tìm kiếm, khoảng cách tiếp cận và waypoint đầu/cuối; chưa gửi nhiệm vụ tới PX4.

**Nghiệm thu:** Người dùng xác nhận M3 hoàn thành trong phạm vi chia tuyến và xem trước phân công. Kết quả kiểm tra offline và checklist ở [`docs/swarm/PHASE_03_REPORT.md`](PHASE_03_REPORT.md).

**Đạt khi:** chia được cho 1, 2, 3 và N UAV; tổng chiều dài các phần khớp tuyến gốc trong sai số công bố; không mất hoặc tạo phần rỗng; xử lý được line/arc và trường hợp biên; dữ liệu nguồn không đổi; preview hiển thị phần giao.

### M4 — Task Ledger và Mission Coordinator

Tạo mô hình mission/task/assignment/plan version/run/progress và state machine độc lập với MAVSDK, NCTEF và UI. Trạng thái task tối thiểu: `PENDING`, `ASSIGNED`, `IN_PROGRESS`, `COMPLETED`, `INTERRUPTED`, `UNKNOWN`. Hai executor báo tiến độ qua một giao diện thống nhất. Coordinator kiểm tra điều kiện bắt đầu, phân công và tổng hợp trạng thái đội.

**Đạt khi:** task được gán/cập nhật độc lập, không đánh dấu hoàn tất nếu thiếu evidence, phân biệt interrupted/unknown, không cấp trùng khi cập nhật đồng thời; tests offline bao phủ chuyển trạng thái và kế hoạch chưa cần bay.

**Đã triển khai** Coordinator và sổ nhiệm vụ trong phiên. Trang Phân nhiệm vụ nhận kết quả Generate, kiểm tra sẵn sàng và ghi phân công. 103 bài kiểm tra offline đạt. Người dùng xác nhận nghiệm thu M4 ngày 2026-12-30 trong phạm vi quản lý và ghi phân công. Chi tiết ở [báo cáo M4](PHASE_04_REPORT.md).

### M5 — Waypoint Mission nhiều UAV

Tái sử dụng MissionService/DroneClient theo từng UAV. Tạo và upload đúng MissionPlan cho UAV được giao; theo dõi upload/start/pause/progress/current waypoint/complete/error và báo cáo vào Task Ledger. Xác minh hỗ trợ thực tế của PX4/MAVSDK hiện dùng đối với Mission API. Không nới preflight, health, Armed/In-air hay failsafe để làm test qua.

**Đạt khi:** mission/telemetry không bị gán nhầm UAV; có thể kiểm thử từng UAV riêng và nhiều UAV trong SITL; trạng thái PX4 phản ánh đúng task; lỗi mission được báo rõ; các giới hạn upload/start/pause được ghi lại.

**Đã nghiệm thu** Người dùng xác nhận M5 hoàn thành trên PX4 SITL/Gazebo ngày 2026-12-31. Tab Mission trên Bản đồ hỗ trợ Upload và Start theo nhóm, theo dõi tiến độ, Pause, Resume và RTH theo từng UAV. Xem [báo cáo M5](PHASE_05_REPORT.md).

### M6 — Continuous Trajectory Tracking nhiều UAV

Mỗi UAV nhận phần tuyến riêng và có tracker/controller/tiến độ/Offboard state độc lập. Tái sử dụng NCTEF và OffboardService hiện có; chuẩn hóa progress cho Coordinator. Kiểm tra frame NED, segment đơn, line/arc, transition, endpoint, Hold/Stop/RTL và điều kiện kết thúc. Không điều chỉnh luật NCTEF chỉ để tạo kết quả so sánh thuận lợi.

**Đạt khi:** luồng bám đơn UAV cũ vẫn hoạt động; tracker của nhiều UAV không chia sẻ state; từng UAV nhận đúng route; đo được progress và cross-track; line/arc/trường hợp biên được test; safety behavior hiện hữu còn hiệu lực.

**Đã nghiệm thu** Người dùng xác nhận M6 hoàn thành trên PX4 SITL/Gazebo ngày 2026-12-31. Tab Mission điều phối các nhóm Polygonal Spiral, tự Arm và Takeoff sau xác nhận Start rồi bám qua Offboard. Xem [báo cáo M6](PHASE_06_REPORT.md).

### M7 — Mô hình lỗi và phân công lại offline

Tạo scenario cho mất kết nối, stale telemetry, task interruption, tiến độ không rõ và UAV không còn khả dụng. Ghi failure events; giữ riêng phần hoàn thành có bằng chứng, phần pending, phần interrupted và phần unknown. Tính kế hoạch mới trên phần việc còn lại, không ghi đè plan cũ; so sánh độ cân bằng trước/sau. Phân tích riêng giới hạn thay đổi mission cho Waypoint và Continuous.

Mốc này trước tiên tạo kế hoạch xem trước offline. Không tự thay mission đang bay; muốn chuyển sang reallocation thực thi cần thiết kế và nghiệm thu safety riêng.

**Đạt khi:** UAV lỗi không nhận việc mới; không tính unknown là completed; phần còn lại được phân chia hợp lệ; plan version và event history được giữ; báo cáo nói rõ điều gì chỉ offline và điều gì đã SITL-verify.

### M8 — Logging và metrics

Mở rộng database hiện có theo hướng truy xuất lại được experiment, run, vehicle, mission, task, plan version, flight method, fleet size, scenario và timestamps. Ghi telemetry, progress, CTE, mode, link state, pin (chỉ khi dữ liệu có thật), fault và plan changes cho từng UAV lẫn toàn đội. Tính thời gian, quãng đường, sai số, completion, cân bằng task, coverage/overlap, recovery time, compute load và communication load. Xuất CSV.

Coverage phải nêu rõ sensor footprint/model; đi hết tuyến không tự chứng minh đã tìm kiếm hết vùng. Năng lượng chỉ tính từ voltage/current đáng tin cậy hoặc gắn nhãn là estimate/proxy; không tạo số liệu pin giả.

**Đạt khi:** tách đúng dữ liệu theo từng run/UAV/method; truy xuất lại một run đầy đủ; metrics được kiểm tra bằng fixture có đáp số biết trước; missing data được đánh dấu; không trộn method và không giả lập số đo như dữ liệu thật.

### M9 — Thực nghiệm, so sánh và hoàn thiện

Lưu experiment config gồm vùng/tuyến/chiều dài/waypoint spacing/fleet size/method/UAV config/PX4-Gazebo-MAVSDK versions/environment/metrics. Chạy các nhóm: một UAV so sánh hai method; 1/2/3 UAV; failure scenarios; tuyến ngắn/dài/nhiều chuyển hướng/có cung/hình dạng vùng khác nhau. Có lượt sơ bộ, ghi cả failure, giữ điều kiện tương đương, chọn số lần lặp dựa trên độ ổn định/tài nguyên (10 lượt hợp lệ là mục tiêu đề xuất, không phải mặc định bắt buộc). Báo cáo mean, standard deviation và success rate.

**Đạt khi:** hai method dùng cùng route reference và điều kiện được mô tả; có dữ liệu tái lập và phân biệt offline/SITL; có biểu đồ thời gian, distance, energy/estimate, CTE, coverage, balance, compute, replan time và success rate; kết luận dựa trên số liệu và nêu giới hạn, không mặc định method nào tốt hơn.

## Dữ liệu và cách so sánh

Mô hình dữ liệu mục tiêu cần giữ định danh `experiment_id`, `run_id`, `vehicle_id`, `mission_id`, `task_id`, `plan_version`, `flight_method`, `number_of_uavs`, `scenario_id` và timestamp. Một tuyến gốc phải sinh được cả các phần analytic và waypoint tương ứng. Khi so sánh, ghi riêng route length được giao, approach/return distance và total actual distance. Thiếu sensor, current, battery hoặc telemetry phải thành giá trị thiếu có nhãn, không suy diễn.

## Cấu trúc thư mục gợi ý

Chỉ là gợi ý; trước mỗi phase cần kiểm tra package/call sites hiện tại để tránh chức năng trùng:

```text
drone/fleet_manager.py
trajectory_planning/swarm_partition.py
trajectory_planning/waypoint_sampler.py
swarm/mission_models.py
swarm/task_ledger.py
swarm/mission_coordinator.py
swarm/mission_state.py
swarm/failure_model.py
swarm/reallocation_evaluation.py
swarm/executors/waypoint_executor.py
swarm/executors/trajectory_executor.py
GUI/fleet_page.py
GUI/swarm_mission_page.py
evaluation/metrics.py
evaluation/experiment_config.py
evaluation/report_generator.py
scripts/start_sitl_3uav_ho_guom.sh
tests/swarm/
tests/evaluation/
docs/swarm/
```

## Báo cáo sau mỗi mốc

Sau M0–M9, tạo báo cáo trong `docs/swarm/`. Báo cáo nêu mục tiêu, phân tích source trước sửa, giải pháp, file tạo/sửa, luồng dữ liệu, cách chạy, kết quả unit/mock và SITL thực tế, lỗi, hạng mục chưa xong, giới hạn/rủi ro, checklist nghiệm thu và mốc kế tiếp. Ghi rõ mỗi mục là **đã triển khai**, **đã kiểm thử offline**, **đã kiểm thử SITL**, **chưa kiểm thử**, **không đạt** hay **chờ xác nhận**. Chỉ chuyển mốc khi mốc hiện tại được nghiệm thu.

**Mốc tiếp theo** M7 phụ trách mô hình lỗi và phân công lại offline.
