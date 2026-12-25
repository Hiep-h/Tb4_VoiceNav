# Giao tiếp của package `voice_person_perception`

Package **chỉ phát thông tin**, không điều khiển robot. Lệnh thoại đi theo hợp đồng chung của
nhóm (`docs/interfaces.md` của repo `tb4-hri-delivery`, mục 2): Mission Manager kiểm tra quyền
rồi quyết định; nhận diện người chỉ báo có ai, ở đâu; việc dừng/cảnh báo do Mission Manager
quyết. Mọi message là JSON trong `std_msgs/msg/String` (chờ ARCH-01 chốt kiểu message riêng).
Muốn đổi định dạng thì sửa file này trước, báo cả nhóm rồi mới sửa code.

`stamp` là thời gian ROS (giây, kiểu số thực), tức là chạy được cả khi dùng `use_sim_time`.

| Topic | Hướng | Tần suất | Ý nghĩa |
|---|---|---|---|
| `/voice/intent` | giọng nói → Mission Manager | theo sự kiện | Một lệnh nói đã hiểu (hợp đồng nhóm mục 2) |
| `/person_detections` | cảm nhận → thực thi | 10 Hz đều đặn | Những người đang thấy |
| `/asr_mute` | thực thi → cảm nhận | khi cần | `std_msgs/Bool`: `true` = tạm ngừng nghe |
| `/asr_status` | cảm nhận → (giao diện) | 10 Hz | Trạng thái micro; bên thực thi không bắt buộc dùng |
| `/asr_listen` | giao diện → cảm nhận | khi bấm nút | `std_msgs/Bool`: `true` = nghe một câu (bấm-để-nói) |

## `config/destinations.yaml` (trạm và vị trí trên map)

Một file dùng chung: phần giọng nói đọc `id`, `name`, `aliases`; Navigation Client đọc `pose`
để gửi `NavigateToPose`. `id` là mã trạm của nhóm (`A`, `B`, `C`, `D`).

```yaml
map: lab_tang3        # tên map lúc đánh dấu; đổi map thì phải đánh dấu lại
frame: map
destinations:
- id: B
  name: trạm B
  aliases: [điểm B, trạm bê, bếp, chỗ tủ lạnh]   # thêm tên chỗ thật của trạm
  pose: {x: 1.5, y: -0.25, yaw: 1.571}           # mét, mét, radian (hệ map)
```

- Ghi bằng `waypoint_marker` (README). Trạm nào chưa có `pose` thì Navigation Client báo
  "chưa biết đường đến X" thay vì đi.
- Thêm tên chỗ thật vào `aliases` ("bếp", "bàn thầy") để nói "mang đến bếp" cũng ra trạm đó.
- Đổi quaternion: `z = sin(yaw/2)`, `w = cos(yaw/2)`, `x = y = 0`.

## `/voice/intent`

Sáu trường đầu là **hợp đồng nhóm** (`docs/interfaces.md` mục 2); các trường sau là thông tin
thêm, Mission Manager có thể bỏ qua.

```json
{"request_id":"voice-103606-0001","intent":"CREATE_DELIVERY",
 "source_station":"A","destination_station":"B","confidence":0.93,"input_channel":"VOICE",
 "text":"mang hàng từ trạm A đến trạm B","needs_confirm":false,
 "candidates":[{"station":"A","score":1.0},{"station":"B","score":1.0}],"stamp":100.5}
```

| Trường | Ý nghĩa |
|---|---|
| `request_id` | `voice-<giờ khởi động>-<số thứ tự>`, mỗi lệnh một mã, để không xử lý một lệnh hai lần |
| `intent` | `CREATE_DELIVERY`, `GET_STATUS`, `PAUSE`, `RESUME`, `CHANGE_DESTINATION`, `CANCEL` (hợp đồng nhóm), hoặc `UNKNOWN` (xem dưới) |
| `source_station` | Trạm lấy hàng nếu người nói có nói ("**từ** trạm A", "lấy hàng **ở** A"); không nói thì `null` |
| `destination_station` | Trạm giao (`CREATE_DELIVERY`) hoặc trạm đích mới (`CHANGE_DESTINATION`); các lệnh khác `null` |
| `confidence` | 0-1: độ khớp tên trạm × độ tin cậy nhận dạng. **Không phải** độ tin cậy về người nói |
| `input_channel` | Luôn `VOICE` |
| `text` | Câu nhận dạng được (hiển thị, ghi log) |
| `needs_confirm` | `true` = chưa chắc (nghe gần đúng, thiếu trạm đích, nhận dạng kém): nên hỏi lại trước khi làm |
| `candidates` | Tối đa 3 trạm khớp nhất kèm điểm, để hỏi lại "trạm B hay trạm C?" |

