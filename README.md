# voice_person_perception: lệnh thoại tiếng Việt và nhận diện người

**Chạy trên robot thật (đủ tham số, bản 23/12/2026):**

```bash
bash scripts/chay_robot.sh update   # có code mới: git pull main + build
bash scripts/chay_robot.sh          # chạy cả hệ thống, robot đang nằm trên dock
bash scripts/chay_robot.sh check    # terminal khác: kiểm tra costmap, mic, cloud
```

Script tự thêm `cloud_env` (web khách), `robot_audio:=robot`, `voice_policy:=voice`, `inspect:=true`. Thiếu
tham số nào thì lỗi gì: xem `AGENTS.md` ở thư mục gốc repo (Codex tự đọc file này).

> ## 🌐 Web gửi hàng cho khách: **https://robot-giao-hang.pages.dev**
>
> <img src="docs/img/web_khach_qr.svg" alt="Mã QR mở web gửi hàng" width="140" align="right">
>
> Mở trên điện thoại hoặc máy tính (4G / wifi nào cũng được), **đăng nhập bằng Google**, chọn trạm
> lấy và trạm giao. Đơn tự được duyệt; robot nhận đơn khi mission_manager chạy với
> `cloud_env:=$HOME/.tb4_mission/cloud.env`. Quét mã QR bên phải để mở nhanh.
> Mã nguồn web: [`cloud/web/`](cloud/web) · cách dựng: [`cloud/README.md`](cloud/README.md).

Module HRI của dự án robot giao hàng TurtleBot 4 (`tb4-hri-delivery`, thư mục
`src/voice_interaction/`), người phụ trách: Hiệp. Package làm hai việc và **chỉ phát thông tin**:

- **Hiểu lệnh nói tiếng Việt** → `/voice/intent` theo hợp đồng nhóm (`docs/interfaces.md` mục 2):
  6 lệnh `CREATE_DELIVERY`, `GET_STATUS`, `PAUSE`, `RESUME`, `CHANGE_DESTINATION`, `CANCEL`,
  trạm `A`–`D`. Mission Manager kiểm tra quyền rồi mới cho robot làm.
- **Nhận diện người bằng camera OAK-D** → `/person_detections` (khoảng cách, góc, đang tiến lại).
  Dừng hay cảnh báo do Mission Manager quyết định.

Định dạng message chi tiết: [INTERFACE.md](INTERFACE.md).

Repo này còn package **`navigation_client`** (mã trạm → Nav2 `/navigate_to_pose`, kèm Nav2 giả để
thử không cần robot): xem [navigation_client/README.md](navigation_client/README.md).

và package **`mission_manager`** (điều phối đơn giao, đăng nhập 3 vai trò, trang web điều khiển
robot từ máy tính/điện thoại; nhận `/voice/intent`, ra lệnh cho `navigation_client`, dừng khi có
người phía trước): xem [mission_manager/README.md](mission_manager/README.md).

và package **`robot_bringup`** (vẽ map, AMCL + Nav2 giới hạn tốc độ cho xe chở hàng,
`robot_check`): xem [robot_bringup/README.md](robot_bringup/README.md).

**Mới clone về, chưa chạy bao giờ: đọc `HUONG_DAN_CHAY.md`** ở thư mục gốc repo (cài, chạy, lưu
trạm sạc, về sạc, lỗi hay gặp).

