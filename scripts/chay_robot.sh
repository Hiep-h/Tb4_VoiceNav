#!/usr/bin/env bash
# Chạy cả hệ thống trên ROBOT THẬT với đủ tham số, để không phải nhớ từng đuôi lệnh.
#
#   bash scripts/chay_robot.sh                     # chạy (robot đang nằm trên dock)
#   START=A bash scripts/chay_robot.sh             # robot đang đứng ở trạm A
#   MAP=~/maps/khac.yaml DEST=~/maps/khac_tram.yaml bash scripts/chay_robot.sh
#   bash scripts/chay_robot.sh rviz:=true          # thêm / đổi tham số bất kỳ của demo.launch.py
#   DRY=1 bash scripts/chay_robot.sh               # chỉ in lệnh, không chạy
#   bash scripts/chay_robot.sh update              # git pull main + build
#   bash scripts/chay_robot.sh check               # đang chạy: kiểm tra costmap, mic, cloud (terminal khác)
set -eo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# workspace: repo nằm trong <ws>/src (repo cá nhân), hoặc chính repo là workspace (repo nhóm)
if [ -z "${WS:-}" ]; then
  if [ "$(basename "$(dirname "$REPO")")" = src ]; then WS=$(cd "$REPO/../.." && pwd)
  elif [ -d "$REPO/src" ]; then WS=$REPO
  else WS=$HOME/ros2_ws; fi
fi
MAP=${MAP:-$HOME/maps/lab.yaml}
DEST=${DEST:-$HOME/maps/lab_tram.yaml}
CLOUD_ENV=${CLOUD_ENV:-$HOME/.tb4_mission/cloud.env}
START=${START:-S}
PKGS="voice_person_perception navigation_client mission_manager robot_bringup"

stop() { echo "DỪNG: $*" >&2; exit 1; }
warn() { echo "CHÚ Ý: $*" >&2; }

load_ros() {
  if [ -f /opt/ros/humble/setup.bash ]; then source /opt/ros/humble/setup.bash; fi
  if [ "${1:-}" != ros_only ]; then
    [ -f "$WS/install/setup.bash" ] || stop "chưa build ở $WS. Chạy: bash scripts/chay_robot.sh update"
    source "$WS/install/setup.bash"
  fi
  command -v ros2 >/dev/null || stop "không thấy lệnh ros2 (cần ROS 2 Humble)"
}

nodes() { ros2 node list --no-daemon --spin-time 3 2>/dev/null || true; }

case "${1:-}" in
update)
  git -C "$REPO" switch main
  git -C "$REPO" pull --ff-only
  load_ros ros_only
  cd "$WS"
  # shellcheck disable=SC2086
  colcon build --symlink-install --packages-up-to $PKGS
  echo "Xong: đã build $(git -C "$REPO" log -1 --format='%h %s') vào $WS/install"
  echo "Chạy: bash scripts/chay_robot.sh"
  exit 0 ;;
check)
  load_ros
  python3 - <<'EOF'
import time

import rclpy

# (what, end of the topic name, what to do when nobody PUBLISHES it: mission_manager
# subscribes to most of them, so the name alone says nothing)
WANT = (
    ('mission_manager', '/delivery/status', 'mission chưa chạy, hoặc khác ROS_DOMAIN_ID'),
    ('costmap của Nav2', '/global_costmap/costmap',
     'Nav2 chưa chạy, hoặc khác ROS_DOMAIN_ID / namespace: web không có màu quanh tường'),
    ('đường đi của Nav2', '/plan', 'Nav2 chưa chạy'),
    ('vùng tránh người', '/proxemics_grid', 'proxemics_node chưa chạy (proxemics:=false?)'),
    ('nghe giọng nói', '/asr_status', 'asr_node chưa chạy, xem lỗi trong terminal chạy mission'),
    ('mic/loa trên robot', '/audio/status', 'robot_audio chưa chạy trên Pi: '
     'bash scripts/robot_audio.sh setup ubuntu@<IP robot>'),
)
rclpy.init()
node = rclpy.create_node('chay_robot_check')
end = time.monotonic() + 4.0
while time.monotonic() < end:
    rclpy.spin_once(node, timeout_sec=0.2)
live = [t for t, _ in node.get_topic_names_and_types() if node.count_publishers(t)]
for what, topic, hint in WANT:
    ok = any(t.endswith(topic) for t in live)
    print(f'CÓ     {what}' if ok else f'THIẾU  {what}: {hint}')
rclpy.shutdown()
EOF
  if [ -f "$CLOUD_ENV" ]; then echo "CÓ     file cloud.env"; else echo "THIẾU  $CLOUD_ENV: không nhận đơn từ web khách"; fi
  exit 0 ;;
esac

[ -f "$MAP" ] || stop "không thấy map $MAP. Đang có: $(ls "$HOME"/maps/*.yaml 2>/dev/null | tr '\n' ' '). Chọn bằng MAP=..."
if [ ! -f "$DEST" ]; then
  stop "không thấy file trạm $DEST. Đang có: $(ls "$HOME"/maps/*.yaml 2>/dev/null | tr '\n' ' '). Chọn bằng DEST=... (đi cùng cặp với map)"
fi
for a in "$@"; do
  case "$a" in
    push_to_talk:=true) warn "push_to_talk:=true làm robot chỉ nghe khi bấm nút. Bỏ đi để mic tự mở ở trạm." ;;
    *:=*) ;;
    *) stop "không hiểu \"$a\" (tham số phải có dạng ten:=gia_tri)" ;;
  esac
done

args=(map:="$MAP" stations_file:="$DEST" initial_station:="$START"
      robot_audio:=robot     # mic + loa cắm trên robot; mic tắt khi robot chạy, tự mở ở trạm
      voice_policy:=voice    # xác nhận hàng bằng lời được
      inspect:=true          # kiểm tra vật cấm ở trạm lấy hàng
      verify:=true           # mã QR / PIN ở trạm giao: đúng mã là xong đơn
      gesture:=true          # 👍 sau khi bấm nút 4 ở trạm lấy hàng (cần mediapipe)
      dock_after_delivery:=false)  # giao xong thì đứng chờ ở trạm; true = tự về dock
if [ -f "$CLOUD_ENV" ]; then
  args+=(cloud_env:="$CLOUD_ENV")
else
  warn "không có $CLOUD_ENV: web khách sẽ KHÔNG đặt đơn được. Xin file này từ Hiệp (không đưa lên GitHub)."
fi

if [ -n "${DRY:-}" ]; then
  echo ros2 launch mission_manager demo.launch.py "${args[@]}" "$@"; exit 0
fi

load_ros
python3 -c 'from mediapipe.tasks.python import vision' 2>/dev/null ||
  warn "máy này chưa cài mediapipe: robot không đọc được 👍. Cài theo mục \"Cử chỉ tay\" trong HUONG_DAN_CHAY.md; chưa cài thì xác nhận bằng lời hoặc trên web."
running=$(nodes)
if grep -q '/mission_manager$' <<<"$running"; then
  stop "đã có một mission_manager đang chạy (máy này hoặc máy khác cùng ROS_DOMAIN_ID). Tắt nó trước."
fi
if grep -q '/bt_navigator$' <<<"$running"; then
  warn "Nav2 đang chạy sẵn, nên dùng nav:=false. Nav2 đó không có vùng tránh người; muốn có thì tắt nó rồi chạy lại."
  args+=(nav:=false)
fi
echo "ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-0}  RMW=${RMW_IMPLEMENTATION:-mặc định}  map=$MAP  trạm=$DEST"
exec ros2 launch mission_manager demo.launch.py "${args[@]}" "$@"