Ví dụ câu nói → intent:

| Câu | intent | source | destination |
|---|---|---|---|
| "mang hàng từ trạm A đến trạm B" | `CREATE_DELIVERY` | A | B |
| "giao đến trạm C" / "mang đến C" | `CREATE_DELIVERY` | `null` | C |
| "lấy hàng ở trạm A" | `CREATE_DELIVERY` (`needs_confirm: true`) | A | `null` |
| "đổi sang trạm D" | `CHANGE_DESTINATION` | `null` | D |
| "dừng lại", "tạm dừng", "chờ đã" | `PAUSE` | | |
| "tiếp tục", "đi tiếp" | `RESUME` | | |
| "hủy đơn", "thôi không cần nữa" | `CANCEL` | | |
| "đơn hàng đến đâu rồi", "giao xong chưa" | `GET_STATUS` | | |
| "đi đến nhà vệ sinh" (không phải trạm) | `UNKNOWN` | | |

Quy ước:
- **Mỗi lệnh chỉ phát một lần.** Lệnh giống hệt trong 1,5 s bị bỏ. Không dùng topic này làm
  watchdog vì khi không ai nói thì nó im lặng.
- `PAUSE` không bao giờ cần xác nhận. Nút dừng khẩn cấp và watchdog vẫn phải có, không dựa vào
  giọng nói.
- Nhận lệnh thoại **không** cấp quyền: Mission Manager kiểm tra quyền như mọi yêu cầu khác.
- `UNKNOWN` **không có trong hợp đồng nhóm**: phát để giao diện/robot báo "chưa hiểu".
  Mission Manager bỏ qua hoặc trả `INVALID`; tắt bằng `publish_unknown:=false`.

## `/person_detections`

```json
{"v":1,"stamp":1730000000.2,"healthy":true,"frame_age_s":0.04,
 "persons":[{"id":3,"distance_m":1.2,"bearing_deg":14.5,"confidence":0.88,"approaching":true}]}
```

| Trường | Ý nghĩa |
|---|---|
| `healthy` | `false` = camera không có hình gần đây (chết, rút cáp...). Khi đó `persons` rỗng nhưng **không có nghĩa là không có người**; bên thực thi nên coi là không biết |
| `frame_age_s` | Số giây từ khung hình cuối; `null` nếu chưa nhận khung nào |
| `persons` | Sắp xếp người gần nhất trước |
| `id` | Mã theo dõi (ổn định qua các khung hình); `null` nếu không theo dõi |
| `distance_m` | Khoảng cách tới người (m); `null` nếu chưa có độ sâu hợp lệ |
| `bearing_deg` | **Dương = người ở bên TRÁI robot**, âm = bên phải (cùng chiều quay yaw của ROS); 0 = chính giữa |
| `approaching` | `true` nếu người đang lại gần (> 0,2 m/s) |
| `source` | (tùy chọn) cách đo khoảng cách: `depth` (OAK-D), `height`/`width` (ước lượng từ khung, chỉ khi thử bằng webcam) |

Quy ước:
- Phát **đều 10 Hz kể cả khi không có ai**, nên bên thực thi dùng nó làm watchdog được:
  không nhận tin trong ~1 s nghĩa là node nhận diện đã chết.
- Ngưỡng dừng/cảnh báo (ví dụ "người trong 1 m và |góc| < 30°") do **bên thực thi** chọn.
  Phần cảm nhận chỉ báo số đo.

## `/asr_mute`

Bên thực thi gửi `true` trong lúc robot phát tiếng bíp hoặc nói, `false` sau đó, để micro
không nghe lại chính robot.

