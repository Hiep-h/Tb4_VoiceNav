# Robot giữ khoảng cách với người (proxemics), mô phỏng Gazebo và cách đánh giá

Tài liệu này mô tả hai phần thêm vào cho yêu cầu môn học: chạy trên mô phỏng 3D, gắn với
các nghiên cứu gần đây, và có kết quả đo được.

1. **Proxemics trong Nav2**: robot đi vòng, giữ vùng riêng quanh người thay vì chỉ dừng
   lại khi gặp người (tương tác **không gian**, *spatial*).
2. **Đo và so sánh**: số liệu khách quan khi robot đi gần người, và thời gian người dùng
   xác nhận qua từng kênh (web, nút trên robot, cử chỉ 👍, giọng nói), cho phần **lời nói /
   không lời / xã hội** (*verbal / non-verbal / social*).

> **Trạng thái:** code và test logic đã xong (test chạy không cần ROS). Gazebo, Nav2 với
> lớp proxemics và các node ROS **chưa được chạy**, vì máy phát triển không có ROS. Cần chạy
> thử trên laptop đã cài `ros-humble-turtlebot4-simulator`, theo
> [HUONG_DAN_CHAY mục 14](../HUONG_DAN_CHAY.md#14-mô-phỏng-gazebo-proxemics-và-đo-kết-quả).

---

## 1. Gắn với nghiên cứu

| Nghiên cứu | Nội dung lấy dùng | Trong code |
|---|---|---|
| Hall (1966), *The Hidden Dimension* | Các vùng khoảng cách: thân mật < 0,45 m, cá nhân < 1,2 m, xã hội < 3,6 m | `proxemics.zone`, các mốc đo của `hri_metrics` |
| Kirby, Simmons, Forlizzi (2009), COMPANION, RO-MAN | Chi phí quanh người là Gaussian **không đối xứng**: phía trước người đang đi rộng hơn phía sau | `proxemics.person_cost` |
| Singamaneni và cs. (2024), khảo sát điều hướng có ý thức xã hội, *IJRR* 43(10):1533–1572 | Ghép chi phí xã hội vào costmap của bộ lập đường; chia chỉ số đánh giá thành an toàn, thoải mái, hiệu quả | Lớp `proxemics_layer` trong Nav2; ba nhóm chỉ số của `hri_metrics` |
| Nahum, Edan, Oron-Gilad (2025), *Advancing a taxonomy for proxemics in robot social navigation*, arXiv:2503.14931 | Phân loại các yếu tố proxemics khi robot đi giữa người (khoảng cách, hướng, chuyển động của người); đưa proxemics thành một lớp riêng trong ngăn xếp điều hướng | Lớp riêng `proxemics_layer` có tính hướng và vận tốc người; các ý khảo sát ở mục 4 |
| Chhetri và cs. (2025), arXiv:2510.22448 | Tổng quan về benchmark tương tác người–robot: cần chỉ số khách quan kèm đánh giá chủ quan, kịch bản lặp lại được | Kịch bản người ảo cố định (`sim_scenario`), so sánh A/B, khảo sát Likert |

Đóng góp của nhóm không nằm ở thuật toán mới. Nhóm đưa các mô hình trên vào **robot giao
hàng thật**, trên map thật của phòng lab, rồi so sánh hai chính sách bằng cùng một bộ chỉ
số, trong mô phỏng lẫn trên robot thật.

---

## 2. Thiết kế

```
camera (thật: YOLO + depth, mô phỏng: sim_people)
   │  /person_detections  (khoảng cách, góc, id)
   ▼
proxemics_node ── TF map→base_link ──► vị trí người trên map ── Tracks ──► vận tốc người
   │  OccupancyGrid /proxemics_grid (cùng kích thước /map, 0..100) + _updates (chỉ ô đổi)
   ▼
Nav2: global_costmap / local_costmap
   plugins: static_layer → proxemics_layer (StaticLayer, use_maximum, trinary false)
            → obstacle/voxel → inflation
   ▼
bộ lập đường né vùng chi phí cao: đi vòng, rộng hơn ở phía trước người đang đi
```

- **Chi phí một người**:
  - trong bán kính thân 0,25 m: 100 (cấm đi);
  - ngoài đó: `peak·exp(−(a²/2σₐ² + s²/2σₛ²))`, với `a` là trục theo hướng đi của người, `s` là trục ngang;
  - σ trước = 0,45 + 0,8·tốc độ (người đi nhanh cần chỗ phía trước rộng hơn); σ sau = 0,35 m; σ ngang = 0,40 m;
  - đứng yên (< 0,15 m/s): hình tròn.
  - `peak = 90` (< 100) nên vẫn đi qua được khi hành lang hẹp. Ô có chi phí < 4 đặt về 0.
- **Tại sao dùng StaticLayer, không viết plugin C++**: StaticLayer của Nav2 Humble đã
  đọc được OccupancyGrid có chi phí từ 0 đến 100 (`trinary_costmap: false`) và cập nhật
  từng phần (`subscribe_to_updates`). Nhờ vậy nhóm không phải biên dịch plugin, và chạy
  được ngay trên TB4 cài từ apt. `use_maximum: true` làm lớp này không bao giờ hạ chi phí
  của tường. Tham số này phải đặt ở cấp costmap; đặt trong `proxemics_layer` thì Humble bỏ qua
  và lớp người ghi đè mất tường của map.
- **Vẫn giữ luật dừng** của `mission_manager` (người trong 0,8 m, ±35° phía trước):
  proxemics làm robot ít phải dừng hơn, nhưng không thay luật an toàn.
- **Mô phỏng** (`sim.launch.py`), có hai lựa chọn world:
  - `world:=warehouse`: world nhà kho có sẵn của TurtleBot 4, kèm map và file trạm S, A–D có sẵn (dùng cho thí nghiệm A/B, ai chạy cũng ra cùng kết quả);
  - map thật của lab (cách dựng ở dưới):
  - `map_to_world` biến map thật (`.pgm`) thành thế giới Gazebo: mỗi ô có vật cản thành tường 0,5 m, gộp thành khối chữ nhật;
  - người đi là `<actor>` đi qua đi lại, người đứng là hình trụ;
  - robot TB4 Standard xuất hiện **đang nằm trên dock**, sau trạm S 0,4 m;
  - `sim_people` lấy vị trí thật của người ảo theo đồng hồ mô phỏng, rồi báo lên `/person_detections` như camera (góc nhìn 70°, xa 6 m). Toàn bộ phần còn lại (mission, web, giọng nói) chạy y như trên robot thật.

---

## 3. Thí nghiệm A/B trong mô phỏng

| | Chính sách A: `stop_only` | Chính sách B: `proxemics` |
|---|---|---|
| Lệnh | `sim.launch.py ... proxemics:=false` | `sim.launch.py ... proxemics:=true` (mặc định) |
| Hành vi | Nav2 chỉ né vật lidar thấy, gặp người thì dừng | Nav2 né vùng riêng của người, vẫn dừng khi người quá gần |

Kịch bản tự sinh từ file trạm:
- một người đứng giữa tuyến A→B, lệch 0,3 m;
- một người đi ngang tuyến B→C, qua lại.

Mỗi chính sách chạy **≥ 5 lần**, cùng một đơn A→B rồi B→C (`auto_confirm_s:=5` để không cần người bấm). Sau đó:

```bash
ros2 run robot_bringup hri_eval            # bảng trung bình ± độ lệch chuẩn theo nhãn
```

| Nhóm | Chỉ số (`hri_metrics`) | Tốt hơn khi |
|---|---|---|
| An toàn | `min_person_m` (gần người nhất), `time_intimate_s` (< 0,45 m) | lớn hơn / nhỏ hơn |
| Thoải mái | `time_personal_s` (< 1,2 m), `stops`, `blocked_events` | nhỏ hơn |
| Hiệu quả | `delivery_s_mean`, `path_m`, `orders_done`, `orders_failed` | nhỏ hơn (thời gian), nhiều hơn (đơn xong) |

Dự đoán cần kiểm chứng:
- B tăng `min_person_m` và giảm `time_personal_s` cùng số lần dừng;
- B đổi lại quãng đường dài hơn một chút.

Nếu A bị kẹt mãi trước người đứng yên (chính sách chỉ dừng không có lối ra), thì đó cũng là
một kết quả cần ghi lại.

Giới hạn cần nói rõ trong báo cáo:
- actor của Gazebo không có va chạm, nên lidar không thấy người đi; chỉ "camera" thấy;
- `sim_people` không xét tường che khuất;
- người ảo đi theo quỹ đạo cố định, không phản ứng lại robot.

---

## 4. Trên robot thật và khảo sát người dùng

**Khách quan**: chạy `demo.launch.py proxemics:=true` (hoặc `false`) cùng
`ros2 run robot_bringup hri_metrics --ros-args -p people_source:=camera -p label:=that_proxemics`.
Ngoài đời không có vị trí "thật" của người, nên chỉ số lấy từ những gì camera thấy.

**Kênh xác nhận** (*verbal / non-verbal*): mỗi người tham gia nhận hàng 4 lần, mỗi lần dùng
một kênh, thứ tự kênh đảo giữa các người (Latin square) để bớt ảnh hưởng của việc quen dần:

| Kênh | Cách xác nhận |
|---|---|
| WEB | bấm trên điện thoại |
| HMI | nút 3 trên robot |
| GESTURE | giơ 👍 trước camera 1 giây |
| VOICE | nói "đã nhận hàng" |

```bash
ros2 run mission_manager hri_report --since 2026-12-15 --csv xac_nhan.csv
```

Lệnh trên lấy từ CSDL mission (bảng audit + lịch sử đơn) thời gian từ lúc robot tới trạm
đến lúc xác nhận, theo từng kênh (số lần, trung bình, trung vị, nhanh và chậm nhất).

**Chủ quan**: sau mỗi lượt, người tham gia trả lời thang Likert 1–5 (các ý theo mục tiêu
an toàn / thoải mái / dễ hiểu mà các khảo sát ở mục 1 dùng):

1. Tôi thấy an toàn khi robot đi ngang qua.
2. Robot giữ khoảng cách phù hợp với tôi.
3. Tôi hiểu robot định đi đâu.
4. Cách xác nhận này dễ dùng.
5. Tôi muốn dùng cách xác nhận này lần sau.

Với 6–10 người tham gia: báo cáo trung vị và khoảng tứ phân vị, so cặp bằng Wilcoxon (mẫu
nhỏ, thang thứ bậc). Không kết luận "có ý nghĩa thống kê" khi ít hơn 6 người. Trước khi làm
cần xin phép người tham gia, và không ghi hình mặt nếu họ không đồng ý.
