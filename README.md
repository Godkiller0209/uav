# UAV Search and Rescue

Dự án Python/PyQt5 nghiên cứu hệ UAV SAR theo hướng **continuous trajectory
planning, trajectory tracking control và multi-UAV coordination**. Trọng tâm
hiện tại là tạo và xem quỹ đạo bao phủ liên tục; GUI bản đồ, kết nối MAVSDK và
luồng Mission cũ được giữ lại để tiếp tục dùng.

## Trạng thái hiện tại

- GUI PyQt5 có trang bản đồ Leaflet, vẽ/chọn/lưu nhiều polygon qua
  `QWebChannel` và trang thao tác UAV.
- Chế độ **Waypoints** tạo các điểm mẫu dọc cùng hình học Polygonal Spiral,
  lưu tọa độ trong `data/waypoints.json` rồi dùng Mission API/MAVSDK
  `MissionPlan`. Chế độ **Polygonal Spiral Offset** giữ phương trình segment
  analytic và dùng NCTEF/Offboard. Hai chế độ dùng chung hình học tham chiếu để
  hỗ trợ so sánh. Waypoints không bo góc; đặt bán kính bo `R = 0` ở chế độ
  Polygonal Spiral để hình học hai tuyến giống hệt nhau.
- Có planner Archimedean Spiral trong `trajectory_planning/`. Nó chuyển GPS
  sang XY cục bộ, kiểm tra polygon đơn giản, xác định tâm tự động hoặc nhận tâm
  người dùng, lấy mẫu đường xoắn, clip theo polygon và ước lượng các chỉ số.
- Bản đồ có lựa chọn Waypoints, Archimedean Spiral và Xoắn ốc đa giác offset.
  Archimedean được lưu ở `data/trajectories.json`; Xoắn ốc đa giác được lưu
  riêng theo khu vực ở `data/polygonal_spiral_trajectories.json`. Archimedean
  hiện là tuyến xem trước; Polygonal Spiral có thể được tab Mission bám bằng
  Offboard theo các segment đã lưu, không chuyển thành MissionPlan waypoint.
- Kết quả Spiral gồm GPS và XY theo local frame (có ghi gốc frame), spacing,
  bán kính ban đầu, hệ số tăng bán kính, chiều dài, Coverage Ratio ước lượng,
  vi phạm biên theo phép clip, số discontinuity và chỉ số đổi hướng/độ cong.
- `DroneClient` dùng MAVSDK 4.0.6 trong QThread/event loop riêng. Phase 1 chuẩn
  hóa telemetry thành `VehicleState`: GPS, local position và velocity N/E/D,
  System ID, timestamp UTC, tuổi dữ liệu và nhãn nguồn vị trí. UI đánh dấu
  stale và khóa các nút điều khiển khi chưa nhận mẫu mới hoặc telemetry quá 5 giây.
- Phase 2 lệnh cơ bản/safety được người dùng xác nhận thành công trên SITL.
- Phase 1 và Phase 3 được người dùng xác nhận hoàn thành trên SITL: GPS gần
  origin, NED/Fresh, disconnect stale/source reset, reconnect và 11 coordinate
  tests đạt.
- Phase 5 hoàn thành theo xác nhận của người dùng: NCTEF offline cho một
  đường thẳng, có trang **Bản đồ + Test thuật toán**. Trang không dùng telemetry
  và không gửi lệnh tới PX4. Bám nhiều đoạn được bổ sung và nghiệm thu ở Phase 8.
- Phase 6 Offboard được nghiệm thu trong luồng bám tích hợp Phase 7 theo xác nhận
  người dùng; không có xác nhận riêng cho lượt thử Offboard độc lập.
- Phase 7 **hoàn thành theo xác nhận người dùng trên PX4 SITL**: NCTEF dùng
  telemetry thật để bám một đoạn AB. Chi tiết từng phép đo SITL không được ghi lại.
- Phase 8 **hoàn thành theo xác nhận người dùng trên PX4 SITL**: tab Mission trên
  bản đồ chính bám toàn tuyến Polygonal Spiral nhiều segment, có chặng tiếp cận,
  Pause/Resume/Stop. Kết quả xác nhận trước đây dùng Hold sau tuyến; code hiện
  chuyển sang RTL tự động, phần đổi này chưa được kiểm tra trên SITL.
- Bổ sung hiện tại cho tuyến Polygonal Spiral: cung quét lớp offset cuối dừng
  trước khi khép kín, sau đó có segment bậc nhất vào trọng tâm lớp cuối. Code đã
  triển khai; phần bổ sung này cần được kiểm tra lại trên PX4 SITL.
- Planner Polygonal Spiral có tùy chọn bo góc analytic bằng cung tròn. Bán
  kính GUI mặc định 1 m; planner giảm bán kính ở đoạn ngắn để giữ ít nhất một
  nửa mỗi đoạn thẳng. JSON lưu phương trình tham số; bản đồ lấy mẫu cung chỉ
  để vẽ. Tracker bám cung theo tiếp tuyến và giữ độ lớn vận tốc đặt bằng V_ref
  trên cả đoạn thẳng lẫn đoạn cong. Cần tạo lại tuyến cũ để nhận cung; thay đổi
  này chưa được xác nhận trên SITL.