## `/audio/mic` và `/audio/speaker` (vòng 25, nội bộ của dự án)

Micro và loa USB gắn trên robot; nhận dạng giọng nói và tổng hợp tiếng vẫn ở laptop.
Có namespace thì thành `/<ns>/audio/...`.

| Topic | Kiểu, QoS | Ai phát → ai nghe | Nội dung |
|---|---|---|---|
| `/audio/mic` | `std_msgs/UInt8MultiArray`, BEST_EFFORT (`sensor_data`) | `robot_audio.py` (Pi) → `asr_node audio_source:=topic` | PCM 16 kHz, S16_LE, mono, mỗi gói 100 ms = 3200 byte. Không gửi khi `/asr_mute` = true hoặc khi loa robot đang phát |
| `/audio/speaker` | `std_msgs/UInt8MultiArray`, RELIABLE, depth 5 | `tts_node output:=topic` → `robot_audio.py` | Cả một câu dưới dạng file WAV (bắt đầu `RIFF`) hoặc MP3 (`ID3` / `0xFFEx`). Phát lần lượt, tối đa 3 câu chờ |

Khi bắt đầu phát, `robot_audio.py` gửi `/asr_mute` true; hết câu cuối 0,3 s thì gửi false.

Vòng 25B (cắm / rút USB, đổi trên web):

| Topic | Kiểu, QoS | Ai phát → ai nghe | Nội dung |
|---|---|---|---|
| `/audio/status` (`/<ns>/…`) | `std_msgs/String` JSON, latched, gửi lại mỗi 2 s | `robot_audio.py` → `asr_node`, `tts_node`, mission_manager | `{"v": 1, "stamp", "connected", "mic": "plughw:2,0" \| null, "speaker": … \| null}`. Quá 6 s không có tin = coi như chưa cắm |
| `/audio/use` | `std_msgs/String`, latched | mission_manager (web) → `asr_node`, `tts_node` | `auto` (cắm thì robot, rút thì laptop) \| `robot` \| `laptop` |
| `/audio/volume` | `std_msgs/Int32`, latched | mission_manager (web) → `tts_node` | Âm lượng giọng robot, 0–130 (%), 100 = như file gốc, mỗi 10 là 3 dB, 0 = tắt (`tts_node` không nói). `tts_node` đổi ngay trong file WAV / MP3 trước khi phát hoặc gửi `/audio/speaker`, nên Pi không cần cập nhật |
| `/tts/say_robot` | `std_msgs/String` | mission_manager (nút "Thử loa robot") → `tts_node` | Như `/tts/say` nhưng luôn phát ở loa robot |

Web: `POST /api/audio/use {"use"}`, `POST /api/audio/volume {"up": true \| false}`, `POST /api/audio/test` (nhân viên trở lên).

## Vòng 26 (nội bộ của dự án)

| Topic / API | Kiểu | Ai phát → ai nghe | Nội dung |
|---|---|---|---|
| `/proxemics/people` (`/<ns>/…`) | `std_msgs/String` JSON, 4 Hz | `proxemics_node` → mission_manager | `{"stamp", "people": [{"x", "y", "vx", "vy"}]}` hệ `map`, để web vẽ mũi tên hướng đi |
| `/proxemics_grid`, `/proxemics_grid_updates` | OccupancyGrid / OccupancyGridUpdate | `proxemics_node` → Nav2, mission_manager | Như cũ; mission_manager giữ một bản để web vẽ |
| `/hri/item_check/request` | thêm `"prepare_s"` | mission_manager → `item_check_node` | Giây chờ giữa nút 3 và ảnh đầu (mặc định 2,0; tham số `inspect_prepare_s`) |
| `GET /m`, `GET /api/mobile_qr.svg` | trang / ảnh | — | Trang điện thoại, mã QR mở trang đó |
| `POST /api/request` | thêm `recipient` | web | Tên người nhận, tối đa 40 ký tự |
| `GET /api/proxemics.png` | PNG RGBA | web | Phần lưới proxemics có người; vị trí ở `proxemics.box` trong `/api/state` |
| `/global_costmap/costmap`, `…/costmap_updates`, `/plan` (`/<ns>/…`) | OccupancyGrid / OccupancyGridUpdate / `nav_msgs/Path` | Nav2 → mission_manager | Để web vẽ costmap và đường đi |
| `GET /api/costmap.png` | PNG RGBA | web | Phần costmap khác 0; vị trí ở `costmap.box` trong `/api/state` |
| `POST /api/localize/dock` | — | web (nhân viên trở lên) | Chạy `dock_localize` khi robot nằm trên dock |

