# M4 — Task Ledger và Mission Coordinator

**Trạng thái hoàn thành theo xác nhận của người dùng ngày 2026-12-30.**
Phạm vi nghiệm thu gồm nhận kế hoạch từ Generate, xem nhóm và ghi phân công
trên trang Phân nhiệm vụ.

## Đã làm

- Generate đưa phiên bản tuyến và các nhóm từ M3 vào sổ nhiệm vụ. Mỗi nhóm có
  định danh riêng, UAV đề xuất, phương thức bay, hình học tuyến và thông tin
  phiên bản. Sổ lưu trong bộ nhớ của phiên ứng dụng.
- Trang **Phân nhiệm vụ** hiển thị nhóm, UAV, chiều dài, trạng thái, tiến độ và
  xác nhận. **Ghi phân công** kiểm tra lại telemetry, GPS, System ID, health và
  preflight rồi ghi toàn bộ kế hoạch trong một lần. Một UAV không đủ điều
  kiện sẽ chặn cả lần ghi và giao diện hiện lý do.
- Coordinator dành một mã lượt chạy cho kế hoạch đã phân công. Executor sẽ
  báo sự kiện theo mã lượt, mã nhóm, UAV và số thứ tự. Kiểm tra và ghi trạng
  thái dùng chung một khóa, tránh ghi hai lần và tránh sự kiện đến muộn
  cập nhật nhầm kế hoạch.
- Nhóm chuyển từ `PENDING` sang `ASSIGNED`, rồi sang `IN_PROGRESS` khi có xác
  nhận bắt đầu. Tiến độ 100% chỉ là số đo. `COMPLETED` cần sự kiện hoàn thành
  kèm bằng chứng. `INTERRUPTED` cần xác nhận dừng hoặc gián đoạn.
- Mất kết nối, telemetry cũ hoặc sai System ID trong một lượt chạy đưa nhóm
  chưa kết thúc sang `UNKNOWN`. Tiến độ đã ghi được giữ lại. Kết nối lại
  không tự đổi nhóm thành đang chạy hay hoàn thành. UAV còn lượt chạy chưa
  xác định sẽ bị chặn khi ghi hoặc dành lượt chạy mới.
- Generate lại tạo phiên bản kế hoạch mới. Kết quả của lượt trước vẫn tra
  được theo mã lượt. Xóa tuyến đang xem sẽ bỏ kế hoạch hiện hành khỏi trang
  Phân nhiệm vụ.

## File đổi

- `swarm/mission_coordinator.py` giữ mô hình sổ nhiệm vụ và giao diện sự kiện
  dùng chung cho Waypoints và bám quỹ đạo liên tục.
- `GUI/task_ledger_page.py` hiển thị sổ nhiệm vụ và thao tác ghi phân công.
- `GUI/main_window.py` chuyển kết quả Generate và trạng thái Fleet vào
  Coordinator, đồng thời mở mục Phân nhiệm vụ trên thanh bên.
- `tests/test_mission_coordinator.py` kiểm tra vòng đời, điều kiện sẵn sàng,
  ghi đồng thời, mất kết nối và cách ly phiên bản.

## Kiểm tra và kết quả

- `.venv/bin/python -m unittest discover -s tests -q` đạt 103 bài kiểm tra,
  gồm 7 bài riêng cho M4.
- Kiểm tra Qt ngoài màn hình với bản đồ giả xác nhận điều hướng, nhận bản phân
  công qua signal, nút khóa khi thiếu điều kiện, ghi thành công khi đủ điều
  kiện và xóa kế hoạch hiện hành khỏi bảng.
- `git diff --check` đạt trong lượt triển khai.
- Người dùng xác nhận M4 hoàn thành sau khi nhận checklist GUI. Xác nhận
  không kèm biên bản từng ca kiểm tra hoặc log bay.

## Checklist nghiệm thu GUI

1. Kết nối đội SITL như M3. Tạo tuyến **Waypoints** ở Bản đồ và mở
   **Phân nhiệm vụ**. Đối chiếu nhóm, UAV và chiều dài với preview.
2. Khi các UAV đủ điều kiện, bấm **Ghi phân công**. Bảng phải chuyển tất cả
   nhóm sang **Đã phân công**, giữ tiến độ **—** và khóa thao tác ghi lặp.
3. Tạo tuyến khác, ngắt kết nối một UAV đã được đề xuất rồi mở
   **Phân nhiệm vụ**. Nút phải khóa, hiện lý do và không có nhóm nào tự
   chuyển sang **Đã phân công**. Kết nối lại hoặc Generate để cập nhật đội.
4. Lặp lại với **Xoắn ốc đa giác offset**. Kiểm tra nhóm và tổng chiều dài
   gồm các cung. Generate lại phải hiện phiên bản mới.

## Giới hạn và mốc tiếp theo

M4 dùng sự kiện giả lập để kiểm tra tiến độ và kết thúc lượt. Giao diện hiện
cho ghi phân công và đọc trạng thái kế hoạch. Đóng ứng dụng sẽ kết thúc phiên
sổ nhiệm vụ. M5 sẽ nối executor Waypoints vào Coordinator, còn M6 sẽ nối
executor bám quỹ đạo liên tục.