- Phase 9 ghi samples/events của cả Waypoints Mission và bám quỹ đạo vào SQLite
  `data/flight_logs.db`; trang Phân tích gắn nhãn từng kiểu bay và hiển thị
  metrics tương ứng. Waypoints có Pause/Resume/Stop · Hold. Code đã triển khai;
  chưa được xác nhận bằng lượt SITL Phase 9.
- PX4 từng báo `Yaw estimate error`; kiểm tra trạng thái preflight hiện tại và
  không Arm/Takeoff nếu cảnh báo còn.
- Chưa triển khai profile độ cao theo tuyến, Cascaded PID, Backstepping hay
  điều phối nhiều UAV. Xuất CSV chưa thuộc phạm vi Phase 9 hiện tại.

## Phương pháp Archimedean Spiral

Đường chuẩn trong mặt phẳng XY là `r(θ) = a + bθ`,
`x = xc + r cos θ`, `y = yc + r sin θ`. Vì sau một vòng `θ` tăng `2π`, khoảng
cách bán kính giữa hai vòng là `2πb`; do đó `b = spiral_spacing / (2π)`.
Spacing nên được chọn dựa trên footprint cảm biến. GUI cho nhập đường kính
footprint; nếu spacing lớn hơn footprint, giao diện phát cảnh báo và coverage
ước lượng có thể thấp.

Đường cong được lấy mẫu thành các đoạn ngắn rồi cắt theo polygon. Những phần
liên tục bên trong được vẽ thành các segment riêng. Các đoạn rời nhau **không
được nối tự động**, vì đường thẳng nối có thể cắt qua vùng ngoài khu vực hoặc
vùng cấm. `Coverage Ratio` là ước lượng theo lưới điểm và footprint tròn; đây
không phải chứng minh bao phủ hoàn toàn. `Boundary Violation` của đường đã clip
được báo 0 theo mô hình hình học, nhưng sai số lấy mẫu và phép chiếu vẫn tồn
tại.

Polygon lõm có thể làm một Spiral chuẩn bị cắt thành nhiều đoạn; Spiral đơn
cũng không bảo đảm bao phủ tốt các góc, nhánh hẹp hoặc vùng xa tâm. Bước nghiên
cứu tiếp theo có thể là đường offset thích nghi biên kết hợp các connector an
toàn bên trong polygon. Phương pháp đó sẽ khác Archimedean Spiral chuẩn và cần
được ghi nhãn riêng.

Phép chiếu hiện tại là equirectangular cục bộ, phù hợp các khu vực nhỏ, không
phù hợp vùng cực hoặc polygon rất rộng/cắt kinh tuyến 180°. Hình học được xử lý
bằng Python thuần, không thêm thư viện ngoài.

## Xoắn ốc đa giác offset

Thuật toán mới chỉ nhận polygon lồi. Nó tạo các lớp bằng cách dịch song song
các cạnh vào trong đúng khoảng spacing; không co polygon theo tỷ lệ. Đường bao
gốc chỉ là ranh giới khu vực; quỹ đạo bắt đầu ở vòng offset đầu tiên nằm bên
trong. Điểm A là đỉnh vòng offset ngoài cùng gần vị trí UAV nhất. Các vòng sau
dùng cùng chỉ số đỉnh, lần lượt được gọi là A, A1, A2, ... Với mỗi vòng trong,
lấy cạnh rời A theo hướng CCW và kéo dài ngược qua A theo hướng CW; giao điểm N
với biên vòng ngoài xác định điểm kết thúc cung quét. Tuyến đi CCW từ A tới N,
rồi nối N tới A1 bằng segment chuyển lớp. Trên lớp offset cuối, thuật toán dùng
cùng quy tắc tia/biên để chọn điểm `N_center`, dừng cung quét trước khi khép
vòng, rồi thêm một segment thẳng từ `N_center` tới trọng tâm diện tích của lớp
offset cuối. Segment `terminal_transition` được lưu trong tuyến và UAV bám như
các segment khác; endpoint cuối là trọng tâm polygon offset trong cùng.

Kết quả hiện là quỹ đạo bậc nhất gồm các đoạn quét, chuyển lớp và đoạn vào
trọng tâm, có chỉ số lớp, tọa độ XY/GPS, phương trình tham số và tangent. Chưa làm
mượt. `data/polygonal_spiral_trajectories.json` lưu kết quả
theo ID khu vực; thêm/xóa khu vực sẽ đồng bộ record, còn thay hình học sẽ xóa
quỹ đạo cũ của khu vực đó.

Mỗi segment cũng lưu `uav_relative_geometry`, với gốc tại vị trí UAV được chọn
khi tạo tuyến và trục X hướng Đông, trục Y hướng Bắc. Đoạn không thẳng đứng lưu
hệ số của `y = m*x + b`; đoạn thẳng đứng lưu `x = c`. Hai đầu mút và tham số
`t` từ 0 đến 1 giữ giới hạn hữu hạn của từng đoạn. Dữ liệu này nằm cùng
trajectory trong `polygonal_spiral_trajectories.json`, không tạo bản sao ở file
khác. Đây là hình học đường bay, chưa có thời gian, vận tốc hoặc gia tốc để làm
đầu vào hoàn chỉnh cho bộ điều khiển bám quỹ đạo.

## Cấu trúc chính