`/api/state` thêm `proxemics {on, box, v, people}`, `costmap {on, box, v}`, `plan` (`[[x, y], …]` hoặc `null`), `dock_localize {running, last, available}`,
`inspect_prepare_left`, `mobile_url`, và `pin` của đơn đang chạy / đang chờ (chỉ web, không có
trong `/delivery/status`).

## Vòng 27: gói vật cấm

- `voice_person_perception/config/banned_items.npz` (cài vào `share/.../config/`): `meta` (JSON
  UTF-8 dạng mảng uint8: `version`, `frame` = 250, `items: [{name, samples: [k]}]`) và với mỗi
  mẫu `p<k>` (float32 N×2, toạ độ trên ảnh 250×250) + `d<k>` (uint8 N×32, ORB). Không có ảnh.
- `item_check_node`: tham số `pack_file` (`auto` = gói của package, `''` = không dùng),
  `export_file` (mặc định `~/.tb4_mission/banned_items.npz`); `/hri/item_check/request` thêm
  `"action": "export"`; `/hri/banned_items` thêm `pack`, `pack_error`, `export_file`, và mỗi vật có
  `source`: `pack` | `local` | `pack+local`.
- Web: `POST /api/banned/export`, `GET /api/banned/pack.npz` (quản trị).

## Vòng 28: web khách trên cloud (Supabase)

Bảng, trạng thái đơn và quyền: `docs/KE_HOACH_WEB_CLOUD.md` mục 4 và `cloud/supabase/schema.sql`.
Ánh xạ trạng thái (`mission_manager/cloud.py STATE_MAP`): `PENDING → da_xep`, `TO_PICKUP →
dang_toi_lay`, `WAIT_LOADING → cho_bo_hang`, `TO_DROPOFF → dang_giao`, `WAIT_UNLOADING → cho_nhan`,
`COMPLETED → da_giao`, `CANCELLED → huy`, `FAILED → loi`; `PAUSED` / `BLOCKED` giữ trạng thái
trước, ghi `chi_tiet`. Đơn cloud vào mission_manager bằng `CREATE_DELIVERY` với actor
`web: <tên người gửi>` (vai trò operator, kênh `CLOUD`). Tham số node `cloud_env` (đường dẫn file
khoá robot, trống = tắt); `/api/state` thêm `cloud {on, online, error, robot_id, last_ok_s, pending: [{id, tram_lay,
tram_giao, ten_nguoi_gui, ten_nguoi_nhan, ghi_chu, tao_luc}]}`. Đơn cloud **chờ nhân viên duyệt
trên web laptop**: `POST /api/cloud/{id}/approve` hoặc `/reject` (body `{reason}`, vai trò
admin / operator, ghi audit); duyệt mới tạo `CREATE_DELIVERY`, từ chối → đơn cloud `huy` +
`ly_do = "Nhân viên không duyệt: …"`.

## `/asr_status` và `/asr_listen` (giao diện `voice_gui`)

`/asr_status` (`std_msgs/String`, JSON), ví dụ:

```json
{"v":1,"stamp":12.3,"state":"listening","level":180.5,"threshold":250.0,
 "backend":"google","fallback":"whisper","backup_ready":true,"backup_failed":false,
 "push_to_talk":true,"mic_off":false,"mic_driving":false}
```

`backup_ready`: bộ dự phòng đã nạp xong (`null` khi không có dự phòng). `backup_failed`
(thêm ở vòng 18): bộ dự phòng nạp lỗi, sẽ không sẵn sàng (khác với "đang nạp").