**Chạy robot từ đầu: [Các lệnh từ vẽ map đến giao hàng](#các-lệnh-từ-vẽ-map-đến-giao-hàng-chép-chạy-theo-thứ-tự)**
(chi tiết từng bước ở [Từ vẽ map đến lúc robot đi](#từ-vẽ-map-đến-lúc-robot-đi-làm-theo-thứ-tự)).

```
Micro → VAD → nhận dạng (Google, Whisper dự phòng | Vosk) → /speech_text → bộ hiểu lệnh → /voice/intent
OAK-D RGB + depth → YOLOv8n (người) + khoảng cách + góc ──────────────────→ /person_detections
```

## Cấu trúc

```
robot_bringup/                      package: SLAM, AMCL + Nav2 giới hạn tốc độ, robot_check
├── launch/slam.launch.py, navigation.launch.py
└── robot_bringup/nav_params.py, robot_check.py
mission_manager/                    package: điều phối đơn giao, web, demo.launch.py
navigation_client/                  package: mã trạm → Nav2
voice_person_perception/            package ROS 2 (ament_python)
├── config/destinations.yaml        trạm A-D, cách gọi khác và vị trí trên map (dùng chung)
├── config/eval_phrases.yaml        câu thử cho eval_voice
├── launch/perception.launch.py     chạy thật: micro + camera
├── launch/fake.launch.py           câu nói và người giả để Mission Manager test khi chưa có robot
├── launch/record_bag.launch.py     thu đầu ra thành rosbag để gửi người khác
├── voice_person_perception/
│   ├── intent.py, vad.py, person_math.py, asr_backends.py   logic thuần, có test
│   ├── vocab.py, waypoints.py, marker_specs.py              logic thuần, có test
│   ├── asr_node.py, intent_resolver_node.py, person_detector_node.py
│   ├── station_marker_gui.py, station_gui.py  cửa sổ map + trạm: vẽ map, lưu map, chạy Nav2
│   ├── robot_modes.py              bật/tắt SLAM, Nav2 cho cửa sổ trạm
│   ├── map_clean.py, import_stations.py, tts_node.py
│   ├── waypoint_marker.py          đánh dấu điểm đến bằng gõ lệnh, ghi vào destinations.yaml
│   ├── destination_markers.py      vẽ các điểm đến lên RViz, tự cập nhật khi file đổi
│   ├── voice_gui.py, gui_render.py giao diện: nút nói, lệnh đã hiểu, bản đồ/radar người
│   ├── webcam_node.py, person_draw.py  thử nhận diện người bằng webcam, ảnh debug có khung
│   ├── camera_check.py             kiểm tra topic, depth, căn chỉnh của camera robot
│   ├── eval_voice.py               đo độ chính xác + độ trễ giọng nói
│   └── fake_voice_node.py, fake_person_node.py
└── test/                           pytest, không cần ROS
```

## Cài đặt

Ubuntu 22.04, ROS 2 Humble.

```bash
cd ~/ros2_ws/src && git clone https://github.com/dhung68/tb4-hri-delivery && cd ..
pip install -r src/tb4-hri-delivery/src/voice_interaction/voice_person_perception/requirements.txt
                                     # đã ghim numpy<2, opencv<4.12 cho ROS Humble
sudo apt install portaudio19-dev            # cho sounddevice
colcon build --packages-select voice_person_perception
source install/setup.bash
```

Nhận dạng giọng nói: mặc định **Google** (cần Internet), **Whisper** dự phòng.

- **Google** (`backend:=google`): dùng gói `SpeechRecognition`, gửi từng câu lên Google, tiếng Việt
  tốt nhất trong ba bộ. Google trả vài phương án; node chọn phương án đầu tiên có tên một điểm đến
  trong `destinations.yaml`, không có thì lấy phương án đầu.
- **Whisper dự phòng** (`fallback:=whisper`): chỉ chạy khi Google báo lỗi (mất mạng, hết hạn mức,
  quá 5 s), và chỉ cho câu đó. Google nghe không ra chữ thì KHÔNG chuyển, để tránh tốn thời gian.
  Model Whisper được tải và nạp ở nền (lần đầu khoảng 500 MB), Google dùng được ngay; log báo
  `whisper dự phòng đã sẵn sàng` khi xong. Nên tải trước một lần, có thanh tiến độ:
  `python3 -c "from faster_whisper import WhisperModel; WhisperModel('small', compute_type='int8')"`.
  Chạy trên laptop.
  Có thể trỏ `whisper_model:=` tới một thư mục model CTranslate2, ví dụ PhoWhisper (Whisper huấn
  luyện thêm cho tiếng Việt).
- **Vosk** (`backend:=vosk`, offline, hợp Raspberry Pi): `bash scripts/download_vosk_model.sh` tải
  `vosk-model-small-vn-0.4` về `models/`. Nhận tiếng Việt kém hơn hai bộ trên.

YOLOv8n (`yolov8n.pt`) được `ultralytics` tự tải lần đầu chạy.

## Chạy

```bash
# Chạy thật (cần micro, Internet, và camera OAK-D đang phát topic):
ros2 launch voice_person_perception perception.launch.py           # Google, Whisper dự phòng
ros2 launch voice_person_perception perception.launch.py whisper_model:=medium
ros2 launch voice_person_perception perception.launch.py fallback:=none   # chỉ Google

# Giả lập (không cần micro/camera):
ros2 launch voice_person_perception fake.launch.py
```

### Giao diện (`voice_gui`)

![voice_gui](docs/voice_gui.png)

```bash
# Laptop, chưa có camera: giọng nói + giao diện, bấm nút để nói
ros2 launch voice_person_perception perception.launch.py person:=false gui:=true push_to_talk:=true
# Có bản đồ: vẽ thêm điểm đến, vị trí robot và người lên bản đồ
ros2 launch voice_person_perception perception.launch.py gui:=true push_to_talk:=true \
    map_yaml:=$HOME/maps/lab.yaml destinations_file:=$DEST
# Xem dữ liệu giả
ros2 launch voice_person_perception fake.launch.py gui:=true
```

- **Trái:** nút micro (xám: bấm để nói; đỏ: đang nghe; vàng: đang nhận dạng), mức âm lượng so với
  ngưỡng (vạch đen), câu vừa nghe, lệnh robot hiểu (xanh: đi luôn; vàng: cần xác nhận; đỏ: dừng),
  tóm tắt người phía trước, bộ nhận dạng đang dùng.
- **Phải:** có `map_yaml` thì là bản đồ với các trạm (xanh lá: đang tới), robot và người; chưa
  có map nhưng biết vị trí robot (TF từ AMCL/SLAM hoặc Nav2 giả) thì là sơ đồ trạm trên lưới 1 m;
  không có cả hai thì là radar người quanh robot (0,5 / 1 / 2 / 3 m). Ép kiểu bằng
  `-p right_panel:=map|plan|radar`.
- Nếu `navigation_client` đang chạy, bên trái có thêm dòng trạng thái robot ("đang đến trạm B,
  còn 1.8 m", "đã tới", "không tới được ...").
- Bấm nút hoặc phím **Space** rồi nói một câu. Câu kết thúc khi im 1,5 s (`ptt_end_silence_ms`),
  hoặc **bấm lần nữa để gửi ngay**; bấm lại khi chưa nói gì là hủy. **Q** để đóng. Không có
  `push_to_talk:=true` thì micro nghe liên tục (câu kết thúc khi im 0,7 s, `end_silence_ms`) và
  nút dùng để tắt/bật micro.
- Nhận dạng sai nhiều: chạy thêm `save_audio_dir:=~/asr_debug` (tham số của `asr_node`). Mỗi câu
  được lưu thành WAV kèm chữ nhận được trong `log.tsv`. Nghe lại: nếu WAV rõ mà chữ sai là lỗi bộ
  nhận dạng; nếu WAV nhỏ, rè, bị cắt là lỗi micro. Câu nói nhỏ được tự khuếch đại (tối đa 8 lần,
  `normalize_audio`).
- **Chỗ ồn:** hai tùy chọn, mặc định tắt, nên đo bằng `eval_voice` trước khi bật:
  - `denoise:=true`: khử ồn nền (quạt, máy lạnh, động cơ, tiếng rè) trước khi gửi nhận dạng. Mẫu
    ồn lấy từ lúc không ai nói (lúc chờ bấm nút). Không khử được giọng người khác nói cùng lúc.
  - Mức ồn nền (mọi chế độ `vad`) là phân vị 15 % độ to của 4 s gần nhất: đi từ phòng yên ra
    hành lang ồn thì ngưỡng tự tăng sau ~3–4 s, không còn kẹt "đang nói" và gửi tiếng ồn đi nhận
    dạng. Lúc chờ bấm nói, chỉ khung nhỏ (≤ 1,5 × mức ồn nền) mới vào mẫu khử ồn: giọng người đứng
    cạnh không bị học thành "ồn".
  - `vad:=silero`: mạng nơ-ron Silero (ONNX ~2 MB; cài `pip install onnxruntime` rồi
    `pip install --no-deps silero-vad` để lấy file mô hình mà không kéo thêm torch) chỉ coi
    là câu nói khi nghe ra **giọng người**: tiếng quạt, xe đẩy, bước chân, động cơ to cũng bỏ qua.
    Đo trên đoạn ghi âm hành lang thật (2 phút): `energy` bắt 1 câu giả lúc chỉ có tiếng
    robot/bước chân, `silero` 0; tốn ~0,25 ms CPU mỗi 32 ms âm thanh. `silero_threshold` (0,5)
    tăng lên 0,7 nếu còn bắt nhầm. Không phân biệt được giọng mình với người nói bên cạnh.
  - `vad:=webrtc`: bộ phát hiện giọng người của WebRTC kết hợp độ to (`pip install
    webrtcvad-wheels`), nhẹ hơn nhưng kém chính xác hơn Silero.
  - Nhiều người nói cùng lúc: chương trình không tách được giọng. Cách hiệu quả nhất là **tai
    nghe có micro / micro cài áo** + bấm-để-nói; robot hỏi lại khi nghe không chắc.
- Câu bị cắt sớm: tăng `ptt_end_silence_ms` (vd. 2000) hoặc giảm `release_ratio` (mặc định 0,6:
  giữa câu, âm to hơn 60% ngưỡng vẫn tính là đang nói). Câu dài tối đa `max_utterance_s` = 10 s.
- Giao diện chỉ hiển thị và gửi `/asr_listen`; vẫn cần `asr_node`, `intent_resolver_node`.

Tham số hay chỉnh (`--ros-args -p tên:=giá trị`):

| Node | Tham số | Mặc định | Ý nghĩa |
|---|---|---|---|
| `asr_node` | `backend` | `google` | `google`, `whisper` hoặc `vosk` |
| | `fallback` | `whisper` | Bộ dự phòng khi `backend` lỗi; `none` = không dùng |
| | `whisper_model` | `small` | Cỡ model hoặc thư mục model CTranslate2 (PhoWhisper) |
| | `model_path` | `none` | Thư mục model Vosk (khi dùng Vosk) |
| | `push_to_talk` | `false` | Chỉ nghe một câu sau mỗi lần bấm nút (`voice_gui`, `/asr_listen`) |
| | `mic_on` | `true` | `false`: micro tắt lúc khởi động, bật bằng nút "Bật mic" trên web. |
| | `mic_at_station` | `false` | `true`: micro tắt khi robot chạy, tự mở khi robot đứng (`/asr_gate` của mission_manager). `demo.launch.py` mặc định `true` |
| | `ptt_end_silence_ms` | `1500` | Bấm-để-nói: im bao lâu thì coi là nói xong |
| | `release_ratio` | `0.6` | Giữa câu, âm trên ngưỡng × hệ số này vẫn tính là đang nói |
| | `tail_ms` | `600` | Giữ lại bấy nhiêu ms sau chữ to cuối cùng (chữ cuối nói nhỏ như "sạc") |
| | `max_utterance_s` | `10` | Câu dài nhất |
| | `normalize_audio` | `true` | Khuếch đại câu nói nhỏ trước khi nhận dạng |
| | `save_audio_dir` | `none` | Lưu từng câu ra WAV + `log.tsv` để nghe lại |
| | `denoise`, `denoise_strength` | `false`, `1.5` | Khử ồn nền trước khi nhận dạng; strength cao = sạch hơn nhưng giọng "rè nước" hơn |
| | `vad`, `vad_aggressiveness` | `energy`, `2` | Tách câu: `energy` (độ to), `webrtc` hoặc `silero` (giọng người, xem trên); aggressiveness 0-3 cho webrtc |
| | `silero_threshold`, `silero_model` | `0.5`, `''` | `vad:=silero`: ngưỡng xác suất giọng người; file .onnx (`''` = trong gói silero-vad) |
| | `device_index` | `-1` | Chỉ số micro; xem `python3 -m sounddevice` |
| | `min_rms` | `250` | Ngưỡng tiếng tối thiểu; ngưỡng thật tự theo tiếng ồn nền |
| | `vosk_grammar` | `false` | Vosk chỉ nhận câu mẫu sinh từ `destinations.yaml` (xem dưới) |
| | `whisper_prompt` | `false` | Gợi ý tên điểm đến cho Whisper (`initial_prompt`) |
| `intent_resolver_node` | `confident` | `0.97` | Điểm khớp tối thiểu để không hỏi lại |
| | `accept` | `0.75` | Dưới mức này coi là `UNKNOWN` |
| `person_detector_node` | `image_topic`, `depth_topic`, `camera_info_topic` | `/oakd/rgb/preview/image_raw`, `/oakd/stereo/image_raw`, `/oakd/rgb/preview/camera_info` | Topic camera; **lấy theo `camera_check` trên robot** |
| | `hfov_deg` | `69` | Góc nhìn ngang dùng khi không có `camera_info` |
| | `infer_rate_hz`, `imgsz` | `5`, `640` | Giảm (`imgsz` 320) nếu CPU yếu; ảnh nhỏ dễ gộp 2 người thành 1 |
| | `conf`, `iou` | `0.4`, `0.8` | `iou` cao: 2 người đứng sát vẫn là 2 khung; `conf` thấp: bắt người xa/khuất |
| | `camera_height_m` | `0.24` | Độ cao ống kính so với sàn (**đo lại trên robot**). Không có depth và người đứng gần (mất đầu): khoảng cách tính từ chỗ chân chạm sàn, nhãn `~` |

Đổi lúc đang chạy, không cần khởi động lại: `ros2 param set /person_detector_node iou 0.85`.
Khung hiện `?m`: depth không có giá trị ở người đó (depth không tới laptop, người quá gần, chỉ
thấy một phần người); kiểm tra bằng `camera_check` và `ros2 topic hz <depth_topic>`.

### Thiên vị nhận dạng về danh sách lệnh

Cả hai đều lấy danh sách điểm đến từ `destinations.yaml` (`voice_person_perception/vocab.py`),
bật qua launch: `vosk_grammar:=true` hoặc `whisper_prompt:=true`.

- **Vosk grammar:** chỉ nhận khoảng 300 câu mẫu ("đi đến X", "mang đồ đến X", "giao đến X", "X",
  câu dừng/hủy) hoặc `[unk]`. Chính xác hơn nhiều với tập lệnh nhỏ, nhưng câu nói ngoài mẫu sẽ bị
  ép về câu mẫu gần nhất hoặc mất chữ. Rủi ro: tên chỗ không có trong danh sách ("nhà vệ sinh")
  có thể bị nghe thành một điểm đến có thật. Cột `wrong_auto` của `eval_voice` đo đúng lỗi này.
- **Whisper prompt:** giúp Whisper viết đúng tên điểm đến; câu nào lặp lại chính prompt bị bỏ.

Mặc định tắt cả hai, bật sau khi `eval_voice` cho thấy có lợi trên giọng thật.

**Thêm bí danh theo lỗi nhận dạng:** sau khi đo, xem cột `heard` trong file kết quả. Từ nào ASR hay
nghe nhầm cho một điểm đến (ví dụ "phòng khác" thay vì "phòng khách") thì thêm vào `aliases`.

## Thử nhận diện người bằng webcam laptop (chưa cần robot)

Dùng webcam thay OAK-D để thử YOLO, theo dõi người, hướng và "đang tiến lại" trước khi lên robot.

```bash
sudo apt install ros-humble-rqt-image-view     # nếu chưa có (xem ảnh có khung người)
ros2 launch voice_person_perception webcam_person.launch.py            # device:=1 nếu có 2 camera
ros2 topic echo /person_detections                                       # terminal khác
```

Mở ra 2 cửa sổ: ảnh webcam có khung người (`rqt_image_view`, topic `/person_detections/image`) và
`voice_gui` với radar người. Nhãn trên khung: `#3 1.2m~ L15 <-` = người số 3, cách ~1,2 m, lệch
trái 15°, đang tiến lại; khung xanh lá xa hơn 2 m, cam 1-2 m, đỏ dưới 1 m hoặc đang tiến lại.

Thử lần lượt:
1. Ngồi trước laptop, rồi nghiêng người lại gần/ra xa: `distance_m` giảm/tăng, tiến lại nhanh thì
   `approaching: true`.
2. Đứng xa 2-3 m (thấy cả người) và đi sang trái/phải: `bearing_deg` dương khi người ở **bên trái
   camera** (bên phải của người đang nhìn vào camera).
3. Hai người cùng lúc: mỗi người giữ một `id` riêng khi di chuyển.
4. Đi ra khỏi khung hình: danh sách `persons` rỗng nhưng tin vẫn ra đều 10 Hz.

**Giới hạn:** webcam không có ảnh độ sâu nên khoảng cách chỉ là **ước lượng** từ kích thước khung
(`source: height` khi thấy cả người, giả sử cao 1,7 m; `source: width` khi chỉ thấy nửa trên, giả
sử vai rộng 0,5 m), sai số có thể 30-50%. Số đo cho báo cáo phải lấy bằng OAK-D trên robot
(`source: depth`). Lần đầu chạy, `ultralytics` tự tải `yolov8n.pt` (~6 MB).

## Kiểm tra camera trên robot (`camera_check`)

Làm trước khi chạy nhận diện người với OAK-D thật. Bật robot, laptop cùng `ROS_DOMAIN_ID`, rồi:

```bash
ros2 run voice_person_perception camera_check
```

Công cụ tự tìm topic ảnh màu, ảnh độ sâu, `camera_info`, nghe 5 s rồi in encoding, kích thước, tần
số và các lỗi thường gặp:

| Báo | Nghĩa | Cách sửa |
|---|---|---|
| Không có ảnh độ sâu | Cấu hình OAK-D của TB4 chỉ phát ảnh màu | Bật `stereo: i_publish_topic: true`, `i_align_depth: true` trong file cấu hình camera rồi chạy lại camera |
| Ảnh màu và depth khác tỉ lệ | Thường do dùng ảnh `preview` (vuông) với depth 16:9 | Dùng `/oakd/rgb/image_raw` (công cụ tự chọn nếu có) |
| Quá chậm (< 4 Hz) | Ảnh chưa nén qua wifi | Chạy node nhận diện trên robot, hoặc giảm độ phân giải |
| Encoding không hỗ trợ | Depth không phải `16UC1`/`32FC1` | Xem cấu hình camera |

Sau đó công cụ in **lệnh chạy `person_detector_node` với đúng topic**, và in liên tục độ sâu ở giữa
ảnh: hướng camera vào tường hoặc một người, đo bằng thước, so hai số (lệch vài cm là ổn). Truyền
các topic đó vào launch:

```bash
ros2 launch voice_person_perception perception.launch.py image_topic:=/oakd/rgb/image_raw \
    depth_topic:=/oakd/stereo/image_raw camera_info_topic:=/oakd/rgb/camera_info
```

Kiểm tra cuối: chạy lệnh `person_detector_node` công cụ in ra (có `debug_image:=true`), mở
`ros2 run rqt_image_view rqt_image_view /person_detections/image`, cho người đứng ở 0,5 / 1 / 2 m.
Nhãn khoảng cách **không có dấu `~`** nghĩa là đang đo bằng depth (`source: depth`).

## Các lệnh từ vẽ map đến giao hàng (chép chạy theo thứ tự)

Laptop cùng wifi với robot. Mỗi khối là một bước; lệnh có ghi `T1`, `T2` thì mỗi lệnh một terminal.

**0. Chuẩn bị (mỗi terminal mới)**
```bash
source ~/ros2_ws/install/setup.bash
export DEST=~/ros2_ws/src/tb4_voicenav/voice_person_perception/config/destinations.yaml
# repo nhóm: export DEST=<thư mục repo nhóm>/src/voice_interaction/voice_person_perception/config/destinations.yaml
ros2 run robot_bringup robot_check            # /scan, /odom, /tf phải ✓
ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"   # nếu robot đang trên dock
```
`robot_check` báo ✗: kiểm tra robot bật, cùng wifi, `ROS_DOMAIN_ID` và `RMW_IMPLEMENTATION` giống
robot (`echo $ROS_DOMAIN_ID $RMW_IMPLEMENTATION`).

**1. Vẽ map và đánh dấu trạm**
```bash
ros2 run teleop_twist_keyboard teleop_twist_keyboard                                           # T1
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab  # T2
```
Trong cửa sổ trạm: **Vẽ map [1]** → lái chậm, xoay chậm, đi hết vòng, quay về chỗ xuất phát →
tới mỗi trạm bấm A–D, quay robot đúng hướng, bấm **Space** (đủ 4 dấu ✓).

**2. Lưu map**: trong cửa sổ trạm bấm **Lưu map [M]** (→ `~/maps/lab.yaml`, `.pgm`) rồi
**Dừng [0]**. Map sạch, không cần sửa: bấm luôn **Chạy Nav2 [2]** (tự lưu rồi chạy Nav2), bỏ
qua bước 3–4.

**3. Sửa map (khi nhiễu)**
```bash
ros2 run voice_person_perception map_clean ~/maps/lab.yaml   # → ~/maps/lab_clean.yaml, .pgm
xdg-open ~/maps/lab_clean_compare.png                        # xem trước | sau
```
Còn dải trắng hình quạt: thêm `--min-width 0.5`; lỡ mất cửa: `--min-width 0.2`; giữ tường dày:
`--wall-depth 0`. Tọa độ trạm giữ nguyên, không đánh dấu lại.

**4. Chạy Nav2 trên map đã sửa** (đóng cửa sổ trạm cũ trước)
```bash
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab_clean
```
Góc trên cửa sổ hiện **% pin** robot (`/battery_state`: xanh ≥ 40 %, cam 20–40 %, đỏ < 20 %,
"Sạc" khi đang trên dock, "Pin ?" khi chưa nối robot); pin < 20 % thì báo đỏ trước khi đi.

**Trạm sạc S (tự động khi rời dock):** cửa sổ trạm theo dõi `/dock_status` của Create 3.
Khi robot **rời dock** (`ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"`,
robot tự lùi ra trước dock) và dừng lại:
- chưa có trạm S, hoặc đang **Vẽ map**: vị trí robot lưu luôn thành trạm **S** "trạm sạc" (bắt
  đầu vẽ map từ dock là có S, không cần làm gì thêm);
- đã có S mà AMCL chưa biết robot ở đâu: robot được đặt ở S ("gốc") ngay khi Nav2 sẵn sàng,
  không cần I/R.
Phím **K** lưu S bằng tay (vị trí robot hiện tại). Chạy cả hệ thống: rời dock rồi
`demo.launch.py ... initial_station:=S` (`dock_station` mặc định `auto`: dùng S khi S đã có vị
trí; `dock_station:=none` = gọi Dock tại chỗ; chưa có S mà robot không thấy dock thì từ chối,
không xoay mò giữa phòng). Nói "về sạc" (hoặc pin <
`low_battery_pct`) thì robot đi tới S rồi Create 3 tự vào dock.

**Chạy Nav2 [2]** → báo AMCL robot ở đâu: chọn trạm robot đang đứng bấm **Ở trạm [I]**, hoặc
bấm **Đặt robot [R]** rồi bấm vào chỗ robot trên map, kéo theo hướng mặt robot (thay 2D Pose
Estimate của RViz; lần sau tự dùng vị trí lần trước) → chờ "Nav2 sẵn sàng" → chọn trạm khác →
**Đi tới [G]** (G lần nữa: hủy). Không bấm **Lưu map [M]** lúc này (ghi đè
map đã sửa). Chạy bằng lệnh thay vì nút:
```bash
ros2 launch robot_bringup navigation.launch.py map:=$HOME/maps/lab_clean.yaml   # max_speed:=0.2 nếu muốn nhanh hơn
ros2 run robot_bringup robot_check --stage navigation
```

**5. Chạy cả hệ thống: giọng nói, web, giao hàng** (đóng cửa sổ trạm trước; robot đứng ở trạm A)
```bash
ros2 run voice_person_perception camera_check            # lấy tên 3 topic camera
ros2 launch mission_manager demo.launch.py map:=$HOME/maps/lab_clean.yaml \
    stations_file:=$DEST initial_station:=A auto_confirm_s:=5 \
    image_topic:=<topic màu> depth_topic:=<topic depth> camera_info_topic:=<topic info>
```
Web tự mở; điện thoại cùng wifi dùng địa chỉ in trong log. Nói "mang từ trạm A đến trạm B".
Nav2 đang chạy bằng script của Đức thì thêm `nav:=false`.
Kiểm một lượt trước khi mời người thử (terminal khác, demo.launch.py đang chạy): camera, micro,
navigation_client, Nav2, mọi trạm có vị trí, pin ≥ 40% (dưới chỉ cảnh báo):
`ros2 run robot_bringup robot_check --stage demo --stations $DEST --camera <topic màu>`.
Phòng ồn: thêm `vad:=silero denoise:=true` vào lệnh demo.

**Trên thân robot (TurtleBot 4 Standard)**: màn hình hiện đơn đang chạy và việc cần làm (chữ
không dấu); **nút 3** = bỏ hàng lên xong / đã nhận hàng, **nút 4** = tạm dừng (bấm lại để đi
tiếp nếu dừng bằng nút 4); đèn USER 1/2 báo đang đi / đang chờ / có lỗi. Robot bị nhấc lên thì đơn
tạm dừng và web nhắc đặt lại vị trí. Chi tiết: mục 11 của `HUONG_DAN_CHAY.md`; tắt bằng
`robot_hmi:=false`.

**Cử chỉ tay** (`gesture:=true`, cần `mediapipe`): cúi xuống, giơ tay gần camera OAK-D (khoảng
0,5 m) và giữ 1 giây: 👍 = xong (như nút 3) hoặc đi tiếp sau khi đã dừng ở robot, ✋ = tạm dừng.
Thử trước trên laptop: `ros2 run voice_person_perception gesture_check`. Cài đặt và giới hạn:
mục 11 của `HUONG_DAN_CHAY.md`.

**Robot lạc vị trí khi chạy web** (không có cửa sổ trạm), dưới bản đồ web:
- Biết robot đứng đúng ở trạm nào: chọn ở **"Robot đang đứng ở"**, bấm **Đặt vị trí robot**.
- Không biết: bấm **Tự dò vị trí** (robot xoay chậm tại chỗ, tối đa 2 vòng, như phím L).
- **Tường nhiều chỗ giống nhau** (dò cả map hay báo "Chưa chắc" hoặc nhầm chỗ): đặt robot ở gần một
  trạm, không cần đúng chỗ, không cần đúng hướng (cửa sổ trạm: chọn trạm, bấm **T**). Chọn **"quanh trạm X"** ở ô cạnh nút (mặc định
  **cả map**) rồi bấm **Tự dò vị trí**. Robot chỉ tìm trong khoảng 1,6 m quanh trạm X, mọi hướng
  (`/initialpose` tại trạm với std 0,8 m và std hướng π thay cho
  `/reinitialize_global_localization`), nên các chỗ giống nhau ở xa không bị xét tới. Chọn sai
  trạm thì báo "Chưa chắc"/"có thể nhầm". Chi tiết: mục 8 của `HUONG_DAN_CHAY.md`.

**Ghi nhớ**: map và `destinations.yaml` đi theo cặp; vẽ map mới thì đánh dấu lại trạm (sửa map
bằng `map_clean` thì không). Log của SLAM/Nav2 bật từ cửa sổ trạm: `~/.ros/robot_bringup/`.

## Từ vẽ map đến lúc robot đi (làm theo thứ tự)

Laptop và robot cùng mạng, cùng `ROS_DOMAIN_ID`; mọi lệnh chạy trên laptop, mỗi lệnh một
terminal đã `source install/setup.bash`. Để gõ ngắn, đặt biến trỏ tới file điểm đến **trong
thư mục `src`** (công cụ ghi vào đây, không phải `install`):

```bash
export DEST=~/ros2_ws/src/tb4-hri-delivery/src/voice_interaction/voice_person_perception/config/destinations.yaml
# dùng repo cá nhân Tb4_VoiceNav thì: ~/ros2_ws/src/tb4_voicenav/voice_person_perception/config/destinations.yaml
```

### Cách nhanh: mọi bước trong một cửa sổ (`station_marker_gui` + `robot_bringup`)

```bash
ros2 run robot_bringup robot_check                                   # robot đã kết nối chưa?
ros2 run teleop_twist_keyboard teleop_twist_keyboard                 # T1: lái robot
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab  # T2
```

Trong cửa sổ trạm:
1. **Vẽ map [1]**: bật SLAM. Lái chậm, xoay chậm, đi hết một vòng; tới từng trạm bấm A–D rồi
   **Space**.
2. **Chạy Nav2 [2]**: tự lưu map (`~/maps/lab`), tắt SLAM, bật AMCL + Nav2 **giới hạn
   0,15 m/s, 0,5 rad/s** trên chính map đó và tự báo vị trí robot cho AMCL (không cần RViz).
   Chờ nhãn góc trên chuyển "Nav2 sẵn sàng".
3. **Đi tới [G]**: robot tự đi tới trạm đang chọn (bấm G lần nữa để hủy).
4. Lần sau chỉ cần bấm **Chạy Nav2**: dùng `~/maps/lab.yaml` đã lưu; robot đứng ở trạm nào thì
   chọn trạm đó và bấm **Ở trạm [I]**; không đứng ở trạm: **Đặt robot [R]** rồi chỉ trên map.
   Robot không bị dời từ lần trước thì vị trí lần trước được gửi tự động
   (`~/.ros/robot_bringup/last_pose.json`), cả khi Nav2 chạy ở terminal khác. Không biết robot ở
   đâu: **tự dò vị trí [L]**: AMCL rải phỏng đoán khắp map, robot **tự xoay chậm tại chỗ** (Nav2
   Spin, có tránh vật cản, tối đa 2 vòng) tới khi chắc chắn → "Đã tự định vị". Đứng ở đoạn hành
   lang giống nhiều chỗ khác thì báo "Chưa chắc vị trí": lái tới gần góc rẽ/cửa rồi bấm L lại,
   hoặc chỉ bằng R. Vật cản quá gần không xoay được thì báo. Bấm L lần nữa để dừng.
   **Dò quanh trạm [T]**: tường nhiều chỗ giống nhau thì đặt robot gần một trạm (không cần đúng
   chỗ, đúng hướng), chọn trạm đó, bấm T: như L nhưng chỉ dò trong khoảng 1,6 m quanh trạm, mọi
   hướng (`/initialpose` tại trạm với std 0,8 m, std hướng π), nên các chỗ giống nhau ở xa
   không bị xét tới. Web có cùng chức năng: ô "quanh trạm X" cạnh nút Tự dò vị trí.
   **Chấm đỏ** trên map là tia laser `/scan` đặt theo vị trí robot hiện tại (như RViz); góc trên
   phải ghi **"Khớp tường X%"** (xanh ≥ 50%, cam dưới). L chỉ báo "Đã tự định vị" khi AMCL chắc
   **và** tia khớp tường; AMCL chắc mà tia lệch thì báo "có thể nhầm sang chỗ giống nhau". Vị
   trí lần trước / trạm sạc S gửi tự động mà tia lệch (robot bị dời) thì cửa sổ nhắc bấm L / I / R.
   Lưu ý: trượt dọc hành lang thẳng thì tường hai bên vẫn khớp, nên số này bắt lệch ngang, lệch
   hướng, sai chỗ hẳn; không bắt được lệch dọc hành lang dài.
   Trạm cách tường dưới 0,4 m (hoặc nằm trên vùng xám/tường) được báo đỏ: Nav2 khó tới, dời ra.
5. **Dừng [0]** hoặc đóng cửa sổ: tắt SLAM/Nav2 do cửa sổ bật. Log ở `~/.ros/robot_bringup/`.

Đổi tốc độ: `-p max_speed:=0.2 -p max_turn:=0.6`. Cách chạy bằng tay từng terminal ở dưới.

### Bước 1. Vẽ map và đánh dấu điểm đến cùng lúc

```bash
ros2 launch turtlebot4_navigation slam.launch.py                     # T1: vẽ map
ros2 launch turtlebot4_viz view_robot.launch.py                      # T2: RViz
ros2 run voice_person_perception destination_markers --ros-args -p file:=$DEST   # T3
ros2 run teleop_twist_keyboard teleop_twist_keyboard                 # T4: lái robot
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab  # T5
```

T5 mở cửa sổ **đánh dấu trạm** (thay cho gõ lệnh trong `waypoint_marker`, vẫn dùng được):

![station_marker_gui](docs/station_marker_gui.png)

- Bên phải: map đang vẽ (`/map`, tự cập nhật), robot (chấm xanh đậm) và các trạm đã đánh dấu.
- Bên trái: các trạm A-D (✓ có vị trí / chưa đánh dấu). Bấm vào dòng (hoặc phím A-D) để chọn.
- **Lưu vị trí robot** (Space): vị trí và hướng hiện tại của robot thành vị trí trạm; tự chuyển
  sang trạm chưa đánh dấu tiếp theo.
- **Chọn trên map** (P): bấm vào map để đặt trạm ở đó; giữ chuột và kéo để chọn hướng robot
  quay mặt khi tới nơi.
- **Xóa vị trí** (Delete) và **Lưu map** (M: chạy `map_saver_cli` vào `~/maps/<map_name>`).
- File được lưu sau mỗi lần đổi. Bí danh (tên chỗ thật) sửa trong `destinations.yaml` hoặc
  bằng `waypoint_marker`. Dùng được cả khi đã có map (chạy cùng `localization.launch.py`).

1. Trong RViz: **Add → By topic → `/destination_markers`** để thấy các điểm (mũi tên xanh + tên).
2. Lái robot **hết một vòng** khu vực trước cho map ổn định (SLAM có thể nắn lại map khi quay
   về chỗ cũ, làm lệch các điểm đã ghi trước đó).
3. Lái tới từng chỗ cần giao đồ, **dừng hẳn**, quay mặt robot về hướng muốn đứng khi tới nơi,
   rồi bấm **Lưu vị trí robot** trên cửa sổ T5. Nếu dùng `waypoint_marker` thì gõ tên ở T5:

   ```
   > trạm B
     Vị trí: x=1.50 y=-0.25 hướng=90°
     id (không dấu) [B]:
     Thêm bí danh, cách nhau dấu phẩy (đang có: điểm B, vị trí B, trạm bê, ...): bếp, chỗ tủ lạnh
     -> đã cập nhật B
   ```

   Mũi tên mới hiện ngay trên RViz. Thêm tên chỗ thật của trạm làm bí danh (vd. `bếp` cho trạm
   B) để nói "mang đến bếp" cũng hiểu là trạm B.
4. Gõ `q` ở T5. Công cụ báo điểm nào còn thiếu vị trí.

### Bước 2. Lưu map (khi SLAM vẫn đang chạy)

Bấm **Lưu map** (M) trên cửa sổ T5, hoặc:

```bash
mkdir -p ~/maps && ros2 run nav2_map_server map_saver_cli -f ~/maps/lab
```

Được `~/maps/lab.yaml` và `lab.pgm`. Các điểm vừa ghi dùng đúng hệ tọa độ của map này. Vẽ map
mới thì phải đánh dấu lại.

### Robot nói (`tts_node`)

```bash
sudo apt install mpg123 espeak-ng && pip install gTTS
ros2 run voice_person_perception tts_node                    # Google (cần mạng lần đầu mỗi câu, rồi lưu cache)
ros2 run voice_person_perception tts_node --ros-args -p engine:=espeak   # offline
ros2 topic pub --once /tts/say std_msgs/String "{data: 'Xin chào'}"
```

Đọc câu trên `/tts/say` (do `mission_manager` gửi) và phát ra loa của máy chạy nó; tắt micro
(`/asr_mute`) khi đang nói. Muốn tiếng phát từ robot: cắm loa USB/Bluetooth vào Raspberry Pi và
chạy `tts_node` trên robot. `demo.launch.py` chạy sẵn node này (`tts:=false` để tắt).

### Dùng trạm Đức đo (`import_stations`)

Nếu trạm được đo bằng script của Đức (`stations.humble.real.yaml`, dạng
`stations: {A: {x, y, yaw}}`), chép sang `destinations.yaml` (giữ tên gọi, aliases):

```bash
ros2 run voice_person_perception import_stations <stations của Đức> --into $DEST \
    --map <map .yaml Đức dùng khi đo>      # --dry-run để xem trước, --only A,B
```

### Bước 2b. Làm sạch map nếu nhiễu (không cần vẽ lại)

Map có tia trắng tỏa ra vùng xám, chấm đen lẻ, hoặc hành lang thiếu tường thì làm sạch là đủ.
Chỉ phải vẽ lại khi **tường bị đúp, góc lệch, méo** (SLAM tính sai vị trí).

```bash
ros2 run voice_person_perception map_clean ~/maps/lab.yaml
# -> ~/maps/lab_clean.pgm, lab_clean.yaml, lab_clean_compare.png (trước | sau)
```

Tool xóa chấm đen nhỏ trong lối đi, xóa vùng trắng hẹp hơn 0,3 m (tia lidar qua khe cửa, kính),
xóa vùng trắng rời và vệt đen lạc trong vùng xám, xóa vệt xoay/nhòe phía sau tường (chỉ giữ mặt
tường dày 0,15 m sát lối đi), rồi **bít vùng xám sát lối đi thành tường** để
Nav2 không vẽ đường xuyên qua chỗ chưa quét. Kích thước ảnh và gốc tọa độ giữ nguyên nên **tọa độ
trạm vẫn đúng**; chạy với `map:=~/maps/lab_clean.yaml`. Mở `lab_clean_compare.png` xem trước khi
dùng; chỉnh `--min-width` (lỡ xóa cửa hẹp thì giảm), `--speck`, `--wall-depth 0` (giữ nguyên
tường), `--seal 0` (không bít),
`--keep-islands`, `--keep-stray`.

### Bước 3. Chạy trên map đã lưu và kiểm tra điểm

Tắt T1 (SLAM), rồi:

```bash
ros2 launch turtlebot4_navigation localization.launch.py map:=$HOME/maps/lab.yaml   # T1
ros2 launch turtlebot4_navigation nav2.launch.py                                     # T6
```

Trong RViz bấm **2D Pose Estimate** đặt vị trí ban đầu của robot. Các mũi tên phải nằm đúng chỗ
trên map. Điểm nào lệch: lái robot tới đúng chỗ, chạy lại `waypoint_marker` (T5), gõ đúng tên đó
và chọn ghi đè.

### Bước 4. Thử cho robot đi tới một điểm (chưa cần giọng nói)

```bash
ros2 run voice_person_perception nav_goal_cmd B --file $DEST       # in lệnh, bỏ `B` để in tất cả
```

Hoặc qua Navigation Client (đúng đường Mission Manager sẽ dùng):
`ros2 launch navigation_client navigation_client.launch.py stations_file:=$DEST` rồi
`ros2 run navigation_client nav_cmd go B`.

Chép lệnh `ros2 action send_goal ...` nó in ra, chạy là robot tự đi tới trạm B bằng Nav2. Làm
lần lượt mọi điểm để chắc đường đi được trước khi ghép giọng nói.

### Bước 5. Ra lệnh bằng giọng nói

```bash
ros2 launch voice_person_perception perception.launch.py destinations_file:=$DEST   # T7
ros2 topic echo /voice/intent                                       # T8: xem lệnh đã hiểu
```

Nói "mang hàng từ trạm A đến trạm B" sẽ ra `"intent": "CREATE_DELIVERY", "source_station": "A",
"destination_station": "B"`. Mission Manager nhận `/voice/intent`, kiểm tra quyền rồi nhờ
Navigation Client tra `pose` của trạm trong cùng `destinations.yaml` và gửi `NavigateToPose` như
bước 4. Định dạng và 6 loại lệnh xem [INTERFACE.md](INTERFACE.md).

### Lệnh trong `waypoint_marker`

| Gõ | Tác dụng |
|---|---|
| tên (vd. `trạm B`, `B`) | Lưu vị trí robot cho trạm đó. Tên, mã hoặc bí danh đã có thì cập nhật trạm cũ (gõ `bếp` là sửa trạm có bí danh `bếp`); tên mới thì thêm điểm, `id` tự sinh không dấu (`phòng họp` thành `phong_hop`) |
| `p` | Lần lưu tới dùng điểm bấm bằng nút **Publish Point** trên RViz thay vì vị trí robot |
| `l` | Liệt kê các điểm |
| `d <id>` | Xóa một điểm |
| `q` | Thoát |

File được lưu sau mỗi lần thêm; lần lưu đầu giữ bản cũ ở `destinations.yaml.bak`. Công cụ từ
chối lưu nếu không có vị trí robot mới (quá 2 s), tức là SLAM/AMCL chưa chạy hoặc chưa đặt vị trí
ban đầu. Ghi file sẽ thay phần chú thích đầu file bằng chú thích chuẩn.

Luôn truyền `destinations_file:=$DEST` khi chạy `perception.launch.py` để node đọc đúng file vừa
ghi; nếu bỏ trống, node đọc bản trong `install`, phải `colcon build` lại mới thấy điểm mới.

## Đo độ chính xác giọng nói (`eval_voice`)

Chạy cùng khâu cắt câu, nhận dạng và hiểu lệnh như trên robot, không cần ROS đang chạy. Câu thử ở
`config/eval_phrases.yaml` (có câu dừng, hủy và điểm đến không tồn tại).

```bash
# 1) Ghi âm (đánh giá luôn bằng Google): mỗi câu nói 3 lần, lưu WAV để so sánh lại
ros2 run voice_person_perception eval_voice --backend google --reps 3 --record-dir eval_audio/hiep
# 2) Chạy lại CÙNG bản ghi với cấu hình khác
ros2 run voice_person_perception eval_voice --backend whisper --from-dir eval_audio/hiep
ros2 run voice_person_perception eval_voice --backend whisper --whisper-model medium \
    --from-dir eval_audio/hiep
ros2 run voice_person_perception eval_voice --backend vosk \
    --model-path models/vosk-model-small-vn-0.4 --vosk-grammar --from-dir eval_audio/hiep
ros2 run voice_person_perception eval_voice --backend whisper --whisper-prompt --from-dir eval_audio/hiep
# Chỗ ồn: ghi âm ở chỗ ồn (bật quạt, có người nói chuyện), rồi so bật/tắt khử ồn và WebRTC
ros2 run voice_person_perception eval_voice --backend google --reps 3 --record-dir eval_audio/on_ao
ros2 run voice_person_perception eval_voice --backend google --denoise --from-dir eval_audio/on_ao
ros2 run voice_person_perception eval_voice --backend google --vad webrtc --denoise --from-dir eval_audio/on_ao
```

Mỗi lần in tỉ lệ đúng, số mẫu theo loại kết quả và thời gian nhận dạng (trung bình, p90), và ghi
`results_<cấu hình>.csv` cạnh bản ghi. Loại kết quả:

| Loại | Ý nghĩa |
|---|---|
| `correct_auto` | Đúng, robot đi luôn |
| `correct_confirm` | Đúng nhưng robot hỏi lại |
| `wrong_confirm` | Sai nhưng robot hỏi lại hoặc không làm gì (an toàn) |
| `missed` | Không nhận ra chữ nào |
| `wrong_auto` | Sai mà robot vẫn làm: lỗi nguy hiểm nhất, cần bằng 0 |

Thời gian đo chỉ là khâu nhận dạng sau khi nói xong; độ trễ đầy đủ còn cộng thêm `end_silence_ms`
(0,7 s chờ im lặng). Nên ghi âm nhiều người, ở chỗ có tiếng ồn giống lúc demo. Bản ghi `eval_audio/`
không commit.

## Thu dữ liệu bằng ros2 bag

Thu đầu ra của phần cảm nhận (đang chạy `perception.launch.py` ở terminal khác) để gửi cho
người làm Mission Manager / Navigation test khi không có robot:

```bash
ros2 launch voice_person_perception record_bag.launch.py           # tên theo ngày giờ, nén zstd
ros2 launch voice_person_perception record_bag.launch.py name:=nguoi_chan_duong
```

Mặc định thu 3 topic nhỏ: `/speech_text`, `/voice/intent`, `/person_detections`. Nhấn `Ctrl+C`
để dừng, bag nằm trong `bags/<tên>/`. Kiểm tra bằng `ros2 bag info bags/<tên>`.

Thu thêm ảnh RGB/depth để test lại bộ nhận diện người offline (rất nặng, vài MB mỗi giây,
chỉ thu đoạn ngắn): thêm `raw:=true`.

**Gửi cho người kia:** nén cả thư mục (`zip -r nguoi_chan_duong.zip bags/nguoi_chan_duong`) rồi
gửi qua Google Drive. Không commit bag lên GitHub.

**Người nhận phát lại:**

```bash
ros2 bag play bags/nguoi_chan_duong            # thêm --loop để lặp
```

Khi phát lại phải **tắt node thật** (`asr_node`, `person_detector_node`, `fake.launch.py`),
nếu không hai nguồn cùng publish một topic. Thu một bag cho từng tình huống cần test
(đi bình thường, người chắn đường, nói sai/không hiểu, mất camera) để người kia kiểm tra
từng trường hợp.

## Camera bật theo nút 4 ở trạm, xong đơn bằng mã QR, tự về dock (vòng 24)

| Phần | File | Việc |
|---|---|---|
| Camera theo yêu cầu | `core.CAMERA_ON`, `core.camera_request`, `hmi.camera_mode` / `robot_request` / `lines_for` | `camera_on_demand`: ở trạm, camera chỉ đọc 👍 trong 60 s sau khi bấm nút 4. Riêng trạm giao có mã: tự đọc mã QR ngay khi tới, không cần nút 4. Còn lại chỉ nhận diện người. Đang đi thì nút 4 vẫn là tạm dừng |
| Xong đơn bằng mã | `core._verified` | `complete_on_verify`: đúng QR / PIN là xong đơn luôn, không cần xác nhận thêm |
| Tự về dock | `core._finish`, `_tick_power` | `dock_after_delivery`: giao xong mà hàng đợi trống thì về dock ("Giao xong, robot về sạc"); còn đơn thì chạy đơn tiếp trước |

`demo.launch.py` bật cả ba mặc định; `mission.launch.py` để tắt. HUONG_DAN_CHAY mục 16. Test:
`mission_manager/test/test_camera_on_demand.py`.

**Nhận diện người tự chọn OAK-D** (`person_backend:=auto`, mặc định trong `perception.launch.py`
và `demo.launch.py`):

| Tình huống | Ai nhận diện |
|---|---|
| Camera robot đang chạy NN (đã bật một lần bằng `scripts/oakd_nn_robot.sh <IP> on`) | Chip OAK-D (`oakd_person_node`); YOLO trên laptop nghỉ |
| Camera không gửi detection trong 2 s (chưa bật NN, đã tắt, mất kết nối) | YOLO trên laptop (`person_detector_node`) tự làm thay |
| Camera gửi lại | Tự chuyển về OAK-D |

- Cách làm: `person_detector_node` (`defer_to_oakd`) nghe `/oakd/nn/spatial_detections`. Có
  tin gần đây thì không chạy YOLO, không phát gì. `oakd_person_node` (`quiet_when_stale`) im
  khi camera không gửi. Như vậy chỉ một node phát `/person_detections` tại một thời điểm.
  Mỗi lần chuyển có log.
- Ép một bên: `person_backend:=oakd` hoặc `person_backend:=yolo`.
- Lúc chuyển có tối đa ~2 s không có kết quả. Mission Manager coi là "bộ nhận diện chậm",
  không phải "không có người".
- Cử chỉ tay (MediaPipe) và đọc mã QR (OpenCV) luôn chạy trên laptop, chỉ khi đã bấm nút 4 ở
  trạm (mã QR ở trạm giao: tự bật). Bật NN trên camera là việc trên robot, không tự làm từ laptop được.

## Web giao hàng cho khách trên cloud: Supabase + Cloudflare Pages (vòng 28)

**Đang chạy: https://robot-giao-hang.pages.dev** (Supabase Singapore, Cloudflare Pages, đăng nhập Google).
Kế hoạch: `docs/KE_HOACH_WEB_CLOUD.md`. Cách dựng (Supabase, Cloudflare, file khoá robot):
`cloud/README.md`. Bật trên robot bằng `demo.launch.py cloud_env:=$HOME/.tb4_mission/cloud.env`
(trống = tắt, không đổi gì so với trước).

| Phần | File | Việc |
|---|---|---|
| Dữ liệu + quyền | `cloud/supabase/schema.sql`, `seed.sql` | 8 bảng, RLS mọi bảng, quyền sửa **theo cột**; trigger kiểm tra chuyển trạng thái (khách chỉ huỷ qua `huy_don`, vận hành duyệt / huỷ / lỗi, robot chỉ đi tới), chặn ≥ 2 đơn đang chạy / ≥ 10 đơn mỗi 24 giờ; `robots.lenh` (web ghi) tách khỏi `trang_thai` (robot ghi); PIN ở `order_secrets` chỉ người gửi đọc (tự chuyển cho người nhận; người nhận thấy dòng "hỏi người gửi"), robot không đọc to PIN đơn cloud; trạm và bản đồ chỉ robot ghi |
| Cầu nối | `mission_manager/cloud.py`, tham số `cloud_env` | Luồng trong mission_manager, REST thuần (`requests`), tài khoản robot riêng (từ chối secret key). Đẩy trạm, bản đồ, nhịp tim 2 s; nhận đơn mới (`nhan_don_tiep`) vào danh sách **chờ nhân viên duyệt trên web laptop** (`CloudSync.decide`, `POST /api/cloud/{id}/approve\|reject`), duyệt xong mới `CREATE_DELIVERY` như web laptop, không đụng Nav2; từ chối → `huy` + lý do; đẩy trạng thái khi đổi, PIN một lần; huỷ trên web → `CANCEL`; lệnh dừng khẩn / chạy tiếp; mất mạng lùi dần 5–30 s; khởi động lại thì đơn chưa duyệt quay lại danh sách, đơn mồ côi báo lỗi; ghi cloud lỗi thì làm lại, không tạo đơn hai lần. Chip "Cloud" trên web laptop |
| Web khách | `cloud/web/` (HTML/CSS/JS thuần, thư viện đi kèm) | Đăng nhập / đăng ký / quên mật khẩu; Gửi hàng; Đơn của tôi (gửi và nhận); chi tiết: 4 bước, diễn biến, bản đồ có robot + 2 trạm, mã QR (nền trắng) + PIN; **không có trang vận hành**: đơn về web laptop (mission) để nhân viên duyệt (thẻ "Đơn từ web khách chờ duyệt"). Thời gian thực, báo mất mạng, báo bản mới |
| Thử | `cloud/tests/test_schema_local.py` (8, Postgres cục bộ + giả lập Supabase, câu upsert giống PostgREST), `cloud/tests/test_fake_robot.py` (1), `mission_manager/test/test_cloud.py` (18), `test_web.py` (endpoint duyệt), `cloud/tools/rls_check.py` (project thật), `cloud/tools/fake_robot.py` (mở web laptop thật ở `localhost:8080` để duyệt, `--tu-duyet`), `cloud/tests/preview_shots.py` (Playwright, dữ liệu giả) | |

**Đã làm ngày 19/12 (chờ Antigravity review, chi tiết trong `docs/REVIEW_LOG.md` vòng 28):**

| # | Việc | Commit |
|---|---|---|
| 1 | Dựng thật: Supabase (schema + seed), Cloudflare Pages (`SKIP_DEPENDENCY_INSTALL=1`), Google OAuth (project `robot-giao`, đã xuất bản, trang `rieng-tu.html`), nút "Đăng nhập bằng Google", tên lấy từ Google | 3b2291e, 7fcfe9c, 5da6122 |
| 2 | Sửa quyền upsert: PostgREST ghi cả cột khoá → cấp `update` cột khoá `stations` / `maps` / `order_secrets` | ad76631 |
| 3 | Robot giả báo nhận mục tiêu như Navigation Client (lõi huỷ sau 5 s) | a5e51a1 |
| 4 | Mã đơn trùng sau khởi động lại robot giả → session theo giờ; cầu nối ghi lại `delivery_id` nếu lần đầu lỗi | aa8650a |
| 5 | Đơn cloud: robot không đọc to PIN; chỉ **người gửi** thấy QR / PIN (người nhận thấy "Hỏi <người gửi>") | 3a26536, a881554 |
| 6 | Link web + mã QR ở đầu README | 0791333 |
| 7 | Redesign web khách (skill studio:redesign): màu cam tín hiệu, tuyến đường kiểu tuyến xe, tab gạch chân, thanh trên gọn trên điện thoại; kiểm 320–1920 px, sáng / tối, tương phản đo ≥ 5:1 | 487245b |
| 8 | Web khách **không có trang vận hành**; đơn chờ nhân viên duyệt trên web laptop (thẻ "Đơn từ web khách chờ duyệt") | 9f3f1a9 |
| 9 | Sửa review Antigravity R28.1–R28.4: khoá danh sách chờ duyệt giữa luồng web và luồng cloud (P1, hết lỗi 500); thông báo "mở email để xác nhận" không bị xoá; ghi PIN trước khi đổi trạng thái đơn; khách huỷ khi mã đơn chưa ghi lên cloud thì robot vẫn huỷ; `rls_check.py` chạy đúng khi tự duyệt (chạy khi mission tắt) | e5ef84c |

Đã thử với robot giả trên laptop Hiệp + điện thoại: đơn đi đủ 4 bước tới "Đã giao xong" (trước bước 8).
Chưa làm: `rls_check.py` trên project thật; robot thật với `cloud_env`; thử lại luồng duyệt mới trên laptop.

## Dạy vật cấm trên laptop (khung 250×250, xem trước) + gói `banned_items.npz` cho GitHub (vòng 27)

Cách dùng: HUONG_DAN_CHAY mục 16 ("Dạy vật cấm ở nhà bằng webcam laptop").

| Phần | File | Việc |
|---|---|---|
| Gói 1 file | `item_check.save_pack / load_pack / default_pack`, `Library(pack=…)`, `Library.export_pack / all_items / listing` | `.npz` nén: `meta` JSON + `p<k>` / `d<k>` (điểm ORB), không ảnh. Nạp 2 tầng: gói repo (`pack`) + dạy ở máy (`local`), cùng tên thì gộp mẫu. Gói hỏng: báo lỗi, vẫn chạy với vật `local`. Xoá trên web chỉ xoá `local` |
| Khung như robot | `item_check.crop_robot_frame` | Vuông giữa ảnh → 250×250 (OAK-D preview giữ tỉ lệ bằng cắt giữa) |
| Xem trước | `Library.preview`, `add_sample(features=…)` | Tính điểm đặc trưng mà chưa lưu; lưu đúng cái đã xem |
| Công cụ laptop | `voice_person_perception/item_teach.py` (`ros2 run … item_teach`, `python3 -m …`, `--export`) | Webcam, không ROS. Space chụp → **kéo chuột khoanh vật** (`cv2.selectROI`, `Library.preview(box=…)`: chỉ lấy điểm trong khung; thử thật 15/12: không khoanh thì 800 điểm phần lớn rơi vào mặt người) → xem điểm + Đạt / Quá ít → Y/Enter lưu, N/Esc lại; `--no-box` dùng ảnh nền B như cũ; T thử (YOLO nếu `--yolo`); E xuất `config/banned_items.npz` của cây nguồn |
| Node + web | `item_check_node` (`pack_file`, `export_file`, action `export`), web "Xuất gói" + tải về, nguồn từng vật | `setup.py` cài `config/*.npz` |

Test: `test_item_check.py` (+5: khung giữa 250×250, chỉ gói vẫn nhận ra, gói + local, gói thiếu /
hỏng, xem trước không lưu), `test_item_teach.py` (5: khung hướng dẫn, chụp → xem → bỏ / giữ,
từ chối mẫu ít điểm, xuất gói, vẽ cửa sổ, `--export`). Chưa thử webcam thật; repo chưa có gói
(Hiệp dạy rồi `git add`).

## Trang điện thoại, vùng tránh người trên map, nút 3 chờ 2 s, giọng nói, định vị lại trên dock (vòng 26)

Cách dùng: HUONG_DAN_CHAY mục 18 (và mục 16 cho nút 3).

| Phần | File | Việc |
|---|---|---|
| Trang `/m` | `web.py` (`/m`, `/api/mobile_qr.svg`, `mobile_url`), `static/m.html`, `m.js`, `m.css`, `app.js` (nút 📱) | Gửi hàng (trạm lấy / giao / người nhận, 🎤 Web Speech → `/api/parse`), theo dõi 4 bước, QR to nền trắng + PIN + ô nhập PIN. Cùng phiên đăng nhập với `/`. Mã QR mở trang lấy địa chỉ LAN node đã in |
| PIN trên web | `bridge.snapshot` | Đơn đang chạy / chờ có `pin` (trước đó trang quản trị hiện ô PIN trống vì `status()` không có PIN); `/delivery/status` trên ROS vẫn không có PIN |
| Vùng tránh người | `proxemics_node` (`/proxemics/people`), node mission (nghe `/proxemics_grid` + `_updates`), `bridge.set_proxemics_grid / patch_proxemics / proxemics_png`, `app.js drawCosts / drawPerson / drawArrow` | Ảnh RGBA đúng lớp Nav2 (chỉ phần có người, vàng → đỏ, mờ dần ở rìa) chồng lên map; biểu tượng người + khoảng cách + mũi tên hướng đi (> 0,15 m/s); ô bật / tắt + chú giải |
| Costmap, đường đi | node mission (nghe `/global_costmap/costmap` + `_updates`, `/plan`), `bridge.set_costmap / set_plan / costmap_png`, `app.js drawCosts / drawPlan` | Costmap toàn cục của Nav2 (xanh nhạt → chàm; phần do người thì đỏ, `costmap_people.py`) và đường Nav2 đang đi (xanh lá) chồng lên map, mỗi lớp một ô bật / tắt. Không có đường của Nav2 thì vẽ nét đứt thẳng tới trạm như cũ |
| Nút 3 chờ 2 s | `core._inspect` (`inspect_prepare_s` = 2,0, gửi `prepare_s`), `item_check_node` (`prepare_s`), `hmi.lines_for` | Tới trạm: "Mời bấm nút 3 rồi đưa hàng trước camera…". Bấm: "Mời đưa hàng trước camera.", OLED "Chup sau 2s...", rồi chụp. Timeout 14 s |
| Giọng nói | `demo.launch.py`, `perception.launch.py`, `asr_node`, `config/destinations.yaml` | Mặc định `denoise:=true`, `vad:=silero` (thiếu thì 1 dòng cảnh báo, dùng energy), `whisper_prompt:=true`. Thêm alias "trạm một…bốn", "khu A…D" và mẹo đặt tên |
| Định vị lại trên dock | `bridge.feed_dock_status / dock_localize / dock_localize_done`, node `_start_dock_localize`, `POST /api/localize/dock`, `app.js renderDockLocalize` | Bị nhấc → đặt xuống → vào dock (cạnh lên của `is_docked`, không có đơn, không đang tự dò): tự chạy `ros2 run robot_bringup dock_localize`. Nút trên web khi robot nằm trên dock. Kết quả nói và hiện trên web |

Test: `mission_manager/test/test_round26.py` (6), `test_inspect_item.py` (chờ 2 s, timeout 20 s).
Đã mở `/m` và trang quản trị bằng Chromium (Playwright) với dữ liệu giả: không lỗi console, QR
của trang và QR đơn đọc lại được bằng OpenCV. Chưa chạy trên robot.

## Micro và loa USB trên robot, xử lý giọng nói trên laptop (vòng 25, 25B)

Cài một lần `bash scripts/robot_audio.sh setup ubuntu@<IP robot>` (chép sang Pi + dịch vụ
`systemd` chạy cùng robot). Sau đó cắm loa / mic USB là dùng (~2 s), rút ra thì về laptop.
`demo.launch.py robot_audio:=auto` mặc định; trên web đổi Tự động / Robot / Laptop và thử loa.
Cách cắm, kiểm tra, lỗi hay gặp: HUONG_DAN_CHAY mục 17.

| Phần | File | Việc |
|---|---|---|
| Trên Pi | `voice_person_perception/robot_audio.py` (một file, chép sang Pi không cần build), `scripts/robot_audio.sh` (`copy` / `check` / `run`) | Thu: `arecord` 16 kHz S16_LE mono, gói 100 ms lên `/audio/mic` (BEST_EFFORT). Phát: nhận file WAV / MP3 trên `/audio/speaker` (RELIABLE), phát lần lượt bằng `aplay` / `mpg123`, tối đa 3 câu chờ. Tự chọn card USB đầu tiên, hoặc `mic_device` / `speaker_device`. Không gửi micro khi `/asr_mute` hoặc khi đang phát; tự gửi `/asr_mute` quanh câu nói (+0,3 s) |
| Laptop nghe | `asr_node` `audio_source:=mic\|topic` | `topic`: gói từ robot đi thẳng vào hàng đợi cũ (VAD, khử ồn, Google / Whisper giữ nguyên). 5 s không có gói thì log nhắc |
| Laptop nói | `tts_node` `output:=speaker\|topic\|both` | `topic`: tạo file như cũ (cache gTTS / espeak) rồi gửi cả file xuống robot; robot tự tắt micro |
| Launch | `perception.launch.py robot_audio`, `demo.launch.py robot_audio` | `auto` (mặc định ở demo) / `true` / `false`, một tham số đặt cả hai node |
| Cắm / rút (25B) | `robot_audio._scan`, `MicReader.loop`, `Player.play_one` | Dò lại card USB mỗi 2 s; `/audio/status` latched + mỗi 2 s. Rút mic: chờ im lặng (báo 1 lần). Rút loa: bỏ câu, không bật mute. Cắm lại (số card đổi cũng được): dùng ngay |
| Đổi trên web (25B) | `asr_node._route`, `tts_node.speakers_for`, `bridge.set_audio_use`, `app.js renderRobotAudio` | `/audio/use` auto / robot / laptop đổi lúc đang chạy; micro laptop chỉ mở khi cần. Nút "Thử loa robot" (`/tts/say_robot`). Dòng trạng thái Đã cắm / Chưa cắm |
| Dịch vụ nền (25B) | `scripts/robot_audio.sh setup / install / uninstall / status` | `tb4-robot-audio.service`, `Restart=always`, nhóm `audio` |

Chỉ dùng `std_msgs` (không cần `audio_common_msgs`) và công cụ ALSA có sẵn trên Ubuntu. Test:
`voice_person_perception/test/test_robot_audio.py` (chọn card, nhận dạng WAV / MP3, đóng gói
PCM, gói robot qua VAD, mic tắt khi mute, phát không chồng câu, bỏ câu cũ, tts gửi file, rút /
cắm mic và loa, chọn robot / laptop), `test_web.py::test_robot_audio_status_switch_and_test_speaker`.
Chưa chạy trên robot.

## Kiểm tra vật cấm bằng nút 3, dạy vật cấm mới (vòng 24)

Bật bằng `demo.launch.py inspect:=true` (mặc định tắt). Cách dùng: HUONG_DAN_CHAY mục 16.

| Phần | File | Việc |
|---|---|---|
| Nhận diện | `voice_person_perception/item_check.py` | Lớp 1: nhãn COCO cấm (`cup`, `wine glass`, `bottle`, `knife`, điểm ≥ 0,5; kéo được phép: `OWN_ALLOWED`). Lớp 2: vật nhóm tự dạy, so điểm ORB + RANSAC homography (≥ 15 điểm khớp). Một vật phải thấy ở ≥ 2 ảnh |
| Node | `voice_person_perception/item_check_node.py` | Chỉ chạy khi có yêu cầu: chờ robot nói xong rồi nhìn 5 s (`window_s`; dừng sớm khi thấy vật cấm, bỏ ảnh nhòe, soi thêm vùng phóng to `zoom_min_score`), lưu mọi lần ở `checks_dir`, chạy YOLO (nạp lần đầu, `yolov8n.pt`) và so mẫu đã dạy. Dạy: chụp nền, chụp mẫu (tách vật bằng ảnh khác nền), xóa. Lưu ảnh lúc phát hiện cho web |
| Luồng đơn | `core._inspect`, `core.on_item_check`, `hmi.robot_request`, `hmi.lines_for` | Nút 3 ở trạm lấy, chưa kiểm → `INSPECT_ITEM`. Hợp lệ → `inspected`. Có vật cấm → nói tên, từ chối. 20 s không trả lời → báo lỗi, không kẹt |
| Khóa đi | `core._confirm`, `core._camera_on`, auto_confirm | Chưa `inspected` thì không đi (nút 4, 👍, giọng nói, nhân viên, tự xác nhận). Quản trị cho đi được, có ghi lịch sử |
| Web | `web.py`, `bridge.item_request`, `app.js renderInspect / renderBanned` | Ô kiểm tra trong thẻ đơn (kèm ảnh khi bị từ chối), thẻ "Vật cấm" cho quản trị: chụp nền, chụp mẫu, thử, xóa |

Test: `mission_manager/test/test_inspect_item.py`, `voice_person_perception/test/test_item_check.py`,
`test_web.py::test_teaching_banned_items_is_admin_only`. Chưa chạy trên robot.

## Tự định vị khi robot nằm trên dock (vòng 22) — cần review phương án

> Antigravity: phần này viết để review. Xem nguyên nhân, cách đang làm và code, rồi trả lời
> các câu hỏi ở cuối mục trong `docs/REVIEW_LOG.md` (mục "Vòng 22").

### 1. Hiện tượng

Bật hệ thống khi robot nằm trên dock thì AMCL đặt robot sai chỗ: tia laser lệch khỏi tường,
Nav2 đi sai. Nhóm phải chạy tay mỗi lần bật:

```
bash /home/le/tb4_delivery_ws_20261211/scripts/dinh_vi_tren_dock.sh 10.11.99.238 --same-dock-orientation
```

### 2. Nguyên nhân

1. **Vị trí trên dock không phải trạm S.** Trạm S được đánh dấu khi robot đã rời dock:
   cách dock khoảng 0,35 m và quay lưng lại dock. Robot nằm trên dock thì quay mặt vào dock.
   Nên `initial_station:=S` (hoặc "Đặt vị trí: S" trên web) báo cho AMCL một vị trí lệch
   khoảng 0,35 m và ngược 180°. AMCL với hiệp phương sai nhỏ không tự sửa được lỗi lớn như vậy.
2. **AMCL không tự tìm lại được khi robot đứng yên.** AMCL chỉ cập nhật khi robot di chuyển
   (`update_min_d` / `update_min_a`). Robot nằm trên dock thì không được cho chạy để AMCL
   hội tụ. Rải hạt toàn map rồi quay tại chỗ (phím L) không làm được khi đang cắm sạc.
3. **Script cũ của nhóm** (`dinh_vi_tren_dock.py`) giải đúng bài toán: khớp một vòng quét
   laser với tường map bằng differential evolution, 6 lần chạy, nhận khi khớp ≥ 60% và
   ≥ 4/6 lần đồng nhất. Nhưng script gắn cứng:
   - đường dẫn map `maps/lab_20261208.yaml` và file trạm `maps/lab_20261208_tram.yaml`;
   - vị trí lắp laser đo tay `(-0.04, 0, yaw +90°)`;
   - khung tìm `--same-dock-orientation = (0.04 ± 0.8, -0.09 ± 0.8, 1.83 ± 0.35 rad)`, số đo
     của một ngày;
   - kiểm tra robot trên dock qua web API `localhost:8080`;
   - mạng FastDDS discovery server trong file `.sh`.

   Đổi map, dời dock hay đổi máy là hỏng; quên chạy thì robot định vị sai.

### 3. Hướng giải quyết đang làm

Giữ ý tưởng của script cũ (khớp laser với tường, không cho robot chạy), bỏ hết phần gắn cứng,
tăng độ chính xác, và tự chạy khi khởi động.

| Bước | Cách làm | Code |
|---|---|---|
| Chạy lúc nào | `demo.launch.py` chạy `dock_localize` (`localize_on_dock:=true`, tắt khi mô phỏng). Robot không trên dock (`/dock_status`) thì bỏ qua. Mission Manager bỏ qua `initial_station` khi robot trên dock | `mission_manager/launch/demo.launch.py`, `mission_manager_node._initial_pose_at_start` |
| Map | `/map` của AMCL (transient local) → trường khoảng cách tới tường (`cv2.distanceTransform`) | `pose_search.DistanceField.from_occupancy` |
| Laser | TF `base_link →` frame của `/scan` (biết cả laser lắp ngược); bỏ tia < 0,35 m (thân robot, dock) và > 6 m | `dock_localize.laser_mount`, `pose_search.scan_to_base` |
| Dữ liệu | 5 vòng quét liền nhau, gộp lại | `dock_localize.run` (`scans`) |
| Tìm ở đâu | Thử lần lượt: (0) `dock_pose` ở đầu file trạm (dùng chung cả nhóm; ghi bằng `--to-stations`); (1) vị trí trên dock đã lưu lần trước cho map này (`~/.tb4_mission/dock_pose.json`, khoá theo kích thước, độ phân giải, gốc map); (2) điểm 0,35 m sau S, quay về phía dock. Mỗi chỗ thử khung ±0,6 m / ±30° rồi ±1,6 m / mọi hướng | `pose_search.load_saved`, `dock_guess_from_station` |
| Tìm thô | Lưới x, y (5 cm; khung rộng 10 cm) × hướng (2°; khung rộng 4°). Chi phí = trung bình khoảng cách tia tới tường, chặn ở 0,5 m; cộng phạt nếu tâm robot không nằm trên ô trống | `pose_search.search`, `_costs` |
| Tìm mịn | Lưới 1 cm × 0,5° quanh điểm tốt nhất | `pose_search.search` |
| Tinh chỉnh | Gauss-Newton trên trường khoảng cách nội suy song tuyến (kiểu ICP với tường map); ngưỡng nhận tia siết dần 0,25 → 0,08 m để loại người, ghế, cửa mở | `pose_search.refine` |
| Điều kiện nhận | (0) **≤ 15% tia đi xuyên tường của map** (thêm sau review R22, chặn trường hợp map khác chung tường bao); (a) khớp ≥ 60% (tia cách tường ≤ 0,15 m); (b) **duy nhất**: không có vị trí nào xa > 0,35 m hoặc lệch > 0,2 rad có chi phí kém hơn dưới 0,02 m; (c) tâm robot trên ô trống; (d) từng vòng quét tinh chỉnh riêng phải lệch ≤ 4 cm và ≤ 1,5° so với kết quả chung; (e) robot vẫn trên dock lúc gửi | `dock_localize.run` |
| Gửi | Chờ AMCL nghe rồi gửi `/initialpose` 3 lần, hiệp phương sai 5 cm / 3°. Lưu vị trí để lần sau tìm quanh đó | `dock_localize.run`, `pose_search.save` |
| Lưu tay | Robot trên dock và AMCL đang đúng (ví dụ ngay sau khi tự về sạc): `--save` lưu vị trí AMCL | `dock_localize` (`save_current`) |
| Chạy tay | `bash scripts/dinh_vi_tren_dock.sh [--save] [--stations FILE] [--ns NS] [--scans N] [--discovery IP]` | `scripts/dinh_vi_tren_dock.sh` |

Kết quả trên map giả lập (12 vị trí, nhiễu laser 1%): chỉ tìm lưới cho sai số trung bình
1,33 cm / 0,24°; có tinh chỉnh còn 0,85 cm / 0,12°. Test: `robot_bringup/test/test_pose_search.py`
(11 test). **Chưa chạy trên robot thật.**

### 4. Điểm yếu đã biết

1. **Ngưỡng khớp 60% có thể lọt.** Một map khác có chung tường bao vẫn cho khớp 74% trong
   test. Rủi ro được giảm nhờ khung tìm nhỏ quanh vị trí đã lưu và điều kiện "duy nhất",
   nhưng không hết.
2. **Lần đầu dựa vào S + 0,35 m.** Nếu S được đánh dấu xa dock hơn thì phải nhờ đến khung
   rộng ±1,6 m, chậm hơn và dễ nhầm hơn.
3. **Hành lang trơn** (không có điểm nhận dạng dọc theo hành lang) thì "không duy nhất" là
   đúng, và robot sẽ không tự định vị được: phải đặt tay.
4. **Vị trí đã lưu sai thì lần sau tìm quanh chỗ sai.** Vẫn bị chặn bởi điều kiện khớp ≥ 60% và
   "duy nhất", rồi chuyển sang tìm quanh S.
5. Chạy trên laptop, không phải trên robot. Khung rộng mất vài giây (chưa đo trên laptop thật).

### 5. Phương án khác đã cân nhắc (để review)

| Phương án | Vì sao chưa chọn |
|---|---|
| Lưu cứng vị trí dock trong file trạm (thêm trạm "D") | Đơn giản nhất và rất chính xác nếu dock không dời (Create 3 vào dock lặp lại được trong vài cm). Nhưng dời dock là sai, và không có kiểm tra. Hiện vị trí đã lưu đóng vai trò này, còn laser để kiểm tra |
| AMCL global localization + quay tại chỗ | Không được cho robot chạy khi đang trên dock; Undock xong mới quay thì lại thêm một bước chạy |
| `slam_toolbox` chế độ localization | Thay hẳn AMCL, đổi cả ngăn Nav2 của TB4; nặng hơn |
| Marker trên dock (AprilTag) để OAK-D nhìn thấy | Rất chính xác và không nhầm map, nhưng phải dán marker và đo vị trí marker trên map; camera hiện dùng cho nhận diện người |
| Nhận dạng dock bằng hồng ngoại của Create 3 | Create 3 chỉ cho biết "thấy dock", không cho toạ độ |
| Differential evolution như script cũ (`scipy`) | Kết quả tương đương lưới + tinh chỉnh; lưới cho kết quả lặp lại được, dễ kiểm tra "duy nhất", không cần scipy |

**Câu hỏi cho Antigravity:**
1. Bộ điều kiện nhận (60%, duy nhất 0,02 m, các vòng quét lệch nhau ≤ 4 cm / 1,5°) có hợp lý
   không, hay nên thêm điều kiện khác (ví dụ tỷ lệ tia nằm trong ô trống của map, ray-casting)?
2. Có nên ghi vị trí dock vào file trạm (trạm "D") để cả nhóm dùng chung, thay vì file riêng
   `~/.tb4_mission/dock_pose.json`?
3. Có phương án nào tốt hơn cho trường hợp robot **không** trên dock lúc bật (đặt giữa hành lang)?

## Đặt đơn bằng giọng nói, xác thực người nhận (QR / PIN, vòng 23), nhận diện người trên OAK-D (vòng 21)

| Phần | File | Việc |
|---|---|---|
| Chỉ dùng giọng nói | `mission_manager/core.py` (`voice_policy: voice`, mặc định trong demo), `intent.py` | Đơn chạy luôn; nghe không rõ hoặc thiếu trạm lấy thì robot hỏi lại và chờ "đúng / không" / tên trạm; xác nhận hàng bằng lời ("đã bỏ hàng lên", "đã nhận hàng", "xong rồi") |
| Người nhận | `intent.find_recipient`, `core` | "… cho anh Hùng": tên người nhận trong đơn, hiện trên web |
| Xác thực người nhận (vòng 23, thay nhận diện khuôn mặt) | `core.py` (`verify_recipient`, `on_qr`, `verify_pin`), `qrcode_svg.py` (tự vẽ QR), `qr_node.py` (`cv2.QRCodeDetector`), `intent.find_pin`, web `/api/order/<id>/qr.svg` + `/verify` | Mỗi đơn có PIN 4 số + mã QR. Ở trạm giao, chỉ cho nhận hàng sau khi camera đọc đúng QR, hoặc PIN đúng (nhập web / đọc bằng lời). Quản trị web xác nhận thay được |
| OAK-D NN | `oakd_persons.py`, `oakd_person_node.py`, `robot_bringup/config/oakd_pro_spatial.yaml`, `scripts/oakd_nn_robot.sh` | Nhận diện người chạy trên chip của camera, cùng định dạng `/person_detections`. Mặc định `person_backend:=auto` (xem mục vòng 24) |

Cách dùng: HUONG_DAN_CHAY mục 15 và 16. **Chưa chạy trên robot/laptop có ROS**: mới có test logic
(hỏi lại, trả lời, người nhận, chặn xác nhận khi chưa xác thực, QR tự vẽ được OpenCV đọc lại,
ghép id người từ OAK-D).

Vòng 23 bỏ hẳn nhận diện khuôn mặt của vòng 21 (`face_id`, `face_node`, `face_enroll`). Lý do:
camera OAK-D đặt thấp (~0,24 m) và ảnh xem trước chỉ 250×250, nên người nhận phải cúi sát
mới nhận được mặt, không thực tế khi dùng thật. Hiệp chốt dùng mã QR + PIN thay thế.

## Mô phỏng Gazebo, proxemics và đánh giá (gắn bài báo)

Thêm cho yêu cầu môn học (mô phỏng 3D, gắn với nghiên cứu gần đây, có kết quả đo). Chi tiết ở
[docs/HRI_DANH_GIA.md](docs/HRI_DANH_GIA.md); cách chạy ở HUONG_DAN_CHAY mục 14.

| Phần | File | Việc |
|---|---|---|
| Proxemics | `voice_person_perception/proxemics.py`, `proxemics_node.py` | Vùng riêng quanh người: Gaussian không đối xứng theo hướng đi. Phát lên `/proxemics_grid` cho Nav2 |
| Lớp costmap | `robot_bringup/nav_params.add_proxemics`, `navigation.launch.py proxemics:=true` | Thêm StaticLayer `proxemics_layer` vào global và local costmap |
| Mô phỏng | `robot_bringup/map_to_world.py`, `sim_scenario.py`, `sim_people.py`, `mission_manager/launch/sim.launch.py` | World nhà kho có sẵn của TB4 (`world:=warehouse`, có file trạm sẵn) hoặc biến map thật thành thế giới Gazebo; thêm người ảo, TB4 nằm trên dock, chạy cả hệ thống với `use_sim_time` |
| Đo | `robot_bringup/hri_metrics.py`, `hri_eval.py` | Chỉ số an toàn, thoải mái, hiệu quả; bảng so sánh A/B |
| Khảo sát | `mission_manager/hri_report.py` | Thời gian xác nhận theo kênh (web / nút / 👍 / giọng nói) |

Nguồn:
- Hall 1966;
- Kirby, Simmons, Forlizzi 2009;
- Singamaneni và cs., IJRR 2024;
- Nahum, Edan, Oron-Gilad 2025 (arXiv:2503.14931);
- Chhetri và cs. 2025 (arXiv:2510.22448).

## Kiểm thử

```bash
cd voice_person_perception && python3 -m pytest -p no:anyio test -q   # -p no:anyio: tránh lỗi _pytest.scope với pytest của Ubuntu
```

Test phủ phần logic thuần: hiểu lệnh, tách đoạn nói, hình học góc/khoảng cách, định dạng
message. Các node ROS được kiểm tra bằng bản giả (stub) của `rclpy`/YOLO/micro khi phát triển.

## Chưa kiểm chứng (cần làm trên robot thật)

- **Vòng 28 (web cloud)**: dựng Supabase + Cloudflare, `rls_check.py` mọi dòng ĐẠT; robot giả
  đi hết 3 đơn từ điện thoại dùng 4G; robot thật nhận đơn từ cloud, QR trên điện thoại quét được.
- **Vòng 25 (âm thanh trên robot)**: độ trễ từ lúc nói tới lúc có chữ qua wifi; tỉ lệ mất gói
  BEST_EFFORT có làm sai nhận dạng không; loa và micro gần nhau có vọng không; CPU của
  `arecord` + `mpg123` trên Pi khi Nav2 đang chạy.
- **Vòng 24 (vật cấm)**: YOLOv8n trên ảnh preview 250×250 có bắt được dao / kéo cầm tay ở
  25–40 cm không; số điểm ORB của vật dạy thêm ở độ phân giải này; ngưỡng 15 điểm khớp có báo
  nhầm với hàng thường không. Đo trên 20–30 lần thử bằng nút "Thử nhận diện".
- **Vòng 22**: `dock_localize` trên robot. Cần xem: ngưỡng khớp 60% và khung ±0,6 m có hợp với dock thật không; dò rộng ±1,6 m mất bao lâu trên laptop; S có đúng là 0,35 m trước dock không.
- **Vòng 21**: `oakd_person_node` với NN trên OAK-D (dấu của `bearing_deg`, `distance_m`, driver có phát mảng rỗng khi không có ai), `qr_node` đọc QR trên màn hình điện thoại qua ảnh 250×250 (chói, khoảng cách), hội thoại hỏi lại bằng giọng nói với micro thật.
- **Mô phỏng Gazebo, lớp proxemics trong Nav2, `proxemics_node`, `sim_people`, `hri_metrics`**:
  chưa chạy trên máy có ROS. Mới có test logic thuần: hàm chi phí, lưới, map → SDF, kịch bản
  người, chỉ số, báo cáo. Cần chạy `sim.launch.py` trên laptop có `ros-humble-turtlebot4-simulator`.
- Độ chính xác nhận dạng tiếng Việt của Vosk và Whisper trong môi trường ồn: cần tự đo
  (tỉ lệ nhận đúng điểm đến trên 30-50 câu).
- Tên topic camera (`/oakd/rgb/preview/...`) và đơn vị depth (mặc định mm) theo TB4 của nhóm.
- Tốc độ YOLO trên Raspberry Pi 4: nếu chậm, chạy node nhận diện trên laptop cùng
  `ROS_DOMAIN_ID`, hoặc bật phát hiện trên OAK-D (`yolo_spatial.yaml` của `depthai-ros`).
- `hfov_deg` mặc định 69° là giá trị ước lượng; dùng `camera_info` khi có.
- `waypoint_marker`, `destination_markers` mới chạy với bản giả của ROS/TF; chưa chạy với SLAM,
  AMCL và RViz thật. Các lệnh `turtlebot4_navigation` ở bước 1-3 theo tài liệu TB4 Humble, kiểm
  tra lại tên launch trên máy nhóm.

## Đề xuất review không sửa hoặc để sau (và lý do)

Code được review từng vòng (Antigravity ↔ Claude, chi tiết trong `docs/REVIEW_LOG.md` của repo
cá nhân). Mục nào **không sửa** hoặc **để sau** đều ghi vào bảng này, kèm lý do phản biện, để
người đọc code biết đó là quyết định có chủ ý chứ không phải bị bỏ sót. Mục nào sau này được làm
thì xóa khỏi bảng.

| Mã (vòng) | Đề xuất | Quyết định | Lý do |
|---|---|---|---|
| H3 (vòng 22) | Xác nhận tay (nút 3 / 👍 / web) xong mà người còn sát khay thì chờ người lùi ra mới chạy | Không cần sửa | Đã có sẵn: sau khi xác nhận, robot tiếp tục qua `_continue`. Nếu còn người trong 0,8 m phía trước thì đơn chuyển BLOCKED, đợi hết người 2 s mới đi (test `test_person_close_in_front_blocks_then_robot_continues`). Người đứng bên hông robot thì camera không thấy, nên thêm điều kiện cũng không giúp gì |
| H7 (vòng 22) | Đèn vàng + chữ "Giảm tốc: có người" khi người ở 1–2 m | Để sau | Đèn vàng đang có nghĩa "chờ bỏ / nhận hàng"; dùng thêm nghĩa mới dễ gây nhầm. Việc giảm tốc và đi vòng đã có lớp proxemics (vòng 20) lo. Chờ đo trên robot xem người có thật sự cần tín hiệu này không |
| H8 (vòng 22) | Tiếng "ting" mỗi 15–20 s khi chờ ở trạm, chào khi người bước tới, nhắc khi người đứng lâu mà chưa xác nhận | Để sau | Đang có lời mời lúc robot tới trạm và lời mời xác minh mặt. Thêm âm định kỳ cần thử thật để chọn nhịp không gây phiền. Làm sau buổi chạy thật |
| H9 (vòng 22) | Hết giờ chờ nhận: hỏi "chờ thêm 60 s" hay "mang hàng về trạm gửi" | Để sau | Đáng làm, nhưng phải thêm một chặng trả hàng vào máy trạng thái đơn (đơn mới hay chặng mới, ai nhận hàng trả). Việc lớn, cần nhóm thống nhất cách làm trước |
| H10 (vòng 22) | Robot chủ động nhờ giúp khi kẹt / lạc / không vào được dock; vòng đèn báo hướng rẽ | Để sau | Phần nhờ giúp: mỗi lỗi đã có thông báo trên web và lời nói riêng (không vào được dock, bánh bị khoá, mất TF). Vòng đèn báo rẽ đọc `cmd_vel` 2 Hz dễ nháy lung tung khi Nav2 chỉnh hướng liên tục; cần thử trên robot |
| Vòng 28 | Khách đăng nhập bằng số điện thoại (như đề xuất) | Làm cách khác: email + mật khẩu, đơn mới phải duyệt | Đăng nhập số điện thoại của Supabase cần nhà cung cấp SMS trả tiền. Duyệt đơn (có công tắc tự duyệt) chặn người lạ gọi robot |
| Vòng 28 | Cầu nối gửi thẳng mục tiêu Nav2 (bản nháp PDF) | Không | Hai nơi cùng ra lệnh Nav2 sẽ giành nhau và mất nút bấm, QR/PIN, vật cấm, tự về dock. Cầu nối tạo đơn trong mission_manager |
| Vòng 28 | Vị trí robot qua Supabase Broadcast | Để sau | Thư viện realtime Python cần 3.11 (Humble 3.10). Ghi `robots.x, y` mỗi 2 s đủ mượt, trong hạn mức miễn phí |
| Vòng 28 | Khách chạm bản đồ / quét QR "Tôi ở đây" | Để giai đoạn 2 (kế hoạch mục 10); Hiệp chọn tạm bỏ qua (19/12) | Phải sửa lõi mission_manager (trạm tạm) và kiểm tra an toàn điểm tới trên robot; làm khi bản 1 chạy ổn |
| Vòng 28 | Màn Vận hành trên web khách (kế hoạch bước 8: duyệt, tự duyệt, dừng khẩn) | Bỏ (Hiệp 19/12) | Web cloud chỉ cho khách; chỉ mission nối với robot nên duyệt và dừng khẩn làm trên web laptop / nút robot. Bảng `settings`, cột `robots.lenh` còn trong schema nhưng không dùng |
| Vòng 28 | supabase-js, qrcode từ CDN | Làm cách khác: chép vào `cloud/web/vendor/` (bản cố định, MIT) | Không phụ thuộc jsdelivr (mạng trường có thể chặn), bản không tự đổi |
| Vòng 27 | Mẫu dạy bằng webcam laptop "khớp sát nhất" camera robot | Làm được phần hình học, không làm được quang học | Cắt giữa → 250×250 giống hệt preview OAK-D; nhưng ống kính, màu, độ nét, ánh sáng của webcam khác OAK-D. Nên sau khi kéo gói về vẫn bấm **Thử nhận diện** trên web với camera robot, thiếu thì chụp thêm 1–2 mẫu bằng camera robot (gộp vào gói khi xuất lại) |
| Vòng 27 | Web "Xuất gói" ghi thẳng vào repo | Không: ghi `~/.tb4_mission/banned_items.npz` rồi tải về | Node chạy từ thư mục `install/`, không biết chắc repo nằm đâu; ghi đè file trong repo từ web dễ làm bẩn git. `item_teach --export` (chạy từ cây nguồn) thì ghi thẳng `config/` |
| Vòng 26 | Whisper prompt nạp cả aliases | Không: chỉ tên trạm | Aliases có cả các cách **nghe nhầm** ("trạm bờ", "trạm xi"); đưa vào prompt sẽ kéo Whisper viết ra đúng chữ sai đó. Tên trạm đã đủ gợi ý |
| Vòng 26 | Định vị lại trên dock chạy ngay trong mission_manager | Làm cách khác: gọi `ros2 run robot_bringup dock_localize` (tiến trình riêng) | Dùng lại đúng node đã chốt ở vòng 22 (5 lần quét, kiểm tra độ lệch, tia xuyên tường), không chép lại logic; mission_manager không cần phụ thuộc `robot_bringup`. Đổi lại mất ~1 s khởi động tiến trình |
| Vòng 26 | Tự định vị lại trên dock khi đang có đơn | Không | Đơn đang chạy mà robot bị nhấc rồi đặt vào dock là tình huống bất thường; để người quyết định (bấm nút trên web) thay vì tự đổi vị trí giữa đơn |
| Vòng 26 | Alias "trạm hai" bắt cả "trạm hai mươi" | Để vậy | Không có trạm số lớn; nếu nhóm thêm trạm đánh số ≥ 10 thì đổi sang tên khác ("khu B") |
| Vòng 25B | Tự đổi robot ↔ laptop theo udev (sự kiện cắm USB) | Làm cách khác: dò `arecord -l` / `aplay -l` mỗi 2 s | Không phải cài luật udev bằng root, không thêm thư viện (pyudev) lên Pi. Hai lệnh `-l` mỗi 2 s gần như không tốn CPU; trễ tối đa 2 s là đủ cho việc cắm tay |
| Vòng 25B | Chế độ "Tự động" đổi luôn khi đang giữa câu | Không: câu dở bị bỏ | Đổi micro giữa lúc người đang nói thì nửa câu ở mỗi micro, nhận dạng sai. Khi đổi nguồn, `asr_node` xoá câu dở; người nói lại |
| Vòng 25 | Truyền tiếng nói xuống robot dạng luồng (stream) | Làm cách khác: gửi cả một file câu | Câu robot nói ngắn (gTTS ~10–40 KB), gửi một lần qua RELIABLE thì không bị đứt giữa câu; luồng phải tự xử lý mất gói và đệm. Đổi lại câu bắt đầu chậm hơn vài chục ms |
| Vòng 25 | `tts_node` vẫn gửi `/asr_mute` khi `output:=topic` | Không: để Pi gửi | Chỉ Pi biết lúc nào loa thật sự bắt đầu và hết phát. Laptop gửi mute theo thời gian đoán sẽ tắt micro quá sớm hoặc quá muộn |
| H2 (vòng 22) → vòng 24 | Kiểm tra vật cấm | Đã làm theo yêu cầu Hiệp (nút 3, `inspect:=true`, mặc định tắt) | Giữ các lo ngại cũ làm giới hạn đã ghi: ảnh 250×250 bắt vật nhỏ kém, có thể bỏ sót, nên đây là lớp **hỗ trợ**, không phải kiểm tra an ninh. Vì vậy quản trị vẫn cho đi được |
| Vòng 24 | Lớp 2 "Few-shot / Embedding matching" (mạng nhúng ảnh) | Làm cách khác: ORB + RANSAC | Không cần tải thêm model (máy nhóm và sandbox không chắc có mạng), chạy CPU vài ms, và có hình học kiểm chứng nên ít báo nhầm với vật chỉ "giống giống". Đổi lại không nhận được vật trơn một màu: từ chối ngay lúc dạy để nhóm biết. Nếu thử thật thấy thiếu, thay hàm `Library.match` bằng embedding mà không đổi giao diện |
| Vòng 24 | Bíp cảnh báo khi phát hiện vật cấm | Không làm riêng | Robot đã nói to tên vật cấm và lý do qua loa (TTS), màn hình OLED hiện "KHONG DUOC GIAO!", web đỏ kèm ảnh. Bíp của Create 3 (`/cmd_audio`) dễ lẫn với tiếng bíp lỗi của chính robot |
| Vòng 24 | CLI dạy vật cấm | Để sau | Web đã đủ (ghi chú của Antigravity là "nếu cần"); CLI phải tự lấy ảnh camera nên trùng node. Có thể gửi tay: `ros2 topic pub --once /hri/item_check/request std_msgs/String "data: '{\"action\": \"sample\", \"name\": \"Bật lửa\"}'"` |
| R22 câu 2 (vòng 22) | Lưu `dock_pose` vào file trạm, ưu tiên hơn file trên máy | Đồng ý một phần | Có đọc `dock_pose` trong file trạm, và đọc nó trước. Nhưng chỉ **ghi** vào file trạm khi chạy kèm `--to-stations` (`save_to_stations:=true`). Tự sửa file trạm mỗi lần bật robot thì file đổi liên tục trong git của cả nhóm, và nếu lần dò đó sai thì lan sang mọi máy |
| Vòng 1–4 | Hủy goal Nav2 cũ khi Nav2 nhận trễ | Không sửa | Gửi lệnh hủy lúc goal mới vừa tới có thể làm `bt_navigator` bỏ luôn cả goal mới. Goal mới đã thay goal cũ, nên rủi ro lớn hơn lợi |
| U7 (vòng 1–4, 10) | YOLO chạy luồng riêng, đồng bộ ảnh màu–depth theo timestamp | Để sau | Cần đo độ trễ callback thật trên robot trước. Thêm luồng khi chưa có số liệu là thêm rủi ro tranh chấp mà chưa biết có lợi không |
| L1 (vòng 7) | Kiểm "khớp tường" cả với vị trí đặt tay (I/R) | Đồng ý một phần: chỉ kiểm vị trí chương trình tự đoán (lần trước, S) | Chấm tay thường lệch 0,2–0,3 m, khớp tường thấp dù robot đúng chỗ, nên sẽ báo nhầm liên tục. Người đặt tay vẫn tự nhìn được chip "Khớp tường" |
| L1 (vòng 7) | Ngưỡng khớp tường 55 % | Dùng 50 % | Hành lang có người qua lại và đồ đạc mới so với lúc vẽ map. Ngưỡng là tham số, sẽ chỉnh theo số đo trên robot thật |
| L3 (vòng 7) | Gọi `/request_nomotion_update` 2 Hz suốt lúc xoay | Chỉ 1 Hz, khi đứng yên chờ chốt sau vòng xoay cuối | Lúc xoay AMCL đã tự cập nhật theo chuyển động (~5 lần/s). Cập nhật thêm nhiều lần ở cùng một góc nhìn làm các phỏng đoán co cụm sớm, dễ chốt vào chỗ sai |
| L4 (vòng 7) | So scan với toàn map bằng NumPy để tự tìm vị trí | Để sau | Trùng việc AMCL đang làm. Chờ số liệu "khớp tường" thật từ L1 rồi mới biết có cần không |
| L6 (vòng 7) | Mốc ArUco để định vị | Để sau | Cần dán thẻ thật và đo vị trí thẻ trên map |
| U2 (vòng 9) | Vosk grammar và Whisper prompt đọc lại khi file trạm đổi | Chưa sửa | Hiếm dùng `vosk_grammar:=true` hay `whisper_prompt:=true`. Phần hiểu lệnh vẫn nhận tên trạm mới ngay |
| U4 (vòng 9) | Dùng nút bấm trên robot để xác nhận | Để sau | `turtlebot4_node` đã gán chức năng cho các nút. Chưa xem cấu hình nút trên robot của nhóm thì dễ dùng trùng nút đang có việc khác (vd. dock) |
| U5 (vòng 9) | Xác nhận bằng giọng nói, thêm từ đánh thức | Để sau | Đụng luồng duyệt lệnh thoại (phần an toàn). Cần thử micro thật để biết "đúng rồi" / "không phải" có bị nghe nhầm không |
| U6 (vòng 9) | Giọng đọc Piper offline | Để sau | Thêm model ~60 MB, trong khi gTTS + espeak đang chạy. Chỉ cần nếu demo phải chạy hoàn toàn không mạng |
| U8 (vòng 9) | Tự dừng khi AMCL không chắc vị trí trong lúc giao | Để sau | Ước đoán (chưa đo): ở hành lang dài, độ không chắc của AMCL có thể vượt 0,5 m dù robot vẫn đúng chỗ, nên ngưỡng cố định sẽ dừng nhầm. Cần số liệu thật. Nếu làm thì chỉ cảnh báo, không tự dừng |
| U9 (vòng 9) | Tự chạy tiếp đơn dở sau khi khởi động lại | Không làm: đóng đơn là thất bại, web báo để người kiểm tra khay | Robot tự lăn bánh ngay khi chương trình vừa bật lại nguy hiểm hơn mất một đơn |
| U10 (vòng 9) | Hiện đường đi Nav2 (`/plan`) trên web | Để sau | Tự dò vị trí, tia laser và khớp tường trên web đã làm ở vòng 12. Đường đi chỉ là hiển thị, không ảnh hưởng chạy |
| UI1–UI4 (vòng 9) | Làm mới giao diện web và cửa sổ trạm | Chờ Hiệp quyết | Việc lớn, chủ yếu về hình thức, sửa nhiều file. Ưu tiên chạy robot thật trước |
| H1 (vòng 10) | Vòng đèn xanh lá khi đang sạc | Không làm: lúc sạc và lúc rảnh trả đèn cho Create 3 | Create 3 tự hiện mức sạc và đèn lỗi (pin yếu, kẹt bánh…). Ghi đè lúc đó là che thông tin an toàn của chính robot |
| H1 (vòng 10) | Đèn tím khi bấm L trong cửa sổ trạm | Không làm | Cửa sổ trạm và mission_manager sẽ tranh nhau điều khiển vòng đèn khi cùng chạy |
| Vòng 12 | Cửa sổ trạm dùng chung `LocalizeRunner` với web | Để sau buổi thử thật | Phần tự dò của cửa sổ trạm đã qua review R6–R8. Không đổi phần đã chốt ngay trước buổi thử. Hai bản đang làm cùng các bước |
| Soi giao diện B1 (vòng 14) | Thông báo cửa sổ trạm hiện tối đa 4 dòng | Đồng ý một phần: 3 dòng chữ 14 px, dài hơn thì thêm "…" | Bên dưới chỉ đủ chỗ 3 dòng trước dòng gợi ý phím (đo trên ảnh 700 px). Câu báo Nav2 từ chối được viết ngắn lại để vừa 3 dòng |
| Soi giao diện B7 (vòng 14) | Hàng trạm cố định 46 px | Đồng ý một phần: 46 px, trừ khi có trạm có tên gọi khác (aliases) | Khi có aliases, hàng cao hơn để hiện dòng "gọi là: …", người đánh dấu trạm cần thấy tên gọi cho lệnh thoại |
| Soi giao diện B8 (vòng 14) | Vẽ phím tắt thành ô phím riêng | Đồng ý một phần: vẽ phím tắt chữ nhỏ, màu nhạt hơn | Ô phím riêng chiếm thêm chỗ trên nút vốn hẹp (3 nút một hàng); chữ nhạt đã tách được nhãn và phím |
| Soi giao diện B9 (vòng 14) | Viền đen quanh bản đồ cửa sổ trạm quá dày, giảm còn 1–2 px | Không sửa | Đó không phải viền vẽ thêm mà là chính ô tường của map (dữ liệu `/map`), map mẫu có tường dày 1 ô = 0,1 m. Làm mỏng là sửa sai dữ liệu |
| Soi giao diện A16 (vòng 14) | Dải vàng "Pin yếu, nên cho robot về sạc" trên web | Chờ nhóm quyết | Thêm chức năng, không phải sửa giao diện. Hiện pin dưới ngưỡng `low_battery_pct` thì mission_manager đã tự cho robot về sạc và không nhận đơn mới; chip pin đỏ và câu trong chip đã báo |
| Thiết kế lại mission 1b (vòng 16) | Nhãn trạm đích trên bản đồ: nền xanh `#18a058`, chữ trắng | Đồng ý một phần: giữ nền xanh, chữ đổi sang `#0b1220` | Chữ trắng trên `#18a058` chỉ đạt 3,4:1, dưới mức 4,5:1 mà chính bản đề xuất yêu cầu cho chữ 12 px; chữ đậm tối đạt 5,5:1 ở cả hai chế độ. Không đổi màu nền vì `#18a058` là màu an toàn "đích hiện tại" dùng chung với chú giải và đường đi. |
| F2 ý 3 (vòng 18) | Khi về sạc, cho Nav2 đỗ ở S quay mặt **vào** dock (`yaw_S + π`) | Không sửa | Theo tài liệu Create 3, `/undock` lùi ra rồi tự xoay 180°, và `/dock` **tự tìm dock quanh robot** trước khi vào. Đỗ quay lưng vào dock là đúng cách iRobot thiết kế. Muốn đỗ hướng khác thì phải gửi hướng riêng cho Nav2, tức đổi giao diện `/navigation/command` (chỉ có `station_id`), mà file giao diện của nhóm không được sửa. Nguyên nhân "xoay tại chỗ rồi dừng" đã sửa ở ý 1 (`dock_station` mặc định `auto`) và ý 2 (chưa có S mà không thấy dock thì từ chối; tới S mà không vào được thì báo rõ cần kiểm tra gì) |
| F2 ý 4 (vòng 18) | Tới S mà không thấy dock thì xoay chậm tìm `dock_visible` rồi mới gọi `/dock` | Không sửa | `/dock` của Create 3 đã tự tìm quanh nó. Tự xoay thêm trước đó là lặp việc, lại thêm một lần robot quay không có Nav2 kiểm vật cản |
| F3 (vòng 18) | Tự phát hiện namespace bằng cách dò ROS graph (`/<ns>/scan`) | Làm cách khác: tham số `robot_ns`, trống thì lấy `$ROBOT_NAMESPACE` | Dò graph lúc vừa bật dễ sai qua wifi/Discovery Server (robot chưa hiện kịp thì chọn "không namespace"). `ROBOT_NAMESPACE` do chính setup.bash của TB4 đặt, nên vẫn tự động mà không đoán |
| F3 (vòng 18) | Namespace cho `voice_gui`, `waypoint_marker` | Để sau | Hai công cụ cũ, demo không dùng (đã có web và cửa sổ trạm) |
| F4 ý b (vòng 18) | Chỉ phanh khi khoảng cách đo bằng depth (bỏ ước lượng theo khung người khi thiếu depth) | Không sửa | Robot chở hàng phải dừng khi có người; tắt ước lượng thì mất depth là robot **không dừng vì người**, nguy hiểm hơn dừng nhầm. Nhánh trả 0,3 m chỉ chạy khi mất cả đầu lẫn chân: camera cao 0,24 m, nhìn dọc khoảng ±27°, nên chân còn trong khung tới khi người cách dưới khoảng 0,5 m (người cách 1,5–2,5 m rơi vào nhánh "theo chân", không phải 0,3 m). Lỗi thật là thiếu CameraInfo nên fx đoán theo `hfov_deg` của khung rộng trong khi ảnh preview là khung vuông cắt giữa, làm mọi khoảng cách ngắn đi. Đã sửa: topic camera theo namespace, và log cảnh báo khi phải đoán fx |
| F5 (vòng 18) | `local_costmap` `origin_z: -0.3`, `z_voxels: 22` | Không sửa | Nav2 ghi rõ `z_voxels` tối đa 16 (mỗi cột voxel là một số 32 bit). Điểm thấp hơn `origin_z` thì Nav2 đã tự đặt vào lớp thấp nhất (mã `voxel_layer.cpp`), không bị bỏ |
| F5 (vòng 18) | `bond_timeout: 20.0` cho `lifecycle_manager` trong `nav2_limited.yaml` | Không sửa | `navigation_launch.py` của nav2_bringup (Humble) chỉ truyền `use_sim_time`, `autostart`, `node_names` cho lifecycle manager, không đọc file params, nên sửa yaml không có tác dụng. Chưa có log sự cố #04 để biết có đúng do bond hết hạn không |
| F9 (vòng 18) | `robot_check` kiểm trùng `/tf_static` | Để sau | Cần log thật để biết trùng kiểu nào (hai `robot_state_publisher`?). Bánh khóa (`wheels_enabled`) và có node nghe `cmd_vel` đã thêm |
| F10 (vòng 18) | Ghi chú `power_saver` trên thẻ Camera của web | Chỉ ghi ở `robot_check` và HUONG_DAN | Web không biết robot bật `power_saver` hay không; ghi trên thẻ khi đang ở dock dễ đổ nhầm nguyên nhân mất ảnh |
| R18.4 (vòng 18) | Dải "Bánh xe bị khóa": bỏ gợi ý menu màn hình vì cho rằng nhóm dùng TB4 **Lite** (không có màn hình) | Đồng ý một phần: thêm lệnh service `<ns>/e_stop` và khởi động lại `turtlebot4`, vẫn giữ gợi ý menu | Robot của nhóm là TurtleBot 4 **Standard** (Hiệp xác nhận 11/12): có màn hình OLED với menu Dock/Undock/EStop, nên gợi ý menu là cách nhanh nhất. Lệnh service để dùng khi không đứng cạnh robot |
| S1 (vòng 19) | Màn hình OLED: lúc rảnh ngừng gửi để menu của robot quay lại | Đồng ý một phần: lúc rảnh gửi **một lần** chữ cố định "SAN SANG … Menu robot: nut 2" | Ngừng gửi thì màn hình giữ mãi chữ của đơn vừa xong ("MOI NHAN HANG!"), người đứng cạnh tưởng robot còn chờ. Chữ lúc rảnh không chứa % pin (dòng trên cùng đã có), nên không gửi lại, bấm nút 2 một lần là menu quay lại và giữ nguyên |
| S3 (vòng 19) | Chạm cản trước: phát âm báo | Chỉ ghi sự kiện (tối đa 1 lần / 3 s) | Create 3 tự kêu và tự lùi khi chạm cản; phát thêm tiếng ở laptop thì trùng và không ở cạnh robot |
| S4 ý 2 (vòng 19) | Người bước tới trạm thì robot nhắc lại lời mời | Để sau | Câu mời đã nói khi tới trạm và màn hình hiện liên tục. Nhắc lại theo khoảng cách camera (dao động ±0,3 m) dễ nói lặp, cần thử ở trạm thật |
| S5 (vòng 19) | Vòng đèn Create 3 chạy "đuổi" lúc tự dò | Không làm | Phải gửi `/cmd_lightring` 5–10 lần/giây qua wifi (Discovery Server) chỉ để trang trí; xanh dương nháy hiện có đã báo đang tự dò |
| S6b (vòng 19) | Nút Y/R1 tay cầm Bluetooth lưu trạm trong cửa sổ trạm | Để sau | Nhóm chưa dùng tay cầm khi vẽ map (đang lái bằng bàn phím laptop) |

## Phát triển và cập nhật lên repo nhóm

Code được phát triển ở repo cá nhân `Hiep-h/Tb4_VoiceNav` rồi chép vào repo nhóm, nhánh
`feature/voice-intent` (PR #1, issue `HRI-01`), theo `docs/workflow.md` của nhóm:

```bash
SRC=~/ros2_ws/src/tb4_voicenav                         # repo cá nhân
cd ~/tb4-hri-delivery && git switch feature/voice-intent && git pull
DST=src/voice_interaction/voice_person_perception
rm -rf $DST && cp -r $SRC/voice_person_perception $DST
find $DST -name __pycache__ -prune -exec rm -rf {} +
mkdir -p $DST/docs && cp $SRC/docs/* $DST/docs/
cp $SRC/README.md $SRC/INTERFACE.md $SRC/requirements.txt $DST/ && cp -r $SRC/scripts $DST/
# Navigation Client -> src/navigation_client (nhánh riêng feature/navigation-client, issue NAV-01)
rm -rf src/navigation_client && cp -r $SRC/navigation_client src/navigation_client
find src/navigation_client -name __pycache__ -prune -exec rm -rf {} +
git add src/voice_interaction && git commit -m "feat: ..." && git push
```

Không clone cả hai repo vào cùng `ros2_ws/src`: colcon sẽ thấy hai package trùng tên.

Nguồn ý tưởng và giấy phép: [docs/references.md](docs/references.md).
