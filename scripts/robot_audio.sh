#!/usr/bin/env bash
# Microphone + speaker on the robot, speech work on the laptop (round 25).
#   bash scripts/robot_audio.sh copy ubuntu@10.11.99.238   # on the laptop: copy 2 files to the Pi
#   bash ~/tb4_audio/robot_audio.sh                        # on the Pi (ssh): run
#   bash ~/tb4_audio/robot_audio.sh check                  # on the Pi: list cards, 3 s test
# Extra ROS parameters after run, e.g.:
#   bash ~/tb4_audio/robot_audio.sh run -p mic_device:=plughw:1,0 -p speaker_device:=plughw:2,0
# Laptop: ros2 launch mission_manager demo.launch.py ... robot_audio:=true
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mode=${1:-run}
case "$mode" in
  copy)
    target=${2:?ubuntu@<IP robot>}
    src="$here/../voice_person_perception/voice_person_perception/robot_audio.py"
    ssh "$target" "mkdir -p ~/tb4_audio"
    scp "$src" "$here/robot_audio.sh" "$target:~/tb4_audio/"
    echo "Đã chép. Trên Pi: bash ~/tb4_audio/robot_audio.sh check, rồi bash ~/tb4_audio/robot_audio.sh"
    ;;
  check)
    echo "== Micro (arecord -l) =="; arecord -l || true
    echo "== Loa (aplay -l) =="; aplay -l || true
    command -v mpg123 >/dev/null || echo "Chưa có mpg123 (giọng Google): sudo apt install mpg123"
    dev=$(arecord -l 2>/dev/null | grep -i usb | head -1 \
      | sed -n 's/^card \([0-9]*\):.*device \([0-9]*\):.*/plughw:\1,\2/p')
    dev=${dev:-default}
    echo "Thu 3 s từ $dev rồi phát lại... (nói gì đó)"
    arecord -q -D "$dev" -f S16_LE -r 16000 -c 1 -d 3 /tmp/tb4_mic_test.wav \
      && aplay -q /tmp/tb4_mic_test.wav && echo "Nghe lại được tiếng mình là mic + loa ổn"
    ;;
  run)
    shift || true
    set +u
    source /opt/ros/humble/setup.bash
    # TurtleBot 4: ROBOT_NAMESPACE, ROS_DOMAIN_ID, Discovery Server come from its setup file
    [ -f /etc/turtlebot4/setup.bash ] && source /etc/turtlebot4/setup.bash
    py="$here/robot_audio.py"
    [ -f "$py" ] || py="$here/../voice_person_perception/voice_person_perception/robot_audio.py"
    exec python3 "$py" --ros-args "$@"
    ;;
  *) echo "copy ubuntu@<IP> | check | run [ -p tham_so:=giá_trị ... ]"; exit 1 ;;
esac