`state`: `idle` (bấm-để-nói, chờ nút), `calibrating` (đo tiếng ồn), `listening` (chờ người nói),
`speech` (đang có người nói), `recognizing` (đang nhận dạng), `muted` (robot đang nói, `/asr_mute`,
hoặc người vận hành tắt micro: khi đó `mic_off` là `true`, chỉ `/asr_listen` bật lại được).
Bên thực thi có thể dùng `speech`/`recognizing` để biết người dùng đang ra lệnh.

`/asr_listen`: `true` = nghe một câu rồi tự dừng (khi `asr_node` chạy `push_to_talk:=true`), tự hủy
nếu 8 s không ai nói; `false` = gửi ngay câu đang nói, hoặc hủy nếu chưa nói gì. Không có `push_to_talk` thì `true`/`false` là bật/tắt micro.
`/asr_mute` của bên thực thi vẫn ưu tiên hơn.

`/asr_gate` (`std_msgs/Bool`, latched, mission_manager → `asr_node`): `false` khi robot đang chạy, `true` khi
đứng. Chỉ có tác dụng khi `mic_at_station:=true`; lúc đó `mic_driving` là `true`. `/asr_listen true` mở micro đến chuyến đi sau.

## Phát lại từ rosbag

Bên thực thi có thể test bằng bag do bên cảm nhận gửi (`ros2 bag play <bag>`). Khi đó
`stamp` là **thời điểm lúc thu**, không phải giờ hiện tại, nên bên thực thi:
- tính watchdog theo **thời điểm nhận tin** (giờ máy của mình), không so `stamp` với đồng hồ;
- dùng `request_id` để nhận biết lệnh mới; bag phát lặp (`--loop`) sẽ có `request_id` lặp lại.

## Test khi chưa có robot

```bash
ros2 launch voice_person_perception fake.launch.py   # câu nói mẫu + người đi tới/đi xa (vòng 20 s)
ros2 topic echo /voice/intent
ros2 topic echo /person_detections
```

Gõ tay một câu (đi qua đúng bộ hiểu lệnh thật):

```bash
ros2 topic pub --once /speech_text std_msgs/msg/String "{data: 'mang hàng từ trạm A đến trạm B'}"
```


## `/hri/gesture` (thêm ở vòng 19, nội bộ của dự án)

`gesture_node` → `mission_manager`, `std_msgs/String` JSON, phát **một lần** mỗi khi một cử chỉ
được giữ đủ lâu (mặc định 1 s, tay gần camera):

```json
{"v":1,"stamp":12.35,"gesture":"THUMB_UP","score":0.88}
```

`gesture`: `THUMB_UP` (👍: xong / đi tiếp sau khi dừng ở robot) hoặc `OPEN_PALM` (✋: tạm dừng).
mission_manager xử lý như nút 3/4 trên robot; nhật ký ghi kênh `GESTURE`.

## `/proxemics_grid` và `/sim/people` (thêm ở vòng 20, nội bộ của dự án)

- `/proxemics_grid` (`nav_msgs/OccupancyGrid`, transient local; có namespace thì là `/<ns>/proxemics_grid`):
  - do `proxemics_node` phát; cùng kích thước, độ phân giải và gốc với `/map`;
  - giá trị 0..100: 100 là thân người, 1..99 là vùng riêng (càng gần càng cao);
  - cả lưới gửi lại mỗi 2 s. Giữa hai lần đó, chỉ phần đổi được gửi trên `/proxemics_grid_updates` (`map_msgs/OccupancyGridUpdate`);
  - Nav2 đọc qua lớp `proxemics_layer` (StaticLayer); `use_maximum: true` và `trinary_costmap: false` đặt ở cấp costmap, vì Humble không đọc chúng trong mục của lớp.
- `/sim/people` (`std_msgs/String` JSON), chỉ có khi chạy mô phỏng (`sim_people`):
  - vị trí thật của người ảo trên map: `{"stamp": t, "people": [{"id", "name", "x", "y", "vx", "vy"}]}`;
  - mission_manager chỉ dùng để tô đỏ người trên costmap ở web;
  - `sim_people` cũng phát `/person_detections` đúng định dạng ở trên, với `"source": "sim"`.

## `/hri/camera_mode` (thêm ở vòng 20, nội bộ của dự án)

