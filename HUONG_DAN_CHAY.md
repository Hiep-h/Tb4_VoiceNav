# Hướng dẫn chạy robot giao hàng (phần HRI) cho người mới clone

Tài liệu này dành cho người **chưa từng chạy** phần của Hiệp. Làm lần lượt từ trên xuống. Phần
đầu chỉ làm một lần trên mỗi laptop; phần sau làm mỗi buổi chạy robot.

**Chạy trên robot thật (đủ tham số, bản 23/12/2026):**

```bash
bash scripts/chay_robot.sh update   # có code mới: git pull main + build
bash scripts/chay_robot.sh          # chạy cả hệ thống, robot đang nằm trên dock
bash scripts/chay_robot.sh check    # terminal khác: kiểm tra costmap, mic, cloud
```

Script tự thêm `cloud_env` (web khách), `robot_audio:=robot`, `voice_policy:=voice`, `inspect:=true`. Thiếu
tham số nào thì lỗi gì: xem [AGENTS.md](AGENTS.md) (Codex tự đọc file này).

> Người phụ trách: Hiệp. Robot: TurtleBot 4 **Standard** (Create 3 + RPLIDAR + OAK-D Pro, màn hình
> OLED + 4 nút trên thân), ROS 2
> **Humble**, Ubuntu 22.04. Mọi lệnh chạy trên **laptop**, không cần SSH vào robot.

Mục lục

