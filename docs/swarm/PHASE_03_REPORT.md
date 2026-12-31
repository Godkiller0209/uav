# M3 — Tuyến chung và preview chia phần cho UAV

**Trạng thái hoàn thành theo xác nhận của người dùng.** Phạm vi nghiệm thu
gồm tạo tuyến chung, chia tuyến, gán nhóm và xem trước phân công.

## Đã làm

- `swarm/route_partition.py` lọc các UAV đang kết nối, telemetry Fresh, có GPS
  hợp lệ và `identity_status == OK`. Tâm đội được tính trong mặt phẳng metric
  equirectangular: một UAV cho chính vị trí UAV đó; hai/ba UAV cho trung bình
  các vị trí theo mét rồi đổi lại WGS84. UAV stale hoặc System ID mismatch
  không tham gia tính tâm hay phân công.
- Khi không có UAV đủ điều kiện, Generate dùng điểm gốc offline đã chọn. Nếu
  không có cả GPS Fresh lẫn điểm offline, GUI nhận thông báo lỗi rõ ràng.
- Mission Waypoints chỉ được chia tại waypoint gốc. Bộ chia chọn K - 1
  ranh giới nội bộ để giảm nhỏ nhất độ lệch chiều dài nhóm lớn nhất so với
  L/K; nếu hòa thì chọn tổng độ lệch nhỏ hơn, rồi chọn bộ chỉ số ranh giới
  nhỏ hơn từ trái sang phải. Waypoint ranh giới được giữ trong cả hai nhóm
  liền kề; từng cạnh gốc chỉ thuộc một nhóm. ID, tọa độ và thứ tự điểm được
  giữ nguyên. Đoạn tìm kiếm không tính khoảng tiếp cận hay RTL.
- Mỗi UAV Waypoints đủ điều kiện phải kết nối, telemetry Fresh, System ID khớp,
  có GPS hợp lệ, Global/Local/Home health đều OK và preflight PX4 hiện tại đạt.
  Trạng thái preflight lấy từ SYS_STATUS của đúng UAV, hết hạn sau 5 giây.
  Cảnh báo gần nhất vẫn hiện ở mục telemetry và nhật ký. Sau khi chia, duyệt các hoán vị UAV–nhóm để giảm nhỏ nhất tổng
  khoảng cách từ GPS hiện tại đến waypoint đầu nhóm. Khi hòa, ưu tiên UAV ID
  theo thứ tự từ điển và nhóm theo thứ tự tuyến. Preview hiển thị riêng chiều
  dài tìm kiếm và khoảng cách tiếp cận.
- Nếu không có UAV đủ điều kiện hoặc không đủ cạnh dài dương để tạo K nhóm,
  tuyến Waypoints chung vẫn hiển thị nhưng không phát ra bất kỳ phân công một
  phần nào. Trường assignment_error nêu rõ lý do.
- Polygonal Spiral chia tại các mốc đều theo tổng chiều dài đoạn thẳng.
  Cung được giữ nguyên phương trình và miền tham số. Nếu mốc trùng đầu cung,
  toàn bộ cung thuộc nhóm sau. Mỗi UAV đủ điều kiện nhận một nhóm theo
  phương án có tổng khoảng cách tiếp cận nhỏ nhất. Preview hiển thị riêng
  chiều dài đoạn thẳng, tổng tuyến gồm các cung và khoảng cách tiếp cận.
- `GUI/main_window.py` đẩy snapshot `FleetManager` sang `MapBridge`. Map chính
  hiển thị các marker đang kết nối; UAV 1 tiếp tục dùng marker cyan hiện có,
  UAV còn lại dùng màu cấu hình riêng. Generate vẽ route từng UAV cùng màu
  marker, thêm tooltip chiều dài và legend. Với Waypoints, tooltip còn có
  waypoint đầu/cuối và khoảng cách tiếp cận. Checkbox **Đường được chia theo
  màu UAV** bật/tắt các đoạn preview.
- Tâm đội và ID UAV dùng làm gốc được lưu như metadata khi planner tạo route.
  Bộ chia không thay đổi hình học tuyến gốc; dữ liệu phân công chỉ phát qua
  signal trong phiên GUI và chưa trở thành nhiệm vụ điều khiển.
- Mỗi lần Generate tạo `route_id` theo khu vực/thuật toán và `route_version`
  mới; partition chứa area ID, frame WGS84/local XY, thứ tự phần, vị trí bắt
  đầu/kết thúc theo chiều dài tích lũy và chiều dài của phần đó.

## File đã sửa/tạo

- Tạo `swarm/__init__.py`, `swarm/route_partition.py`.
- Sửa `GUI/map_bridge.py`, `GUI/main_window.py`,
  `trajectory_planning/trajectory_adapter.py`, `assets/map.js`,
  `assets/map.html`, `AGENTS.md`, `README.md`,
  `docs/architecture_uav_control.md`, `docs/swarm/multi_uav_roadmap.md`
  và tạo `tests/test_waypoint_route_partition.py`.

## Kiểm tra đã chạy

- .venv/bin/python -m py_compile swarm/route_partition.py GUI/map_bridge.py,
  git diff --check và .venv/bin/python -m unittest
  tests.test_waypoint_route_partition -v đều đạt. 8 unit tests bao phủ ranh
  giới waypoint, cạnh dùng đúng một lần, cân bằng/tie-break, ghép UAV theo
  khoảng cách, readiness và lỗi all-or-nothing.
