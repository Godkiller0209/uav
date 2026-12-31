# M7 — Tái phân công nhiệm vụ trong PX4 SITL/Gazebo

**Trạng thái** Hoàn thành theo xác nhận của người dùng.

## Luồng thực hiện

- Khi một UAV đang làm nhiệm vụ mất kết nối, telemetry quá hạn, báo failsafe
  hoặc dừng nhiệm vụ, trạm giữ mốc tiến độ cuối cùng. Bấm RTH trên thẻ UAV
  cũng kích hoạt luồng này sau khi PX4 chấp nhận lệnh. RTL sau khi hoàn thành
  bình thường được ghi là hoàn thành tuyến.
- Trạm loại UAV gặp sự cố khỏi phương án mới và yêu cầu các UAV còn hoạt động
  chuyển sang Hold. Worker xác nhận telemetry Fresh, đang bay, Hold và đã
  giảm tốc trước khi báo tiếp. Nếu chưa xác nhận được, trạm dừng phân công
  lại và hiển thị nguyên nhân.
- Bộ lập kế hoạch bỏ phần hoàn thành có xác nhận. Với Waypoints, phần chưa
  xác nhận được lấy từ waypoint trước mục tiêu hiện tại, giữ lại cạnh cuối
  nếu chưa có xác nhận hoàn thành. Với bám liên tục, dùng hình chiếu cuối
  còn trong dung sai bám để cắt đoạn thẳng đang dở. Cung đang dở được bay
  lại từ đầu với nguyên phương trình. Nếu thiếu mốc trong đoạn, bay lại từ
  đầu đoạn. Mốc này biểu thị tiến độ bám theo telemetry.
- Với Waypoints, trạm gộp các điểm còn lại theo thứ tự tuyến gốc và loại
  các điểm cả đội đã đến, kể cả điểm ranh giới dùng chung và điểm xác nhận
  ở lần tái phân công trước. Điểm đầu của cạnh đang dở được giữ tới khi
  waypoint tiếp theo có xác nhận. Nếu chỉ còn một waypoint hợp lệ,
  trạm giao đúng điểm đó cho UAV gần nhất. Các đoạn
  nối giữa waypoint không liền số được tính vào chiều dài cần chia. Trạm
  chọn ranh giới tại waypoint gốc để giảm chênh lệch tải, rồi gán nhóm để
  tổng quãng đường tiếp cận nhỏ nhất. Khi còn ít cạnh hơn số UAV, các UAV
  dư tiếp tục Hold. Bản đồ thay nét đứt cũ bằng tuyến mới theo màu UAV,
  giữ toàn bộ số waypoint gốc và vệt GPS đã bay. Điểm chưa khảo sát màu
  hồng đậm, điểm đã được PX4 xác nhận màu xanh lá. Màu waypoint được giữ
  qua các lần tái phân công của cùng tuyến. Vệt thực tế UAV 1 màu xanh dương đậm.
- Với bám liên tục, trạm ghép phần còn lại theo thứ tự tuyến gốc và thêm
  chặng nối qua các khoảng trống. Ranh giới chia gần mốc quãng đường đều,
  có thể nằm trong đoạn thẳng tìm kiếm và giữ nguyên từng cung. Chặng nối
  nằm giữa hai đoạn của cùng một nhóm là đường thẳng từ cuối đoạn trước
  đến đầu đoạn sau. Chúng được tính vào tải bay và tách khỏi tiến độ
  tìm kiếm. Nếu hai đoạn thuộc hai nhóm khác nhau, mỗi UAV tiếp cận điểm
  đầu nhóm của mình. Trạm tối thiểu
  hóa tổng khoảng cách từ vị trí Hold đến đầu nhóm. Bản đồ thay nét đứt cũ
  bằng tuyến mới nét đứt theo màu UAV được giao. Vệt GPS thực tế tiếp tục
  hiển thị. Kế hoạch mới của cả hai phương thức có
  phiên bản và mã lượt riêng, lưu trong sổ nhiệm vụ của phiên.
- Với Waypoints, trạm Upload MissionPlan khi từng UAV đã ổn định trong Hold.
  Chỉ sau khi tất cả báo nạp thành công, worker đặt lại waypoint đầu và
  chuyển sang Mission khi đang bay. Với bám liên tục, từng worker dựng
  phần tuyến trong hệ NED của UAV, kiểm tra hình học, sau đó vào Offboard.
  Ở chỗ đổi hướng sang hoặc từ chặng nối, bộ bám giảm tốc trước khi chuyển đoạn.
- Nếu chỉ một phần đội khởi động được tuyến mới, trạm yêu cầu những UAV đã
  khởi động giữ vị trí và báo lỗi. Trang Đội UAV vẫn có điều khiển thủ công.

## File đổi

