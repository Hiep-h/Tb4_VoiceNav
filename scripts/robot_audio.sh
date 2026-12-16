#!/usr/bin/env bash
# Microphone + speaker on the robot, speech work on the laptop (rounds 25, 25B).
#   bash scripts/robot_audio.sh setup ubuntu@10.11.99.238  # laptop, ONCE: copy + start at boot
#   bash scripts/robot_audio.sh copy ubuntu@10.11.99.238   # laptop: only copy the 2 files
#   bash ~/tb4_audio/robot_audio.sh check                  # Pi: list cards, 3 s record + play back
#   bash ~/tb4_audio/robot_audio.sh                        # Pi: run in this window
#   sudo bash ~/tb4_audio/robot_audio.sh install|uninstall # Pi: start at boot (systemd) or not
#   bash ~/tb4_audio/robot_audio.sh status                 # Pi: service state + last log lines
# After setup: plug the USB speaker / mic in, it is used within ~2 s; unplug, nothing breaks.
# Extra ROS parameters after run, e.g.:
#   bash ~/tb4_audio/robot_audio.sh run -p mic_device:=plughw:1,0 -p speaker_device:=plughw:2,0
# Laptop: ros2 launch mission_manager demo.launch.py ...   (robot_audio:=auto by default)
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mode=${1:-run}
service=tb4-robot-audio

usb_card() {   # $1 = arecord | aplay -> plughw:<card>,<device> of the first USB card
  "$1" -l 2>/dev/null | grep -i usb | head -1 \
    | sed -n 's/^card \([0-9]*\):.*device \([0-9]*\):.*/plughw:\1,\2/p' || true
}

find_py() {    # personal repo layout, or the team repo (package in another folder)
  local f="$here/../voice_person_perception/voice_person_perception/robot_audio.py"
  [ -f "$f" ] || f=$(find "$here/.." -path '*/voice_person_perception/robot_audio.py' \
                     -not -path '*/build/*' -not -path '*/install/*' 2>/dev/null | head -1)
  echo "$f"
}

copy_to() {
  target=${1:?ubuntu@<IP robot>}
  src=$(find_py)
  [ -f "$src" ] || { echo "Không thấy robot_audio.py trong repo"; exit 1; }
  ssh "$target" "mkdir -p ~/tb4_audio"
  scp "$src" "$here/robot_audio.sh" "$target:~/tb4_audio/"
}

case "$mode" in
  copy)
    copy_to "$2"
    echo "Đã chép. Trên Pi: bash ~/tb4_audio/robot_audio.sh check"
    ;;
  setup)
    copy_to "$2"
    echo "Cài chạy nền (hỏi mật khẩu sudo của robot):"
    ssh -t "$2" "sudo bash ~/tb4_audio/robot_audio.sh install"
    ;;
  check)
    echo "== Micro (arecord -l) =="; arecord -l || true
    echo "== Loa (aplay -l) =="; aplay -l || true
    command -v mpg123 >/dev/null || echo "Chưa có mpg123 (giọng Google): sudo apt install mpg123"
    mic=$(usb_card arecord); mic=${mic:-default}
    spk=$(usb_card aplay); spk=${spk:-default}          # R25.2: play back on the USB speaker
    echo "Thu 3 s từ $mic rồi phát lại ra $spk... (nói gì đó)"
    arecord -q -D "$mic" -f S16_LE -r 16000 -c 1 -d 3 /tmp/tb4_mic_test.wav \
      && aplay -q -D "$spk" /tmp/tb4_mic_test.wav && echo "Nghe lại được tiếng mình là mic + loa ổn"
    ;;
  install)
    [ "$(id -u)" = 0 ] || { echo "Chạy bằng sudo"; exit 1; }
    user=${SUDO_USER:-ubuntu}
    dir=$(cd "$here" && pwd)
    cat > /etc/systemd/system/$service.service <<UNIT
[Unit]
Description=TB4 USB microphone + speaker for the laptop (robot_audio.py)
After=network-online.target sound.target
Wants=network-online.target

[Service]
User=$user
SupplementaryGroups=audio
ExecStart=/bin/bash $dir/robot_audio.sh run
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload
    systemctl enable --now $service
    echo "Đã cài: robot_audio tự chạy cùng robot. Cắm loa / mic USB là dùng được sau ~2 s."
    echo "Xem: bash $dir/robot_audio.sh status   Gỡ: sudo bash $dir/robot_audio.sh uninstall"
    ;;
  uninstall)
    [ "$(id -u)" = 0 ] || { echo "Chạy bằng sudo"; exit 1; }
    systemctl disable --now $service 2>/dev/null || true
    rm -f /etc/systemd/system/$service.service
    systemctl daemon-reload
    echo "Đã gỡ dịch vụ $service"
    ;;
  status)
    systemctl --no-pager status $service || true
    journalctl -u $service -n 20 --no-pager || true
    ;;
  run)
    shift || true
    set +u
    source /opt/ros/humble/setup.bash
    # TurtleBot 4: ROBOT_NAMESPACE, ROS_DOMAIN_ID, Discovery Server come from its setup file
    [ -f /etc/turtlebot4/setup.bash ] && source /etc/turtlebot4/setup.bash
    py="$here/robot_audio.py"
    [ -f "$py" ] || py=$(find_py)
    exec python3 -u "$py" --ros-args "$@"
    ;;
  *) echo "setup|copy ubuntu@<IP> | check | install | uninstall | status | run [-p ...]"; exit 1 ;;
esac