```text
GUI/                         PyQt5 pages, QWebChannel bridge
assets/                      Leaflet HTML/JavaScript
coverage_path_planning/      Lấy mẫu Polygonal Spiral thành waypoint và lưu Mission
trajectory_planning/         Planner, adapter và phép đổi hệ tọa độ
trajectory_tracking/         Models, hình học và controller NCTEF độc lập
drone/                       DroneClient, MAVSDK và telemetry
mission/                     Xác thực và tạo MAVSDK MissionPlan
tests/                       Unit test hình học và lưu trữ trajectory
data/                        Polygon, waypoint và trajectory cục bộ
```

Waypoints và continuous trajectory dùng hai biểu diễn riêng. `MapBridge` tạo
Polygonal Spiral một lần, lấy mẫu các đoạn thẳng vào `data/waypoints.json` và
lưu phương trình analytic tương ứng vào `data/polygonal_spiral_trajectories.json`.
MissionService nạp danh sách GPS để tạo MissionPlan; MapMissionBridge nạp tuyến
analytic cho NCTEF. Tuyến Waypoints Zigzag cũ trong JSON không được chạy nhầm:
Mission yêu cầu Generate lại bằng thuật toán Waypoints hiện tại.

## Cài đặt và chạy

Linux/macOS, từ thư mục dự án:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

Tắt môi trường ảo bằng `deactivate`. Trên Windows PowerShell, bật bằng
`.venv\Scripts\Activate.ps1`.

## Kết nối PX4 SITL, xem telemetry và điều khiển cơ bản

Kết nối/telemetry thuộc Phase 1. Các action thủ công thuộc Phase 2; Phase 2
được người dùng xác nhận thành công trên SITL. Chưa có điều khiển bám quỹ đạo
hay Offboard. Chỉ kiểm thử với SITL:

1. Khởi chạy PX4/Gazebo bằng `make px4_sitl gz_x500`.
2. Trong môi trường Python của dự án, chạy `python main.py`.
3. Mở trang UAV. URI mặc định là `udpin://0.0.0.0:14540`; có thể sửa URI trong
   giao diện nếu PX4/MAVSDK đang dùng endpoint khác.
4. Bấm **Connect**. Trang hiển thị GPS, độ cao, System ID, position/velocity
   local NED, pin, health và thời điểm nhận telemetry. Khi dữ liệu stale hoặc
   mất kết nối, UI báo trạng thái và khóa các nút điều khiển.
5. Sau khi telemetry Fresh, đánh dấu xác nhận **PX4 SITL + Gazebo**. Lệnh bay và
   Mission sẽ bị khóa nếu chưa xác nhận này; xác nhận được xóa khi ngắt kết nối.
6. Arm chỉ được phép khi PX4 health đạt và UAV đang ở mặt đất. Takeoff cần Arm
   trước, nhận độ cao 1–100 m (mặc định 3 m), rồi chờ telemetry báo UAV rời đất.
   Tốc độ cất cánh do PX4 điều khiển; UI không gửi tham số tốc độ không được
   MAVSDK 4.0.6 hỗ trợ.
7. Disarm bị từ chối khi UAV đang bay. Hold, RTL và Land chỉ gửi khi telemetry
   xác nhận UAV đang bay; RTL cần Home. Ngắt kết nối khi đang bay yêu cầu xác nhận
   riêng. Telemetry stale khóa action cả ở GUI lẫn DroneClient.

Các điều kiện safety có mock tests; người dùng đã xác nhận các action Phase 2
trên SITL. GUI chưa hỗ trợ điều khiển UAV thật. Người dùng cũng đã xác nhận
Phase 1 connect/disconnect/reconnect và telemetry stale trên SITL.

## Phase 3: home SITL và hệ tọa độ

`trajectory_planning/coordinate_transform.py` cung cấp các phép đổi:

- GPS dùng latitude/longitude WGS84 và altitude tuyệt đối AMSL.
- Vị trí local dùng NED mét: North, East, Down; Down dương hướng xuống.
- Planner Spiral dùng XY cục bộ với X=East, Y=North; helper đổi đúng thứ tự
  thành phần ngang khi chuyển sang NED.
- Origin phải chọn rõ `SIM_HOME`, `VEHICLE_START` hoặc `FIXED_MAP_ORIGIN`.
  Phép chiếu equirectangular dành cho khu vực tìm kiếm nhỏ.

