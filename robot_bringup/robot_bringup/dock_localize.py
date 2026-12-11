"""Robot on its dock -> tell AMCL where it is, from the laser alone. Never moves the robot.

    ros2 run robot_bringup dock_localize --ros-args -p stations_file:=$DEST
    (demo.launch.py runs it by itself: localize_on_dock:=true, the default)

Replaces scripts/dinh_vi_tren_dock.sh of the team workspace, without its hard-coded map,
stations file, laser mounting, network settings and "same dock orientation" numbers:

- map: the /map AMCL uses (topic, transient local), not a file path;
- laser mounting: TF base_link -> the scan's frame;
- where to look: the docked pose saved last time on this map (~/.tb4_mission/
  dock_pose.json), else 0.35 m behind station S facing it (S from stations_file);
  if that window fails, a wide search (+-1.6 m around it, any heading);
- docked: /dock_status (Create 3), not the web API;
- accepted only if the scan fits the walls (>= min_ratio) and no clearly different pose
  fits about as well; then /initialpose once AMCL listens, and the pose is saved for next
  time. Otherwise nothing is sent and it says why (set the pose on the web / RViz).

    ros2 run robot_bringup dock_localize --ros-args -p save_current:=true
        robot docked and AMCL already right (e.g. after "Về sạc"): just save that pose.
"""

import math
import time

import numpy as np

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rclpy.time import Time

from robot_bringup import pose_search, robot_ns
from robot_bringup.pose_search import (load_saved, map_key, save, save_to_stations, station_s,
                                       stations_dock_pose)