`std_msgs/String`, transient local. `mission_manager` phát mỗi khi đổi việc:
- `gesture`: robot đang chờ ở trạm (chờ bỏ hàng / nhận hàng, hoặc tạm dừng bằng nút 4 / ✋). `gesture_node` bật đọc cử chỉ, `person_detector_node` chạy chậm lại (`station_infer_rate_hz`, mặc định 2 lần/s).
- `person`: các lúc còn lại. YOLO chạy đủ tốc độ, cử chỉ tắt.

Khi chưa nhận được tin nào (chạy riêng, không có mission), `gesture_node` đọc cử chỉ liên tục.

## Vòng 21 / 23: đặt đơn chỉ bằng giọng nói, xác thực người nhận bằng QR / PIN (nội bộ của dự án)

`/voice/intent` có thêm (ngoài docs/interfaces.md, giống GO_DOCK / GET_BATTERY):
- `intent`: `CONFIRM_LOADED` ("đã bỏ hàng lên"), `CONFIRM_UNLOADED` ("đã nhận hàng"), `YES` / `NO` (cả câu chỉ là "đúng rồi", "không"…; trả lời câu robot hỏi, hoặc "xong" ở trạm);
- khoá `recipient`: tên sau "cho" / "người nhận là" ("cho anh Hùng" → "Hùng"), hoặc `null`.

Chỉ `voice_policy: voice` nhận các intent mới; `trust` / `confirm` coi chúng là lệnh không hợp lệ như trước.

- intent `VERIFY_PIN` kèm khoá `pin` (4 chữ số): "mã PIN 4 8 2 9" hoặc chỉ "4 8 2 9" ở trạm giao. Câu khác có đúng một dãy 4 số thì `pin` đi kèm intent của câu đó; mission_manager chỉ dùng khi đang chờ mã và mã khớp. Nhận ở mọi `voice_policy`, vì chỉ dùng để mở khoá.

`/delivery/status` có thêm `recipient`, `pin`, `verify_required`, `verified`. Chuỗi của mã QR là `TB4:<delivery_id>:<pin>`.

`/hri/camera_mode` có thêm `qr`: đơn ở trạm giao, cần xác thực mà chưa xác thực. `qr_node` chỉ đọc ảnh lúc này; cử chỉ vẫn bật, YOLO chậm lại.

`/hri/qr` (`std_msgs/String` JSON, `qr_node`): `{"v", "stamp", "text"}`, nội dung của mã QR đọc được. Cùng một chuỗi chỉ gửi lại sau 1 s.

### Kiểm tra vật cấm (vòng 24, nội bộ của dự án)

| Topic | Kiểu | Ai phát | Nội dung |
|---|---|---|---|
| `/hri/item_check/request` | `std_msgs/String` JSON | mission_manager | `{"request_id", "action", "name"}`; `action`: `check` (nút 3), `test`, `background`, `sample`, `delete` |
| `/hri/item_check/result` | `std_msgs/String` JSON | `item_check_node` | `{"request_id", "action", "ok", "found": [{"name", "label", "source": "coco"\|"taught", "score", "frames"}], "frames", "text", "seen"}`; `seen: false`: chưa có hàng trước camera (`ok` cũng `false`) |
| `/hri/banned_items` | `std_msgs/String` JSON, latched | `item_check_node` | `{"taught": [{"name", "samples"}], "coco": {"knife": "dao", ...}}` |

Lệnh mới của Mission Manager: `INSPECT_ITEM` (ADMIN, OPERATOR, SYSTEM). Đơn có thêm
`inspect_required`, `inspected`. Khi `inspect_item:=true`, `CONFIRM_LOADED` bị từ chối tới khi
`inspected` (trừ ADMIN). Web: `POST /api/banned/{background|sample|delete|test}` (admin),
`GET /api/item_check.jpg`.

Web: `GET /api/order/<id>/qr.svg` (vẽ mã QR trên máy chủ), `POST /api/order/<id>/verify {"pin"}` (400 nếu sai).

`/person_detections` từ `oakd_person_node` giống hệt `person_detector_node`, `"source": "oakd"`.
