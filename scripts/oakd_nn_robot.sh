#!/usr/bin/env bash
# Turn the person detector ON the OAK-D on (or back off) on the TurtleBot 4.
#   bash scripts/oakd_nn_robot.sh 10.11.99.238 on     # copy oakd_pro_spatial.yaml, restart
#   bash scripts/oakd_nn_robot.sh 10.11.99.238 off    # put the stock file back
# Replaces /opt/ros/humble/share/turtlebot4_bringup/config/oakd_pro.yaml on the robot
# (the stock one is kept as oakd_pro.yaml.orig) and restarts the turtlebot4 service.
# Asks for the robot's password (user ubuntu) for ssh and sudo.
set -euo pipefail
ip=${1:?robot IP}; mode=${2:-on}; user=${ROBOT_USER:-ubuntu}
here=$(cd "$(dirname "$0")/.." && pwd)
cfg=/opt/ros/humble/share/turtlebot4_bringup/config/oakd_pro.yaml
case "$mode" in
  on)
    src="$here/robot_bringup/config/oakd_pro_spatial.yaml"     # team repo: another folder
    [ -f "$src" ] || src=$(find "$here" -path '*robot_bringup/config/oakd_pro_spatial.yaml' \
                           -not -path '*/install/*' -not -path '*/build/*' | head -1)
    scp "$src" "$user@$ip:/tmp/oakd_pro_spatial.yaml"
    ssh -t "$user@$ip" "sudo cp -n $cfg $cfg.orig && sudo cp /tmp/oakd_pro_spatial.yaml $cfg \
      && sudo systemctl restart turtlebot4 && echo 'Đã bật NN trên OAK-D, chờ ~30 s'"
    ;;
  off)
    ssh -t "$user@$ip" "test -f $cfg.orig && sudo cp $cfg.orig $cfg \
      && sudo systemctl restart turtlebot4 && echo 'Đã trả file gốc'"
    ;;
  *) echo "on | off"; exit 1 ;;
esac
echo "Kiểm tra: ros2 topic hz /oakd/nn/spatial_detections (có namespace thì /<ns>/oakd/...)"