def _yaw(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


class DockLocalize(Node):

    def __init__(self):
        super().__init__('dock_localize')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('stations_file', '')
        self.declare_parameter('min_ratio', 0.6)
        self.declare_parameter('window_m', 0.6)
        self.declare_parameter('window_deg', 30.0)
        self.declare_parameter('wide_m', 1.6)
        self.declare_parameter('require_docked', True)
        self.declare_parameter('save_current', False)
        self.declare_parameter('timeout_s', 90.0)
        # several scans while the robot stands still: more points, less noise, and a check
        # that each scan alone gives the same pose
        self.declare_parameter('scans', 5)
        self.declare_parameter('max_spread_cm', 4.0)
        self.declare_parameter('max_spread_deg', 1.5)
        # rays that cross a wall of the map on the way: a wrong map / wrong pose
        self.declare_parameter('max_through_wall', 0.15)
        self.declare_parameter('grid_points', 360)     # points for the grid search
        # also write the pose as dock_pose into the stations file (shared by the team)
        self.declare_parameter('save_to_stations', False)
        self.declare_parameter('base_frame', 'base_link')
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self.ns = robot_ns.resolve(get('robot_ns'))
        R = lambda topic: robot_ns.name(self.ns, topic)  # noqa: E731
        self.map, self.scan, self.docked, self.amcl = None, None, None, None
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from nav_msgs.msg import OccupancyGrid
        from sensor_msgs.msg import LaserScan
        self._PoseMsg = PoseWithCovarianceStamped
        self.create_subscription(OccupancyGrid, R('/map'), self._set('map'), latched)
        self.create_subscription(LaserScan, R('/scan'), self._set('scan'),
                                 qos_profile_sensor_data)
        self.create_subscription(PoseWithCovarianceStamped, R('/amcl_pose'),
                                 self._set('amcl'), latched)
        try:
            from irobot_create_msgs.msg import DockStatus
            self.create_subscription(DockStatus, R('/dock_status'),
                                     lambda m: setattr(self, 'docked', bool(m.is_docked)),
                                     qos_profile_sensor_data)
        except ImportError:
            self.get_logger().warn('Không có irobot_create_msgs: không kiểm tra được dock')
            self.docked = True
        self.pub = self.create_publisher(PoseWithCovarianceStamped, R('/initialpose'), 10)
        from tf2_ros import Buffer
        self.tf = Buffer()
        self.tf_listener = robot_ns.listen_tf(self.tf, self, self.ns)

    def _set(self, name):
        return lambda msg: setattr(self, name, msg)

    def wait(self, what, check, timeout):
        end = time.monotonic() + timeout
        while rclpy.ok() and not check():
            if time.monotonic() > end:
                raise RuntimeError(f'Hết {timeout:.0f} s mà chưa có {what}')
            rclpy.spin_once(self, timeout_sec=0.2)

    def laser_mount(self, frame):
        base = self.get_parameter('base_frame').value
        # spin while waiting: the static TF arrives through this node (R22.1)
        self.wait(f'TF {base} -> {frame}',
                  lambda: self.tf.can_transform(base, frame, Time()), 15.0)
        t = self.tf.lookup_transform(base, frame, Time())
        q = t.transform.rotation
        mirror = 1.0 - 2.0 * (q.x * q.x + q.y * q.y) < 0.0        # mounted upside down
        return t.transform.translation.x, t.transform.translation.y, _yaw(q), mirror

    def _save(self, key, pose, stations_file):
        save(key, pose)
        if self.get_parameter('save_to_stations').value and stations_file:
            save_to_stations(stations_file, pose)
            self.get_logger().info(f'Đã ghi dock_pose vào {stations_file}')

    def run(self):
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        log = self.get_logger()
        timeout = float(get('timeout_s'))
        self.wait('/map (Nav2/AMCL đã chạy chưa?)', lambda: self.map is not None, timeout)
        key = map_key(self.map.info, self.map.data)
        stations_file = get('stations_file') if get('stations_file') not in ('', 'auto') \
            else ''
        if get('require_docked'):
            self.wait('/dock_status', lambda: self.docked is not None, 20.0)
            if not self.docked:
                log.info('Robot không nằm trên dock: bỏ qua (đặt vị trí trên web / RViz)')
                return 1
        if get('save_current'):
            self.wait('/amcl_pose', lambda: self.amcl is not None, 10.0)
            p = self.amcl.pose.pose
            pose = (p.position.x, p.position.y, _yaw(p.orientation))
            self._save(key, pose, stations_file)
            log.info(f'Đã lưu vị trí trên dock theo AMCL: {pose[0]:.2f}, {pose[1]:.2f}, '
                     f'{math.degrees(pose[2]):.0f}°')
            return 0

        info = self.map.info
        field = pose_search.DistanceField.from_occupancy(
            self.map.data, info.width, info.height, info.resolution,
            (info.origin.position.x, info.origin.position.y))
        shared = stations_dock_pose(stations_file) if stations_file else None
        saved = load_saved(key)
        s = station_s(stations_file) if stations_file else None
        guesses = []
        if shared:
            guesses.append(('dock_pose trong file trạm', shared))
        if saved and (not shared or math.hypot(saved[0] - shared[0], saved[1] - shared[1]) > 0.05):
            guesses.append(('vị trí trên dock đã lưu trên máy này', saved))
        if s:
            guesses.append(('0,35 m sau trạm S', pose_search.dock_guess_from_station(*s)))
        if not guesses:
            log.error('Chưa có vị trí dock đã lưu, file trạm cũng không có S: đặt vị trí '
                      'trên web / RViz một lần rồi chạy lại với -p save_current:=true')
            return 1

        scans = []
        for _ in range(max(1, int(get('scans')))):
            self.scan = None
            self.wait('/scan mới', lambda: self.scan is not None, 30.0)
            scans.append(self.scan)
        mount = self.laser_mount(scans[0].header.frame_id)
        per_scan = [pose_search.scan_to_base(sc.ranges, sc.angle_min, sc.angle_increment,
                                             *mount, range_min=sc.range_min,
                                             range_max=sc.range_max) for sc in scans]
        pts = np.vstack(per_scan)
        # the grid only needs a few hundred points spread around (R22.3): from one scan,
        # evenly by angle; all the points are used to refine
        n = int(get('grid_points'))
        first = per_scan[0]
        pts_grid = first[np.linspace(0, len(first) - 1, min(n, len(first))).astype(int)] \
            if len(first) else first
        if len(per_scan[0]) < 50:
            log.error(f'Quá ít tia laser ({len(pts)}) để định vị')
            return 1
        min_ratio = float(get('min_ratio'))
        fit, used = None, None
        for name, center in guesses:
            for xy, yaw in ((float(get('window_m')), math.radians(float(get('window_deg')))),
                            (float(get('wide_m')), math.pi)):
                f = pose_search.search(field, pts_grid, center, xy=xy, yaw=yaw,
                                       xy_step=0.05 if xy < 1 else 0.1,
                                       yaw_step=math.radians(2 if yaw < math.pi else 4))
                log.info(f'Thử quanh {name} ±{xy:.1f} m: ({f.pose[0]:.2f}, {f.pose[1]:.2f}, '
                         f'{math.degrees(f.pose[2]):.0f}°) khớp {f.ratio:.0%}'
                         + ('' if f.unique else ', CÓ CHỖ KHÁC KHỚP GẦN BẰNG'))
                if f.ratio >= min_ratio and f.unique and f.free:
                    fit, used = f, name
                    break
            if fit:
                break
        if fit is None:
            log.error(f'Chưa chắc vị trí (cần khớp ≥ {min_ratio:.0%} và chỉ một chỗ khớp): '
                      'không gửi /initialpose. Đặt vị trí trên web / RViz.')
            return 1
        # sharpen with every point, then each scan on its own must agree
        sharp, rms = pose_search.refine(field, pts, fit.pose)
        moved = math.hypot(sharp[0] - fit.pose[0], sharp[1] - fit.pose[1])
        turned = abs(math.atan2(math.sin(sharp[2] - fit.pose[2]),
                                math.cos(sharp[2] - fit.pose[2])))
        if rms is None or moved > 0.1 or turned > 0.1 or not field.free_at(sharp[0], sharp[1]):
            log.error('Tinh chỉnh không ổn định (ít điểm gần tường, hoặc bị kéo xa / vào ô '
                      'không trống): không gửi')        # R22.2
            return 1
        each = [pose_search.refine(field, p, sharp)[0] for p in per_scan if len(p) >= 50]
        if len(each) < 2 and len(scans) >= 2:
            log.error(f'Chỉ {len(each)} lần quét đủ điểm: không so được các lần quét với '
                      'nhau, không gửi')                 # R22.2
            return 1
        spread_cm = 100 * max((math.hypot(e[0] - sharp[0], e[1] - sharp[1]) for e in each),
                              default=0.0)
        spread_deg = math.degrees(max((abs(math.atan2(math.sin(e[2] - sharp[2]),
                                                      math.cos(e[2] - sharp[2])))
                                       for e in each), default=0.0))
        log.info(f'Tinh chỉnh với {len(pts)} điểm laser từ {len(scans)} lần quét: '
                 f'sai số trung bình tới tường {100 * (rms or 0):.1f} cm; các lần quét lệch '
                 f'nhau tối đa {spread_cm:.1f} cm, {spread_deg:.1f}°')
        if spread_cm > float(get('max_spread_cm')) or \
                spread_deg > float(get('max_spread_deg')):
            log.error('Các lần quét cho vị trí khác nhau (robot đang bị đẩy? có người đi '
                      'qua?): không gửi. Chạy lại khi xung quanh yên.')
            return 1
        fit.pose = sharp
        fit.ratio = pose_search.ratio_at(field, pts, sharp)
        crossing = pose_search.through_wall_ratio(field, pts, sharp)
        log.info(f'Khớp tường {fit.ratio:.0%}, tia xuyên tường {crossing:.0%}')
        if fit.ratio < min_ratio:                        # R22.2
            log.error(f'Sau tinh chỉnh chỉ khớp {fit.ratio:.0%} < {min_ratio:.0%}: không gửi')
            return 1
        if crossing > float(get('max_through_wall')):
            log.error(f'{crossing:.0%} tia laser đi xuyên tường của map (nhầm map hoặc sai '
                      'chỗ): không gửi')
            return 1
        if get('require_docked') and not self.docked:
            log.error('Robot vừa rời dock trong lúc dò: không gửi')
            return 1
        self.wait('AMCL nghe /initialpose', lambda: self.pub.get_subscription_count() > 0, 30.0)
        x, y, yaw = fit.pose
        msg = self._PoseMsg()
        msg.header.frame_id = 'map'
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        msg.pose.pose.orientation.z = math.sin(yaw / 2)
        msg.pose.pose.orientation.w = math.cos(yaw / 2)
        msg.pose.covariance[0] = msg.pose.covariance[7] = 0.05 ** 2
        msg.pose.covariance[35] = math.radians(3) ** 2
        for _ in range(3):
            self.pub.publish(msg)
            rclpy.spin_once(self, timeout_sec=0.3)
        self._save(key, fit.pose, stations_file)
        log.info(f'Đã đặt vị trí trên dock (từ {used}): x={x:.3f} y={y:.3f} '
                 f'hướng {math.degrees(yaw):.1f}°, khớp tường {fit.ratio:.0%}. Không di chuyển.')
        return 0


def main(args=None):
    rclpy.init(args=args)
    node = DockLocalize()
    code = 1
    try:
        code = node.run()
    except RuntimeError as exc:
        node.get_logger().error(str(exc))
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return code


if __name__ == '__main__':
    main()
