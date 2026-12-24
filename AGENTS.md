# Hướng dẫn cho Codex / AI agent (và người) chạy robot

Robot giao hàng TurtleBot 4, ROS 2 Humble, Ubuntu 22.04. Trả lời người dùng bằng tiếng Việt.

## Chạy trên robot thật: chỉ dùng script này

Chạy từ thư mục gốc của repo:

```bash
bash scripts/chay_robot.sh update   # khi có code mới: git pull main + build
bash scripts/chay_robot.sh          # chạy cả hệ thống, robot đang nằm trên dock
bash scripts/chay_robot.sh check    # terminal khác, sau khoảng 1 phút: kiểm tra đủ chưa
```

**Không tự ghép lệnh `ros2 launch` và không dùng `mission.launch.py` cho robot thật.** Các lệnh ngắn
trong README là ví dụ, thiếu tham số. Muốn xem lệnh đầy đủ mà chưa chạy: `DRY=1 bash scripts/chay_robot.sh`.

Đổi khi cần:

| Tình huống | Cách chạy |
|---|---|
| Robot không ở dock mà đứng ở trạm A | `START=A bash scripts/chay_robot.sh` |
| Map / file trạm khác (luôn đi theo cặp) | `MAP=... DEST=... bash scripts/chay_robot.sh` |
| Thêm tham số | `bash scripts/chay_robot.sh rviz:=true` |

Mặc định: map `~/maps/lab.yaml`, trạm `~/maps/lab_tram.yaml`. Không thấy file thì script dừng và liệt kê
file đang có: hỏi người dùng chọn file nào, đừng đoán.

## Script đã thêm sẵn những gì, thiếu thì lỗi gì

| Tham số | Thiếu thì |
|---|---|
| `cloud_env:=$HOME/.tb4_mission/cloud.env` | Mission không có ô "Cloud", web khách báo robot ngoại tuyến, đơn khách không hiện để duyệt |
| `robot_audio:=robot` | Có thể nghe bằng mic laptop thay vì mic trên robot |
| `voice_policy:=voice` | Mặc định của `mission.launch.py` là `confirm`: nói "đã nhận hàng" bị từ chối |
| `inspect:=true` | Không kiểm tra vật cấm (bật lửa, kéo, pin) |
| `initial_station:=S` | Robot không biết mình đang ở đâu trên map |

- **Không thêm `push_to_talk:=true`**: có nó thì phải bấm nút robot mới nghe. Mặc định mic tắt khi robot
  chạy, tự mở khi robot đứng ở trạm hoặc chờ đơn, tắt lúc robot nói.
- **Không thêm `nav:=false`** trừ khi Nav2 đã chạy riêng (script tự nhận ra). Nav2 chạy riêng không có
  vùng tránh người.
- **Chỉ một mission chạy một lúc.** `fake_robot.py` hoặc mission thứ hai sẽ lấy mất đơn của web khách.

## Sau khi chạy

1. Mở http://localhost:8080. Vừa cập nhật code thì bấm `Ctrl+Shift+R` một lần.
2. Phải thấy: ô "Cloud: đã kết nối", bản đồ có màu quanh tường (Costmap), ô Giọng nói báo đang nghe.
3. Cho robot rời dock bằng nút **Rời dock** trên web. Hỏi người dùng trước mọi lệnh làm robot di chuyển.

| Thấy | Làm |
|---|---|
| "Chưa nhận được costmap từ Nav2" | Chạy `check`; Nav2 chưa chạy hoặc khác `ROS_DOMAIN_ID` / namespace |
| Không có ô Cloud | Thiếu file `~/.tb4_mission/cloud.env`, xin Hiệp |
| Mic robot không nghe | Một lần cho mỗi robot: `bash scripts/robot_audio.sh setup ubuntu@<IP robot>` |
| Dải đỏ "NAV2 KHÔNG HOẠT ĐỘNG" | Tắt lệnh đang chạy (Ctrl+C) rồi chạy lại script |

## Quay video trang web

`python3 scripts/quay_web.py`: tự cuộn xuống camera khi robot ở trạm hoặc có người cách dưới 1,5 m lúc robot
đang chạy (`--gan <mét>`), xong thì cuộn lên; Ctrl+C để lưu vào `~/Videos`. Mission ở máy khác: thêm `--url http://<IP>:8080`. Cài lần đầu: xem đầu file.

## Không được làm

- In, gửi hoặc commit nội dung `cloud.env`, mật khẩu, khoá.
- Tự nâng `numpy` (phải < 2) và `opencv` (phải < 4.12).
- `git reset --hard` / xoá thay đổi chưa commit của người dùng. `git pull` báo xung đột thì dừng lại và hỏi.

Chi tiết hơn: `HUONG_DAN_CHAY.md`.