1. [Cài đặt một lần](#1-cài-đặt-một-lần)
2. [Mỗi terminal mới](#2-mỗi-terminal-mới)
3. [Kiểm tra kết nối robot](#3-kiểm-tra-kết-nối-robot)
4. [Cửa sổ trạm: phím tắt](#4-cửa-sổ-trạm-phím-tắt)
5. [Lần đầu: vẽ map, lưu trạm sạc S và các trạm A–D](#5-lần-đầu-vẽ-map-lưu-trạm-sạc-s-và-các-trạm-ad)
6. [Các lần sau: chạy trên map đã có, robot đang ở dock](#6-các-lần-sau-chạy-trên-map-đã-có-robot-đang-ở-dock)
7. [Map có rồi nhưng chưa có trạm sạc S](#7-map-có-rồi-nhưng-chưa-có-trạm-sạc-s)
8. [Robot không biết mình ở đâu](#8-robot-không-biết-mình-ở-đâu)
9. [Chạy cả hệ thống: giọng nói, camera, web, giao hàng](#9-chạy-cả-hệ-thống-giọng-nói-camera-web-giao-hàng)
10. [Cho robot về sạc](#10-cho-robot-về-sạc)
11. [Đèn và tiếng bíp của robot](#11-đèn-và-tiếng-bíp-của-robot)
12. [File nằm ở đâu, dùng map của người khác](#12-file-nằm-ở-đâu-dùng-map-của-người-khác)
13. [Lỗi hay gặp](#13-lỗi-hay-gặp)

---

## 1. Cài đặt một lần

### 1.1 ROS và gói TurtleBot 4

Laptop cần ROS 2 Humble và các gói TurtleBot 4 (vẽ map, Nav2, message của Create 3):

```bash
sudo apt update
sudo apt install ros-humble-turtlebot4-navigation ros-humble-turtlebot4-msgs \
    ros-humble-irobot-create-msgs ros-humble-teleop-twist-keyboard \
    ros-humble-nav2-map-server ros-humble-rmw-cyclonedds-cpp \
    portaudio19-dev mpg123 espeak-ng
```

### 1.2 Lấy code và build

```bash
mkdir -p ~/ros2_ws/src && cd ~/ros2_ws/src
git clone https://github.com/dhung68/tb4-hri-delivery        # repo nhóm (cần quyền truy cập)
cd ~/ros2_ws
pip install -r src/tb4-hri-delivery/src/voice_interaction/voice_person_perception/requirements.txt
pip install -r src/tb4-hri-delivery/src/mission_manager/requirements.txt
colcon build --symlink-install --packages-up-to \
    voice_person_perception navigation_client mission_manager robot_bringup
```

- `requirements.txt` đã ghim `numpy<2` và `opencv<4.12`. Không tự nâng 2 gói này, vì ROS
  Humble sẽ lỗi.
- `--packages-up-to ...` chỉ build 4 package của phần HRI, không build phần của Đức.
- `--symlink-install`: sửa code Python không cần build lại. Thêm file mới hoặc sửa launch/setup.py
  thì build lại.

### 1.3 Cập nhật code về sau

```bash
cd ~/ros2_ws/src/tb4-hri-delivery && git switch main && git pull
cd ~/ros2_ws && colcon build --symlink-install --packages-up-to \
    voice_person_perception navigation_client mission_manager robot_bringup
```

`git pull` báo xung đột ở `destinations.yaml`: bạn đã lưu trạm vào file trong repo. Đọc mục
[2](#2-mỗi-terminal-mới) để để file trạm ra ngoài repo.

### 1.4 Mạng

Laptop và robot **cùng wifi**, cùng `ROS_DOMAIN_ID` và cùng RMW với robot. Thêm vào cuối
`~/.bashrc`, thay số domain cho đúng robot của nhóm:

```bash
source /opt/ros/humble/setup.bash
source ~/ros2_ws/install/setup.bash
export ROS_DOMAIN_ID=0                         # giống robot
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp   # giống robot
```

`~/.bashrc` còn dòng `source` tới workspace không còn tồn tại thì xóa dòng đó đi. Nếu để lại,
mỗi terminal mới sẽ báo `No such file or directory`.

---

## 2. Mỗi terminal mới

Mọi công cụ đọc và ghi một **file trạm** (`destinations.yaml`: vị trí trạm A–D, trạm sạc S, tên
gọi cho giọng nói). Đặt biến `DEST` trỏ tới file đó trong **mỗi terminal**.

Nên để file trạm **cạnh map, ngoài repo**. Như vậy `git pull` không đè mất trạm, và map với trạm
luôn đi cùng nhau. Làm một lần:

```bash
mkdir -p ~/maps
cp ~/ros2_ws/src/tb4-hri-delivery/src/voice_interaction/voice_person_perception/config/destinations.yaml \
   ~/maps/lab_tram.yaml
```

Sau đó mỗi terminal (hoặc thêm vào `~/.bashrc`):

```bash
export DEST=~/maps/lab_tram.yaml
```

> **Map và file trạm đi theo cặp.** Vẽ map mới thì phải đánh dấu lại trạm. Sửa nhiễu bằng
> `map_clean` thì không phải đánh dấu lại.

---

## 3. Kiểm tra kết nối robot

Bật robot, chờ robot khởi động xong (khoảng 1–2 phút), rồi:

```bash
ros2 run robot_bringup robot_check
```

Phải thấy ✓ ở `/scan`, `/odom`, `/tf`, pin. Nếu ✗:

- Robot đã bật hẳn chưa, laptop có cùng wifi không.
- `echo $ROS_DOMAIN_ID $RMW_IMPLEMENTATION` phải giống robot.
- Thử `ros2 topic list`. Không thấy `/scan` nghĩa là chưa thông mạng với robot.

---

## 4. Cửa sổ trạm: phím tắt

Gần như mọi thao tác map và trạm làm trong **một cửa sổ**:

```bash
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab
```

`map_name:=lab` nghĩa là map lưu và đọc ở `~/maps/lab.yaml`. Dùng map đã làm sạch thì đặt
`map_name:=lab_clean`.

| Phím | Làm gì |
|---|---|
| **1** | Vẽ map: bật SLAM |
| **2** | Chạy Nav2: tự lưu map nếu đang vẽ, tắt SLAM, bật AMCL + Nav2 (chậm 0,15 m/s) |
| **0** | Dừng: tắt SLAM/Nav2 do cửa sổ bật |
| **M** | Lưu map vào `~/maps/<map_name>` (chỉ dùng khi đang vẽ map) |
| **A**…**D**, **S** | Chọn trạm (S là trạm sạc) |
| **Space** | Lưu vị trí + hướng robot hiện tại thành vị trí trạm đang chọn |
| **P** | Chọn trạm bằng chuột: bấm vào map, kéo để chọn hướng |
| **Delete** | Xóa vị trí trạm đang chọn |
| **K** | Lưu vị trí robot hiện tại thành **trạm sạc S** |
| **I** | Báo AMCL "robot đang đứng ở trạm đang chọn" |
| **R** | Báo AMCL vị trí robot bằng chuột: bấm vào chỗ robot, kéo theo hướng mặt robot |
| **L** | Robot không biết mình ở đâu: tự dò, robot xoay chậm tại chỗ |
| **T** | Như L nhưng chỉ dò quanh trạm đang chọn (khoảng 1,6 m, mọi hướng): dùng khi tường nhiều chỗ giống nhau |
| **G** | Đi tới trạm đang chọn (bấm lần nữa để hủy) |

Trên màn hình:

- Góc trên bên trái là **% pin**: xanh ≥ 40 %, cam 20–40 %, đỏ < 20 %, "Sạc" khi đang trên dock.
- Map bên phải có **chấm đỏ** là tia laser.
- Ô **"Khớp tường X%"** ở góc trên phải cho biết vị trí robot trên map có đúng không: xanh ≥ 50 %
  là ổn, cam là có thể sai chỗ.
- Dòng chữ màu ở trên cùng là thông báo. Đỏ là lỗi, cần đọc.

Lái robot bằng bàn phím ở terminal khác:

```bash
ros2 run teleop_twist_keyboard teleop_twist_keyboard     # i: tiến, j/l: xoay, k: dừng; lái chậm
```

---

## 5. Lần đầu: vẽ map, lưu trạm sạc S và các trạm A–D

Bắt đầu với **robot nằm trên dock sạc**. Đây là cách dễ nhất: trạm sạc S được lưu **tự động**.

**Bước 1.** Mở cửa sổ trạm (terminal 1) và bàn phím lái (terminal 2):

```bash
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab   # T1
ros2 run teleop_twist_keyboard teleop_twist_keyboard                                            # T2
```

**Bước 2.** Bấm **1** (Vẽ map). Chờ map bắt đầu hiện bên phải.

**Bước 3.** Cho robot rời dock (terminal 3):

```bash
ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"
```

Robot tự lùi ra khỏi dock rồi dừng. Khoảng 1 giây sau khi robot đứng yên, cửa sổ báo xanh:
**"Đã thêm trạm sạc S tại x=… y=…"**. Trạm S có trong danh sách bên trái.

> **Phải mở cửa sổ trạm và bấm 1 TRƯỚC khi rời dock.** Cửa sổ chỉ lưu S khi nó *thấy* robot
> rời dock. Lỡ rời dock trước thì xem [mục 7](#7-map-có-rồi-nhưng-chưa-có-trạm-sạc-s).
>
> Nếu robot rời dock rồi lái đi luôn, không dừng lại, cửa sổ **không** lưu S. Làm vậy để tránh lưu
> S ra giữa hành lang. Khi đó cho robot về dock rồi làm lại bước 3.

**Bước 4.** Lái robot **chậm**, xoay chậm, đi hết một vòng khu vực rồi quay về gần chỗ xuất phát.
SLAM nắn lại map khi quay về chỗ cũ, nên đi hết vòng **trước** rồi mới đánh dấu trạm.

**Bước 5.** Đánh dấu từng trạm:

- Lái tới chỗ giao/nhận hàng, **dừng hẳn**.
- Quay mặt robot theo hướng muốn đứng khi tới nơi.
- Bấm chữ của trạm (**A**…**D**), rồi bấm **Space**. Dòng trạm có dấu ✓.

Trạm cách tường dưới 0,4 m bị báo đỏ. Khi đó dời trạm ra xa tường một chút, vì Nav2 khó tới chỗ
quá sát tường.

**Bước 6.** Bấm **M** (Lưu map). Map được ghi vào `~/maps/lab.yaml` và `lab.pgm`.

**Bước 7.** Bấm **2** (Chạy Nav2). Cửa sổ tắt SLAM, bật AMCL + Nav2 trên map vừa lưu và tự báo
vị trí robot. Chờ nhãn chuyển **"Nav2 sẵn sàng"**.

**Bước 8.** Thử: chọn một trạm, bấm **G**. Robot tự đi tới. Bấm **G** lần nữa để hủy.

**Bước 9.** Cho robot về dock (xem [mục 10](#10-cho-robot-về-sạc)), rồi bấm **0** hoặc đóng cửa
sổ.

Xong lần đầu: đã có `~/maps/lab.yaml`, `lab.pgm` và file trạm `$DEST` với S, A–D.

**Map nhiều chấm nhiễu** (thường gặp ở chỗ có cửa kính): làm sạch, không cần vẽ lại, không cần
đánh dấu lại trạm.

```bash
ros2 run voice_person_perception map_clean ~/maps/lab.yaml   # → ~/maps/lab_clean.yaml, .pgm
xdg-open ~/maps/lab_clean_compare.png                        # so sánh trước | sau
```

Từ đó dùng `map_name:=lab_clean` và `map:=$HOME/maps/lab_clean.yaml`.

---

## 6. Các lần sau: chạy trên map đã có, robot đang ở dock

Đây là cách chạy hằng ngày. Robot **nằm trên dock**, map và trạm S đã có từ lần đầu.

```bash
ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST -p map_name:=lab
```

1. Bấm **2** (Chạy Nav2).
2. Rời dock: `ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"`
3. Robot lùi ra rồi dừng. Cửa sổ báo xanh, một trong hai câu sau:
   - **"Robot đã rời dock: đặt vị trí robot ở trạm sạc S"**: khi Nav2 sẵn sàng, AMCL được báo
     robot đang ở S.
   - **"Robot đã rời dock, đang ở trạm sạc S"**: AMCL đã có vị trí (từ lần trước).

   Không cần bấm I/R, không cần RViz.
4. Nhìn ô **"Khớp tường"**:
   - Xanh, và chấm đỏ nằm trùng tường trên map: vị trí đúng, robot đi được.
   - Cam, hoặc cửa sổ báo "Vị trí robot có vẻ sai": dock đã bị dời chỗ so với lúc lưu S. Bấm
     **L** để tự dò, hoặc **R** để chỉ trên map. Sau đó lưu lại S: cho robot về dock, rời dock lại
     khi đang ở chế độ Vẽ map, hoặc đứng trước dock rồi bấm **K**.

> Vẫn phải **mở cửa sổ trước rồi mới rời dock**. Rời dock trước thì cửa sổ không biết robot vừa
> ở S. Khi đó cửa sổ gửi vị trí lần trước đã lưu (`~/.ros/robot_bringup/last_pose.json`). Nếu sai,
> dùng I / R / L.

Robot **không** nằm trên dock mà đứng ở một trạm: bấm **2**, chọn trạm đó, bấm **I**.

---

## 7. Map có rồi nhưng chưa có trạm sạc S

Gặp khi map được vẽ mà không xuất phát từ dock, hoặc lúc vẽ quên mở cửa sổ trước khi rời dock.
Chọn một trong hai cách.

**Cách 1: bấm K (nhanh).**

1. Mở cửa sổ trạm, bấm **2** (Chạy Nav2), báo vị trí robot bằng **I**, **R** hoặc **L**. Chờ ô
   "Khớp tường" xanh.
2. Lái robot tới **ngay trước dock, quay lưng về dock**, như chỗ robot dừng sau khi rời dock.
3. Bấm **K**. Cửa sổ báo "Đã thêm trạm sạc S".

**Cách 2: để robot tự lưu.**

1. Mở cửa sổ trạm, bấm **2**, báo vị trí robot (I / R / L) cho tới khi "Khớp tường" xanh.
2. Lái robot lại gần dock rồi cho nó tự vào:
   `ros2 action send_goal /dock irobot_create_msgs/action/Dock "{}"`
3. Rời dock: `ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"`
4. Robot dừng trước dock thì cửa sổ tự lưu S.

Cách 2 cho S đúng chỗ Create 3 tự lùi ra. Đây cũng là chỗ dễ vào lại dock nhất.

---

## 8. Robot không biết mình ở đâu

**Robot nằm trên dock lúc bật: tự định vị, không cần chạy `dinh_vi_tren_dock.sh` nữa.**
`demo.launch.py` chạy sẵn `dock_localize` (tắt bằng `localize_on_dock:=false`):

1. Chờ AMCL có map. Nếu Create 3 báo **không** nằm trên dock thì bỏ qua.
2. Lấy một vòng quét laser, tìm vị trí khớp tường nhất trong khung ±0,6 m / ±30°, quanh
   vị trí trên dock đã lưu lần trước. Lần đầu chưa có vị trí đã lưu thì tìm quanh điểm
   0,35 m sau trạm S. Không ra thì mở rộng ±1,6 m, mọi hướng.
3. Chỉ gửi `/initialpose` khi đủ hai điều kiện: tia laser khớp tường từ 60% trở lên, và
   không có chỗ nào khác khớp gần bằng. Gửi xong thì lưu lại vị trí để lần sau dò nhanh
   hơn. Không chắc thì không gửi, log báo lý do; khi đó đặt vị trí trên web hoặc RViz.
4. Không bao giờ cho robot chạy.

Robot nằm trên dock thì đừng cho `initial_station:=S`: S cách dock 0,35 m và quay ngược
hướng (Mission Manager giờ tự bỏ qua `initial_station` khi thấy robot trên dock).

Cách dò (chính xác hơn bản cũ):
1. Lấy 5 vòng quét liền nhau trong lúc robot đứng yên.
2. Tìm thô trên lưới rồi tìm mịn.
3. Tinh chỉnh từng milimét cho tia laser nằm sát tường map, giống ICP. Tia ở xa tường (người,
   ghế, cửa mở) bị loại dần.
4. Kiểm tra thêm: từng vòng quét riêng lẻ phải ra cùng vị trí, lệch nhau ≤ 4 cm và ≤ 1,5°.
   Không thì có người đi qua hoặc robot đang bị đẩy, và không gửi gì.

Trên map giả lập có nhiễu laser 1%, sai số trung bình khoảng 0,9 cm và 0,1°. Bước tìm lưới
không tinh chỉnh cho khoảng 1,3 cm và 0,24°. Ngoài đời, sai số còn phụ thuộc map vẽ có chuẩn
không (ô map 5 cm).

| Chạy riêng (như script cũ) | Lệnh |
|---|---|
| Dò lại vị trí | `bash scripts/dinh_vi_tren_dock.sh` (hoặc `ros2 run robot_bringup dock_localize --ros-args -p stations_file:=$DEST`) |
| Mạng của máy nhóm (FastDDS discovery server) | `bash scripts/dinh_vi_tren_dock.sh --discovery 10.11.99.238` |
| Lưu vị trí trên dock theo AMCL lúc đang đúng (ví dụ ngay sau khi robot tự về sạc) | `bash scripts/dinh_vi_tren_dock.sh --save` |

Vị trí đã lưu nằm ở `~/.tb4_mission/dock_pose.json`, mỗi map một dòng. Dời dock sang chỗ
khác thì xoá dòng của map đó trong file, để robot dò lại từ trạm S.

Dấu hiệu:

- Robot trên map nằm sai chỗ.
- Chấm đỏ lệch hẳn khỏi tường.
- "Khớp tường" cam.
- Nav2 đi lung tung.

Cách sửa, từ nhanh tới chậm (trong cửa sổ trạm; khi chạy cả hệ thống thì dùng web, xem cuối
mục):

| Cách | Khi nào |
|---|---|
| **I** | Robot đang đứng đúng ở một trạm: chọn trạm đó rồi bấm I |
| **R** | Biết robot đứng đâu: bấm R, bấm vào chỗ robot trên map, kéo theo hướng mặt robot |
| **L** | Không biết: robot xoay chậm tại chỗ (tối đa 2 vòng, có tránh vật cản) tới khi chắc chắn |
| **T** | Robot ở **gần** một trạm nhưng không nhớ đúng chỗ, đúng hướng: chọn trạm đó rồi bấm T. Như L nhưng chỉ dò trong khoảng 1,6 m quanh trạm, mọi hướng, nên không nhầm sang chỗ tường giống nhau ở xa |

Khi dùng **L**:

- Báo "**Đã tự định vị**" là xong.
- Báo "**Chưa chắc vị trí**" hoặc "**có thể nhầm sang chỗ giống nhau**": robot đang ở đoạn hành
  lang giống nhiều chỗ khác. Lái tới gần góc rẽ hoặc cửa rồi bấm L lại, hoặc dùng R.
- Báo không xoay được: vật cản quá gần. Lái robot ra chỗ trống.
- Bấm **L** (hoặc **T**) lần nữa để dừng.
- Dò cả map hay báo "Chưa chắc" vì tường nhiều chỗ giống nhau: đặt robot gần một trạm, chọn trạm
  đó, bấm **T**. Dùng T mà vẫn báo "Chưa chắc": kiểm tra robot có thật ở gần trạm đã chọn không.

**L** và **T** không chạy khi robot còn trên dock. Rời dock trước.

**Khi chạy cả hệ thống (không có cửa sổ trạm), dùng web:**

- Bản đồ web vẽ **chấm đỏ** là tia laser. Chip **"Khớp tường X%"** cam là robot đang sai chỗ.
- Biết robot đứng ở trạm nào: chọn trạm ở **"Robot đang đứng ở"**, bấm **Đặt vị trí robot**.
- Không biết: bấm **Tự dò vị trí**, xác nhận. Robot xoay chậm tại chỗ giống phím L, kết quả hiện
  ngay cạnh nút. Bấm **Dừng dò** để dừng.
- **Tường nhiều chỗ giống nhau** (dò cả map hay báo "Chưa chắc" hoặc nhầm chỗ): đặt robot ở gần một
  trạm, không cần đúng chỗ, không cần đúng hướng. Chọn **"quanh trạm X"** ở ô cạnh nút (mặc định là
  **cả map**) rồi bấm **Tự dò vị trí**. Robot chỉ tìm trong khoảng 1,6 m quanh trạm X, mọi hướng,
  nên các chỗ giống nhau ở xa không bị xét tới. Robot phải thật sự ở gần trạm đã chọn: chọn sai trạm
  thì sẽ báo "Chưa chắc" hoặc "có thể nhầm".
- Nút chỉ dành cho nhân viên/quản trị. Nút bị khóa khi robot trên dock, đang giao đơn, đang dừng
  khẩn, hoặc Nav2 không hoạt động. Đang dò mà có người lại gần phía trước, hoặc bấm DỪNG KHẨN,
  thì robot dừng dò ngay. Đơn mới tạo trong lúc dò thì chờ dò xong rồi mới chạy.

Sau mỗi lần báo lại vị trí (I, R, L, nút web), bản đồ vật cản của Nav2 được tự xóa sau 1 giây.
Vì vậy nhấc robot sang chỗ khác rồi báo lại vị trí thì không còn bị kẹt vì "vật cản ma" vẽ theo
vị trí sai trước đó.

---

## 9. Chạy cả hệ thống: giọng nói, camera, web, giao hàng

Đóng cửa sổ trạm trước, vì lệnh dưới đây tự bật Nav2.

**Bước 1. Lấy tên topic camera** (một lần cho mỗi robot):

```bash
ros2 run voice_person_perception camera_check
```

**Bước 2. Chạy**, robot đang nằm trên dock. Cách nên dùng: `bash scripts/chay_robot.sh` (đủ tham số). Hoặc gõ tay:

```bash
ros2 launch mission_manager demo.launch.py map:=$HOME/maps/lab.yaml stations_file:=$DEST \
    dock_station:=S initial_station:=S robot_audio:=robot inspect:=true \
    cloud_env:=$HOME/.tb4_mission/cloud.env \
    image_topic:=<topic màu> depth_topic:=<topic depth> camera_info_topic:=<topic info>
```

Rồi rời dock: `ros2 action send_goal /undock irobot_create_msgs/action/Undock "{}"`

- `dock_station:=S`: nút "Về sạc", lệnh "về sạc" và pin yếu đều dùng trạm S. Từ vòng 18 mặc định
  là `auto`: file trạm có S đã có vị trí thì tự dùng S, nên quên tham số này cũng không sao.
  `dock_station:=none` mới là gọi Dock tại chỗ (chỉ khi robot đã ở ngay trước dock). Chưa có S mà
  robot không thấy tia hồng ngoại của dock thì web từ chối, không cho robot xoay mò giữa phòng.
- **Robot chạy có namespace** (TurtleBot 4 bật với `namespace:=/robot2`, `ros2 topic list` ra
  `/robot2/scan`...): thêm `robot_ns:=robot2` vào lệnh demo, cửa sổ trạm (`-p robot_ns:=robot2`)
  và `robot_check --ns robot2`. Đã `export ROBOT_NAMESPACE=/robot2` (setup.bash của TB4) thì
  không cần, mọi node tự lấy biến đó.
- `initial_station:=S`: báo AMCL robot bắt đầu ở S. Robot đứng ở trạm A thì đặt
  `initial_station:=A`.
- Phòng ồn: thêm `vad:=silero denoise:=true`.
- Nav2 đang chạy bằng script của Đức: thêm `nav:=false`.

**Bước 3. Kiểm một lượt** trước khi mời người thử (terminal khác):

```bash
ros2 run robot_bringup robot_check --stage demo --stations $DEST --camera <topic màu>
```

**Bước 4. Mở web.** Trang web tự mở trên laptop. Điện thoại cùng wifi gõ địa chỉ in trong log
(dạng `http://192.168.x.x:8080`). Không vào được thì mở cổng: `sudo ufw allow 8080`.

**Bước 5. Ra lệnh**: nói "mang từ trạm A đến trạm B", hoặc tạo đơn trên web.

Nút **DỪNG KHẨN** trên web ai cũng bấm được. Robot dừng và khóa tới khi bấm "Bỏ dừng khẩn" rồi
"Tiếp tục".

Web hiện dải **"NAV2 KHÔNG HOẠT ĐỘNG"**: phần nhận lệnh đi của Nav2 (`bt_navigator`) đã tắt,
mọi đơn sẽ thất bại. Tắt lệnh demo rồi chạy lại. Xem dòng Nav2 trong [mục 13](#13-lỗi-hay-gặp).

Robot lạc vị trí giữa buổi: xem cuối [mục 8](#8-robot-không-biết-mình-ở-đâu) (nút **Tự dò vị
trí** trên web).

Lần mở lại mà web hiện dải đỏ **"ĐƠN BỊ GIÁN ĐOẠN"**: lần trước chương trình tắt giữa lúc đang
giao. Kiểm tra khay xem còn hàng không rồi bấm **"Đã kiểm tra khay"**.

---

## 10. Cho robot về sạc

| Đang chạy gì | Cách |
|---|---|
| Hệ thống (`demo.launch.py`, `dock_station` mặc định `auto` = trạm S) | Bấm **Về sạc** trên web, hoặc nói "**về sạc**" / "về trạm sạc". Robot đi tới S rồi Create 3 tự vào dock. Pin dưới ngưỡng thì robot tự về |
| Chỉ cửa sổ trạm | Chọn **S**, bấm **G**. Tới nơi thì chạy `ros2 action send_goal /dock irobot_create_msgs/action/Dock "{}"` |
| Không chạy gì, robot ở gần dock | `ros2 action send_goal /dock irobot_create_msgs/action/Dock "{}"` |

Hỏi pin: nói "**pin còn bao nhiêu**". Loa laptop đọc số %, robot bíp 1–4 tiếng.

Kiểm tra robot có đang sạc không:

- Cửa sổ trạm ghi "Sạc X%".
- Web có chip pin.
- Thanh trên cùng của web hiện **IP của robot** ("Robot: 10.11.62.202", giống số trên màn hình robot, lấy từ topic `<ns>/ip` của TurtleBot 4): dùng để `ssh ubuntu@<IP>` mà không phải cúi xem màn hình. Không thấy dòng này là laptop chưa nhận được topic `ip` (kiểm tra `ros2 topic echo /ip` hoặc `/<ns>/ip`).
- Thẻ **Sạc pin** trong tab Thống kê, có nút **Tải CSV**.

Robot nằm trên dock **1 phút** mà không sạc (dock chưa cắm điện, robot nằm lệch): cửa sổ và web
báo đỏ.

---

## 11. Đèn và tiếng bíp của robot

TurtleBot 4 (kể cả bản Standard) không có loa đọc chữ. Câu nói phát ra **loa laptop**. Robot chỉ có tiếng bíp và
vòng đèn 6 bóng.

| Đèn | Nghĩa |
|---|---|
| Đỏ nhấp nháy | Dừng khẩn |
| Đỏ | Dừng vì có người phía trước, bị chặn, hoặc nằm trên dock mà không sạc |
| Vàng nhấp nháy | Đang chờ bỏ hàng hoặc nhận hàng: **lại gần robot** |
| Vàng | Tạm dừng |
| Xanh dương | Đang đi (cả lúc về dock) |
| Xanh dương nhấp nháy | Đang tự dò vị trí (xoay tại chỗ, nút trên web) |
| Xanh lá (5 s) | Vừa giao xong |
| Đèn mặc định của Create 3 | Rảnh hoặc đang sạc (Create 3 tự hiện mức sạc và lỗi) |

Robot dừng khi có người phía trước gần hơn **0,5 m**, hoặc **1,2 m** nếu người đó đang đi về phía
robot. Người tránh ra khoảng 2 giây thì robot đi tiếp. Người đứng chắn quá 10 giây thì robot tự
đi vòng, cả lúc giao đơn lẫn lúc về dock (còn dưới 1,5 m tới dock thì chỉ đứng chờ).

### Màn hình, nút và đèn trên thân robot (TurtleBot 4 Standard)

Người đứng ở trạm không cần mở web:

- **Màn hình** (dưới dòng IP + pin) hiện đơn đang chạy và việc cần làm, chữ không dấu:
  `A -> C` / `MOI NHAN HANG!` / `Xong: bam nut 3` / `Tam dung: nut 4` / `Tu di sau 20s`. Lúc
  dừng khẩn, bánh bị khóa, robot bị nhấc lên thì hiện lý do. Lúc rảnh hiện `SAN SANG`; muốn
  dùng menu của robot (Dock / Undock / EStop) thì bấm **nút 2** (Back) một lần.
- **Nút 3**: bỏ hàng lên xong / đã nhận hàng (chỉ có tác dụng khi robot đang chờ ở trạm). Nhật
  ký ghi kênh "Nút trên robot".
- **Nút 4**: tạm dừng robot. Bấm lại nút 4 thì đi tiếp, **chỉ** khi lần dừng đó cũng do nút 4;
  dừng từ web thì phải cho đi tiếp trên web.
- Nút 1 (Select) và nút 2 (Back) vẫn là của menu robot. Nút 3, 4 trong menu chỉ dời con trỏ,
  không bao giờ chạy Dock/Undock/EStop.
- **Đèn USER 1** (xanh): sáng = hệ thống chạy, nháy = đang đi giao. **Đèn USER 2**: vàng nháy =
  đang chờ người ở trạm hoặc tạm dừng; đỏ nháy = dừng khẩn / bị chặn / bánh khóa / bị nhấc.
- **Robot bị nhấc lên** (Create 3 tự biết): đơn đang đi thì tạm dừng, web hiện dải "Robot vừa bị
  nhấc lên". Đặt robot xuống rồi đặt lại vị trí (I/R/L hoặc nút trên web); bất kỳ lệnh đặt vị
  trí nào cũng xóa dải này. Chắc vị trí vẫn đúng thì bấm "Vị trí vẫn đúng".
- **Đang tự đi tiếp (`auto_confirm_s`) mà có người đứng sát robot** (dưới 0,5 m phía trước): robot
  không tự chạy, chờ người lùi ra rồi thêm khoảng 3 giây mới đi. Màn hình hiện `Cho nguoi lui ra`.
- **Cử chỉ tay** (tùy chọn, xem dưới): 👍 = như nút 3, ✋ = tạm dừng.
- Không muốn dùng màn hình và nút: `robot_hmi:=false`. Laptop không có gói `turtlebot4_msgs` thì
  chỉ có màn hình, không có nút và đèn.

### Cử chỉ tay trước camera (tùy chọn)

Dùng khi tay bận hoặc đeo găng, không tiện bấm nút. **Cúi xuống**, đưa bàn tay ra trước camera
OAK-D (ở mũi robot, thấp khoảng 24 cm), cách khoảng **0,3–0,5 m**, giữ yên **1 giây**:

| Cử chỉ | Khi nào | Robot làm gì |
|---|---|---|
| 👍 ngón cái | Robot đang chờ ở trạm | Bỏ hàng lên xong / đã nhận hàng (như nút 3) |
| 👍 ngón cái | Robot đang dừng **do ✋ hoặc nút 4** | Đi tiếp |
| ✋ xòe bàn tay | Có đơn đang chạy | Tạm dừng (như nút 4) |

Nhận được thì:
- màn hình robot hiện `DA NHAN: OK` (hoặc `DA NHAN: CHO`) khoảng 2 giây;
- web hiện thông báo xanh "Robot đã nhận: 👍 Cử chỉ tay: đồng ý" (nút 3/4 cũng vậy);
- thẻ đơn và mục Hoạt động ghi "Đã xác nhận nạp hàng (cử chỉ tay)" / "Tạm dừng (cử chỉ tay)";
- tab Nhật ký (quản trị) ghi kênh "Cử chỉ tay". Tay ở xa (nhỏ trong ảnh), giơ chưa đủ 1 giây, hay cử chỉ khác (✌️, ✊) thì bỏ qua.
Một lần giữ 👍 chỉ tính một lần (sau đó nghỉ 3 giây). Dừng từ web, dừng khẩn hay robot bị nhấc
thì 👍 **không** cho đi tiếp được.

**Cài một lần trên laptop** (MediaPipe đòi `opencv-contrib-python` bản mới, cần numpy 2, sẽ làm
hỏng ROS Humble; nên cài không kèm phụ thuộc rồi thêm từng gói):

```bash
pip install --no-deps "mediapipe==0.10.21"
pip install absl-py attrs "flatbuffers>=2.0" matplotlib "protobuf>=4.25.3,<5" sentencepiece
python3 -c "from mediapipe.tasks.python import vision; print('ok')"
# báo thiếu jax: pip install "jax<0.5" "jaxlib<0.5"
```

Lần chạy đầu tự tải mô hình (~8 MB) về `~/.cache/tb4_gesture/` (cần mạng).

**Thử trước bằng webcam laptop**, nhất là với đúng loại găng của lab:

```bash
ros2 run voice_person_perception gesture_check      # q để thoát
```

Cửa sổ ghi cử chỉ, độ tin cậy và cỡ tay (`tay=0.30`); giữ đủ lâu thì in `==> THUMB_UP`. Găng
trắng / trong suốt có thể nhận kém (mô hình học trên tay trần). Webcam ở gần hơn camera robot
nên có thể cần `--min-size 0.15`.

**Thử với camera của robot** (sau khi webcam đã nhận được; Hiệp đã thử 11/12: webcam nhận đúng
👍 và ✋):

```bash
ros2 run voice_person_perception gesture_node --ros-args \
    -p image_topic:=/oakd/rgb/preview/image_raw -p verbose:=true
```

Mỗi giây in `Thấy: THUMB_UP 0.85 tay=0.31 ảnh 250x250`; giữ đủ lâu thì in `Cử chỉ: THUMB_UP`. Luôn
`Thấy: -` khi giơ tay: tay chưa vào khung (cúi thấp hơn, ngang mũi robot) hoặc ảnh tối. Hay ghi
`xa quá`: đưa tay gần hơn hoặc thêm `-p min_size:=0.18`.

**Chạy cùng hệ thống**: thêm `gesture:=true` vào lệnh `demo.launch.py`. `gesture_node` đọc cùng
ảnh với bộ nhận diện người (`image_topic`), chạy trên laptop. Ảnh preview của OAK-D chỉ
250×250: nếu tay ở 0,5 m vẫn báo "xa quá" thì đưa tay gần hơn, hoặc chạy riêng
`ros2 run voice_person_perception gesture_node --ros-args -p min_size:=0.18`.

**Một camera robot, hai việc theo lúc** (tự động, không cần chỉnh). `mission_manager` báo trên
`/hri/camera_mode` camera robot đang dùng vào việc gì:

| Lúc | `camera_mode` | Nhận diện người (YOLO) | Cử chỉ 👍/✋ (MediaPipe) |
|---|---|---|---|
| Đang đi, rảnh, về sạc, dừng vì có người | `person` | 5 lần/s | tắt |
| Chờ bỏ hàng / chờ nhận hàng ở trạm; tạm dừng bằng nút 4 hoặc ✋ | `gesture` | chậm lại, 2 lần/s | bật |

Ở trạm, YOLO vẫn chạy (chậm lại) chứ không tắt hẳn, vì hai việc vẫn cần nó: robot phải biết
còn người đứng trước mặt lúc rời trạm, và chế độ tự xác nhận phải chờ người lùi ra.

Cách chỉnh:
- Muốn ở trạm tắt hẳn YOLO: chưa hỗ trợ, vì lý do an toàn ở trên.
- Muốn YOLO ở trạm chạy nhanh như lúc đi: thêm `-p station_infer_rate_hz:=0` cho `person_detector_node`.
- Muốn đọc cử chỉ cả lúc đi như trước: thêm `-p follow_mode:=false` cho `gesture_node`.

Log in ra "Camera robot: cử chỉ tay (đang chờ ở trạm)" hoặc "Camera robot: nhận diện người"
mỗi khi đổi việc.

(Tuỳ chọn, ít dùng) `gesture_camera:=webcam` cho cử chỉ đọc từ webcam cắm laptop thay vì camera
robot. Mặc định là `robot`.

---

## 12. File nằm ở đâu, dùng map của người khác

| File | Chỗ |
|---|---|
| Map | `~/maps/<tên>.yaml` + `.pgm` |
| File trạm (S, A–D) | `$DEST` (khuyên `~/maps/<tên>_tram.yaml`) |
| Vị trí robot lần trước | `~/.ros/robot_bringup/last_pose.json` |
| Log SLAM/Nav2 bật từ cửa sổ trạm | `~/.ros/robot_bringup/` |
| Cấu hình Nav2/AMCL đã chỉnh | `~/.ros/robot_bringup/nav2_limited.yaml`, `localization_tuned.yaml` |
| Đơn hàng, tài khoản, lịch sử sạc | `~/.tb4_mission/mission.db` |

**Dùng map người khác đã vẽ** (vd. của Hiệp), không vẽ lại:

1. Xin **3 file**: `lab.yaml`, `lab.pgm` (hoặc bản `lab_clean`) và file trạm đi cùng map đó.
2. Chép vào `~/maps/` của mình, đặt `DEST` trỏ tới file trạm.
3. Kiểm tra dòng `image:` trong `lab.yaml` trỏ đúng tên file `.pgm`.
4. Chạy như [mục 6](#6-các-lần-sau-chạy-trên-map-đã-có-robot-đang-ở-dock). Dock phải đặt **đúng
   chỗ cũ**, vì S được lưu theo vị trí dock lúc vẽ map. Dời dock thì lưu lại S ([mục 7](#7-map-có-rồi-nhưng-chưa-có-trạm-sạc-s)).

---

## 13. Lỗi hay gặp

| Hiện tượng | Nguyên nhân / cách sửa |
|---|---|
| `robot_check` ✗ ở `/scan`, `/odom` | Khác wifi, `ROS_DOMAIN_ID` hoặc RMW. Robot chưa bật xong |
| Bấm **2** báo không có map | Sai `map_name`. Phải có `~/maps/<map_name>.yaml` |
| Rời dock mà không lưu S | Mở cửa sổ **sau** khi rời dock, hoặc robot không dừng lại. Xem [mục 7](#7-map-có-rồi-nhưng-chưa-có-trạm-sạc-s) |
| "Robot đã rời dock nhưng chưa có vị trí trên map" | Đang ở chế độ Dừng [0], hoặc chưa có S. Bấm **1** (vẽ map) hoặc **2** rồi I/R/L, sau đó **K** |
| **K** báo đỏ không lưu | Cửa sổ chưa biết vị trí robot. Bấm 1 hoặc 2 trước, báo vị trí bằng I/R/L |
| "Khớp tường" cam, chấm đỏ lệch tường | Robot sai chỗ trên map. Dùng I / R / L ([mục 8](#8-robot-không-biết-mình-ở-đâu)) |
| Lệnh "về sạc" bị từ chối | File trạm chưa có S (đánh dấu bằng **K** khi robot ở trước dock), hoặc đặt `dock_station:=` trạm chưa có vị trí |
| Bấm "Về sạc", web báo "File trạm web đang dùng (...) không có trạm sạc S" dù đã lưu S | Demo đang đọc **file khác** với file đã lưu S: thường do chạy thiếu `stations_file:=$DEST`, hoặc `$DEST` trống trong terminal đó (`echo $DEST`), nên web lấy file mẫu chỉ có A–D. Đường dẫn trong thông báo là file đang dùng; dấu hiệu nữa: bản đồ web không có nhãn S. Tắt demo, `export DEST=~/maps/lab_tram.yaml`, chạy lại có `stations_file:=$DEST` |
| Ô camera trên web không còn khung người / chữ "N person(s)", hoặc hình đứng yên khi có người vào; thanh trạng thái báo "Mất: Camera" | `person_detector_node` lỗi khi gặp người. Xem log của nó; nếu có "Numpy is not available" / "_ARRAY_API not found" là numpy bị nâng lên 2.x (hay xảy ra sau khi cài gói cho cử chỉ tay): `pip install "numpy<2" "opencv-python<4.12"`, kiểm tra `python3 -c "import numpy,torch;print(numpy.__version__);torch.zeros(1).numpy()"`. Từ bản này node không tắt nữa mà ghi "DETECTOR ERROR" lên hình |
| Bấm "Về sạc", robot **xoay tại chỗ rồi dừng** | Create 3 không tìm thấy dock quanh nó. Trước vòng 18: chạy thiếu `dock_station:=S` nên gọi Dock ngay tại trạm giao. Nay web báo rõ: "Đã tới trạm S nhưng không vào được dock (robot không thấy tia hồng ngoại...)". Kiểm tra dock có điện, và S còn ngay trước dock khoảng 0,5 m (dời dock thì đánh dấu lại S) |
| Dải "Bánh xe bị khóa" trên web / đèn **MTR** tắt | Create 3 khóa bánh (EStop trên menu, robot bị nhấc, lỗi). Tắt EStop trên menu màn hình robot, đặt robot chạm sàn; vẫn khóa thì khởi động lại Create 3. `robot_check` cũng báo dòng "Bánh xe (MTR)" |
| Mọi thứ "không thấy" (scan, Nav2, camera, dock) dù robot chạy | Robot có namespace (`ros2 topic list \| grep scan` ra `/robot2/scan`): thêm `robot_ns:=robot2` |
| Trên dock mà báo **không sạc** | Dock chưa cắm điện, robot nằm lệch. Đẩy robot vào lại |
| "Nav2 KHÔNG NHẬN lệnh đi" (cửa sổ trạm) / dải "NAV2 KHÔNG HOẠT ĐỘNG" (web) | `bt_navigator` đã tắt, **không phải trạm có vật cản**. Tắt hết Nav2 (cửa sổ: **0**; demo: Ctrl+C), kiểm tra `ros2 node list \| grep bt_navigator` không còn gì, rồi bật lại **một** Nav2. Hay gặp nhất: 2 Nav2 cùng chạy (cửa sổ trạm + script của Đức, hoặc 2 laptop). Không kích hoạt riêng `bt_navigator` bằng tay |
| "Không tới được trạm (Nav2 báo lỗi 6)" | Đường bị chặn thật, hoặc trạm quá sát tường (cửa sổ báo đỏ): dời trạm ra ≥ 0,4 m. Robot vừa bị nhấc đi chỗ khác thì báo lại vị trí (I / R / L hoặc nút web) |
| Map nhiều chấm nhiễu | `map_clean` (cuối [mục 5](#5-lần-đầu-vẽ-map-lưu-trạm-sạc-s-và-các-trạm-ad)) |
| `git pull` xung đột `destinations.yaml` | Để file trạm ngoài repo ([mục 2](#2-mỗi-terminal-mới)), rồi `git checkout -- <file>` |
| Điện thoại không mở được web | Khác wifi, hoặc tường lửa: `sudo ufw allow 8080` |
| Robot không nghe lệnh | Xem log `asr_node`. Chỗ ồn thì thêm `vad:=silero denoise:=true` |

Tài liệu chi tiết hơn cho từng phần nằm trong README của từng package: `voice_person_perception`,
`mission_manager`, `navigation_client`, `robot_bringup`.

> **Chưa kiểm chứng trên robot thật:** tự lưu và tự đặt trạm S khi rời dock, phím L và "Khớp
> tường", vòng đèn. Gặp chỗ không đúng như tài liệu thì báo Hiệp kèm ảnh màn hình cửa sổ trạm và
> log terminal.

---

## 14. Mô phỏng Gazebo, proxemics và đo kết quả

Thiết kế, nguồn bài báo và cách làm thí nghiệm: [docs/HRI_DANH_GIA.md](docs/HRI_DANH_GIA.md).
**Chưa chạy thử trên máy có ROS**: lần đầu chạy, gặp lỗi gì thì gửi log.

**Cài một lần** (Gazebo Ignition Fortress + TB4 simulator):

```bash
sudo apt install ros-humble-turtlebot4-simulator ros-humble-map-msgs
cd ~/ros2_ws && colcon build --symlink-install && source install/setup.bash
```

**Cách 1: world có sẵn của TurtleBot 4 (nhà kho `warehouse`)**. Không cần chuẩn bị gì: map 2D của
nó lấy từ `turtlebot4_navigation`, file trạm S, A–D có sẵn ở `robot_bringup/config/sim_warehouse_stations.yaml`.
Tạo đơn, ra lệnh thoại, về sạc đều như thật:

```bash
ros2 launch mission_manager sim.launch.py world:=warehouse
```

`world:=depot` hoặc `world:=maze` cũng chạy được, nhưng phải tự làm file trạm có S (đặt trạm
bằng `station_marker_gui` trên map đó) rồi cho thêm `stations_file:=<file>`.

**Cách 2: map thật của lab**. Không cần quét 3D: tường được dựng cao 0,5 m từ các ô đen
của map 2D, đủ cho lidar và Nav2. Cần map + file trạm có S:

```bash
ros2 launch mission_manager sim.launch.py map:=$HOME/maps/lab.yaml stations_file:=$DEST
```

- Lần đầu Gazebo tải mô hình người từ Fuel nên cần Internet và hơi lâu.
- Robot hiện ra trên dock, sau S. Khoảng 20 s sau, vị trí ban đầu được gửi tự động.
- Web và lệnh thoại dùng như robot thật (micro laptop).
- Có 2 người ảo: một người đứng giữa A→B, một người đi ngang B→C.
- Kịch bản người nằm ở `~/maps/sim/warehouse_hri_people.yaml` (cách 1) hoặc `~/maps/sim/lab_sim_people.yaml` (cách 2). Muốn đổi thì chép ra file khác, sửa, rồi chạy thêm `people:=<file>`:

```yaml
people:
  - {name: dung_cua, stand: [1.2, 0.5, 3.14]}          # x, y, hướng mặt (rad)
  - {name: di_ngang, walk: [[2.0, -1.0], [2.0, 1.5]], speed: 0.8}
```

**So sánh có/không proxemics** (mỗi bên ≥ 5 lần, cùng một đơn):

```bash
ros2 launch mission_manager sim.launch.py ... proxemics:=true  auto_confirm_s:=5   # nhãn proxemics
ros2 launch mission_manager sim.launch.py ... proxemics:=false auto_confirm_s:=5   # nhãn stop_only
# Ctrl+C khi đơn xong: hri_metrics ghi ~/hri_runs/<nhãn>_<giờ>.csv và một dòng vào summary.csv
ros2 run robot_bringup hri_eval --out ~/hri_runs/bang.md
```

Các tuỳ chọn khác:

| Tuỳ chọn | Tác dụng |
|---|---|
| `gazebo_gui:=false` | Chạy Gazebo không có cửa sổ (máy yếu) |
| `rviz:=true` | Mở RViz |
| `voice:=false` | Không chạy phần giọng nói |
| `mic_at_station:=false` | Micro nghe cả khi robot đang chạy (mặc định: chạy thì tắt, đứng ở trạm hoặc chờ đơn thì mở) |
| `mic_on:=false` | Micro tắt đến khi bấm "Bật mic" trên web |

Xem lớp proxemics trong RViz: thêm Map với topic `/proxemics_grid`, hoặc xem
`/global_costmap/costmap`.

**Trên robot thật**:

```bash
ros2 launch mission_manager demo.launch.py stations_file:=$DEST initial_station:=S proxemics:=true
ros2 run robot_bringup hri_metrics --ros-args -p people_source:=camera -p label:=that_proxemics
ros2 run mission_manager hri_report --since 2026-12-15      # thời gian xác nhận theo kênh
```

| Hiện tượng | Xử lý |
|---|---|
| Gazebo báo không tìm thấy mô hình `walk.dae` / `Standing person` | Máy không vào được Fuel: chạy lại khi có mạng, hoặc dùng kịch bản chỉ có người đứng (hình trụ, không cần Fuel) |
| Robot không nằm trên dock | File trạm không có S: cho `x:= y:= yaw:=` |
| Robot không đi, AMCL chưa có vị trí | Tăng `initialpose_delay_s:=40` hoặc bấm "Đặt vị trí" trên web |
| Costmap không thấy vùng quanh người | `ros2 topic echo /proxemics_grid_updates --once`: nếu trống thì xem `/person_detections` có người không, và TF `map→base_link` |

---

## 15. Nhận diện người chạy ngay trên chip OAK-D

Camera OAK-D Pro có chip AI riêng (Myriad X). Bật lên thì nhận diện người chạy trên camera:
laptop và Raspberry Pi không phải chạy YOLO, không có ảnh nào phải gửi qua wifi để nhận
diện, mỗi người có luôn toạ độ 3D từ camera stereo. **Chưa thử trên robot thật.**

**Bật trên robot** (thay file cấu hình camera của TB4, file gốc được giữ lại làm `.orig`):

```bash
cd ~/ros2_ws/src/tb4_voicenav
bash scripts/oakd_nn_robot.sh <IP robot> on      # hỏi mật khẩu robot (user ubuntu)
ros2 topic hz /oakd/nn/spatial_detections          # chờ ~30 s; phải có nhịp đều, kể cả lúc không có ai
```

**Chạy demo:** không cần thêm gì. Mặc định `person_backend:=auto`:
- camera robot đang chạy NN thì dùng chip OAK-D, YOLO trên laptop nghỉ;
- camera không trả lời (chưa bật NN, hoặc đã tắt bằng `off`) thì YOLO trên laptop tự làm thay;
- camera trả lời lại thì tự chuyển về OAK-D.

Log in ra mỗi lần chuyển: "Nhận diện người: chip OAK-D đang làm…" hoặc "…YOLO trên máy này làm
thay". Muốn ép một bên: `person_backend:=oakd` hoặc `person_backend:=yolo`.

Không cần thêm gì khác: web, Mission Manager và proxemics vẫn đọc `/person_detections` như cũ,
ô camera trên web vẫn có khung người.

| Kiểm tra | Cách làm |
|---|---|
| Hướng trái/phải đúng | Đứng lệch sang **trái** robot: `ros2 topic echo /person_detections` phải ra `bearing_deg` **dương** |
| Khoảng cách đúng | Đứng cách 2 m (đo bằng thước): `distance_m` ≈ 2 |
| Khung người lệch trên web | Dùng mobilenet thì cho thêm `-p nn_input_size:=300` (yolo 416) |

Tắt (trả file gốc): `bash scripts/oakd_nn_robot.sh <IP robot> off`. Muốn dùng model nhẹ hơn,
sửa `nn.i_nn_config_path` trong `robot_bringup/config/oakd_pro_spatial.yaml` thành
`depthai_ros_driver/mobilenet` rồi chạy lại `oakd_nn_robot.sh <IP> on`, và cho `oakd_person_node`
`person_labels:="['15']"`.

---

## 16. Đặt đơn hoàn toàn bằng giọng nói, xác thực người nhận bằng mã QR / PIN

### Luồng mặc định (vòng 24): camera chỉ bật khi bấm nút 4 ở trạm

```bash
ros2 launch mission_manager demo.launch.py stations_file:=$DEST gesture:=true verify:=true
```

| Lúc | Camera robot | Người làm gì |
|---|---|---|
| Đang đi, rảnh | Chỉ nhận diện người (dừng, né); cử chỉ và QR **tắt** | — |
| Tới trạm lấy hàng | Vẫn chỉ nhận diện người. Màn hình: "Xong: bam nut 4 / roi gio ngon cai" | Bỏ hàng lên → **bấm nút 4** → **giơ 👍** trước camera → robot chở đi |
| Tới trạm giao | **Tự đọc mã QR**, không cần nút 4. Màn hình: "CHUA XAC THUC / Dua ma QR truoc / camera / doc PIN" | **Đưa mã QR** trước camera, hoặc nói **"mã" rồi đọc 4 số** → đúng mã là **xong đơn** (lấy hàng luôn) |
| Giao xong, không còn đơn | — | Robot **tự về dock** |

- Bấm nút 4 bật camera trong 60 giây. Qua 60 giây chưa xong thì bấm lại.
- Đang đi mà bấm nút 4 thì vẫn là tạm dừng như cũ.
- Mã PIN (nhập web đủ 4 số là tự gửi, hoặc nói "mã 4 8 2 9", phải có chữ "mã" hoặc "PIN" ở trước) cũng làm xong đơn giống QR.
- Nút 3 và lời "đã bỏ hàng lên" vẫn dùng được ở trạm lấy.
- Muốn quay về cách cũ (camera đọc suốt lúc chờ ở trạm, xác thực xong còn phải xác nhận,
  không tự về dock): `camera_on_demand:=false complete_on_verify:=false dock_after_delivery:=false`.
- Không bật `verify` thì ở trạm giao, bấm nút 4 rồi giơ 👍 giống trạm lấy.
- Nhận diện người chạy trên chip OAK-D khi chạy kèm `person_backend:=oakd` (mục 15). Mặc
  định vẫn chạy YOLO trên laptop. Cử chỉ (MediaPipe) và đọc QR luôn chạy trên laptop, nhưng
  chỉ khi đã bấm nút 4 (mã QR ở trạm giao: tự bật).


### Kiểm tra vật cấm ở trạm lấy hàng (vòng 24, `inspect:=true`)

```bash
ros2 launch mission_manager demo.launch.py stations_file:=$DEST gesture:=true verify:=true inspect:=true
```

| Bước | Người làm | Robot |
|---|---|---|
| 1 | Robot tới trạm lấy: "Đã tới trạm A. Mời bấm nút 3 rồi đưa hàng trước camera để kiểm tra." Màn hình "KIEM TRA HANG / Bam nut 3 roi dua / hang truoc cam" | — |
| 2 | **Bấm nút 3** (hoặc nút "Kiểm tra hàng" trên web), rồi đưa hàng trước camera, cách 25–40 cm | "Mời đưa hàng trước camera.", màn hình "Chup sau 2s...", chờ 2 s rồi nhìn liên tục 5 s tính từ lúc robot nói xong; thấy vật cấm thì dừng ngay |
| 3a | — | Có vật cấm: "Phát hiện vật không được phép giao: dao. Robot từ chối nhận hàng." Màn hình "KHONG DUOC GIAO!", web hiện tên + ảnh. Đổi hàng, bấm nút 3 lại |
| 3b | — | Hợp lệ: "Hàng hợp lệ. Mời bỏ hàng lên khay rồi bấm nút 4 rồi giơ ngón cái" |
| 4 | Bỏ hàng lên, **nút 4 → 👍** (hoặc nút 3 lần nữa, hoặc nói "đã bỏ hàng lên") | Chở đi |

- Chưa kiểm tra thì robot **không đi**: nút 4, 👍, giọng nói, nút "Đã bỏ hàng" của nhân viên
  và tự xác nhận đều bị từ chối. Chỉ **quản trị** trên web cho đi được (ghi vào lịch sử đơn).
- Camera / `item_check_node` không trả lời trong 20 s: robot nói "Không kiểm tra được hàng:
  camera không trả lời", bấm nút 3 để thử lại. Không bao giờ kẹt ở "DANG KIEM TRA".
- Robot tự nhận: cốc, ly thủy tinh, chai, dao (YOLOv8 COCO, đổi bằng tham số `banned_coco`
  của `item_check_node`, dạng JSON `{"knife": "dao"}`). Phải thấy ở ít nhất 2 trong 5 ảnh liền nhau mới tính.
  Riêng chai / cốc / ly (YOLO hay gọi nhầm bật lửa, pin, kéo): điểm ≥ 0,65, ít nhất 3 ảnh, và bỏ
  khi nằm trùng chỗ vật mà mô hình riêng đã nhận ra.
- **Kéo được phép giao** (từ 25/12/2026). Mô hình riêng vẫn biết kéo nhưng bỏ qua; muốn cấm lại thì
  đặt `own_allowed:='[]'` cho `item_check_node`.
- Không có gì được đưa lên thì robot nói "Chưa thấy hàng. Đưa hàng lại gần camera, lắc nhẹ, rồi bấm
  nút 3.", không báo "Hàng hợp lệ". Cách nhận biết là ảnh có thay đổi, nên người đi lại ngay trước
  camera cũng có thể bị tính là có hàng.
- Mọi lần kiểm tra (cả hợp lệ) lưu ở `~/.tb4_mission/item_checks/<ngày-giờ>_<kết quả>/`: tối đa 8 ảnh
  và `ket_qua.json` (điểm từng ảnh). Giữ 100 lần mới nhất; `keep_checks:=0` để tắt. Robot bỏ sót
  thì mở thư mục này xem ảnh nhòe, tối hay vật quá nhỏ.

**Dạy vật cấm mới** (web, thẻ "Vật cấm", chỉ quản trị):

1. Hướng camera robot vào chỗ sẽ đưa vật (khay hoặc tay), để trống, bấm **Chụp nền**.
2. Nhập tên (vd. "Bật lửa"), đưa vật vào đúng chỗ đó cách cam 25–40 cm, bấm **Chụp mẫu**.
   Lặp 3–5 lần, mỗi lần xoay vật một chút.
3. Bấm **Thử nhận diện** với vật đó trước cam: phải ra "Thử: Phát hiện: Bật lửa". Thử thêm
   với hàng bình thường: phải ra "không thấy vật cấm".
4. Xóa bằng nút "Xóa" cạnh tên. Mẫu nằm ở `~/.tb4_mission/banned_items/<tên>/` (ảnh `.jpg`
   để xem lại, đặc trưng `.npz`).
5. Bấm **Xuất gói** → link **Tải banned_items.npz** → chép vào
   `voice_person_perception/config/` của repo (xem dưới).

**Dạy vật cấm ở nhà bằng webcam laptop, không cần robot** (vòng 27):

```bash
ros2 run voice_person_perception item_teach                     # webcam 0; hoặc --camera 2
# không source ROS cũng được:
cd ~/ros2_ws/src/tb4_voicenav/voice_person_perception && python3 -m voice_person_perception.item_teach
```

**Tự động, không cần phím và chuột** (`--auto`):

```bash
ros2 run voice_person_perception item_teach --auto "Bật lửa" "Pin LiPo"     # dạy lần lượt từng vật
```

Để một tờ giấy trắng lên bàn phím, gập màn hình xuống cho webcam chỉ thấy tờ giấy. Loa đọc việc cần
làm: đặt vật lên giấy, bỏ tay ra, mỗi mẫu xoay một hướng khác. Máy chỉ chụp khi vật nằm một mình trong
khung (viền xanh); có tay, áo hay mặt người chạm mép khung (viền đỏ) thì không chụp. Ảnh bị loại thì
terminal ghi thông số và cách sửa, vd. `CHƯA ĐƯỢC: Giống ảnh đã lưu. Thông số: điểm 210 (cần 40),
nét 96 (cần 12), …`. Đủ 5 mẫu (`--samples`) thì máy tự thử trên giấy trống và với vật đặt lại, rồi tự
xuất gói `banned_items.npz`. Cả quá trình ghi ở `~/.tb4_mission/item_teach_report.json`. **Q**: dừng,
`--mute`: tắt loa.

- Vật trơn một màu (không chữ, không hoa văn) không dạy được bằng cách này; máy sẽ báo ít điểm.
- Dao, chai, cốc, ly thủy tinh đã có YOLO nhận, không cần dạy.

**Huấn luyện mô hình riêng** (cho vật trơn, bóng, trong: bật lửa, pin; và kéo). Ở `~/ros2_ws`, đã
source ROS, có `yoloe-11s-seg.pt` và `yolov8n.pt` trong thư mục đang đứng:

```bash
P=voice_person_perception; REC=~/.tb4_mission/item_record
python3 -m $P.item_record "tay không" "bật lửa" "pin" "kéo"          # ~1 phút, làm theo loa
python3 -m $P.item_train label $REC/<lượt>                           # khoanh vật, xem _train/xem.jpg
python3 -m $P.item_train train $REC/<lượt 1> $REC/<lượt 2> --backgrounds <thư mục ảnh nền>
python3 -m $P.item_train try $REC/<lượt khác> --model $REC/<lượt 2>/_train/banned_yolo.pt
```

- Mỗi lượt quay ở một chỗ khác, đừng để cửa sổ sau lưng. Lượt "tay không" để máy khỏi nhầm tay áo.
- Khung xanh trong `xem.jpg` không ôm trọn vật thì bỏ ảnh đó (`--drop 2_pin/07.jpg`) hoặc vẽ tay
  (`--polygons viền.json`). Vật được phép mà dễ nhầm (điện thoại) thì `--other "điện thoại"`.
- Huấn luyện bằng CPU mất khoảng 25 phút. Đo bằng `try` trên một lượt **không** dùng để dạy; điểm
  trên ảnh cùng lượt luôn đẹp hơn thực tế.
- Dùng cho robot: chép `banned_yolo.pt` vào `voice_person_perception/config/` rồi build lại.
  `item_check_node` tự dùng thêm mô hình này (`own_model:=''` để tắt, `own_min_score` mặc định 0.5).

**Bằng phím và chuột**: cửa sổ có 2 nửa: trái là webcam với **khung vuông vàng** (đúng phần robot nhìn thấy: giữa ảnh,
thu về 250×250 như camera OAK-D), phải là khung đó phóng to. Tên vật gõ ở terminal lúc mở
(đổi bằng phím **R**).

| Phím | Việc |
|---|---|
| **Space** | Chụp → **kéo chuột khoanh quanh vật** (chỉ vật, không lấy mặt, tay, áo) → **Enter** → **xem trước**: các điểm đặc trưng trong khung (xanh = Đạt, đỏ = Quá ít điểm) và số điểm. **C** khi đang khoanh: huỷ |
| **B** | Chụp nền (khung trống); chỉ cần khi chạy `--no-box` (tách vật bằng nền thay vì khoanh) |
| **Y** / **Enter** | Giữ mẫu vừa xem (chỉ khi Đạt) |
| **N** / **Esc** | Bỏ, chụp lại |
| **T** | Bật / tắt thử nhận diện ngay trên khung (thêm `--yolo yolov8n.pt` để thử cả dao, chai…) |
| **E** | Xuất **1 file** `voice_person_perception/config/banned_items.npz` (mọi vật: gói repo + dạy ở máy này) |
| **Q** | Thoát |

Cầm vật trong khung, cách webcam 25–40 cm, mỗi vật 3–5 mẫu (xoay một chút, mặt có chữ / hình
về phía cam). Xong thì đẩy lên GitHub:

```bash
cd ~/ros2_ws/src/tb4_voicenav
git add voice_person_perception/config/banned_items.npz      # ~50–100 KB / 10 vật, không có ảnh
git commit -m "Thêm vật cấm" && git push
```

Máy khác `git pull` rồi `colcon build --packages-select voice_person_perception` là
`item_check_node` tự nạp gói (log "Gói vật cấm: … (N vật)"), cộng với vật dạy riêng ở máy đó.
Thẻ "Vật cấm" trên web ghi nguồn từng vật: **gói repo** / **máy này**. Vật trong gói repo không xóa
trên web được (chỉ đọc). Bỏ một vật khỏi gói, ở máy có repo:

```bash
ros2 run voice_person_perception item_teach --remove "Bật lửa"     # bỏ khỏi gói + máy này, xuất lại
git add voice_person_perception/config/banned_items.npz && git commit -m "Bỏ vật cấm" && git push
```

Chỉ xoá thư mục `~/.tb4_mission/banned_items/<tên>` là **chưa đủ**: lần xuất sau vẫn gộp vật đó từ
gói cũ.
Chỉ xuất lại gói mà không mở webcam: `ros2 run voice_person_perception item_teach --export`.

Giới hạn: vật dạy thêm được so bằng điểm đặc trưng (ORB), nên cần vật **có hình in, chữ, hoa
văn** (bật lửa có nhãn, hộp pin, lọ có nhãn). Vật trơn một màu bị từ chối ngay lúc chụp mẫu
("Vật quá trơn"). Ảnh preview của camera chỉ 250×250, nên vật nhỏ phải đưa gần.

`demo.launch.py` giờ mặc định `voice_policy:=voice`: không có bước duyệt trên web.

| Bạn nói | Robot |
|---|---|
| "Giao từ trạm A tới trạm B cho anh Hùng" | Tạo đơn, đi luôn |
| "Giao tới trạm B cho chị Lan" (không nói lấy ở đâu) | Robot đứng ở trạm nào thì lấy ở đó; không đứng ở trạm nào thì hỏi "Lấy hàng ở trạm nào?" → nói "trạm A" |
| Câu nghe không rõ (vd. "giao cho C" không dấu) | Hỏi lại "Lấy hàng ở trạm A, giao tới trạm C, đúng không?" → nói "đúng rồi" / "không" (chờ 20 s) |
| Ở trạm lấy: "đã bỏ hàng lên" / "xong rồi" | Chở hàng đi |
| Ở trạm giao: "đã nhận hàng" / "xong rồi" | Xong đơn |
| "Dừng lại", "đi tiếp", "hủy", "về sạc", "pin còn bao nhiêu" | Như trước |

Web vẫn xem được mọi thứ; câu robot đang hỏi hiện ở đầu thẻ "Đơn đang chạy". Muốn quay lại
cách cũ: `voice_policy:=trust` (nghe không rõ thì chờ duyệt web) hoặc `confirm`.

**Xác thực người nhận bằng mã QR / PIN** (`verify:=true`, thay cho nhận diện khuôn mặt từ vòng 23).

Khi tạo đơn, hệ thống sinh cho đơn một **mã PIN 4 số** và một **mã QR**. Robot đọc to mã PIN,
ví dụ "Mã nhận hàng là 4 8 2 9". Thẻ "Đơn đang chạy" trên web hiện cả mã QR lẫn PIN. Người
gửi chuyển mã cho người nhận: đọc PIN, hoặc gửi ảnh chụp mã QR.

Tới trạm giao, robot nói "Mời người nhận đưa mã QR của đơn trước camera robot, hoặc đọc mã
PIN", màn hình hiện "CHUA XAC THUC". Người nhận chọn một trong ba cách:

| Cách | Làm gì |
|---|---|
| Mã QR | Đưa điện thoại (hoặc giấy in) trước camera robot, cách 25–50 cm, ngang ống kính |
| PIN trên web | Nhập 4 số vào ô "Nhập PIN" ở thẻ đơn |
| PIN bằng lời | Nói "mã 4 8 2 9" hoặc "mã PIN 4 8 2 9" (phải có chữ "mã" hoặc "PIN", đọc liền 4 số) |

- Đúng mã: robot nói "Xác thực thành công…". Từ lúc đó mới xác nhận nhận hàng được, bằng lời,
  nút 3 hay 👍.
- Chưa xác thực thì mọi xác nhận đều bị từ chối, trừ quản trị trên web (ghi vào lịch sử đơn).
  `auto_confirm_s` cũng chờ.
- Sai QR: robot nói "Mã đơn không khớp" (tối đa 6 giây một lần).
- Sai PIN 5 lần: khoá 60 giây.
- Có người đứng sát khay quá 3 giây mà chưa xác thực: robot nhắc cách quét QR / đọc PIN
  (tối đa 10 giây một lần).

Chạy: `ros2 launch mission_manager demo.launch.py stations_file:=$DEST gesture:=true verify:=true`

Ghi chú:
- Mã QR được vẽ ngay trên laptop (không cần Internet). Camera đọc bằng OpenCV, không phải tải
  model nào.
- Ai mở được web cũng thấy mã của đơn đang chạy, nên đây là kiểm tra "có mã" để tránh giao
  nhầm, không phải bảo mật chặt. Muốn chặt hơn phải bật đăng nhập và chỉ cho người nhận xem.
- Thử camera đọc QR riêng: `ros2 run voice_person_perception qr_node --ros-args -p follow_mode:=false`
  rồi đưa mã trước camera, log in ra "Mã QR: …"

---

## 17. Micro và loa USB trên robot (vòng 25, 25B)

Người đứng cạnh robot nói và nghe robot trả lời ngay tại robot. Pi chỉ thu và phát (vài % CPU,
~32 KB/s qua wifi khi đang nghe). Laptop vẫn nhận dạng (Google / Whisper) và tạo tiếng (gTTS /
espeak), nên Pi **không cần Internet**.

**Cài một lần** (trên laptop, không cần ssh tay):

```bash
bash scripts/robot_audio.sh setup ubuntu@<IP robot>     # chép 2 file + cài chạy nền cùng robot
```

Lệnh hỏi mật khẩu sudo của robot một lần. Từ đó `robot_audio` tự chạy mỗi khi bật robot.

**Mỗi buổi**: cắm loa / mic USB vào cổng USB-C trên robot. Khoảng 2 s sau web hiện
**"Loa/mic robot: Đã cắm"** và robot tự nghe / nói bằng chúng. Chạy xong rút ra cất: robot tự
quay về micro / loa laptop, không lỗi, không cần khởi động lại gì.

```bash
ros2 launch mission_manager demo.launch.py stations_file:=$DEST     # robot_audio:=auto mặc định
```

**Trên web** (thẻ Giọng nói):

| Chỗ | Việc |
|---|---|
| Dòng "Loa/mic robot: …" | Đã cắm (mic ✓/✗, loa ✓/✗) / Chưa cắm / robot_audio chưa chạy trên Pi; đang nghe và nói bằng robot hay laptop |
| Ô chọn | **Tự động** (cắm thì robot, rút thì laptop) / **Mic/loa robot** / **Mic/loa laptop**. Đổi ngay, không cần chạy lại launch |
| **Âm lượng − / +** | Giọng robot to / nhỏ hơn từ câu sau, cho cả loa robot và loa laptop; nhớ cho lần chạy sau. 0–130%; trên 100% có thể rè; 0 là tắt hẳn (web hiện chữ đỏ: người chắn đường không nghe xin nhường). Đã 130% mà vẫn nhỏ: vặn nút trên loa, hoặc `alsamixer` trên Pi (F6 chọn loa USB) |
| Nút **Thử loa robot** | Robot nói "Loa trên robot đã sẵn sàng." trên loa robot (dù đang chọn laptop) |

Lần đầu cắm, hoặc có lỗi, kiểm tra trên Pi:

```bash
ssh ubuntu@<IP robot>
bash ~/tb4_audio/robot_audio.sh check        # liệt kê card, thu 3 s từ mic USB, phát lại ra loa USB
bash ~/tb4_audio/robot_audio.sh status       # dịch vụ có chạy không + 20 dòng log cuối
```

Chưa có `mpg123` thì cài: `sudo apt install mpg123` (cần cho giọng Google; giọng espeak chỉ cần
`aplay` có sẵn). Micro và loa là hai card khác nhau mà robot chọn sai: gỡ dịch vụ
(`sudo bash ~/tb4_audio/robot_audio.sh uninstall`) rồi chạy tay
`bash ~/tb4_audio/robot_audio.sh run -p mic_device:=plughw:2,0 -p speaker_device:=plughw:3,0`.
Không muốn dùng dịch vụ nền: bỏ `setup`, dùng `copy ubuntu@<IP>` rồi chạy tay
`bash ~/tb4_audio/robot_audio.sh` trong cửa sổ ssh.

**Kiểm tra từng chiều**:

| Chiều | Lệnh trên laptop | Đúng khi |
|---|---|---|
| Robot có chạy | `ros2 topic echo /audio/status --once` | `"mic": "plughw:…"`, `"speaker": "plughw:…"` |
| Micro robot → laptop | `ros2 topic hz /audio/mic` | ~10 Hz (0 Hz khi robot đang nói là đúng) |
| Laptop → loa robot | Nút "Thử loa robot", hoặc `ros2 topic pub --once /tts/say_robot std_msgs/String "{data: 'Xin chào'}"` | Loa robot nói |

**Lỗi hay gặp**:

- Web "robot_audio chưa chạy trên Pi": chưa `setup`, robot chưa bật xong, khác `ROS_DOMAIN_ID`
  hoặc namespace. Xem `robot_audio.sh status` trên Pi.
- Robot tự nghe lại tiếng mình: loa đặt sát micro. Tăng khoảng cách, hoặc giảm âm lượng
  loa trên Pi (`alsamixer`, chọn card USB).
- Tiếng nhận dạng bị đứt quãng: wifi mất gói (micro dùng BEST_EFFORT để không nghẽn). Lại gần
  router hoặc dùng mạng 5 GHz.

---

## 18. Trang điện thoại, vùng tránh người trên bản đồ, định vị lại trên dock (vòng 26)

**Trang điện thoại `/m`** cho người gửi / người nhận (không có bản đồ, nhật ký, cài đặt):

1. Trên trang quản trị bấm **📱 Trang điện thoại** (thanh trên cùng): hiện mã QR của
   `http://<IP laptop>:8080/m`. Terminal cũng in dòng "Trang gửi / nhận hàng (điện thoại)".
2. Người dùng quét bằng camera điện thoại (cùng wifi với laptop). Có đăng nhập thì đăng nhập
   bằng tài khoản nhân viên.
3. Trang có 3 phần:
   - **Gửi hàng**: chọn trạm lấy, trạm giao, tên người nhận (không bắt buộc), bấm Gửi đơn.
     Nút 🎤 dùng nhận dạng giọng của trình duyệt (Chrome Android, Safari): điền sẵn trạm, kiểm tra rồi bấm Gửi đơn.
   - **Theo dõi**: 4 bước Đang tới lấy → Chờ bỏ hàng → Đang giao → Đã tới nơi, kèm câu hướng dẫn.
   - **Mã nhận hàng** (khi `verify:=true`): mã QR to nền trắng + PIN 4 số. Ở trạm giao: đưa mã
     trước camera robot; không quét được thì nhập PIN vào ô rồi bấm Xác nhận.

Điện thoại nhớ đơn mình vừa gửi. Người nhận chưa gửi đơn nào thì thấy đơn robot đang chạy.

**Vùng tránh người trên bản đồ web** (bật sẵn, tắt bằng `proxemics:=false`): quanh mỗi người có vùng màu vàng →
đỏ, đúng lớp chi phí Nav2 đang dùng (`/proxemics_grid`). Người hiện bằng biểu tượng người + khoảng
cách; người đang đi có mũi tên hướng đi. Ô **Vùng tránh người** dưới bản đồ để bật / tắt khi chụp
báo cáo (trình duyệt nhớ lựa chọn).

**Định vị lại trên dock**:

- Tự động (khi `localize_on_dock:=true`, mặc định ở demo): robot bị nhấc lên rồi được đặt lại
  vào dock → robot tự dò lại vị trí bằng laser (~2 s), nói "Đã lấy lại vị trí trên dock." và
  dải cảnh báo "Robot vừa bị nhấc lên" biến mất. Không chạy khi đang có đơn.
- Bằng tay: khi robot nằm trên dock, bấm **Định vị lại trên dock** (dải cảnh báo, hoặc dưới bản
  đồ). Không thành công thì web ghi lý do (vd. "khớp tường 52% < 60%"), đặt vị trí bằng tay.

**Giọng nói mặc định chuẩn hơn** (vòng 26): `demo.launch.py` giờ bật sẵn `denoise:=true`,
`vad:=silero` (chưa cài thì log 1 dòng và tự dùng `energy`), `whisper_prompt:=true`. Cài
Silero một lần cho phòng ồn: `pip install onnxruntime silero-vad`.

Mẹo đặt tên trạm: 2–3 âm tiết, khác hẳn nhau ("trạm một", "khu B", "bếp", "bàn thầy"). Tên một
chữ cái ("trạm B") hay bị nghe thành "trạm bờ". File mẫu `destinations.yaml` có sẵn "trạm một …
trạm bốn" và "khu A … khu D". Mạng yếu hoặc Google nghe sai nhiều: chạy Whisper trên laptop
`backend:=whisper` (lần đầu tải model vài phút).

---

## 19. Web giao hàng cho khách trên cloud (vòng 28)

Khách mở link `https://<tên>.pages.dev` trên điện thoại (không cần cùng wifi với robot), gửi
hàng, theo dõi robot, lấy mã QR + PIN. Dựng lần đầu (Supabase, Cloudflare): `cloud/README.md`.

**Mỗi buổi chạy robot với web cloud:**

```bash
ros2 launch mission_manager demo.launch.py map:=... stations_file:=$DEST \
  cloud_env:=$HOME/.tb4_mission/cloud.env
```

- Web laptop hiện chip **Cloud: đã kết nối**. Trạm và bản đồ của robot tự lên web khách.
- Đơn khách gửi hiện trên **web laptop** (mission), thẻ **Đơn từ web khách chờ duyệt**: nhân
  viên bấm **Duyệt** (đơn vào hàng đợi robot) hoặc **Từ chối** kèm lý do (khách thấy lý do).
  Web khách không có trang vận hành. Thử không có robot: `fake_robot.py` mở web laptop ở
  http://localhost:8080 để duyệt (hoặc thêm `--tu-duyet`).
- Ở trạm: làm như mọi đơn (nút 3 / 4, 👍, giọng nói). Người nhận mở đơn trên điện thoại, đưa
  mã QR trước camera robot hoặc đọc PIN.
- Dừng khẩn: nút trên robot hoặc web laptop (web khách không có).

**Chưa có robot:** `python3 cloud/tools/fake_robot.py --env ~/.tb4_mission/cloud.env` (robot
giả chạy giữa 3 trạm A, B, C, thêm `--verify` để thử QR / PIN).

**Lỗi hay gặp:**

| Hiện tượng | Nguyên nhân / cách xử lý |
|---|---|
| Chip "Cloud: mất kết nối" | Laptop mất mạng, sai mật khẩu robot trong `cloud.env`, hoặc project Supabase bị tạm dừng (gói miễn phí dừng sau 7 ngày không dùng: mở dashboard) |
| Web khách: "Robot ngoại tuyến" | mission_manager không chạy với `cloud_env`, hoặc mất mạng quá 15 s |
| Web khách: "Robot chưa gửi danh sách trạm" | Robot chưa kết nối cloud lần nào |
| Đơn báo "Robot khởi động lại giữa đơn" | mission_manager tắt khi đơn đang chạy; gửi lại đơn |
| Đơn "Không giao được" ngay | Robot từ chối (trạm lạ, đang dừng khẩn…); lý do hiện trong đơn |