- Sau cập nhật preflight, 24 bài kiểm tra telemetry, Fleet Manager và
  Waypoints đạt. Kiểm tra mô phỏng xác nhận lọc đúng System ID, phục hồi,
  hết hạn dữ liệu và ngắt kết nối.
- Người dùng xác nhận nghiệm thu M3. Không có biên bản kết quả từng ca SITL
  kèm theo xác nhận này.

## Checklist kiểm tra trên GUI

1. Mở terminal thứ nhất và khởi động swarm SITL:

   ```bash
   cd /home/god/uav_code
   bash scripts/start_sitl_swarm_ho_guom.sh /home/god/PX4-Autopilot
   ```

2. Mở terminal thứ hai và chạy GUI:

   ```bash
   cd /home/god/uav_code
   source .venv/bin/activate
   python main.py
   ```

3. Mở trang **Đội UAV**, kết
   nối 1, 2 hoặc 3 UAV. Xác nhận marker UAV 2/3 xuất hiện trên bản đồ chính
   với màu khác nhau; các UAV phải báo telemetry Fresh và System ID đúng mới
   được tính vào tâm/phân công.
4. Mở **Bản đồ → Khu vực**, chọn Waypoints, chọn một polygon, nhập footprint,
   rồi bấm **Generate**. Kiểm tra có đúng K đoạn màu UAV và mỗi đoạn chỉ bắt
   đầu/kết thúc tại waypoint gốc. Hai đoạn kề nhau phải cùng hiện waypoint
   ranh giới; tổng chiều dài các nhóm phải bằng tuyến gốc và mỗi cạnh chỉ được
   tính một lần. Các chiều dài được cân bằng theo tiêu chí minimax, nên không
   nhất thiết phải bằng nhau tuyệt đối. Tooltip có waypoint đầu/cuối và khoảng
   cách tiếp cận.
5. Chuyển sang **Xoắn ốc đa giác offset**, nhập spacing/bán kính bo và bấm
   **Generate**. Kiểm tra màu đổi tại đúng ranh giới đã chia. Tooltip hiển thị
   chiều dài đoạn thẳng, tổng tuyến và khoảng cách tiếp cận. So sánh chiều dài
   đoạn thẳng giữa các nhóm. Tổng tuyến có thể khác nhau do số cung và độ dài
   cung khác nhau.
6. Thử kết nối lần lượt một, hai và ba UAV. Khi có một UAV Fresh, gốc phải
   trùng vị trí của nó; với hai UAV, gốc phải ở trung điểm metric; với ba,
   gốc phải ở trọng tâm metric. Dòng trạng thái Generate nêu ID UAV dùng làm
   gốc và chiều dài mỗi phần.
7. Ngắt một UAV hoặc tạo trạng thái health không đạt rồi Generate lại. UAV đó
   không nhận nhóm. Nếu số UAV đủ điều kiện không đủ để chia hợp lệ, tuyến gốc
   vẫn hiển thị nhưng không có đoạn phân công nào; thông báo phải nêu lý do.
   Kết nối lại/khôi phục health rồi Generate để thấy nó tham gia lại. Bấm
   checkbox **Đường được chia theo màu UAV** để ẩn/hiện các đường phân công.
8. Chỉ kiểm tra preview. Chưa bấm Load/Start Mission và không Arm/Takeoff.

## Tiêu chí đạt

- Bản đồ chính phản ánh marker các UAV đang kết nối; màu marker và route
  assignment tương ứng nhau.
- Gốc route dùng centroid ngang metric từ đúng roster Fresh/System ID hợp lệ;
  một UAV tương đương vị trí của chính UAV đó.
- Tổng chiều dài của các phần khớp chiều dài route chia; các phần được giữ thứ
  tự, không có khoảng trống, và xử lý được line lẫn circular arc.
- Waypoints có đúng K nhóm khi đủ điều kiện; đầu/cuối nhóm đều là waypoint
  gốc, waypoint biên được dùng chung, từng cạnh được tính đúng một lần, chia
  theo minimax/tie-break và gán UAV tối ưu tổng khoảng tiếp cận.
- Khi K = 0 hoặc không đủ cạnh dài dương, preview không có phân công một
  phần và UI nêu lý do.
- Thay roster bằng disconnect/reconnect rồi Generate lại sẽ cập nhật tâm và
  phân công. Route preview không kích hoạt PX4.

## Mốc tiếp theo

M4 đã hoàn thành và bổ sung Task Ledger cùng Mission Coordinator để theo dõi
nhiệm vụ, phân công và tiến độ theo từng UAV. Xem [báo cáo M4](PHASE_04_REPORT.md). M5 và M6 phụ trách thực thi Waypoint
Mission và bám quỹ đạo liên tục nhiều UAV.

## Kiểm tra trang Đội UAV

- Thanh điều hướng chỉ có một mục Đội UAV. Chọn từng UAV ở danh sách để
  kiểm tra System ID, URI, telemetry, cảnh báo và nhật ký tương ứng.
- Kết nối và xác nhận SITL riêng cho từng UAV. Kiểm tra nút điều khiển
  chỉ mở cho UAV có xác nhận, System ID khớp và telemetry Fresh.
- Generate tuyến từ Bản đồ và đối chiếu nhóm của từng UAV trong tab
  Mission. Thay đổi cấu hình nháp của một UAV rồi chuyển qua lại giữa các
  UAV để xác nhận các giá trị được giữ riêng trong phiên.
- Quy trình Mission đơn của UAV 1 có trong Đội UAV → UAV 1 → Mission.
