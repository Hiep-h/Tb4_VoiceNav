#!/usr/bin/env bash
# Robot nằm trên dock: dò vị trí bằng laser rồi báo AMCL (thay script cũ của nhóm).
# Không cho robot chạy. AMCL (demo.launch.py hoặc Nav2 của nhóm) phải đang chạy.
#   bash scripts/dinh_vi_tren_dock.sh                       # dò và đặt vị trí
#   bash scripts/dinh_vi_tren_dock.sh --save                # vị trí AMCL đang đúng: chỉ lưu lại
#   ... --to-stations                                       # ghi thêm dock_pose vào file trạm
#   bash scripts/dinh_vi_tren_dock.sh --stations ~/maps/lab_tram.yaml --ns robot2
#   bash scripts/dinh_vi_tren_dock.sh --discovery 10.11.99.238   # mạng FastDDS discovery
#                                                                 # server như máy của nhóm
set -e
WS=${TB4_WS:-$HOME/ros2_ws}
stations=${DEST:-}; ns=${ROBOT_NAMESPACE:-}; extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    --save) extra+=(-p save_current:=true) ;;
    --to-stations) extra+=(-p save_to_stations:=true) ;;
    --stations) stations=$2; shift ;;
    --ns) ns=$2; shift ;;
    --scans) extra+=(-p scans:=$2); shift ;;
    --discovery)
      export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_SUPER_CLIENT=True ROS_LOCALHOST_ONLY=0
      export ROS_DISCOVERY_SERVER="$2:11811;127.0.0.1:11813;"
      shift ;;
    *) echo "Không hiểu: $1 (--save | --to-stations | --stations FILE | --ns NS | --scans N | --discovery IP)"
       exit 1 ;;
  esac
  shift
done
source /opt/ros/humble/setup.bash
source "$WS/install/setup.bash"
exec ros2 run robot_bringup dock_localize --ros-args \
  -p stations_file:="${stations}" -p robot_ns:="${ns:-none}" "${extra[@]}"