- `swarm/recovery_coordinator.py` điều phối Hold, lập kế hoạch, chuẩn bị và Start.
  `swarm/recovery_plan.py` tính phương án phần việc còn lại.
- `swarm/mission_coordinator.py` lưu mốc bay lại, phiên bản tuyến và sự kiện.
  `swarm/waypoint_executor.py`, `swarm/tracking_executor.py`,
  `drone/drone_client.py` và `mission/mission_service.py` nối điều kiện
  SITL và đường thực thi mới cho từng UAV.
- `GUI/main_window.py`, `GUI/map_bridge.py`, `GUI/fleet_mission_bridge.py`,
  `assets/map.js` và `assets/map.html` hiển thị trạng thái tái phân công và tuyến mới.
- `tests/test_recovery.py` kiểm tra planner, coordinator và worker bằng mock.

## Kết quả kiểm tra

- 147 bài kiểm tra offline đạt. Các ca M7 bao gồm RTH và mất kết nối, xác
  nhận Hold của cả đội, Upload lỗi, Start một phần, RTL khi hoàn thành,
  giữ nguyên cung và Start Waypoints từ Hold. Kiểm tra thêm thứ tự waypoint
  qua hai lần tái phân công, chia tải có đoạn nối, tuyến chỉ còn một cạnh,
  loại waypoint ranh giới đã tới, giữ điểm đầu cạnh dở qua nhiều lần
  tái phân công, giao một waypoint cuối, cắt đoạn thẳng từ mốc bám và xử
  lý chặng nối trong hoặc giữa các nhóm.
- Kiểm tra Qt ngoài màn hình với WebEngine mô phỏng, cú pháp JavaScript,
  liên kết ID HTML và `git diff --check` đạt.
- Người dùng xác nhận M7 hoàn thành ở mức toàn mốc. Lượt xác nhận
  không kèm log SITL hoặc kết quả từng ca trong checklist.
- Lần kiểm tra độc lập trong workspace gặp lỗi Gazebo Transport
  `getifaddrs`.

## Checklist kiểm thử lại trên SITL

1. Chạy đội ba UAV và xác nhận SITL cho từng chiếc. Dùng vùng có đủ tuyến
   để đội còn nhiều công việc sau khi bấm RTH. Bắt đầu Bay Waypoints.
2. Khi cả ba đang bay, bấm RTH trên thẻ UAV 2. Kiểm tra UAV 2 về Home.
   UAV 1 và 3 phải vào Hold trước khi xuất hiện tuyến mới. Sau khi cả hai
   Upload thành công, kiểm tra chúng chuyển sang Mission và bay đúng phần
   còn lại, từ waypoint đầu của nhóm mới. Kiểm tra tuyến nét đứt cũ đã
   biến mất, hiện nét đứt của nhóm mới và giữ vệt GPS thực tế. Kiểm tra
   toàn bộ số waypoint giữ nguyên và những điểm đã đi qua vẫn màu xanh lá. Mỗi UAV
   phải đi theo thứ tự số waypoint tăng dần, bỏ điểm đã tới của cả đội.
   Kiểm tra riêng trường hợp một điểm đầu cạnh dở được giữ để bay đến
   mục tiêu kế tiếp.
3. Sau khi kết thúc lượt trên, lặp lại với Xoắn ốc đa giác offset có cung.
   Kiểm tra cả hai giữ vị trí, tự vào Offboard trở lại và bám đúng tuyến
   mới. Xác nhận vệt GPS giữ nguyên và nét đứt cũ được thay bằng tuyến mới
   theo màu UAV được giao. Thử RTH giữa đoạn thẳng và giữa
   cung. Chặng nối và tiếp cận không làm tăng phần trăm tìm kiếm.
4. Thử một lượt mất telemetry trong SITL. Kiểm tra UAV mất quan sát bị loại,
   nhóm cũ ghi Chưa rõ và UAV còn lại được phân công theo mốc cuối có bằng
   chứng. Theo dõi riêng hành vi failsafe của chiếc bị mất liên lạc.
5. Đối chiếu phiên bản mới và kết quả trên Bản đồ, Phân nhiệm vụ. Một lỗi
   Hold, chuẩn bị hoặc Upload phải chặn Start mới. Nếu một Start thất
   bại, kiểm tra các UAV khởi động được chuyển về Hold.

## Giới hạn và mốc tiếp theo

Chỉ dùng PX4 SITL. Các lệnh tới từng autopilot độc lập. Việc đổi nhiệm vụ
phụ thuộc PX4 xác nhận chế độ, telemetry và preflight. M7 chưa điều phối
tránh va chạm, chưa kiểm tra hình học với vật cản hoặc đường RTH của UAV
bị loại. Các đoạn nối Waypoints có thể cắt qua phần đã bay. Lịch sử phiên bản và sự cố nằm
trong bộ nhớ phiên. M8 là mốc tiếp theo, phụ trách lưu dữ liệu và metrics của đội.
