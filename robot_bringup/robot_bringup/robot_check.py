"""Check the robot before driving it: network, sensors, map, localization, Nav2.

    ros2 run robot_bringup robot_check                     # base: is the robot reachable?
    ros2 run robot_bringup robot_check --stage mapping     # + /map and the robot on it
    ros2 run robot_bringup robot_check --stage navigation  # + AMCL, Nav2 ready
    ros2 run robot_bringup robot_check --stage demo --stations $DEST
        # + camera, microphone node, navigation_client, every station has a pose, battery
    ros2 run robot_bringup robot_check --json              # for scripts; exit code 0/1
    ros2 run robot_bringup robot_check --ns robot2         # robot started with a namespace
                                                           # (default: $ROBOT_NAMESPACE)

Each line is ✓ or ✗ with what to do when it fails. It only listens; it never moves the
robot.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass

STAGES = ('base', 'mapping', 'navigation', 'demo')
DEMO_BATTERY_PCT = 40          # below: charge before a demo (a delivery run takes a while)
CAMERA_TOPIC = '/oakd/rgb/preview/image_raw'
NAV_NODES = ('map_server', 'amcl', 'controller_server', 'planner_server', 'bt_navigator',
             'behavior_server', 'velocity_smoother')   # recoveries; speed limits live here


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ''
    hint: str = ''
    required: bool = True


def env_checks(env=None):
    env = os.environ if env is None else env
    out = []
    distro = env.get('ROS_DISTRO', '')
    out.append(Check('ROS 2', distro == 'humble', distro or 'chưa source ROS',
                     'source /opt/ros/humble/setup.bash'))
    out.append(Check('ROS_DOMAIN_ID', True, env.get('ROS_DOMAIN_ID', '0 (mặc định)'),
                     'phải giống robot và các máy khác', required=False))
    out.append(Check('RMW', True, env.get('RMW_IMPLEMENTATION', 'mặc định (Fast DDS)'),
                     'phải giống robot và các máy khác', required=False))
    local = env.get('ROS_LOCALHOST_ONLY', '0') == '1'
    out.append(Check('ROS_LOCALHOST_ONLY', not local, '1: chỉ thấy máy này' if local else 'tắt',
                     'unset ROS_LOCALHOST_ONLY (đang chặn kết nối tới robot)'))
    return out


HINTS = {
    '/scan': 'robot chưa bật / khác ROS_DOMAIN_ID hoặc RMW / khác mạng wifi',
    '/odom': 'robot chưa bật hoặc chưa kết nối',
    '/tf': 'robot chưa bật hoặc chưa kết nối',
    '/battery_state': 'Create 3 chưa kết nối với Raspberry Pi',
    '/map': 'chưa chạy SLAM (slam.launch.py) hoặc map server (navigation.launch.py)',
    'tf_map': 'SLAM chưa chạy, hoặc AMCL chưa có vị trí ban đầu (Robot ở trạm / '
              '2D Pose Estimate / initial_station:=)',
    CAMERA_TOPIC: 'camera OAK-D chưa chạy trên robot, hoặc topic khác: '
                  'ros2 run voice_person_perception camera_check. Robot đang trên dock: '
                  'cấu hình TB4 có power_saver: true thì OAK-D tự tắt ảnh khi sạc',
    '/asr_status': 'asr_node chưa chạy (perception.launch.py / demo.launch.py) hoặc micro lỗi',
    '/navigation/status': 'navigation_client chưa chạy (mission.launch.py / demo.launch.py)',
    'nav_action': 'Nav2 chưa chạy xong: ros2 launch robot_bringup navigation.launch.py map:=...',
    'wheels': 'bánh Create 3 đang bị khóa (đèn MTR tắt): tắt EStop trên menu màn hình robot '
              'hoặc ros2 service call <ns>/e_stop irobot_create_msgs/srv/EStop '
              '"{e_stop_on: false}"; đặt robot chạm sàn; vẫn tắt thì khởi động lại Create 3',
    'cmd_vel': 'không node nào nghe cmd_vel: Create 3 / republisher chưa nối (namespace đúng '
               'chưa? --ns), lệnh chạy sẽ không tới bánh',
}


def wheels_check(msg):
    """/wheel_status (irobot_create_msgs/WheelStatus): wheels_enabled."""
    if msg is None:
        return Check('Bánh xe (MTR)', True, 'không có tin /wheel_status', required=False)
    on = bool(getattr(msg, 'wheels_enabled', True))
    return Check('Bánh xe (MTR)', on, 'đang bật' if on else 'BỊ KHÓA (wheels_enabled: false)',
                 HINTS['wheels'])


def station_checks(path):
    """One check per station of destinations.yaml: it needs a pose on the map."""
    import yaml
    try:
        with open(os.path.expanduser(path), encoding='utf-8') as f:
            items = (yaml.safe_load(f) or {}).get('destinations') or []
    except (OSError, yaml.YAMLError, AttributeError) as exc:
        return [Check('File trạm', False, f'{path}: {exc}',
                      '--stations <destinations.yaml đã đánh dấu trạm>')]
    if not items:
        return [Check('File trạm', False, f'{path}: không có trạm nào',
                      'đánh dấu trạm trong cửa sổ trạm (station_marker_gui)')]
    out = []
    for item in items:
        sid = str(item.get('id', '?'))
        pose = item.get('pose') if isinstance(item, dict) else None
        ok = isinstance(pose, dict) and 'x' in pose and 'y' in pose
        detail = f"x={float(pose['x']):.2f} y={float(pose['y']):.2f}" if ok else 'chưa có vị trí'
        out.append(Check(f'Trạm {sid}', ok, detail,
                         'chọn trạm trong cửa sổ trạm rồi bấm Space / bấm trên map',
                         required=sid != 'S'))       # the dock S is optional
    return out


def battery_check(pct, stage):
    """Battery line; in the demo stage a low battery is a (non-blocking) warning."""
    if pct is None:
        return Check('/battery_state', True, 'có (không đọc được %)')
    ok = stage != 'demo' or pct >= DEMO_BATTERY_PCT
    return Check('/battery_state', ok, f'pin {pct:.0f}%',
                 f'dưới {DEMO_BATTERY_PCT}%: sạc trước khi demo', required=ok)


def summarize(checks):
    """(text, exit code): exit 1 when a required check failed."""
    lines, failed = [], 0
    for c in checks:
        mark = '✓' if c.ok else ('✗' if c.required else '!')
        line = f'{mark} {c.name:<22} {c.detail}'
        if not c.ok:
            failed += c.required
            if c.hint:
                line += f'\n    → {c.hint}'
        lines.append(line)
    lines.append('ĐẠT' if not failed else f'CHƯA ĐẠT: {failed} mục')
    return '\n'.join(lines), 1 if failed else 0


def ros_checks(stage, timeout, camera=CAMERA_TOPIC, ns=''):
    import rclpy

    from robot_bringup.robot_ns import listen_tf
    from robot_bringup.robot_ns import name as ns_name
    R = lambda topic: ns_name(ns, topic)  # noqa: E731
    from nav_msgs.msg import OccupancyGrid, Odometry
    from rclpy.qos import (DurabilityPolicy, QoSProfile, ReliabilityPolicy,
                           qos_profile_sensor_data)
    from sensor_msgs.msg import BatteryState, Image, LaserScan
    from std_msgs.msg import String
    from tf2_msgs.msg import TFMessage

    rclpy.init()
    node = rclpy.create_node('robot_check')
    got = {}

    def keep(topic):
        return lambda msg: got.setdefault(topic, msg)

    topics = [('/scan', LaserScan, qos_profile_sensor_data),
              ('/odom', Odometry, qos_profile_sensor_data),
              ('/tf', TFMessage, 10),
              ('/battery_state', BatteryState, qos_profile_sensor_data)]
    if stage != 'base':
        topics.append(('/map', OccupancyGrid,
                       QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                  reliability=ReliabilityPolicy.RELIABLE)))
    if stage == 'demo':
        topics += [(camera, Image, qos_profile_sensor_data),
                   ('/asr_status', String, 10),
                   ('/navigation/status', String, 10)]
    own = ('/asr_status', '/navigation/status')   # the project's own topics: no namespace
    for topic, kind, qos in topics:
        node.create_subscription(kind, topic if topic in own else R(topic), keep(topic), qos)
    dock = None
    try:
        from irobot_create_msgs.msg import DockStatus, WheelStatus
        node.create_subscription(DockStatus, R('/dock_status'), keep('/dock_status'),
                                 qos_profile_sensor_data)
        node.create_subscription(WheelStatus, R('/wheel_status'), keep('/wheel_status'),
                                 qos_profile_sensor_data)
        dock = True
    except ImportError:
        pass
    tf_buffer = None
    if stage != 'base':                  # mapping, navigation, demo
        from tf2_ros import Buffer
        tf_buffer = Buffer()
        listen_tf(tf_buffer, node, ns)

    end = time.time() + timeout
    while time.time() < end and len(got) < len(topics) + (2 if dock else 0):
        rclpy.spin_once(node, timeout_sec=0.1)

    checks = []
    for topic, _, _ in topics:
        msg = got.get(topic)
        detail = 'có' if msg is not None else f'không nhận được trong {timeout:.0f} s'
        if topic == '/battery_state' and msg is not None:
            pct = None
            if msg.percentage == msg.percentage and msg.percentage >= 0:   # NaN / -1: unknown
                pct = msg.percentage * 100 if msg.percentage <= 1.0 else msg.percentage
            checks.append(battery_check(pct, stage))
            continue
        if topic == '/map' and msg is not None:
            i = msg.info
            detail = f'{i.width}x{i.height} ô, {i.width * i.resolution:.1f} x ' \
                     f'{i.height * i.resolution:.1f} m'
        hint = HINTS.get(CAMERA_TOPIC if topic == camera else topic, '')
        checks.append(Check(topic if topic in own else R(topic), msg is not None, detail, hint))
    if dock:
        msg = got.get('/dock_status')
        checks.append(Check('/dock_status', True,
                            'không có tin' if msg is None else
                            ('đang trên dock: rời dock trước khi đi' if msg.is_docked
                             else 'không trên dock'), required=False))
        checks.append(wheels_check(got.get('/wheel_status')))
    # someone (Create 3 / its republisher) must listen to cmd_vel, else Nav2 drives nothing
    listeners = node.count_subscribers(R('/cmd_vel'))
    checks.append(Check(R('/cmd_vel'), listeners > 0, f'{listeners} node nghe', HINTS['cmd_vel'],
                        required=False))

    if tf_buffer is not None:
        from rclpy.time import Time
        ok, detail = False, 'không có'
        end = time.time() + timeout
        while time.time() < end and not ok:
            rclpy.spin_once(node, timeout_sec=0.1)
            try:
                t = tf_buffer.lookup_transform('map', 'base_link', Time())
                ok = True
                detail = f'x={t.transform.translation.x:.2f} y={t.transform.translation.y:.2f}'
            except Exception:
                pass
        checks.append(Check('TF map → base_link', ok, detail, HINTS['tf_map']))

    if stage in ('navigation', 'demo'):
        from lifecycle_msgs.srv import GetState
        for name in NAV_NODES:
            client = node.create_client(GetState, R(f'/{name}/get_state'))
            label, ok = 'không thấy node', False
            if client.wait_for_service(timeout_sec=1.0):
                future = client.call_async(GetState.Request())
                rclpy.spin_until_future_complete(node, future, timeout_sec=2.0)
                if future.result() is not None:
                    label = future.result().current_state.label
                    ok = label == 'active'
            checks.append(Check(f'{name}', ok, label,
                                'Nav2 chưa khởi động xong hoặc lỗi: xem terminal Nav2'))
        from nav2_msgs.action import NavigateToPose
        from rclpy.action import ActionClient
        client = ActionClient(node, NavigateToPose, R('/navigate_to_pose'))
        ok = client.wait_for_server(timeout_sec=timeout)
        checks.append(Check(R('/navigate_to_pose'), ok, 'sẵn sàng' if ok else 'không có',
                            HINTS['nav_action']))
    node.destroy_node()
    rclpy.shutdown()
    return checks


def main(argv=None):
    ap = argparse.ArgumentParser(description='Kiểm tra robot trước khi chạy')
    ap.add_argument('--stage', choices=STAGES, default='base')
    ap.add_argument('--timeout', type=float, default=3.0)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--camera', default=CAMERA_TOPIC,
                    help='topic ảnh màu (image_topic của demo.launch.py)')
    ap.add_argument('--ns', default='',
                    help='namespace của robot (vd. robot2); mặc định $ROBOT_NAMESPACE')
    ap.add_argument('--stations', default=None,
                    help='destinations.yaml: kiểm mọi trạm đã có vị trí (stage demo)')
    args = ap.parse_args(argv)
    checks = env_checks()
    if checks[0].ok:
        from robot_bringup.robot_ns import resolve
        ns = resolve(args.ns)
        if ns:
            checks.append(Check('Namespace robot', True, f'/{ns}', required=False))
        checks += ros_checks(args.stage, args.timeout, args.camera, ns)
    if args.stations:
        checks += station_checks(args.stations)
    elif args.stage == 'demo':
        checks.append(Check('File trạm', False, 'chưa đưa --stations',
                            '--stations <destinations.yaml> (file demo.launch.py dùng)'))
    text, code = summarize(checks)
    if args.json:
        print(json.dumps({'stage': args.stage, 'ok': code == 0,
                          'checks': [asdict(c) for c in checks]}, ensure_ascii=False, indent=1))
    else:
        print(f'Kiểm tra robot ({args.stage}):')
        print(text)
    return code


if __name__ == '__main__':
    sys.exit(main())