Gazebo Sim đặt gốc GPS của simulator trong SDF bằng `spherical_coordinates`;
world `simulation/worlds/uav_sar_ho_guom.sdf` khai báo gốc 21.0285°N,
105.8542°E và elevation 10 m. PX4 hướng dẫn `PX4_HOME_LAT/LON/ALT` cho
Gazebo Classic; world SDF là cách dùng ở đây cho Gazebo Sim mới. Tọa độ GPS
được đặt tại Hà Nội. Cảnh Baylands (cỏ, đường, cây và mặt nước) chỉ dùng để
hiển thị; collision vật lý vẫn là mặt đất phẳng, không phải địa hình Hà Nội.
World tham chiếu mesh và texture từ Gazebo Fuel; máy mới có thể cần tải asset
khi chạy lần đầu. [PX4 Gazebo Sim guide](https://docs.px4.io/main/en/sim_gazebo_gz/),
[Gazebo spherical coordinates](https://gazebosim.org/api/sim/8/spherical_coordinates.html).

Khởi chạy custom world từ checkout PX4 có Gazebo Sim. Script mở Gazebo server
trực tiếp từ SDF của dự án rồi chạy PX4 ở standalone mode; giữ terminal đó mở
cho tới khi dừng SITL:

```bash
bash scripts/start_sitl_ho_guom.sh /path/to/PX4-Autopilot
```

Sau khi Gazebo/PX4 khởi động, mở `python main.py`, kết nối như thường lệ và
xác nhận GPS gần tọa độ khai báo. Người dùng đã xác nhận GPS/NED/Fresh và
disconnect/reconnect thành công trên SITL. Nếu có cảnh báo Wayland/Qt nhưng GUI Gazebo
không mở, server có thể vẫn chạy; kiểm tra PX4 tiếp tục qua bước kết nối.
Trên trang UAV, nhãn `Nguồn vị trí` chỉ đổi
sang `PX4_SITL` khi người vận hành bật xác nhận SITL; đây là khai báo rõ ràng,
không phải nhận dạng tự động. Ngắt kết nối sẽ xóa xác nhận. Chạy kiểm tra offline
bằng `python -m unittest tests.test_coordinate_transform -v`.

## Dùng Spiral trên bản đồ

1. Chọn **Vẽ đa giác mới**, tạo polygon rồi **Hoàn thành và lưu**.
2. Chọn polygon trong danh sách.
3. Chọn **Waypoints** hoặc **Xoắn ốc đa giác offset** cho polygon đang chọn.
   Waypoints dùng cùng hình học Polygonal Spiral; Xoắn ốc đa giác giữ phương
   trình analytic để NCTEF bám. Archimedean hiện chỉ tạo đường xem trước.
4. Với Waypoints, nhập cạnh `n` của footprint camera hình vuông. `n` điều
   khiển cả khoảng cách giữa hai lớp offset và khoảng cách tối đa giữa các
   waypoint; chế độ này không bo góc. Với Xoắn ốc đa giác, nhập khoảng cách
   giữa các lớp và bán kính bo góc R (0–50 m); không có khoảng waypoint riêng.
   Hai chế độ dùng cùng vị trí UAV làm gốc chọn điểm bắt đầu.
5. Nhấn **Generate**. Waypoints hiển thị các điểm đánh số, lưu tuyến vào
   `data/waypoints.json` và lưu hình học tham chiếu analytic cùng khu vực trong
   file Polygonal Spiral. Xoắn ốc đa giác vẽ lớp offset nét cyan, đoạn
   đi theo chu vi màu đỏ, connector N→A kế tiếp màu xanh lá, mũi tên chiều bay
   CCW và các đỉnh A, A1, A2 cùng điểm N. Những góc phù hợp được thay bằng cung
   tròn tiếp tuyến với hai đoạn thẳng. Tooltip hiển thị phương trình tham số
   `x(t)=cx+R cos(θ0+Δθt)`, `y(t)=cy+R sin(θ0+Δθt)`, `0≤t≤1`. Bản đồ lấy mẫu
   phương trình để vẽ; JSON không lưu chuỗi điểm lấy mẫu.

Trong tab **Mission**, Waypoints cho phép cấu hình độ cao AGL, tốc độ, ngưỡng
cảnh báo khoảng cách tới waypoint đầu và hành động kết thúc. Chỉ cần Load rồi
Start Mission; Start tự Build actions, tạo MissionPlan, Validate và Upload
trước khi hiện xác nhận chạy. Sau xác nhận, PX4 tự Arm, cất cánh và chạy
Mission; UAV phải đang Landed, telemetry Fresh và SITL đã xác nhận. Ngưỡng
khoảng cách waypoint đầu chỉ tạo cảnh báo để người vận hành kiểm tra, không
chặn Start. Tốc độ waypoint mặc định là 2.5 m/s. Chế độ này không dùng
NCTEF/Offboard. Polygonal Spiral có ô độ cao bám quỹ đạo AGL riêng và V_ref
mặc định 2.5 m/s. Ô này không thay đổi độ cao Takeoff thủ công trên trang UAV.
Thẻ **Độ cao thực hiện nhiệm vụ** phía trên hiển thị độ cao mục tiêu của thuật
toán đang chọn; độ cao thực tế vẫn nằm ở Telemetry **Độ cao tương đối**.

Sau khi Waypoints Mission kết thúc, chỉ đổi thuật toán khi telemetry Fresh
xác nhận UAV **Disarmed · Landed**. Chọn **Xoắn ốc đa giác offset** sẽ xóa
tuyến Waypoints và vệt GPS khỏi bản đồ, xóa route của khu vực đang chọn khỏi
`data/waypoints.json`, đồng thời xóa quỹ đạo tham chiếu của khu vực đó trong
`data/polygonal_spiral_trajectories.json`. Polygon tìm kiếm và flight log vẫn
được giữ. Nhấn Generate để tạo tuyến Polygonal Spiral mới; muốn chạy Waypoints
lại thì Generate Waypoints lần nữa.

Bản đồ phân biệt polygon, tâm Spiral và từng segment quỹ đạo. Khu vực lõm có
thể tạo nhiều segment; không có đường nối ngoài vùng. Xóa/tạo lại bằng cách
đổi tham số và nhấn Generate.

Trong tab **Khu vực**, phần **Hiển thị trên bản đồ** bật/tắt hình khu vực,
đường quỹ đạo đã tạo và vệt GPS của UAV. Quỹ đạo tham chiếu màu Amber `#F59E0B`
nét đứt; vệt GPS màu Emerald `#10B981` nét liền, mỏng còn khoảng 65% so với
trước. Không có
đường highlight riêng cho chặng tiếp cận hoặc đoạn đang bám. Nút **Xóa đường
bay UAV** xóa toàn bộ vệt đang hiển thị, không xóa quỹ đạo trong file. Vệt được
giữ đầy đủ cho tới khi bạn chủ động xóa, không tự cắt bỏ
các điểm cũ khi UAV tiếp tục di chuyển.
Vệt cũ được giữ khi telemetry ngắt; khi kết nối lại, đường mới bắt đầu thành
một đoạn riêng để không nối liền qua khoảng mất tín hiệu.

## Dùng trang Bản đồ + Test thuật toán

Phase 5 thêm trang kiểm thử NCTEF offline trong thanh điều hướng bên trái.
Trang nhận vị trí theo local NED ngang (North/East, mét), chạy controller
Python và vẽ hình học/vector lên bản đồ. Cần Internet để tải nền OpenStreetMap.

1. Chạy GUI bằng `.venv/bin/python main.py` hoặc lệnh trong phần bắt đầu nhanh.
2. Chọn **Test NCTEF** ở thanh bên trái.
3. Bấm **Load Example** để điền ví dụ (gốc O được đặt tại tâm bản đồ), hoặc
   chọn **Chọn gốc O** và click bản đồ. Sau đó chọn UAV/P, rồi chọn A và B.
4. P/A/B được hiển thị theo Descartes gốc O: `x=East−East_O`,
   `y=North−North_O`. Kiểm tra phương trình AB, `V_ref` và `k_e`; bấm
   **Run Algorithm**. Bản đồ hiện Q, đoạn P–Q, đường AB đỏ nét đứt, tangent
   xanh dương và pháp tuyến xanh lá tại Q, cùng vận tốc tổng hợp màu tím tại
   UAV. Bảng bên phải hiện Q, t/n, các thành phần vận tốc và V_d theo cặp
   Cartesian `(x,y)=(East,North)`.
5. Đổi vị trí hoặc tham số sẽ xóa kết quả cũ. **Reset Result** chỉ xóa kết quả;
   **Xóa UAV**, **Xóa A/B**, **Xóa gốc O** và **Clear All** xóa dữ liệu tương ứng.
   **Clear All** cũng xóa Q, P–Q, vệt bay và các số liệu trực quan của lượt bám trước.

`V_ref` phải dương, `k_e` không âm và A/B không được trùng nhau. Phương trình
hình học và controller dùng đường thẳng vô hạn qua A/B; vị trí hình chiếu có
thể nằm ngoài đoạn hữu hạn AB. Phương trình trên GUI dùng hệ Descartes lấy
điểm O trên bản đồ làm gốc, `x=East−East_O`, `y=North−North_O`, hiển thị
`y=ax+b` hoặc `x=c` cho đường đứng. `V_ref` là độ lớn vận tốc ngang mong muốn;
luật NCTEF hiện tại giữ `|V_d|=V_ref`. Tỷ lệ vector chỉ điều chỉnh chiều dài
mũi tên tổng hợp màu tím trên bản đồ, không thay đổi vận tốc tính toán. Hai
vector thành phần tiếp tuyến/pháp tuyến chỉ hiện trong bảng kết quả.

Hai tham số `V_ref` và `k_e` trong tab **Setup** và **UAV** được đồng bộ hai
chiều: sửa ở tab nào thì ô bên kia cập nhật theo. `V_ref` phải nằm trong khoảng
`0.1–5.0 m/s`; **Run Algorithm** dùng giá trị chung cho phép thử offline, còn
**Bắt đầu bám đường** dùng nó cho UAV SITL. `k_e` phải không âm. **Load Example**
đặt `V_ref = 0.5 m/s` và `k_e = 0.3 m⁻¹`.

Trong tab **Setup**, NCTEF chạy offline: không cần kết nối, không dùng Mission
API và không gửi lệnh MAVSDK/Offboard. NCTEF là controller ngang 2D với
`v_D=0`. Tab **UAV** là workflow riêng để bám đoạn AB trên PX4 SITL; nó lấy
mục tiêu độ cao AGL từ ô `Độ cao Takeoff` trên trang UAV.

### Bám một đoạn thẳng · Phase 7 hoàn thành trên SITL

Trong trang **Bản đồ + Test thuật toán**, cột bên phải có hai tab **Setup** và
**UAV**. Setup dùng để chọn gốc O, vẽ đoạn AB, xem phương trình và kiểm tra
NCTEF offline. Điểm P chọn bằng tay chỉ dành cho phép tính offline. Tab UAV dùng
cùng kết nối MAVSDK với trang UAV chính; không tạo kết nối thứ hai.

Các bước dưới đây là quy trình có thể dùng để lặp lại kiểm tra; người dùng đã
xác nhận Phase 7 hoàn thành trên PX4 SITL. Log chi tiết từng bước không được lưu.

1. Khởi động PX4 SITL/Gazebo. Trong tab **UAV**, kết nối, xác nhận PX4 SITL và
   đợi telemetry Fresh cùng local position health OK. Nếu PX4 hiện `Yaw estimate
   error` hoặc cảnh báo preflight/failsafe, đừng Arm/Takeoff.
2. Arm và Takeoff thủ công ở trang **UAV** chính. Đặt độ cao Takeoff mong muốn
   rồi đợi UAV ổn định; tab test không tự Arm hoặc Takeoff.
3. Trong tab **Setup**, chọn O rồi chọn A và B để tạo đoạn ngắn theo hướng bay
   mong muốn, sao cho B nằm phía trước UAV. Kiểm tra đường và phương trình. O
   chỉ đổi hệ tọa độ Descartes dùng để hiển thị; điều khiển dùng tọa độ GPS đổi
   sang local NED theo telemetry hiện tại.
4. Sang tab **UAV**, kiểm tra mục tiêu AGL lấy từ ô Takeoff; dùng `V_ref` chung
   khoảng 0.3–0.5 m/s cho lần đầu rồi bấm **Bắt đầu bám đường**. Backend yêu cầu SITL
   được xác nhận, telemetry Fresh, local position OK, UAV Armed/In-air, không
   chạy Mission và PX4 không còn status nghiêm trọng. Vận tốc ngang tổng hợp
   không vượt `V_ref` đã đặt (tối đa 5.0 m/s). Offboard thủ công riêng vẫn bị
   giới hạn ở 1.0 m/s.
5. Xác nhận Flight Mode `OFFBOARD`, UAV đi về AB, cross-track `e_ct` giảm, Q nằm
   trên đường và độ cao giữ gần mục tiêu. Khi UAV tới trong 1.5 m quanh B (hoặc
   qua B với cross-track nhỏ), controller dừng và PX4 chuyển `HOLD`.
6. Thử **Pause · Hold**, **Resume** và **Stop · Hold**. Kiểm tra thu hồi xác
   nhận SITL hoặc disconnect khi đang bám; xác nhận controller dừng/failsafe PX4
   hoạt động theo cấu hình.

Tab UAV hiển thị kết nối, nguồn, freshness, Armed/In-air, flight mode, local
health, GPS, vị trí NED, AGL, độ cao mục tiêu, vận tốc và PX4 status. Bản đồ
hiển thị marker UAV thật, điểm chiếu Q, sai số P–Q và vệt bay. NCTEF cập nhật
10 Hz từ local NED trong MAVSDK worker; endpoint kết thúc phiên bằng Hold.

Chỉ thử với PX4 SITL, không dùng UAV thật. Nếu có preflight/failsafe hoặc Stop
không xác nhận Hold, không Start lại cho tới khi đã kiểm tra trạng thái PX4.
Phase 7 đã được người dùng xác nhận hoàn thành; Phase 6 được kiểm tra trong tích
hợp đó, nhưng lượt Offboard độc lập không được ghi nhận riêng.

### Bám toàn tuyến Polygonal Spiral · Phase 8 hoàn thành trên SITL

Trang **Bản đồ** có tab **Khu vực** để tạo/lưu quỹ đạo và tab **Mission** để
nạp, xem trước và bám các segment Polygonal Spiral của khu vực đang chọn. Đây
là luồng Offboard riêng; nó không biến tuyến thành `MissionPlan` waypoint.
Người dùng xác nhận đã kiểm thử Phase 8 trên PX4 SITL và phase đạt; log riêng
theo từng lượt không được lưu trong repository.

1. Khởi động PX4 SITL/Gazebo theo phần bắt đầu nhanh. Mở GUI, vào **Bản đồ** và
   chọn khu vực có Polygonal Spiral đã lưu. Nếu chưa có tuyến, tạo và lưu tuyến
   ở tab **Khu vực**.
2. Mở tab **Khu vực**, tạo và lưu lại Polygonal Spiral để JSON có đoạn cuối
   `terminal_transition` vào trọng tâm. Sau đó mở tab **Mission** và kiểm tra
   đúng khu vực, số segment, có một đoạn vào trọng tâm và tổng chiều dài. Tuyến
   cũ vẫn xem trước được nhưng Start sẽ yêu cầu tạo lại.
   Kết nối PX4 SITL, đợi telemetry Fresh/local position OK rồi bật xác nhận SITL.
   Nếu PX4 báo lỗi preflight hoặc failsafe, không Arm/Takeoff.
3. Arm và Takeoff thủ công từ tab Mission hoặc trang UAV; ô **Takeoff** chỉ
   đặt độ cao cho lệnh cất cánh thủ công. Trước khi bám, đặt riêng **Độ cao bám
   quỹ đạo AGL** trong panel Mission; giá trị này được chốt khi bắt đầu lượt.
4. Đặt `V_ref` thấp, khoảng 0.3–0.5 m/s cho lần chạy đầu, rồi nhấn
   **Bắt đầu bám quỹ đạo**. UAV đi từ vị trí hiện tại tới đầu tuyến nếu cần,
   sau đó bám lần lượt các segment đã lưu. Chặng tiếp cận chỉ tồn tại trong
   lượt chạy, không sửa JSON. Ở `circular_arc`, NCTEF tính cross-track theo
   tiếp tuyến tại điểm chiếu Q. Độ lớn vận tốc đặt trên cung và đoạn thẳng đều
   bằng `V_ref`; hướng vector vẫn đổi theo tiếp tuyến và cross-track.
5. Theo dõi mode `OFFBOARD`, segment hiện tại, `e_ct`, khoảng cách tới đầu mút
   và độ cao. Ở lớp offset cuối, UAV phải quét đường bao mở rồi bám segment cuối từ
   điểm N vào trọng tâm polygon offset trong cùng. Quỹ đạo tham chiếu là nét
   đứt màu Amber; vệt GPS thực tế là nét liền màu Emerald; marker UAV màu Cyan
   có vòng pulse. Không có đường highlight riêng cho chặng tiếp cận hoặc segment
   đang bám.
6. Dùng **Pause · Hold**, **Resume** và **Stop · Hold** để kiểm tra điều khiển
   phiên. Khi hoàn tất segment cuối, app yêu cầu PX4 RTL về Home. Tab Mission
   chuyển sang `RETURNING`; sau khi telemetry xác nhận hạ cánh, trạng thái thành
   `RTH_COMPLETED`. Bấm Stop/Hold giữa tuyến vẫn dừng bám và giữ vị trí.

Tuyến cũ không có cung vẫn đọc và bám như trước. Để áp dụng bán kính mới, tạo
lại tuyến ở tab **Khu vực**, kiểm tra số cung bo góc trong thông báo và tab
**Mission**, rồi mới chạy SITL.

Ứng dụng không tự Arm/Takeoff; chỉ dùng PX4 SITL. `V_ref` tối đa 5.0 m/s,
nhưng nên bắt đầu thấp. Kiểm tra cảnh báo PX4 và trạng thái failsafe trước mỗi
lượt bay.

### Ghi log và phân tích hiệu suất · Phase 9 đang chờ kiểm thử SITL

Mỗi lượt **Bắt đầu bám quỹ đạo** hoặc **Start Mission** Waypoints được PX4 chấp
nhận sẽ tạo Flight ID riêng. Metadata flight, samples telemetry và events nằm
trong `data/flight_logs.db`; writer dùng thread riêng và ghi theo batch. Khi mở
lại ứng dụng, flight còn hoạt động được đổi thành `INTERRUPTED` vì chưa có xác
nhận an toàn rằng lượt bay đã kết thúc.

1. Kết nối PX4 SITL, chờ telemetry Fresh/local position OK, xác nhận SITL và
   kiểm tra cảnh báo preflight trước khi bay.
2. Chạy Waypoints Mission hoặc Polygonal Spiral. Mở trang **Phân tích**: flight
   mới xuất hiện lần lượt là `Flight N (Waypoints)` hoặc
   `Flight N (Bám quỹ đạo)`. Metrics và biểu đồ được cập nhật khi có mẫu mới.
3. Với Waypoints, nhấn **Pause** rồi **Resume**; kiểm tra trạng thái Mission và
   tốc độ thực tế trong biểu đồ. **Stop · Hold** dừng Mission, yêu cầu PX4 giữ
   vị trí và đóng flight với trạng thái `STOPPED`. Với bám quỹ đạo, có thể dùng
   Pause/Resume/Stop · Hold hiện có ở panel Mission.
4. Waypoints ghi cross-track tới đoạn hiện do PX4 thực hiện, tốc độ đặt từ
   Mission và tốc độ thực từ telemetry. Bám quỹ đạo ghi sai lệch NCTEF và vận
   tốc đặt/thực. Hai kiểu bay dùng cùng trang metrics và biểu đồ; tab mỗi flight
   hiển thị nhãn thuật toán để so sánh.
5. Khi Mission kết thúc bằng RTL, log tiếp tục ghi đến khi PX4 xác nhận hạ cánh;
   trạng thái cuối là `RTH_COMPLETED`. Với bám quỹ đạo, dùng RTL khi log còn
   `RUNNING`/`PAUSED` để ghi chặng trở về. Nếu mất kết nối trước xác nhận hạ
   cánh, flight thành `INTERRUPTED`.
6. Chọn một flight đã kết thúc rồi **Xóa chuyến bay**. Chỉ flight đang chọn cùng
   samples/events của nó bị xóa; lịch sử flight khác vẫn còn sau khi khởi động
   lại GUI. Flight đang chạy, Pause hoặc `RETURNING` không thể xóa.

Metrics là RMS, max absolute và mean absolute cross-track trên các mẫu có
`cross_track_error_m`; Completion là tiến độ quỹ đạo lớn nhất đã ghi; Duration
là thời gian từ Start đến kết thúc (bao gồm RTH); Segment transitions chỉ đếm
các đoạn tuyến đã lưu, không tính chặng tiếp cận. Time within tolerance là tỷ
lệ thời gian dựa trên các khoảng mẫu có CTE hợp lệ trong ±1.5 m. Trước khi có
mẫu hợp lệ, GUI hiển thị `N/A`.

Phase 9 đã được triển khai trong source nhưng **chưa nghiệm thu**. Cần xác nhận
trên SITL rằng cả hai kiểu bay được gắn nhãn đúng, mẫu/metrics cập nhật,
Pause/Resume/Stop Waypoints hoạt động, RTL được ghi tới lúc hạ cánh, xóa riêng
flight và khôi phục lịch sử sau khởi động lại đều hoạt động như mô tả.

## Kiểm tra

Chạy toàn bộ unit tests (không cần PX4/Gazebo):

```bash
python -m unittest discover -s tests -v
```

Test bao gồm hình học Archimedean/Polygonal Spiral, đồng bộ lưu trữ khu vực,
đổi hệ tọa độ WGS84/ENU/NED, MAVSDK action interlock, telemetry lifecycle và
NCTEF (cardinal headings, projection/sign, giới hạn đầu vào, vector
decomposition). Kết quả và tổng số test gần nhất được ghi trong báo cáo Phase 5
của `AGENTS.md`; unit tests offline không thay thế kiểm tra SITL.

## Hướng nghiên cứu sau

- Đánh giá planner trên polygon thực và cải tiến bao phủ vùng biên/góc.
- Chọn chiến lược connector an toàn hoặc trajectory kiểu offset thích nghi.
- Mở rộng từ kiểm thử NCTEF trên một đường sang progress và bám nhiều segment
  Polygonal Spiral; xem
  [`docs/trajectory_tracking_interface.md`](docs/trajectory_tracking_interface.md).
- So sánh Cascaded PID và Backstepping trong module control riêng.
- Nghiên cứu Offboard để gửi setpoint liên tục; Mission API chỉ giữ làm luồng
  waypoint dự phòng/đối chứng.
- Sau đó mới triển khai phân vùng, phối hợp, phát hiện lỗi và phân phối lại
  nhiệm vụ cho nhiều UAV.

Không khẳng định GUI, PX4 hoặc điều khiển bay đã được kiểm chứng chỉ từ việc
code tồn tại. Bản đồ Leaflet/MapTiler cần Internet; không đưa API key vào log
hoặc tài liệu công khai.

## Bắt đầu nhanh: mở Terminal và chạy chương trình

### Linux: chạy GUI bản đồ

Mở Terminal trong VS Code bằng **Terminal → New Terminal**, hoặc mở ứng dụng
Terminal của Linux. Trước tiên chuyển đến thư mục dự án:

```bash
cd /home/god/uav_code
```

Chỉ làm bước cài đặt này lần đầu, hoặc khi tạo lại môi trường Python:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Mỗi lần chạy ứng dụng, mở Terminal tại thư mục dự án rồi chạy:

```bash
cd /home/god/uav_code
source .venv/bin/activate
python main.py
```

Cửa sổ **UAV Search & Rescue** sẽ mở. Chọn **Bản đồ** để vẽ polygon và tạo
Waypoints/Spiral theo mục [Dùng Spiral trên bản đồ](#dùng-spiral-trên-bản-đồ).
Chỉ dùng GUI bản đồ và sinh quỹ đạo thì không cần khởi động PX4/Gazebo.

### Linux: chạy GUI cùng PX4 SITL và Gazebo Sim

Cần hai Terminal. Trước khi chạy, dừng phiên PX4/Gazebo cũ bằng **Ctrl+C** ở
Terminal đang chạy phiên đó.

**Terminal 1 — PX4/Gazebo:**

```bash
cd /home/god/uav_code
bash scripts/start_sitl_ho_guom.sh /home/god/PX4-Autopilot
```

Đường dẫn `/home/god/PX4-Autopilot` là checkout trên máy phát triển hiện tại;
nếu PX4 nằm ở nơi khác, thay bằng đường dẫn thư mục PX4 của bạn. Giữ Terminal 1
mở. Script khởi chạy Gazebo với world có GPS gốc Hồ Gươm, rồi chạy PX4 SITL.

**Terminal 2 — ứng dụng GUI:**

```bash
cd /home/god/uav_code
source .venv/bin/activate
python main.py
```

Trong GUI, mở trang **UAV**, dùng URI mặc định `udpin://0.0.0.0:14540` và bấm
**Connect**. Đợi telemetry chuyển sang **Fresh**. Với world này, GPS dự kiến
gần `21.0285, 105.8542`; trang cũng hiện độ cao tuyệt đối, độ cao tương đối và
vị trí/vận tốc NED. Chỉ đánh dấu xác nhận **PX4 SITL + Gazebo** khi đúng là
đang kết nối SITL. Xác nhận này mở khóa các nút lệnh; nó không tự nhận dạng loại
UAV.

Trong ảnh SITL gần nhất PX4 báo `Preflight Fail: Yaw estimate error`. Khi còn
cảnh báo preflight nghiêm trọng, không bấm **Arm** hoặc **Takeoff**. Để kiểm tra
Phase 3 chỉ cần xem GPS, NED, health và telemetry Fresh; không cần cho UAV bay.

Khi kết thúc, bấm **Disconnect** trong GUI rồi nhấn **Ctrl+C** ở Terminal 1 để
dừng PX4/Gazebo. Đóng GUI bằng nút đóng cửa sổ hoặc **Ctrl+C** ở Terminal 2.

### Nếu chương trình không kết nối hoặc không hiện tọa độ

- Nếu Python báo thiếu package, xác nhận Terminal đã bật `.venv`, sau đó chạy
  `python -m pip install -r requirements.txt`.
- Nếu trạng thái UAV là **Disconnected** hoặc tọa độ là `—`, kiểm tra Terminal 1
  xem PX4 đã khởi động và Gazebo đã spawn model chưa. Khi SITL đang chạy, xem các
  topic cảm biến bằng:

  ```bash
  gz topic -l | grep -E 'clock|pose/info|navsat|imu'
  ```

- Nếu bản đồ không tải, cần kết nối Internet để nạp Leaflet/MapTiler.
