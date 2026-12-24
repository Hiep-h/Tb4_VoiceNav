# mission_manager — điều phối, phân quyền, web

Package này có 3 phần:
- **Điều phối (Mission Manager):** nhận lệnh từ giọng nói, web và các node ROS khác; xếp hàng các đơn giao; ra lệnh cho Navigation Client đi lấy hàng rồi đi giao.
- **Phân quyền:** đăng nhập với 3 vai trò.
- **Trang web:** điều khiển robot bằng máy tính hoặc điện thoại trong cùng mạng.

Code theo `docs/interfaces.md` 0.1 của nhóm. Các message tạm dùng JSON trong `std_msgs/String`, chờ ARCH-01 chốt kiểu message.

![web](docs/web.png)

## Chạy chính thức bằng một lệnh

Trước đó chỉ cần làm một lần: vẽ map và đánh dấu trạm bằng `station_marker_gui` (xem README chính).

```bash
ros2 launch mission_manager demo.launch.py stations_file:=$DEST initial_station:=A auto_confirm_s:=5 \
    image_topic:=<topic màu> depth_topic:=<topic depth> camera_info_topic:=<topic info>   # theo camera_check
```

Lệnh này bật luôn: localization trên `~/maps/lab.yaml` (đổi bằng `map:=`), Nav2, micro và hiểu lệnh, nhận diện người, Navigation Client, Mission Manager, robot nói và web.

**Mở giao diện:** trang web **tự bật** trên máy chạy lệnh (`open_browser:=false` để tắt). Log in
khung:
```
================================================================
  GIAO DIỆN ĐIỀU KHIỂN ROBOT
  Máy này:                    http://localhost:8080
  Máy khác / điện thoại cùng wifi: http://192.168.0.105:8080
================================================================
```
Máy khác hoặc điện thoại **cùng wifi** gõ địa chỉ thứ hai (địa chỉ này cũng hiện ở góc trên
trang web: "Điện thoại: …"). Không vào được thì mở cổng: `sudo ufw allow 8080`.

| Tham số | Tác dụng |
|---|---|
| `max_speed:=0.15`, `max_turn:=0.5` | Giới hạn tốc độ Nav2 (robot_bringup; TB4 gốc 0.26 m/s, 1.0 rad/s) |
| `nav:=false` | Không bật localization + Nav2 (đã chạy riêng, vd. bằng script của Đức) |
| `dock_station:=S` | Trạm đánh dấu **ngay trước dock sạc**: nút "Về sạc", pin yếu và `dock_when_idle_s` dùng nó |
| `dock_when_idle_s:=120` | Rảnh 120 s thì tự về sạc |
| `tts:=false`, `tts_engine:=espeak` | Tắt robot nói / nói bằng giọng offline |
| `require_login:=true` | Bắt đăng nhập 3 vai trò (mặc định: ai mở web cũng điều khiển được) |
| `initial_station:=A` | Robot bắt đầu đứng ở trạm A: tự gửi `/initialpose`, không cần RViz. Đặt lại được trên web bằng ô "Robot đang đứng ở" |
| `auto_confirm_s:=5` | Tới trạm chờ 5 s rồi tự đi tiếp, không cần bấm "Đã bỏ hàng lên" / "Đã nhận hàng". `0` = phải bấm |
| `voice_policy` | Mặc định `trust` ở launch này: nói "mang từ A đến B" hoặc "giao tới B" là robot chạy luôn. Câu robot chưa chắc vẫn chờ duyệt. `confirm` = mọi lệnh thoại chờ duyệt |
| `default_source` | Khi nói "giao tới B" mà robot không đứng gần trạm nào (≤ 1,5 m) thì lấy hàng ở trạm này. Đứng gần trạm nào thì lấy luôn ở trạm đó |
| `push_to_talk:=true gui:=true` | Chỉ nghe khi bấm nút trên voice_gui, tránh nghe nhầm ở chỗ đông người |
| `perception:=false`, `person:=false`, `rviz:=true` | Tắt micro và camera / chỉ tắt camera / mở RViz |
| `sim:=true` | Không có robot: Nav2 giả trên laptop (thêm `person:=false`) |

Lúc chạy chỉ cần nói lệnh (hoặc bấm trên web) rồi xem robot đi trên bản đồ web.

