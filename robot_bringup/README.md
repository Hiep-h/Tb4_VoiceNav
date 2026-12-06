# robot_bringup — vẽ map, AMCL, Nav2 cho robot giao hàng (TurtleBot 4, Humble)

Làm lại phần triển khai robot theo cách của dự án: dùng launch gốc của
`turtlebot4_navigation`, chỉ đổi những gì robot giao hàng cần, có test, và điều khiển được từ
cửa sổ trạm (`station_marker_gui`).

| Lệnh | Làm gì |
|---|---|
| `ros2 run robot_bringup robot_check` | Kiểm tra trước khi chạy: ROS, `ROS_DOMAIN_ID`, RMW, `ROS_LOCALHOST_ONLY`, `/scan`, `/odom`, `/tf`, pin, dock. `--stage mapping`: thêm `/map`, vị trí robot trên map. `--stage navigation`: thêm trạng thái map_server, AMCL, Nav2 và `/navigate_to_pose`. `--json` cho script; mã thoát 0/1 |
| `ros2 launch robot_bringup slam.launch.py` | Vẽ map, dùng `config/slam_clean.yaml` (ít nhiễu hơn bản gốc TB4); `slam_params:=default` dùng bản gốc; `rviz:=true` mở RViz |
| `ros2 launch robot_bringup navigation.launch.py map:=$HOME/maps/lab.yaml` | AMCL trên map đã lưu + Nav2 **giới hạn tốc độ** |

Thường không cần gõ hai lệnh launch: nút **Vẽ map** / **Chạy Nav2** trong `station_marker_gui`
gọi chúng (xem README chính, "Cách nhanh").

## Nav2 chậm lại cho xe chở hàng

`navigation.launch.py` đọc `nav2.yaml` gốc của TurtleBot 4, hạ các giới hạn rồi ghi ra
`~/.ros/robot_bringup/nav2_limited.yaml` (dòng đầu file ghi rõ đã đổi gì). Chỉ hạ, không bao giờ
tăng:

| Tham số | TB4 gốc | Mặc định ở đây | Đổi bằng |
|---|---|---|---|
| `FollowPath.max_vel_x`, `max_speed_xy`, `velocity_smoother.max_velocity[x]` | 0.26 m/s | 0.15 | `max_speed:=` |
| `FollowPath.max_vel_theta`, `behavior_server.max_rotational_vel`, `velocity_smoother.max_velocity[θ]` | 1.0 rad/s | 0.5 | `max_turn:=` |
| `velocity_smoother.min_velocity` (lùi, xoay phải), `behavior_server.min_rotational_vel` | -0.26 / -1.0, 0.4 | theo max_speed / max_turn | (theo trên) |
| `FollowPath.acc_lim_x/decel_lim_x`, `velocity_smoother.max_accel/max_decel[x]` | 2.5 m/s² | 0.5 | `max_accel:=` (khay không đổ khi đề-pa/phanh) |
| `FollowPath.acc_lim_theta/decel_lim_theta`, `rotational_acc_lim`, `max_accel/max_decel[θ]` | 3.2 rad/s² | 1.0 | `max_turn_accel:=` |
| `FollowPath.trans_stopped_velocity` | 0.25 | max_speed / 2 | (theo max_speed) |
| `robot_radius` (2 costmap) | 0.175 m | giữ | `robot_radius:=` (khay rộng hơn đế) |
| `inflation_radius` | 0.45 m | giữ | `inflation_radius:=` |

AMCL dùng `localization.yaml` của TB4, chỉnh 3 chỗ (ghi ra
`~/.ros/robot_bringup/localization_tuned.yaml`) để tự dò vị trí (phím L) trên cả map đỡ trượt:

| Tham số AMCL | TB4 gốc | Ở đây | Lý do |
|---|---|---|---|
| `max_particles` | 2000 | 4000 (`amcl_max_particles:=`) | rải khắp map vẫn đủ dày; chắc rồi KLD tự giảm hạt |
| `update_min_a` | 0.2 rad | 0.1 rad | xoay chậm vẫn cập nhật laser đủ dày |
| `laser_min_range` | -1 | 0.18 m | bỏ tia dính thân robot/khay (giống `slam_clean.yaml`) |

`amcl_tune:=false` giữ nguyên TB4 gốc. Đưa file riêng `localization_params:=` thì dùng nguyên file đó.

Tham số khác: `nav2_params:=` (file nav2.yaml riêng), `localization_params:=` (AMCL riêng),
`rviz:=true`, `use_sim_time:=true` (mô phỏng).

Sau khi bật, AMCL cần biết robot đang ở đâu một lần: nút **Ở trạm [I]** hoặc **Đặt robot [R]**
(bấm chỗ robot trên map, kéo theo hướng) trong cửa sổ trạm, vị trí lần trước (tự gửi),
`initial_station:=A` của `demo.launch.py`, hoặc 2D Pose Estimate trên RViz. Chuyển từ
**Vẽ map** sang **Chạy Nav2** trong cửa sổ trạm thì vị trí được chuyển tự động.

`mission_manager/launch/demo.launch.py` cũng dùng `navigation.launch.py` này (cùng
`max_speed`, `max_turn`) khi `nav:=true`.

## So với `robot_deployment_duc` (repo nhóm)

| | robot_deployment_duc | robot_bringup |
|---|---|---|
| Chạy | script `humble.sh <lệnh>` | `ros2 launch` / nút trong cửa sổ trạm |
| Giới hạn tốc độ | 0,15 m/s, 0,5 rad/s | như vậy, đổi được bằng tham số |
| Đo trạm | `station` → `stations.humble.real.yaml` | Space trong cửa sổ trạm → `destinations.yaml` (dùng thẳng cho giọng nói, Navigation Client, web); file của Đức nạp được bằng `import_stations` |
| Đặt vị trí ban đầu | RViz | tự động (từ SLAM hoặc vị trí lần trước), nút "Ở trạm" / "Đặt robot" trong cửa sổ trạm |
| Kiểm tra | `check real base` | `robot_check --stage base/mapping/navigation` |
| Jazzy, Gazebo | có | chưa (chỉ Humble) |

## Test

`cd robot_bringup && python3 -m pytest -q -p no:anyio test` — tham số Nav2 (trên bản sao
`nav2.yaml` Humble của TurtleBot 4 trong `test/data`, Apache-2.0) và logic `robot_check`.
Chưa chạy trên robot thật.

## Vẽ map ít nhiễu

`config/slam_clean.yaml` (mặc định của `slam.launch.py` và nút **Vẽ map** trong cửa sổ trạm)
đổi so với bản gốc TB4: tầm lidar 6 m (tia xa là nguồn vệt hình quạt), khớp scan mỗi 0,25 m /
0,25 rad, chờ TF 0,5 s (scan trễ qua wifi không bị bỏ), khép vòng chặt hơn (khép sai làm cong
map). Phòng rộng hơn 12 m: `slam_params:=default` hoặc sửa `max_laser_range`.

Cách lái quan trọng hơn tham số: đi 0,15–0,2 m/s, xoay ≤ 0,3 rad/s (teleop bấm `z` vài lần),
rẽ cung rộng thay vì quay tại chỗ, đi hết vòng rồi quay về chỗ xuất phát, vẽ lúc vắng người.
Wifi yếu: chạy SLAM ngay trên robot (SSH, `ros2 launch turtlebot4_navigation slam.launch.py`).