## Dùng với phần robot của Đức (`robot_deployment_duc`)

Đức đã chỉnh sẵn AMCL/Nav2 (giới hạn 0,15 m/s, 0,5 rad/s) và đo trạm bằng script riêng.
Dùng Nav2 của Đức, phần còn lại chạy bằng `demo.launch.py nav:=false` (không bật thêm Nav2
thứ hai):

```bash
# 1. Chép tọa độ trạm Đức đo vào destinations.yaml (giữ tên gọi cho giọng nói), một lần
#    sau mỗi lần Đức đo lại; --map kiểm tra trạm được đo trên đúng map này
ros2 run voice_person_perception import_stations \
    ~/tb4-hri-delivery/robot_deployment_duc/stations/stations.humble.real.yaml \
    --into $DEST --map ~/tb4-hri-delivery/robot_deployment_duc/maps/humble/real/lab_v1.yaml

# 2. Terminal 1 (thư mục robot_deployment_duc): AMCL + Nav2 của Đức
bash scripts/humble.sh navigation real maps/humble/real/lab_v1.yaml

# 3. Terminal 2: giọng nói, camera, Navigation Client, điều phối, web, robot nói
ros2 launch mission_manager demo.launch.py nav:=false stations_file:=$DEST initial_station:=A
```

`initial_station:=A` gửi `/initialpose` cho AMCL của Đức, thay bước đặt vị trí trên RViz (robot
phải đứng đúng trạm A). Trạm còn `null` trong file của Đức giữ vị trí cũ và được báo ra.
Mã băm map không khớp thì `import_stations` dừng (thêm `--force` nếu chắc chắn).

## Trên trang web có gì

- **Bản đồ**: chấm đỏ là tia laser `/scan` đặt theo vị trí robot hiện tại, chip **"Khớp tường
  X%"** (xanh ≥ 50 %: vị trí đúng; cam: có thể sai chỗ). **Tự dò vị trí** (nhân viên/quản trị, có
  hỏi xác nhận): AMCL rải phỏng đoán khắp map, robot xoay chậm tại chỗ (Nav2 Spin) tới khi AMCL
  chắc **và** tia khớp tường; giống phím L của cửa sổ trạm (`voice_person_perception/
  localize_runner.py`). Bị chặn khi robot trên dock, đang giao, dừng khẩn hoặc Nav2 không hoạt
  động; dừng ngay khi bấm DỪNG KHẨN, khi có người lại gần phía trước, hoặc khi robot bắt đầu về
  dock. Đơn mới chờ dò xong. Vòng đèn xanh dương nhấp nháy trong lúc dò. Sau mỗi lần đặt vị trí
  (nút, `initial_station`, tự dò xong) bản đồ vật cản Nav2 được xóa sau 1 s (không còn "vật cản
  ma" khi robot bị nhấc đi chỗ khác).
- Dải **NAV2 KHÔNG HOẠT ĐỘNG**: `bt_navigator` không ở trạng thái `active` (hỏi lifecycle mỗi 3 s)
  thì Nav2 từ chối mọi lệnh đi. Tắt rồi bật lại Nav2; kiểm tra không có 2 Nav2 cùng chạy.
- **DỪNG KHẨN** (góc phải, ai cũng bấm được): hủy goal, gửi vận tốc 0 trong 1,5 s, robot bíp và
  nói "Dừng khẩn cấp". Robot **khóa** tới khi bấm "Bỏ dừng khẩn" rồi "Tiếp tục".
- **Pin**: % pin, đang sạc / trên dock (từ `/battery_state`, `/dock_status`). Pin dưới
  `low_battery_pct` (15%): làm xong đơn đang chạy rồi về sạc, không nhận đơn mới tới khi đủ
  `resume_battery_pct` (30%). Nút **Về sạc** / **Rời dock**; có đơn mới khi robot đang trên dock
  thì tự rời dock rồi đi.
- **Giọng nói**: trạng thái micro robot (đang nghe, có người nói, đang nhận dạng) và mức âm
  lượng; nút **Bấm để robot nghe** (bấm-để-nói) hoặc bật/tắt micro; câu robot vừa nghe được →
  hiểu thành lệnh gì → đã làm / chờ duyệt / không hiểu; câu robot vừa nói.
- **Robot nói** (`tts_node`, loa của máy chạy nó): nhận đơn, tới trạm "mời bỏ hàng lên",
  chở hàng, "mời nhận hàng", giao xong, "xin nhường đường", pin yếu, lỗi; trả lời câu hỏi trạng
  thái và lệnh sai. Tắt micro khi đang nói để robot không tự nghe mình. TurtleBot 4 không có
  loa đọc chữ: câu nói phát ở loa laptop (hoặc loa gắn vào Raspberry Pi nếu chạy `tts_node` trên
  robot) và hiện chữ trên web.
- **Tiếng bíp của robot** (loa Create 3, `beep:=true`): tới trạm "tinh-tinh"; xin nhường đường
  hoặc trên dock mà không sạc "bíp bíp"; dừng khẩn "bííp" dài trầm; pin yếu 3 nốt đi xuống;
  hỏi pin 1–4 tiếng bíp ngắn (< 25 %, < 50 %, < 75 %, ≥ 75 %).
- **Vòng đèn 6 bóng của robot** (Create 3, `lightring:=true`), nhìn từ xa biết robot đang làm gì:
  **đỏ nhấp nháy** dừng khẩn; **đỏ** dừng vì có người / bị chặn / trên dock mà không sạc;
  **vàng nhấp nháy** chờ bỏ hàng hoặc nhận hàng (lại gần robot); **vàng** tạm dừng; **xanh dương nhấp nháy** đang tự dò vị trí; **xanh dương**
  đang đi (cả về dock); **xanh lá** 5 s sau khi giao xong. Rảnh hoặc đang sạc: trả đèn cho Create 3
  (nó tự hiện mức sạc, lỗi). Tắt mission_manager cũng trả đèn lại.
- **Hỏi pin bằng giọng nói**: "pin còn bao nhiêu", "kiểm tra pin"… → "Pin còn 65 phần trăm,
  đang sạc." (đọc ở loa, hiện ở Nhật ký, kèm tiếng bíp theo mức pin). Không cần duyệt.
- **Trên dock mà không sạc**: robot nằm trên dock hơn 1 phút, pin chưa đầy (< 95 %) mà không
  sạc (dock chưa cắm điện, robot nằm lệch) → ô pin đỏ "trên dock nhưng KHÔNG sạc", ghi nhật ký,
  nói và bíp một lần. Cửa sổ trạm cũng báo.
- **Thống kê**: tổng đơn, giao thành công, tỉ lệ thành công, thời gian trung bình / nhanh nhất /
  lâu nhất, đơn từ giọng nói, theo tuyến, lý do thất bại; **Tải CSV** để đưa vào báo cáo.
  Mục **Sạc pin**: số lần sạc, thời gian trên dock, pin lúc về / lúc rời, % tăng mỗi lần và
  mỗi giờ, lần sạc đang diễn ra (lưu trong `mission.db`, bảng `charges`).
- Đơn đang chạy, tạo đơn, lệnh thoại chờ duyệt, hàng đợi, bản đồ (robot, trạm, người), camera
  (khung người), lịch sử, nhật ký.

## Cách các phần nối với nhau

```
 Giọng nói ── /voice/intent ──┐
 Web (đăng nhập) ── HTTP ─────┼──> mission_manager ── /navigation/command ──> navigation_client ──> Nav2
 Node ROS khác ── /delivery/request ┘       │  ^                                     │
                                            │  └──── /navigation/status, /response ──┘
 /person_detections, /map, TF, camera ─────>│
                                            ├──> /delivery/status   (đổi trạng thái + đơn đang chạy mỗi 1 s)
                                            └──> /delivery/response (1 tin / yêu cầu)
```

- Robot chỉ di chuyển qua Navigation Client, sau khi Mission Manager đã chấp nhận lệnh (interfaces.md, mục 1).
- Người dùng và vai trò lấy từ **phiên đăng nhập** ở máy chủ. Server bỏ qua `user_id` hoặc `role` do trình duyệt gửi lên (mục 3).
- Mỗi yêu cầu được trả lời bằng `decision` là `ACCEPTED`, `REJECTED`, `INVALID` hoặc `FAILED` (mục 4).
- Gửi lại cùng một `request_id` thì nhận lại đúng câu trả lời cũ, lệnh không bị chạy lần hai (mục 8).

## Một đơn giao chạy thế nào

```
PENDING → TO_PICKUP → WAIT_LOADING → TO_DROPOFF → WAIT_UNLOADING → COMPLETED
 (chờ)   (đi tới trạm lấy) (bấm "Đã bỏ hàng lên") (đi tới trạm giao) (bấm "Đã nhận hàng")
                 ↕ PAUSED (tạm dừng / tiếp tục)    ↕ BLOCKED (có người phía trước)
          bất kỳ lúc nào: CANCELLED (hủy) / FAILED (Nav2 lỗi, quá giờ chờ xác nhận)
```

| Tình huống | Robot làm gì |
|---|---|
| Đang có đơn chạy | Đơn mới vào hàng đợi (tối đa `max_queue`); hàng đợi đầy thì trả `REJECTED` |
| Trạm không có hoặc chưa đánh dấu tọa độ | `INVALID` |
| Tạm dừng khi đang đi | Hủy goal Nav2; khi tiếp tục thì gửi lại goal |
| Tạm dừng khi đang chờ hàng | Đồng hồ chờ dừng lại; khi tiếp tục thì đếm lại từ đầu |
| Đổi đích khi đang chở hàng | Gửi goal mới (Navigation Client thay goal cũ) |
| Có người gần hơn `stop_distance_m`, trong khoảng ±`stop_bearing_deg` phía trước | `BLOCKED`, hủy goal; người đi khỏi được 2 s thì đi tiếp |
| Người vẫn đứng chắn | Xin đường lần nữa sau 5 s; sau `detour_after_s` tự tìm đường vòng (tối đa 3 lần mỗi đơn, cả lúc về dock; còn dưới 1,5 m tới dock thì chỉ chờ); sau 30 s báo nhân viên |
| Nhận diện người không gửi tin nữa | Không chặn mãi; Nav2 vẫn tự tránh vật cản |
| Navigation Client không trả lời sau 5 s, hoặc Nav2 báo lỗi | `FAILED`, ghi rõ lý do; robot chuyển sang đơn tiếp theo |
| Quá `loading_timeout_s` / `unloading_timeout_s` mà không ai xác nhận | `FAILED`; nếu hàng còn trên robot thì báo kèm |
| Hủy khi hàng đang trên robot | Hủy được, kèm cảnh báo "hàng vẫn còn trên robot" |

## Phân quyền

Mặc định **không cần đăng nhập** (`require_login:=false`): ai mở web cũng điều khiển được, mọi
thao tác ghi là "Web" trong nhật ký. Bật `require_login:=true` để dùng 3 vai trò dưới đây (đúng
interfaces.md mục 3).

| Vai trò | Được làm |
|---|---|
| **Quản trị** (`admin`) | Mọi việc; quản lý tài khoản; xem nhật ký yêu cầu |
| **Nhân viên** (`operator`) | Tạo đơn; duyệt lệnh thoại; tạm dừng và tiếp tục; xác nhận nạp và giao hàng. Chỉ đổi đích hoặc hủy đơn **của mình** hoặc đơn tạo từ giọng nói |
| **Người xem** (`viewer`) | Chỉ xem |
| Giọng nói (không đăng nhập) | Ra lệnh **tạm dừng** và hỏi trạng thái ngay. Tạo đơn, đổi đích, hủy, tiếp tục thì **chờ nhân viên duyệt** trên web (`voice_policy:=confirm`) |

- Lần chạy đầu tiên, node tự tạo tài khoản `admin` với mật khẩu ngẫu nhiên, lưu ở `~/.tb4_mission/admin_password.txt` (chỉ chủ máy đọc được, không in ra log). Đổi mật khẩu xong file tự xóa. Muốn tự đặt mật khẩu đầu: `export TB4_ADMIN_PASSWORD=...` trước khi launch (không lộ qua `ps`/`ros2 param`).
- Phiên đăng nhập hết hạn sau 12 giờ không dùng và tối đa 24 giờ; sai mật khẩu 5 lần/5 phút thì khóa theo máy + tên (máy khác vẫn đăng nhập được).
- Mật khẩu được mã hóa (PBKDF2-SHA256, có salt).
- Sai mật khẩu 5 lần thì tài khoản đó bị khóa đăng nhập 5 phút.
- Cookie phiên là `HttpOnly` và `SameSite=Strict`. Mọi lệnh POST phải có header `X-TB4`, nên trang web khác không giả lệnh được.
- Mọi yêu cầu và quyết định được ghi vào tab **Nhật ký**.

Theo interfaces.md, `confidence` của giọng nói không phải là xác thực người nói. Vì vậy mặc định lệnh thoại phải qua một người đã đăng nhập duyệt. `voice_policy:=trust` cho giọng nói tự chạy lệnh (trừ câu robot chưa chắc) và **chỉ nên dùng khi demo**.

## Cài và chạy

```bash
sudo apt install portaudio19-dev mpg123 espeak-ng                 # micro, robot nói
pip install -r src/tb4-hri-delivery/src/mission_manager/requirements.txt   # fastapi, uvicorn
# (repo cá nhân Tb4_VoiceNav: src/tb4_voicenav/mission_manager/requirements.txt)
# Ubuntu 24.04 (Jazzy): pip cần thêm --break-system-packages (hoặc dùng venv)
cd ~/ros2_ws && colcon build --symlink-install && source install/setup.bash
```

**Laptop, chưa có robot** (dùng Nav2 giả, robot giả đi trên sơ đồ trạm):
```bash
ros2 launch mission_manager mission.launch.py sim:=true stations_file:=$HOME/stations_test.yaml
# mở http://localhost:8080 , đăng nhập admin (mật khẩu ở log)
ros2 launch voice_person_perception perception.launch.py person:=false push_to_talk:=true gui:=true   # thêm giọng nói
```
Nhận diện người bằng webcam để thử `BLOCKED`: `ros2 launch voice_person_perception webcam_person.launch.py`.

**Robot thật** (Nav2 đã chạy theo README chính, trạm đã đánh dấu bằng `station_marker_gui`):
```bash
ros2 launch mission_manager mission.launch.py stations_file:=$DEST
```
Điện thoại hoặc máy khác trong cùng wifi mở `http://<IP laptop>:8080` (IP có trong log). Nếu không vào được thì mở cổng: `sudo ufw allow 8080`.

**Nói lệnh trên web.** Nút "Nói lệnh" dùng nhận dạng giọng của trình duyệt (Chrome hoặc Edge, tiếng Việt), nên nói ngay trên điện thoại được.
- Trên `localhost` thì micro chạy luôn.
- Từ máy khác thì trình duyệt bắt buộc HTTPS. Tạo chứng chỉ tự ký:
  ```bash
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=tb4" \
      -keyout ~/.tb4_mission/key.pem -out ~/.tb4_mission/cert.pem
  ros2 launch mission_manager mission.launch.py stations_file:=$DEST \
      ssl_certfile:=$HOME/.tb4_mission/cert.pem ssl_keyfile:=$HOME/.tb4_mission/key.pem
  ```
  Rồi mở `https://<IP>:8080` và chấp nhận cảnh báo chứng chỉ.
- Không dùng micro thì gõ câu vào ô bên cạnh. Câu được hiểu bằng chính bộ hiểu lệnh của `voice_person_perception`.

**Tài khoản từ terminal** (ví dụ khi quên mật khẩu admin):
```bash
ros2 run mission_manager mission_users list
ros2 run mission_manager mission_users add an operator     # hỏi mật khẩu
ros2 run mission_manager mission_users passwd admin
ros2 run mission_manager mission_users role an viewer
ros2 run mission_manager mission_users del an
```

**Gửi lệnh từ node ROS khác** (tin cậy với vai trò `ros_request_role`):
```bash
ros2 topic pub --once /delivery/request std_msgs/String \
  "{data: '{\"request_id\":\"req-001\",\"intent\":\"CREATE_DELIVERY\",\"source_station\":\"A\",\"destination_station\":\"B\"}'}"
ros2 topic echo /delivery/response
ros2 topic echo /delivery/status
```

## Tham số (`mission_manager`)

| Tham số | Mặc định | Ý nghĩa |
|---|---|---|
| `stations_file` | `auto` | `destinations.yaml` (bản do `station_marker_gui` ghi). Tự nạp lại khi file đổi |
| `port`, `host` | `8080`, `0.0.0.0` | Địa chỉ web |
| `ssl_certfile`, `ssl_keyfile` | `none` | Bật HTTPS |
| `db_path` | `~/.tb4_mission/mission.db` | Tài khoản, lịch sử đơn, nhật ký (SQLite) |
| `admin_password` | `none` | Mật khẩu admin cho lần chạy đầu (mặc định: ngẫu nhiên) |
| `voice_policy` | `confirm` | `confirm` hoặc `trust` |
| `max_queue` | `10` | Số đơn chờ tối đa |
| `loading_timeout_s`, `unloading_timeout_s` | `300` | Chờ xác nhận nạp/giao quá lâu thì `FAILED`; `0` = không giới hạn |
| `nav_ack_timeout_s` | `5` | Navigation Client không trả lời thì `FAILED` |
| `stop_on_person`, `stop_distance_m`, `stop_bearing_deg`, `clear_after_s` | `true`, `0.5`, `35`, `2` | Dừng khi có người phía trước |
| `approach_stop_distance_m` | `1.2` | Người **đang đi về phía** robot (cờ `approaching` của camera): dừng sớm ở khoảng này. Cờ đo tốc độ lại gần tương đối, ngưỡng `approach_speed` 0,2 m/s của `person_detector_node` phải lớn hơn tốc độ robot, nếu không người đứng yên cũng bị tính là đang lại gần |
| `detour_after_s`, `detour_stop_distance_m` | `10`, `0.3` | Người đứng chắn quá lâu thì đi vòng qua họ, `0` = chỉ chờ. Đang vòng thì chỉ dừng khi người đứng yên gần hơn 0,3 m (phải nhỏ hơn `stop_distance_m`, không thì robot không bao giờ đi vòng), hoặc người đang đi tới gần hơn `approach_stop_distance_m`. Không có lối vòng thì quay lại chờ, đơn không bị hủy |
| `lightring`, `beep` | `true`, `true` | Vòng đèn và tiếng bíp của Create 3 |
| `camera_topic`, `camera_rate_hz` | `/person_detections/image`, `5` | Ảnh camera cho web. Cần `debug_image:=true` ở `person_detector_node`, hoặc trỏ thẳng tới ảnh camera |
| `map_topic`, `map_frame`, `base_frame` | `/map`, `map`, `base_link` | Bản đồ và vị trí robot |
| `ros_request_role` | `operator` | Quyền của lệnh gửi qua `/delivery/request` (`admin`, `operator`, `viewer`, `system`) |

Launch có thêm `nav_client:=true` (chạy luôn navigation_client), `sim:=false` (Nav2 giả) và `speed` (tốc độ robot giả).

## Phần thêm ngoài interfaces.md (cần nhóm chốt ở ARCH-01)

- Intent `CONFIRM_LOADED` và `CONFIRM_UNLOADED`: nhân viên xác nhận đã bỏ hàng lên và đã nhận hàng (mục 6 có trạng thái chờ nhưng chưa có lệnh xác nhận).
- Lệnh thoại chờ duyệt được trả `decision: ACCEPTED` kèm `status: NEEDS_CONFIRMATION`. Khi được duyệt, lệnh chạy với `request_id` là `<id gốc>-ok`.
- `/delivery/request` tạm là topic JSON; contract ghi là service hoặc action.
- `/delivery/status` có thêm các trường `state_text`, `resume_state`, `loaded`, `created_by`, `input_channel` và `history`.

## File

| File | Việc |
|---|---|
| `core.py` | Trạng thái đơn, hàng đợi, quyền, xử lý tin Nav và người (không ROS, có test) |
| `auth.py` | Tài khoản, mật khẩu, phiên đăng nhập, lịch sử, nhật ký (SQLite) |
| `bridge.py` | Nối core với web và ROS (khóa luồng, ảnh map, ảnh camera) |
| `web.py` | API FastAPI |
| `static/` | Trang web (HTML, CSS, JS; không cần build) |
| `mission_manager_node.py` | Node ROS 2 |
| `mission_users.py` | Quản lý tài khoản từ terminal |

Test: `cd mission_manager && python3 -m pytest -q -p no:anyio test` (74 test; test web cần `pip install httpx`).
