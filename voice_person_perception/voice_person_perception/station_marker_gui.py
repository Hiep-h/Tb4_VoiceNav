"""Window to mark the delivery stations on the map (replaces typing in waypoint_marker).

    ros2 run voice_person_perception station_marker_gui --ros-args \\
        -p file:=$DEST -p map_name:=lab

Works while mapping (slam.launch.py) or on a saved map (localization.launch.py):
it shows the live /map, the robot (TF map -> base_link) and the stations.

- Click a station row (or press A-D) to select it.
- "Lưu vị trí robot" / Space: the robot's current pose becomes the station.
- "Chọn trên map" / P, then click on the map: the station goes there; drag
  while clicking to set the direction the robot should face.
- "Xóa vị trí" / Delete: remove the station's pose (the station stays).
- "Lưu map" / M: runs map_saver_cli to <maps_dir>/<map_name>(.yaml/.pgm).
- Q / Esc: quit. destinations.yaml is saved after every change.

Running the robot from the same window (robot_modes.py, robot_bringup):
- "Vẽ map" / 1: starts SLAM.
- "Chạy Nav2" / 2: saves the map, stops SLAM, starts AMCL + Nav2 (slowed down) on
  that map and tells AMCL where the robot is (its pose on the map just drawn) - no
  RViz needed. Without SLAM it uses <maps_dir>/<map_name>.yaml.
- "Ở trạm" / I: the robot stands at the selected station (AMCL initial pose).
- "Đặt robot" / R: click where the robot is on the map, drag for its heading (like
  RViz 2D Pose Estimate). Nav2 started again on the same map: the robot's last known
  pose (~/.ros/robot_bringup/last_pose.json) is sent to AMCL by itself.
- "tự dò vị trí" / L: global localization: AMCL guesses everywhere, the robot turns slowly
  on the spot (Nav2 Spin) until it is sure where it is, or says it is not sure.
- "dò quanh trạm" / T: the same, but only around the selected station (any heading, ~1.6 m):
  for walls that look alike in several places. The robot only has to be near the station.
- K: save the robot's pose as the charging station S (added if missing). Done by itself
  when the robot leaves the dock (/dock_status): the first time, or while drawing the
  map; later, leaving the dock before Nav2 knows where the robot is puts it at S.
- Stations closer than 0.4 m to a wall (or off the free floor) are flagged in red.
- "Đi thử tới" / G: drive to the selected station with Nav2 (G again cancels).
- "Dừng" / 0: stops what this window started. Quitting stops it too.
"""

import json
import math
import os
import subprocess
import threading
import time

import cv2
import numpy as np
import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped
from nav_msgs.msg import OccupancyGrid
from sensor_msgs.msg import BatteryState, LaserScan
from rclpy.node import Node
from rclpy.qos import (DurabilityPolicy, QoSProfile, ReliabilityPolicy,
                       qos_profile_sensor_data)
from rclpy.time import Time

from voice_person_perception import gui_render as gr
from voice_person_perception import robot_modes as rm
from voice_person_perception import station_gui as sg
from voice_person_perception import waypoints as wp
from voice_person_perception.dock_watch import DockWatcher
from voice_person_perception.fileio import atomic_write, shutdown, sigterm_as_ctrl_c
from voice_person_perception import scan_match as smatch
from voice_person_perception.global_localize import (NEAR_SETTLE_S, NEAR_STD_XY,
                                                     GlobalLocalizer, near_covariance,
                                                     std_from_covariance)
from voice_person_perception.localize_runner import amcl_listens
from voice_person_perception import robot_ns

WINDOW = 'TB4 - danh dau tram'


class StationMarkerGui(Node):

    def __init__(self):
        super().__init__('station_marker_gui')
        self.declare_parameter('file', '')
        self.declare_parameter('map_name', 'lab')
        self.declare_parameter('maps_dir', '~/maps')
        self.declare_parameter('map_topic', '/map')
        self.declare_parameter('map_frame', 'map')
        self.declare_parameter('base_frame', 'base_link')
        self.declare_parameter('max_tf_age_s', 2.0)
        self.declare_parameter('max_speed', 0.15)     # Nav2 started from this window
        self.declare_parameter('max_turn', 0.5)
        # TurtleBot 4 started with namespace:=/robot2: '' = $ROBOT_NAMESPACE, 'none' = none
        self.declare_parameter('robot_ns', '')
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self.path = get('file')
        if not self.path:
            raise RuntimeError('Thiếu -p file:=<destinations.yaml trong thư mục src>')
        self.map_name = get('map_name')
        self.maps_dir = os.path.expanduser(get('maps_dir'))
        self.map_frame, self.base_frame = get('map_frame'), get('base_frame')
        self.max_age = float(get('max_tf_age_s'))
        self.ns = robot_ns.resolve(get('robot_ns'))
        R = self._rn = lambda topic: robot_ns.name(self.ns, topic)  # noqa: E731

        self.data = wp.load(self.path)
        if self.map_name:
            self.data['map'] = self.map_name
        self.data['frame'] = self.map_frame
        ids = [d['id'] for d in self.data['destinations']]
        self.selected = next((d['id'] for d in self.data['destinations']
                              if 'pose' not in d), ids[0] if ids else None)
        self.pick_mode = False   # False | 'station' | 'robot'
        self._auto_pose = None
        self.drag_start = None   # world point where the mouse went down (pick mode)
        self.drag_now = None
        self.message, self.message_colour = 'Chọn một trạm, lái robot tới đó rồi bấm Lưu.', gr.DARK
        self.saving_map = False

        self.lock = threading.Lock()
        self.grid = None         # latest OccupancyGrid
        self.grid_version = 0
        self._mapview = None
        self._mapview_version = -1

        from tf2_ros import Buffer
        self.tf_buffer = Buffer()
        self.tf_listener = robot_ns.listen_tf(self.tf_buffer, self, self.ns)
        qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                         reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(OccupancyGrid, R(get('map_topic')), self._on_map, qos)
        # Create 3 battery: shown in the header, warning before a long trip
        self.battery = None                  # (percent, charging, monotonic time)
        self._battery_warned = False
        self.create_subscription(BatteryState, R('/battery_state'), self._on_battery,
                                 qos_profile_sensor_data)
        # Create 3 dock: leaving it saves the charging station S / puts the robot there
        self.dock_watch = DockWatcher()
        self.is_docked = None
        self._go_home = False                # robot is at S: tell AMCL when Nav2 is up
        try:
            from irobot_create_msgs.msg import DockStatus
            self.create_subscription(DockStatus, R('/dock_status'), self._on_dock_status,
                                     qos_profile_sensor_data)
        except ImportError:                  # no irobot_create_msgs: no dock features
            self.get_logger().info('Không có irobot_create_msgs: bỏ qua theo dõi dock')
        self.get_logger().info(f'File trạm: {self.path}')

        # running SLAM / Nav2 from this window
        self.modes = rm.RobotModes(max_speed=float(get('max_speed')),
                                   max_turn=float(get('max_turn')), ns=self.ns)
        self._shown_state = self.modes.state
        self._graph = set()
        self._graph_at = 0.0
        self.initial_pub = self.create_publisher(PoseWithCovarianceStamped, R('/initialpose'),
                                                 10)
        self.nav_client = None
        try:
            from nav2_msgs.action import NavigateToPose
            from rclpy.action import ActionClient
            self._NavigateToPose = NavigateToPose
            self.nav_client = ActionClient(self, NavigateToPose, R('/navigate_to_pose'))
        except ImportError:
            self.get_logger().warn('Không có nav2_msgs: tắt nút "Đi thử tới"')
        self.goal_handle = None
        self.goal_station = None
        self.goal_left = None
        # L: find the robot on the map by itself (AMCL global localization + turning)
        self.glocal = GlobalLocalizer()
        self._glocal_lock = threading.RLock()
        self._spin_seq = 0
        self._reinit_seq = 0                     # only the newest L's reinit answer counts
        self._spin_live = None                   # seq of the Spin goal we still want
        self._near = None                        # T: (x, y, yaw, station) searched around
        self._near_due = None                    # (time, reinit seq): AMCL took /initialpose
        self._spin_client = self._spin_handle = None
        try:
            from nav2_msgs.action import Spin
            from rclpy.action import ActionClient
            self._Spin = Spin
            self._spin_client = ActionClient(self, Spin, R('/spin'))
        except ImportError:
            pass
        # /scan drawn on the map + how well it fits the walls (checks L and remembered poses)
        self._scan = None
        self.create_subscription(LaserScan, R('/scan'), self._on_scan, qos_profile_sensor_data)
        self._field = self._field_view = None
        self._overlay = (None, None)             # (map points, match ratio)
        self._overlay_t = 0.0
        self._initial_check = False              # modes.initial_pose is a guess: check it
        self.pose_check = smatch.PoseCheck()
        # AMCL services for L, made now so discovery is done before L needs them
        from std_srvs.srv import Empty
        self._global_cli = self.create_client(Empty, R('/reinitialize_global_localization'))
        self._nomotion_cli = self.create_client(Empty, R('/request_nomotion_update'))
        # after the robot was placed again (I, R, L, S, last pose): forget the obstacles
        # marked while AMCL had it in the wrong place ("phantom obstacles")
        self._clear_clients, self._clear_due = [], None
        self.nav2_state = None          # bt_navigator lifecycle label, None = unknown
        try:
            from nav2_msgs.srv import ClearEntireCostmap
            self._clear_clients = [
                (self.create_client(ClearEntireCostmap, R(name)), ClearEntireCostmap)
                for name in ('/global_costmap/clear_entirely_global_costmap',
                             '/local_costmap/clear_entirely_local_costmap')]
        except ImportError:
            pass
        self.create_subscription(PoseWithCovarianceStamped, R('/amcl_pose'), self._on_amcl_pose,
                                 QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                            reliability=ReliabilityPolicy.RELIABLE))

    # ---- ROS callbacks (executor thread)

    def _on_map(self, msg):
        with self.lock:
            self.grid = msg
            self.grid_version += 1

    def _on_scan(self, msg):
        with self.lock:
            self._scan = (msg, time.monotonic())

    # ---- state

    def scan_overlay(self, view):
        """(Nx2 map points of the latest /scan, share of them on a map wall, fresh) at the
        pose AMCL/SLAM gives now; points/ratio None without a new scan, a map or the TF.
        Worked out at most every 0.4 s and only for a /scan message not used yet (the
        window redraws at ~12 Hz); fresh is True only on the call that worked it out, so
        L and the pose check never count one scan twice."""
        now = time.monotonic()
        if now - self._overlay_t < 0.4:
            return (*self._overlay, False)
        self._overlay_t = now
        with self.lock:
            scan = self._scan
        if scan is None or now - scan[1] > 2.0 or not isinstance(view, gr.MapView) \
                or not self.nav_running():
            self._overlay = (None, None)             # lost /scan, Nav2 off: dots go away
            return (*self._overlay, False)
        if scan[0] is getattr(self, '_overlay_msg', None):
            return (*self._overlay, False)           # same /scan as last time
        self._overlay = (None, None)
        msg = scan[0]
        try:
            tf = self.tf_buffer.lookup_transform(self.map_frame, msg.header.frame_id, Time())
        except Exception:
            return (*self._overlay, False)
        self._overlay_msg = msg
        if self._field_view is not view:             # new /map or map file
            self._field = smatch.WallField(view.grey, view.res, view.origin)
            self._field_view = view
        t, q = tf.transform.translation, tf.transform.rotation
        x, y, yaw, mirror = smatch.laser_pose_from_tf(t.x, t.y, q.x, q.y, q.z, q.w)
        pts = smatch.scan_points(msg.ranges, msg.angle_min, msg.angle_increment, (x, y, yaw),
                                 msg.range_min, msg.range_max, mirror=mirror)
        self._overlay = (pts, self._field.match(pts))
        return (*self._overlay, True)

    def check_match(self, view):
        """Feed the scan match to L and to the check of a pose the program gave AMCL."""
        pts, ratio, fresh = self.scan_overlay(view)
        if not fresh:
            return pts, ratio
        now = time.monotonic()
        with self._glocal_lock:
            self.glocal.on_match(now, ratio)
        verdict = self.pose_check.update(now, ratio)
        if verdict and verdict[0] == 'bad':
            self.say(f'Vị trí robot có vẻ sai: tia laser chỉ khớp {verdict[1]:.0%} tường '
                     '(robot bị dời chỗ?). Bấm L để tự dò, hoặc chọn trạm bấm I / bấm R.',
                     gr.AMBER)
        return pts, ratio

    def robot_pose(self):
        """(x, y, yaw) or None, and the reason when None."""
        try:
            tf = self.tf_buffer.lookup_transform(self.map_frame, self.base_frame, Time())
        except Exception:
            return None, 'Chưa có vị trí robot: SLAM/AMCL đã chạy chưa? (localization cần ' \
                         '2D Pose Estimate)'
        age = (self.get_clock().now() - Time.from_msg(tf.header.stamp)).nanoseconds * 1e-9
        if age > self.max_age:
            return None, f'Vị trí robot cũ {age:.1f} s: SLAM/AMCL có đang chạy không?'
        t, q = tf.transform.translation, tf.transform.rotation
        return (t.x, t.y, wp.yaw_from_quaternion(q.x, q.y, q.z, q.w)), None

    def mapview(self):
        with self.lock:
            grid, version = self.grid, self.grid_version
        self._has_map = True              # a real map (live /map or the saved file)
        if grid is None:
            view = self.file_mapview()
            if view is not None:
                return view
            self._has_map = False             # only an empty grid around the stations
            robot, _ = self.robot_pose()
            return gr.plan_view(self.data['destinations'], robot, max_w=sg.MAP_W,
                                max_h=sg.PANEL_H - 34)
        if version != self._mapview_version:
            info = grid.info
            img = sg.occupancy_to_image(grid.data, info.width, info.height)
            self._mapview = gr.MapView(img, info.resolution,
                                       (info.origin.position.x, info.origin.position.y),
                                       max_w=sg.MAP_W, max_h=sg.PANEL_H - 34)
            self._mapview_version = version
        return self._mapview

    def file_mapview(self):
        """The saved map file, shown until /map arrives (Nav2 still starting, or not
        running yet), so stations can be checked on the map right away."""
        if self.modes.state == rm.MAPPING:
            return None                              # SLAM draws a new map
        path = getattr(self.modes, 'map_yaml', None) or self.map_target() + '.yaml'
        try:
            key = (path, os.path.getmtime(path))
        except OSError:
            return None
        if getattr(self, '_file_view_key', None) != key:
            self._file_view_key, self._file_view = key, None
            try:
                from PIL import Image
                from voice_person_perception import map_clean as mc
                meta, img = mc.load_map(path)
                free, occ = mc.classify(img, int(meta.get('negate', 0)),
                                        float(meta.get('occupied_thresh', 0.65)),
                                        float(meta.get('free_thresh', 0.196)))
                grey = np.full(img.shape, mc.UNKNOWN, dtype=np.uint8)
                grey[free], grey[occ] = mc.FREE, mc.OCCUPIED
                origin = meta.get('origin', [0.0, 0.0, 0.0])
                self._file_view = gr.MapView(Image.fromarray(grey, mode='L'),
                                             float(meta['resolution']),
                                             (float(origin[0]), float(origin[1])),
                                             max_w=sg.MAP_W, max_h=sg.PANEL_H - 34)
            except Exception as exc:                 # bad yaml / missing pgm
                self.get_logger().warn(f'Không đọc được map {path}: {exc}',
                                       throttle_duration_sec=10.0)
        return self._file_view

    def say(self, text, colour=gr.DARK):
        self.message, self.message_colour = text, colour
        self.get_logger().info(text)

    # ---- actions

    def select(self, station_id):
        if wp.find(self.data, station_id) is not None:
            self.selected = station_id
            self.pick_mode = False
            self.say(f'Đang chọn trạm {station_id}.')

    def set_pose(self, x, y, yaw, how):
        if not self.selected:
            return
        wp.upsert(self.data, self.selected, pose=wp.make_pose(x, y, yaw))
        try:
            wp.save(self.path, self.data)
        except OSError as exc:
            self.say(f'Không ghi được file: {exc}', gr.RED)
            return
        warn = self.station_warning(self.selected)
        if warn:
            self.say(f'Đã lưu, NHƯNG: {warn}', gr.RED)
        else:
            self.say(f'Đã lưu trạm {self.selected} ({how}): x={x:.2f} y={y:.2f} '
                     f'hướng {math.degrees(yaw):.0f}°', gr.GREEN)
        todo = wp.missing_pose(self.data)
        if todo:
            self.selected = todo[0]  # move on to the next unmarked station

    DOCK_ID = 'S'
    DOCK_ALIASES = ['trạm sạc', 'chỗ sạc', 'điểm sạc', 'dock']

    def mark_dock(self, pose=None):
        """K: save the robot's pose as the charging station S (adds S if missing).
        Stand the robot just in front of the dock (after /undock it is there by itself),
        facing away from it; Nav2 drives to S, Create 3's /dock does the last part.
        Also done by itself when the robot leaves the dock (see on_undocked)."""
        robot, why = (pose, '') if pose is not None else self.robot_pose()
        if robot is None:
            self.say(why, gr.RED)
            return
        added = wp.upsert(self.data, self.DOCK_ID, name='trạm sạc',
                          aliases=self.DOCK_ALIASES) == 'added'
        self.selected = self.DOCK_ID
        self.set_pose(*robot, how='trạm sạc, vị trí robot')
        self.selected = self.DOCK_ID
        if added and self.message_colour != gr.RED:   # keep a write error / wall warning
            self.say(f'Đã thêm trạm sạc S tại x={robot[0]:.2f} y={robot[1]:.2f}. Chạy demo với '
                     'dock_station:=S initial_station:=S.', gr.GREEN)

    def save_robot_pose(self):
        robot, why = self.robot_pose()
        if robot is None:
            self.say(why, gr.RED)
            return
        self.set_pose(*robot, how='vị trí robot')

    def clear_pose(self):
        item = wp.find(self.data, self.selected) if self.selected else None
        if not item or 'pose' not in item:
            self.say('Trạm này chưa có vị trí.', gr.GREY)
            return
        del item['pose']
        wp.save(self.path, self.data)
        self.say(f'Đã xóa vị trí trạm {self.selected}.', gr.AMBER)

    def station_warning(self, sid):
        """Too close to a wall / not on free floor on the current map, or None."""
        item = wp.find(self.data, sid)
        view = self.mapview()
        if not item or 'pose' not in item or not hasattr(view, 'grey'):
            return None
        return sg.clearance_warning(sid, view, item['pose'])

    def check_all_stations(self):
        """Once per map: warn about stations Nav2 will struggle to reach."""
        view = self.view
        if not hasattr(view, 'grey') or view is getattr(self, '_checked_view', None) \
                or self.display_mode()[0] in (rm.MAPPING, rm.SWITCHING):
            return                               # the map still grows while drawing
        self._checked_view = view
        warns = [w for w in (self.station_warning(d['id'])
                             for d in self.data['destinations']) if w]
        if warns:
            self.say(warns[0] + (f' (+{len(warns) - 1} trạm khác, xem log)'
                                 if len(warns) > 1 else ''), gr.RED)
            for w in warns[1:]:
                self.get_logger().warn(w)

    def _on_amcl_pose(self, msg):
        std_xy, std_yaw = std_from_covariance(list(msg.pose.covariance))
        with self._glocal_lock:
            self.glocal.on_pose(time.monotonic(), std_xy, std_yaw)

    def global_localize(self, around=False):
        """L: find the robot on the map by itself. AMCL spreads its guesses over the whole
        map, the robot turns slowly on the spot (Nav2 Spin, checks obstacles) until the
        guesses collapse onto one place. L (or T) again stops.
        around (T): guesses only around the selected station, any heading: walls that look
        alike elsewhere on the map are never considered."""
        if self.glocal.active:
            self.stop_glocal('Đã dừng tự dò vị trí.')
            return
        near = None
        if around:
            item = wp.find(self.data, self.selected) if self.selected else None
            if not item or 'pose' not in item:
                self.say('T: chọn trạm robot đang ở gần (trạm đã có vị trí) rồi bấm T.', gr.RED)
                return
            p = item['pose']
            near = (float(p['x']), float(p['y']), float(p.get('yaw', 0.0)), self.selected)
        if not self.nav_running():
            self.say('Chỉ dùng khi AMCL/Nav2 đang chạy (nút Chạy Nav2).', gr.RED)
            return
        if self.docked_now():
            self.say('Robot đang trên dock: cho rời dock trước (/undock), rồi bấm L. Rời dock '
                     'xong mà đã có trạm sạc S thì robot tự được đặt ở S.', gr.RED)
            return
        if self.goal_handle is not None or self.goal_station is not None:
            self.say('Robot đang đi: hủy đường đi (G) trước khi tự dò.', gr.RED)
            return
        if near is None and not self._global_cli.service_is_ready():
            self.say('AMCL chưa sẵn sàng (/reinitialize_global_localization): đợi chút rồi '
                     'bấm lại.', gr.RED)
            return
        if near is not None and not amcl_listens(self.initial_pub):
            self.say('AMCL chưa sẵn sàng (không ai nghe /initialpose): đợi chút rồi bấm '
                     'lại.', gr.RED)
            return
        self._auto_done, self._go_home = True, False
        self.pose_check.disarm()                 # L checks the match itself
        if self.modes.state in (rm.NAV_STARTING, rm.NAV_READY):
            self.modes.initial_pose = None       # do not pull it back to an old guess
        where = f' quanh trạm {near[3]} (~{2 * NEAR_STD_XY:.1f} m, mọi hướng)'.replace(
            '.', ',') if near else ''
        self.say(f'Đang tự dò vị trí{where}: robot xoay chậm tại chỗ (tối đa 2 vòng). Để chỗ '
                 'quanh robot trống.', gr.BLUE)
        with self._glocal_lock:
            self._near, self._near_due = near, None
            actions = self.glocal.start(time.monotonic())
        self._do_glocal(actions)

    def stop_glocal(self, message=None):
        """Stop "find myself" (L again, another mode, a goal, I/R, quitting)."""
        with self._glocal_lock:
            self._near_due = None
            actions = self.glocal.cancel()
        self._do_glocal(actions)
        if message and actions is not None:
            self.say(message, gr.AMBER)

    def _do_glocal(self, actions):
        for action in actions:
            if action == 'nomotion':             # robot still: update from this scan
                from std_srvs.srv import Empty
                if self._nomotion_cli.service_is_ready():
                    self._nomotion_cli.call_async(Empty.Request())
            elif action == 'reinit':
                from std_srvs.srv import Empty
                with self._glocal_lock:
                    self._reinit_seq += 1
                    rseq = self._reinit_seq
                    near = self._near
                if near is not None:                 # T: guesses only around the station
                    self.send_near_pose(near)
                    with self._glocal_lock:
                        self._near_due = (time.monotonic() + NEAR_SETTLE_S, rseq)
                    continue
                future = self._global_cli.call_async(Empty.Request())

                def reinit_done(fut, rseq=rseq):
                    try:
                        ok = fut.result() is not None
                    except Exception:  # noqa: BLE001 - AMCL gone
                        ok = False
                    with self._glocal_lock:
                        if rseq != self._reinit_seq:     # answer to an older L: ignore
                            return
                        follow = self.glocal.on_reinit_done(time.monotonic(), ok)
                    self._do_glocal(follow)
                future.add_done_callback(reinit_done)
            elif action == 'spin':
                self._send_spin()
            elif action == 'cancel_spin':
                with self._glocal_lock:
                    self._spin_live = None           # any late accept cancels itself
                    handle, self._spin_handle = self._spin_handle, None
                if handle is not None:
                    handle.cancel_goal_async()
            elif action == 'done_ok':
                self.clear_costmaps()
                self.say('Đã tự định vị: kiểm tra chấm robot trên map đúng chỗ, rồi chọn trạm '
                         'bấm G.', gr.GREEN)
            elif action == 'done_unsure':
                std = self.glocal.last_std
                why = f' (sai số ~{std[0]:.1f} m)' if std else ''
                self.say('Chưa chắc vị trí' + why + ': chỗ này giống nhiều chỗ khác trên map. '
                         + self._retry_hint(), gr.AMBER)
            elif action == 'done_mismatch':
                m = self.glocal.last_match or 0.0
                self.say(f'AMCL chắc một chỗ nhưng tia laser chỉ khớp {m:.0%} tường: có thể '
                         'nhầm sang chỗ giống nhau. ' + self._retry_hint(), gr.AMBER)
            elif action == 'done_blocked':
                self.say('Không xoay được (vật cản quá gần robot): dời robot ra chỗ thoáng '
                         'rồi bấm L lại, hoặc chỉ bằng R.', gr.RED)
            elif action == 'done_failed':
                self.say('AMCL không trả lời lệnh tự dò: kiểm tra Nav2/AMCL rồi bấm L lại, '
                         'hoặc chỉ bằng R.', gr.RED)

    def _retry_hint(self):
        with self._glocal_lock:
            near = self._near
        if near is not None:
            return (f'Đã dò quanh trạm {near[3]}: robot có thật ở gần trạm đó không? Đặt '
                    'robot gần trạm hơn rồi bấm T lại, hoặc chỉ bằng R.')
        return ('Đặt robot gần một trạm, chọn trạm đó rồi bấm T (dò quanh trạm); hoặc lái '
                'tới gần góc rẽ / cửa rồi bấm L lại; hoặc chỉ bằng R.')

    def send_near_pose(self, near):
        """T: /initialpose at the station with a wide spread (any heading)."""
        x, y, yaw, _ = near
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = self.map_frame
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        _, _, qz, qw = wp.quaternion_from_yaw(yaw)
        msg.pose.pose.orientation.z, msg.pose.pose.orientation.w = qz, qw
        msg.pose.covariance = near_covariance()
        self.initial_pub.publish(msg)

    def clear_costmaps(self):
        self._clear_due = None
        for client, kind in self._clear_clients:
            if client.service_is_ready():
                client.call_async(kind.Request())

    def _send_spin(self):
        if self._spin_client is None or not self._spin_client.server_is_ready():
            with self._glocal_lock:
                self.glocal.cancel()
            self.say('Không có Nav2 Spin (/spin): lái robot xoay chậm một vòng bằng tay, '
                     'AMCL vẫn đang dò; hoặc chỉ bằng R.', gr.AMBER)
            return
        goal = self._Spin.Goal()
        goal.target_yaw = 2.0 * math.pi              # one full turn, slowly (max_turn)
        try:
            goal.time_allowance.sec = 60
        except AttributeError:
            pass
        with self._glocal_lock:
            if not self.glocal.active:           # stopped between reinit and here
                return
            self._spin_seq += 1
            seq = self._spin_live = self._spin_seq
            future = self._spin_client.send_goal_async(goal)

        def accepted(fut):
            handle = fut.result()
            if handle is None or not handle.accepted:
                self._spin_result(seq, False)
                return
            with self._glocal_lock:
                stale = seq != self._spin_live or not self.glocal.active
                if not stale:
                    self._spin_handle = handle
            if stale:                              # cancelled before Nav2 accepted it
                handle.cancel_goal_async()
                return
            handle.get_result_async().add_done_callback(
                lambda f: self._spin_result(seq, getattr(f.result(), 'status', 0) == 4))
        future.add_done_callback(accepted)

    def _spin_result(self, seq, ok):
        # executor thread: the GUI thread ticks the same localizer
        with self._glocal_lock:
            if seq != self._spin_live:
                return                             # an old, cancelled turn
            self._spin_live = self._spin_handle = None
            actions = self.glocal.on_spin_done(time.monotonic(), ok)
        self._do_glocal(actions)

    def _on_battery(self, msg):
        pct = msg.percentage
        if pct != pct or pct < 0:            # NaN / -1: unknown
            return
        pct = pct * 100.0 if pct <= 1.0 else pct
        charging = msg.power_supply_status == BatteryState.POWER_SUPPLY_STATUS_CHARGING
        self.battery = (pct, charging, time.monotonic())
        if pct < sg.BATTERY_LOW and not charging and not self._battery_warned:
            self._battery_warned = True
            self.say(f'Pin yếu {pct:.0f}%: cho robot về dock sạc trước khi đi tiếp.', gr.RED)
        elif pct >= sg.BATTERY_LOW + 5 or charging:
            self._battery_warned = False

    def _on_dock_status(self, msg):
        self.is_docked = bool(msg.is_docked)

    def docked_now(self):
        """True / False from Create 3's /dock_status, None without it. Not guessed from
        "charging": a full battery stops charging while the robot is still on the dock."""
        return self.is_docked

    def on_undocked(self, event, pose):
        """The robot has just left the dock and stopped in front of it."""
        dock = wp.find(self.data, self.DOCK_ID)
        if event == 'settled':
            mapping = self.display_mode()[0] == rm.MAPPING
            if dock is None or 'pose' not in dock or mapping:
                # first time, or drawing the map (SLAM knows exactly where it is)
                self.mark_dock(pose)
            else:
                self.say('Robot đã rời dock, đang ở trạm sạc S.', gr.BLUE)
            return
        # no map pose yet: it is standing at S, use that as its start ("gốc")
        if dock is not None and 'pose' in dock:
            self._go_home, self._home_tries = True, 0
            self.say('Robot đã rời dock: đặt vị trí robot ở trạm sạc S '
                     '(khi Nav2 chạy).', gr.BLUE)
        else:
            self.say('Robot đã rời dock nhưng chưa có vị trí trên map: bấm Chạy Nav2, '
                     'báo vị trí (I/R) rồi bấm K để lưu trạm sạc.', gr.AMBER)

    def check_charging(self):
        """On the dock (/dock_status) for a minute, battery not full, not charging: the
        dock is unplugged or the robot sits askew. Say it once."""
        now = time.monotonic()
        if self.is_docked and self.battery is not None and now - self.battery[2] < 5.0:
            pct, charging, _ = self.battery
            since = getattr(self, '_docked_since', None)
            if since is None:
                self._docked_since = since = now
            stuck = not charging and pct < 95.0 and now - since > 60.0
            if stuck and not getattr(self, '_no_charge_said', False):
                self._no_charge_said = True
                self.say(f'Robot trên dock nhưng KHÔNG sạc (pin {pct:.0f}%): kiểm tra dock đã '
                         'cắm điện, robot nằm đúng chỗ.', gr.RED)
            elif charging:
                self._no_charge_said = False
        else:
            self._docked_since, self._no_charge_said = None, False

    def battery_view(self):
        if self.battery is None:
            return {'battery_pct': None}
        pct, charging, t = self.battery
        return {'battery_pct': pct, 'battery_charging': charging,
                'battery_age_s': time.monotonic() - t}

    def nav_running(self):
        return self.modes.state in (rm.NAV_STARTING, rm.NAV_READY) or self.external() == 'nav'

    def toggle_place(self):
        """Put the robot on the map by hand (RViz 2D Pose Estimate in this window)."""
        if self.pick_mode == 'robot':
            self.pick_mode = False
            self.drag_start = self.drag_now = None
            return
        if not self.nav_running():
            self.say('Chỉ dùng khi AMCL/Nav2 đang chạy (nút Chạy Nav2).', gr.RED)
            return
        self.pick_mode = 'robot'
        self.drag_start = self.drag_now = None
        self.say('Bấm vào chỗ robot đang đứng trên map, giữ chuột kéo theo hướng mặt robot.',
                 gr.AMBER)

    def place_robot(self, pose, how, check=False):
        self.stop_glocal()
        self.send_initial_pose(pose, check=check)
        if self.modes.state in (rm.NAV_STARTING, rm.NAV_READY):
            self.modes.set_initial_pose(pose)
            self._initial_check = check
        self._auto_done = True                       # the user said where it is
        self.say(f'Đã báo AMCL vị trí robot ({how}).', gr.GREEN)

    def toggle_pick(self):
        self.pick_mode = False if self.pick_mode == 'station' else 'station'
        self.drag_start = self.drag_now = None
        if self.pick_mode:
            self.say(f'Bấm vào map để đặt trạm {self.selected}; giữ chuột và kéo để chọn hướng.',
                     gr.AMBER)

    def map_target(self):
        return os.path.join(self.maps_dir, self.map_name or 'map')

    def save_map_blocking(self):
        """Run map_saver_cli; returns True when <target>.yaml was written."""
        with self.lock:
            have_map = self.grid is not None
        if not have_map:
            self.say('Chưa có map để lưu: không nhận được /map. Lưu map cần SLAM đang chạy '
                     '(nút Vẽ map); robot giả không vẽ map.', gr.RED)
            return False
        os.makedirs(self.maps_dir, exist_ok=True)
        target = self.map_target()
        self.saving_map = True
        self.say(f'Đang lưu map vào {target}.yaml ...', gr.BLUE)
        # -t: the map topic of a namespaced robot (/robot2/map), else it waits on /map
        cmd = ['ros2', 'run', 'nav2_map_server', 'map_saver_cli', '-f', target,
               '-t', self._rn(self.get_parameter('map_topic').value)]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            ok = done.returncode == 0 and os.path.isfile(target + '.yaml')
            if ok:
                self.say(f'Đã lưu map: {target}.yaml và .pgm.', gr.GREEN)
            else:
                reason = sg.saver_error(done.stdout + done.stderr, done.returncode)
                self.say('Lưu map lỗi: ' + reason, gr.RED)
            return ok
        except Exception as exc:  # noqa: BLE001
            self.say(f'Lưu map lỗi: {exc}', gr.RED)
            return False
        finally:
            self.saving_map = False

    def save_map(self):
        if self.saving_map:
            return
        threading.Thread(target=self.save_map_blocking, daemon=True).start()

    # ---- SLAM / Nav2 from this window

    def graph_nodes(self):
        """Names of running ROS nodes, refreshed once a second."""
        now = time.time()
        if now - self._graph_at > 1.0:
            try:
                # only this robot's nodes: another robot's amcl on the same domain is
                # not "Nav2 runs in another terminal" for this one
                mine = f'/{self.ns}' if self.ns else '/'
                self._graph = {name for name, space in self.get_node_names_and_namespaces()
                               if space.rstrip('/') == mine.rstrip('/')}
            except Exception:  # noqa: BLE001
                self._graph = set()
            self._graph_at = now
        return self._graph

    def external(self):
        """'slam' / 'nav' when SLAM or AMCL runs but was not started by this window."""
        if self.modes.running:
            return None
        nodes = self.graph_nodes()
        if 'slam_toolbox' in nodes:
            return 'slam'
        if 'amcl' in nodes:
            return 'nav'
        return None

    def mode_mapping(self):
        self.stop_glocal()
        if self.modes.state == rm.SWITCHING:
            return
        ext = self.external()
        if ext:
            self.say(f"{'SLAM' if ext == 'slam' else 'AMCL/Nav2'} đang chạy ở terminal khác: "
                     'tắt nó trước (Ctrl+C) rồi bấm lại.', gr.RED)
            return
        self.cancel_goal()
        before = self.modes.state
        self.modes.state = rm.SWITCHING      # stopping Nav2 first can take a few seconds

        def run():
            try:
                self.modes.start_mapping()
            except OSError as exc:
                self.modes.state = before
                self.say(f'Không bật được SLAM: {exc}', gr.RED)
                return
            self.say('Đang bật SLAM. Lái robot thật chậm, xoay chậm, đi hết một vòng; tới '
                     'mỗi trạm bấm Space. Xong bấm "Chạy Nav2".', gr.BLUE)
        threading.Thread(target=run, daemon=True).start()

    def mode_nav(self):
        self.stop_glocal()
        if self.modes.state == rm.SWITCHING:
            return
        ext = self.external()
        if ext == 'nav':
            self.say('AMCL/Nav2 đang chạy ở terminal khác: dùng luôn (I, G), không cần bấm.',
                     gr.AMBER)
            return
        if ext == 'slam':
            self.say('SLAM đang chạy ở terminal khác: bấm Lưu map (M), tắt terminal SLAM rồi '
                     'bấm lại.', gr.RED)
            return
        was_mapping = self.modes.state == rm.MAPPING
        before = self.modes.state
        self.modes.state = rm.SWITCHING
        self.cancel_goal()

        def run():
            pose = None
            if was_mapping:
                pose, _ = self.robot_pose()          # where the robot is on the map just drawn
                if not self.save_map_blocking():
                    self.modes.state = before
                    return
            map_yaml = self.map_target() + '.yaml'
            if not os.path.isfile(map_yaml):
                self.say(f'Chưa có map {map_yaml}: bấm Vẽ map trước.', gr.RED)
                self.modes.state = before
                return
            home = self.dock_pose() if pose is None and self._go_home else None
            if home is not None:
                pose = home                          # just left the dock: it stands at S
                self._go_home = False
            remembered = pose is None and self.load_last_pose(map_yaml) is not None
            if pose is None:
                pose = self.load_last_pose(map_yaml)  # where it was when last used
            self._initial_check = home is not None or remembered    # guesses: check them
            with self.lock:
                self.grid = None                     # show the map server's copy next
                self.grid_version += 1
            try:
                self.modes.start_navigation(map_yaml, pose)
            except OSError as exc:                   # e.g. `ros2` not on PATH
                self.modes.state = rm.IDLE
                self.say(f'Không bật được Nav2: {exc}', gr.RED)
                return
            if home is not None:
                self.say('Đang bật AMCL + Nav2, đặt robot ở trạm sạc S (vừa rời dock).',
                         gr.BLUE)
            elif remembered:
                self.say('Đang bật AMCL + Nav2, đặt robot theo vị trí lần trước. Sai thì '
                         'chọn trạm bấm I, hoặc bấm R rồi chỉ trên map.', gr.BLUE)
            elif pose is None:
                self.say('Đang bật AMCL + Nav2. Chọn trạm robot đang đứng bấm I, hoặc '
                         'bấm R rồi chỉ chỗ robot trên map.', gr.BLUE)
            else:
                self.say('Đã lưu map, đang bật AMCL + Nav2 trên map này (vị trí robot tự '
                         'chuyển sang).', gr.BLUE)
        threading.Thread(target=run, daemon=True).start()

    def mode_stop(self):
        self.stop_glocal()
        self.cancel_goal()
        if not self.modes.running:
            self.say('Cửa sổ này chưa bật SLAM/Nav2 nào.', gr.GREY)
            return
        self.say('Đang tắt ...', gr.AMBER)
        threading.Thread(target=lambda: (self.modes.stop(), self.say('Đã tắt SLAM/Nav2.')),
                         daemon=True).start()

    def send_initial_pose(self, pose, loose=False, check=False):
        """loose: a remembered pose - wider spread so AMCL can still settle. check: the
        program guessed it (last pose, S): warn if the scan does not fit the walls there."""
        x, y, yaw = pose
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = self.map_frame
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        _, _, qz, qw = wp.quaternion_from_yaw(yaw)
        msg.pose.pose.orientation.z, msg.pose.pose.orientation.w = qz, qw
        cov = [0.0] * 36
        cov[0] = cov[7] = (0.5 if loose else 0.25) ** 2
        cov[35] = math.radians(30 if loose else 15) ** 2
        msg.pose.covariance = cov
        self.initial_pub.publish(msg)
        self._clear_due = time.monotonic() + 1.0     # once AMCL moved the TF there
        if check:
            self.pose_check.arm(time.monotonic())   # does the scan fit there? (a moment)
        else:
            self.pose_check.disarm()                # the user / SLAM said so: no check

    def robot_here(self):
        item = wp.find(self.data, self.selected) if self.selected else None
        if not item or 'pose' not in item:
            self.say('Trạm đang chọn chưa có vị trí.', gr.RED)
            return
        if self.modes.state not in (rm.NAV_STARTING, rm.NAV_READY) and \
                self.external() != 'nav':
            self.say('Chỉ dùng khi AMCL/Nav2 đang chạy (nút Chạy Nav2).', gr.RED)
            return
        p = item['pose']
        pose = (float(p['x']), float(p['y']), float(p.get('yaw', 0.0)))
        self.place_robot(pose, f'trạm {self.selected}')

    def nav_ready(self):
        return self.nav_client is not None and self.nav_client.server_is_ready()

    def can_send_goal(self):
        """nav_ready() and bt_navigator not known to be down (the mode machine keeps
        using nav_ready(): it only tracks whether Nav2 came up)."""
        return self.nav_ready() and not self.nav2_broken()

    NAV2_BROKEN_AFTER_S = 5.0   # not 'active' this long (with the action up) = broken

    def poll_nav2(self):
        """Every 3 s while Nav2 should run: is bt_navigator 'active'? An inactive one
        still advertises /navigate_to_pose but refuses every goal (08/12 test)."""
        now = time.monotonic()
        if now - getattr(self, '_nav2_poll_t', 0.0) < 3.0:
            return
        self._nav2_poll_t = now
        try:
            from lifecycle_msgs.srv import GetState
        except ImportError:
            return
        if getattr(self, '_nav2_cli', None) is None:
            self._nav2_cli = self.create_client(GetState, self._rn('/bt_navigator/get_state'))
        pending = getattr(self, '_nav2_pending', None)
        if not self._nav2_cli.service_is_ready():
            self.forget_nav2()                       # not there: Nav2 not up (yet)
            return
        if pending is not None and not pending[0].done():
            if now - pending[1] > 6.0:               # advertised but not answering: hung
                self._drop_nav2_question()
                self._set_nav2_state('unresponsive', now)
            return
        future = self._nav2_cli.call_async(GetState.Request())
        self._nav2_pending = (future, now)

        def done(fut):
            pend = self._nav2_pending
            if pend is None or pend[0] is not fut:   # an old / dropped question: ignore
                return
            try:
                self._set_nav2_state(fut.result().current_state.label, time.monotonic())
            except Exception:  # noqa: BLE001
                pass
        future.add_done_callback(done)

    def _set_nav2_state(self, label, now):
        if label == 'active':
            self._nav2_bad_since = None
        elif getattr(self, '_nav2_bad_since', None) is None:
            self._nav2_bad_since = now
        self.nav2_state = label

    def nav2_broken(self):
        """bt_navigator not 'active' for a while, with /navigate_to_pose already up: the
        08/12 case. A Nav2 that is starting passes through 'inactive' for a moment;
        that is not reported."""
        since = getattr(self, '_nav2_bad_since', None)
        return (self.nav2_state not in (None, 'active') and self.nav_ready()
                and since is not None
                and time.monotonic() - since >= self.NAV2_BROKEN_AFTER_S)

    def _drop_nav2_question(self):
        pending = getattr(self, '_nav2_pending', None)
        if pending is not None and not pending[0].done():
            try:
                self._nav2_cli.remove_pending_request(pending[0])
            except Exception:  # noqa: BLE001 - older rclpy: just forget it
                pass
        self._nav2_pending = None

    def forget_nav2(self):
        """Left Nav2 (stop, mapping, the other terminal closed): start clean next time."""
        if getattr(self, '_nav2_cli', None) is not None:
            self._drop_nav2_question()
        self.nav2_state, self._nav2_bad_since = None, None

    def go_toggle(self):
        self.stop_glocal()                       # no /spin fighting /navigate_to_pose
        if self.goal_handle is not None or self.goal_station is not None:
            self.cancel_goal()
            self.say('Đã hủy đường đi.', gr.AMBER)
            return
        item = wp.find(self.data, self.selected) if self.selected else None
        if not item or 'pose' not in item:
            self.say('Trạm đang chọn chưa có vị trí.', gr.RED)
            return
        if not self.nav_ready():
            self.say('Nav2 chưa sẵn sàng (bấm "Chạy Nav2" và chờ).', gr.RED)
            return
        if not self.can_send_goal():
            self.say(f'Nav2 không nhận lệnh (bt_navigator: {self.nav2_state}): bấm 0 rồi 2, '
                     'kiểm tra không có 2 Nav2 cùng chạy.', gr.RED)
            return
        low = self.battery is not None and self.battery[0] < sg.BATTERY_LOW \
            and not self.battery[1] \
            and time.monotonic() - self.battery[2] <= sg.BATTERY_STALE_S   # not a stale %
        p = item['pose']
        goal = self._NavigateToPose.Goal()
        goal.pose.header.frame_id = self.map_frame   # stamp 0: latest TF (clocks differ)
        goal.pose.pose.position.x, goal.pose.pose.position.y = float(p['x']), float(p['y'])
        _, _, qz, qw = wp.quaternion_from_yaw(float(p.get('yaw', 0.0)))
        goal.pose.pose.orientation.z, goal.pose.pose.orientation.w = qz, qw
        self.goal_station, self.goal_left = self.selected, None
        future = self.nav_client.send_goal_async(goal, feedback_callback=self._on_feedback)
        future.add_done_callback(self._on_goal_response)
        if low:
            self.say(f'Đang đi tới trạm {self.selected}, NHƯNG pin chỉ còn '
                     f'{self.battery[0]:.0f}%: robot có thể dừng giữa đường.', gr.RED)
        else:
            self.say(f'Đang đi tới trạm {self.selected} ...', gr.BLUE)

    def _on_feedback(self, msg):
        self.goal_left = getattr(msg.feedback, 'distance_remaining', None)

    def _on_goal_response(self, future):
        handle = future.result()
        if handle is None or not handle.accepted:
            self.say('Nav2 KHÔNG NHẬN lệnh đi (không phải do trạm có vật cản): bấm 0 rồi 2, '
                     'kiểm tra không có 2 Nav2 cùng chạy.', gr.RED)
            self.goal_station = None
            return
        self.goal_handle = handle
        handle.get_result_async().add_done_callback(self._on_goal_result)

    def _on_goal_result(self, future):
        station = self.goal_station
        self.goal_handle = self.goal_station = None
        status = future.result().status
        if status == 4:      # GoalStatus.STATUS_SUCCEEDED
            self.say(f'Đã tới trạm {station}.', gr.GREEN)
        elif status == 5:    # CANCELED
            pass
        else:
            self.say(f'Không tới được trạm {station} (Nav2 báo lỗi {status}): đường bị chặn '
                     'hoặc trạm quá sát tường. Robot vừa bị dời chỗ thì báo lại vị trí '
                     '(I / R / L) rồi đi lại.', gr.RED)

    def cancel_goal(self):
        handle = self.goal_handle
        self.goal_handle = self.goal_station = None
        if handle is not None:
            handle.cancel_goal_async()

    LAST_POSE = os.path.expanduser('~/.ros/robot_bringup/last_pose.json')

    def save_last_pose(self, robot):
        """Remember where the robot is on this map (every few seconds while Nav2 runs)."""
        now = time.monotonic()
        if now - getattr(self, '_last_pose_saved', 0.0) < 3.0:
            return
        self._last_pose_saved = now
        path = getattr(self.modes, 'map_yaml', None) or self.map_target() + '.yaml'
        try:
            atomic_write(self.LAST_POSE, json.dumps(
                {'map': os.path.abspath(path), 'x': robot[0], 'y': robot[1],
                 'yaw': robot[2], 'time': time.time()}))
        except OSError:
            pass

    def load_last_pose(self, map_yaml):
        """(x, y, yaw) saved for this map, or None."""
        try:
            with open(self.LAST_POSE, encoding='utf-8') as f:
                d = json.load(f)
            if os.path.abspath(map_yaml) != d['map']:
                return None
            return float(d['x']), float(d['y']), float(d['yaw'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def dock_pose(self):
        dock = wp.find(self.data, self.DOCK_ID)
        if dock is None or 'pose' not in dock:
            return None
        p = dock['pose']
        return float(p['x']), float(p['y']), float(p.get('yaw', 0.0))

    def go_home(self, robot):
        """Robot left the dock before AMCL knew where it was: it stands at S. Sent as soon
        as AMCL runs (Nav2 itself waits for that pose), repeated a few times for a Nav2
        started elsewhere; this window's own Nav2 repeats it via RobotModes."""
        if not self._go_home or not self.nav_running():
            return
        home = self.dock_pose()
        if home is None or robot is not None:
            self._go_home, self._home_tries = False, 0   # nothing to do / localized
            return
        if self.modes.state in (rm.NAV_STARTING, rm.NAV_READY):
            self._go_home, self._home_tries = False, 0
            self.place_robot(home, 'vừa rời dock, ở trạm sạc S', check=True)
            return
        now = time.monotonic()                   # external Nav2: resend until it sticks
        if now < getattr(self, '_home_next', 0.0):
            return
        self._home_tries = getattr(self, '_home_tries', 0) + 1
        self._home_next = now + 3.0
        self.send_initial_pose(home, check=True)
        self._auto_done = True
        if self._home_tries == 1:
            self.say('Đã báo AMCL vị trí robot (vừa rời dock, ở trạm sạc S).', gr.GREEN)
        if self._home_tries >= 5:
            self._go_home, self._home_tries = False, 0

    def auto_localize(self, robot):
        """Nav2 from another terminal and AMCL does not know where the robot is: send the
        last known pose a few times. The user can always correct it with I or R."""
        if self.modes.state != rm.IDLE or self.external() != 'nav' or self._go_home:
            self._auto_done, self._auto_tries = False, 0     # ready for the next start
            return
        if robot is not None:
            self._auto_done = True           # localized once: never override it later
        now = time.monotonic()
        if getattr(self, '_auto_done', False) or getattr(self, '_auto_tries', 0) >= 5 \
                or now < getattr(self, '_auto_next', 0.0):
            return
        if getattr(self, '_auto_tries', 0) == 0:
            self._auto_pose = self.load_last_pose(self.map_target() + '.yaml')
        if self._auto_pose is None:
            self._auto_done = True
            return
        self._auto_tries = getattr(self, '_auto_tries', 0) + 1
        self._auto_next = now + 3.0
        self.send_initial_pose(self._auto_pose, loose=True, check=True)
        self.say('Đặt robot theo vị trí lần trước. Sai thì chọn trạm bấm I, hoặc bấm R '
                 'rồi chỉ trên map.', gr.BLUE)

    def tick_modes(self):
        robot, _ = self.robot_pose()
        if robot is not None and self.nav_running() and not self.glocal.active:
            self.save_last_pose(robot)               # not the noisy guesses while finding
        event = self.dock_watch.update(time.monotonic(), self.docked_now(), robot)
        if event:
            self.on_undocked(*event)
        self.check_charging()
        now = time.monotonic()
        with self._glocal_lock:
            actions = []
            due = self._near_due
            if due is not None and now >= due[0]:        # T: AMCL has the guesses now
                self._near_due = None
                if due[1] == self._reinit_seq:
                    actions = self.glocal.on_reinit_done(now, True)
            actions += self.glocal.tick(now)
        self._do_glocal(actions)
        if self._clear_due is not None and time.monotonic() >= self._clear_due:
            self.clear_costmaps()
        if not self.glocal.active:
            self.go_home(robot)
            self.auto_localize(robot)
        for action in self.modes.tick(self.nav_ready(), robot is not None):
            if action == 'initial_pose' and self.modes.initial_pose is not None:
                self.send_initial_pose(self.modes.initial_pose, check=self._initial_check)
        state = self.modes.state
        if state != self._shown_state:
            if state == rm.NAV_READY:
                self.say('Nav2 sẵn sàng. Chọn trạm, bấm "Đi thử tới" (G) để thử.', gr.GREEN)
            elif state == rm.IDLE and self.modes.detail:
                self.say('SLAM/Nav2 đã tắt: ' + self.modes.detail, gr.RED)
            self._shown_state = state
        if self.goal_station is not None and self.goal_left is not None:
            self.message = f'Đang đi tới trạm {self.goal_station}: còn {self.goal_left:.1f} m'
            self.message_colour = gr.BLUE

    def display_mode(self):
        """(state, text) for the panel, also when SLAM/Nav2 runs from another terminal."""
        ext = self.external() if self.modes.state == rm.IDLE else None
        if ext == 'nav' or self.modes.state in (rm.NAV_STARTING, rm.NAV_READY):
            self.poll_nav2()
            if self.nav2_broken():
                return 'NAV_BROKEN', f'Nav2 không nhận lệnh ({self.nav2_state})'
        elif self.nav2_state is not None or getattr(self, '_nav2_pending', None):
            self.forget_nav2()                      # not in Nav2 any more: no old verdict
        if ext == 'slam':
            return rm.MAPPING, 'SLAM (chạy ở terminal khác)'
        if ext == 'nav':
            return (rm.NAV_READY if self.nav_ready() else rm.NAV_STARTING,
                    'AMCL/Nav2 (chạy ở terminal khác)')
        return self.modes.state, self.modes.text()

    # ---- drawing and input (main thread)

    def frame(self):
        self.tick_modes()
        robot, _ = self.robot_pose()
        mode, mode_text = self.display_mode()
        self.view = self.mapview()
        left, self.rects = sg.render_left({
            'has_map': self._has_map,
            'mode': mode, 'mode_text': mode_text, 'nav_ready': self.can_send_goal(),
            'goal_active': self.goal_station is not None,
            'stations': self.data['destinations'], 'selected': self.selected,
            'pick_mode': self.pick_mode == 'station',
            'place_mode': self.pick_mode == 'robot', 'localizing': self.glocal.active,
            'localizing_near': self.glocal.active and self._near is not None,
            'robot_ok': robot is not None,
            'message': self.message, 'message_colour': self.message_colour,
            'map_target': f"{self._short(self.maps_dir)}/{self.map_name or 'map'}",
            'saving_map': self.saving_map, **self.battery_view()})
        scan_pts, match = self.check_match(self.view)
        self.check_all_stations()
        preview = None
        if self.pick_mode and self.drag_start is not None:
            yaw = sg.drag_yaw(self.drag_start, self.drag_now or self.drag_start)
            preview = (*self.drag_start, yaw if yaw is not None else (robot[2] if robot else 0))
        note = ('Bấm chỗ robot đang đứng, kéo theo hướng mặt robot'
                if self.pick_mode == 'robot' else
                f'Bấm vào map để đặt trạm {self.selected}, kéo để chọn hướng'
                if self.pick_mode else None)
        right = sg.render_right(self.view, self.data['destinations'], robot, self.selected,
                                preview, note, scan=scan_pts, match=match)
        return gr.to_bgr(sg.compose(left, right))

    @staticmethod
    def _short(path):
        home = os.path.expanduser('~')
        return '~' + path[len(home):] if path.startswith(home) else path

    def on_mouse(self, event, x, y):
        if x >= sg.PANEL_W:
            if not self.pick_mode or self.view is None:
                return
            world = self.view.to_world(x - sg.PANEL_W, y)
            if event == cv2.EVENT_LBUTTONDOWN:
                self.drag_start, self.drag_now = world, world
            elif event == cv2.EVENT_MOUSEMOVE and self.drag_start is not None:
                self.drag_now = world
            elif event == cv2.EVENT_LBUTTONUP and self.drag_start is not None:
                yaw = sg.drag_yaw(self.drag_start, world)
                if yaw is None:
                    robot, _ = self.robot_pose()
                    yaw = robot[2] if robot else 0.0
                if self.pick_mode == 'robot':
                    self.place_robot((self.drag_start[0], self.drag_start[1], yaw),
                                     'chọn trên map')
                else:
                    self.set_pose(self.drag_start[0], self.drag_start[1], yaw,
                                  how='chọn trên map')
                self.pick_mode = False
                self.drag_start = self.drag_now = None
            return
        if event != cv2.EVENT_LBUTTONDOWN:
            return
        name = sg.hit(getattr(self, 'rects', {}), x, y)
        if name is None:
            return
        if name.startswith('station:'):
            self.select(name.split(':', 1)[1])
        elif name == 'save_pose':
            self.save_robot_pose()
        elif name == 'pick':
            self.toggle_pick()
        elif name == 'clear':
            self.clear_pose()
        elif name == 'save_map':
            self.save_map()
        elif name == 'mode_map':
            self.mode_mapping()
        elif name == 'mode_nav':
            self.mode_nav()
        elif name == 'mode_stop':
            self.mode_stop()
        elif name == 'go':
            self.go_toggle()
        elif name == 'here':
            self.robot_here()
        elif name == 'place':
            self.toggle_place()
        elif name == 'localize':
            self.global_localize()
        elif name == 'localize_near':
            self.global_localize(around=True)

    def on_key(self, key):
        """key from cv2.waitKeyEx. Returns False to quit."""
        if key in (65535, 65288, 65439, 8, 127):  # Delete / Backspace (GTK and Qt codes)
            self.clear_pose()
            return True
        if not sg.is_char_key(key):
            return True                  # arrows, Home, Menu...: never a command
        key &= 0xFF
        if key in (ord('q'), ord('Q'), 27):
            return False
        if key == ord(' '):
            self.save_robot_pose()
        elif key in (ord('p'), ord('P')):
            self.toggle_pick()
        elif key in (ord('m'), ord('M')):
            self.save_map()
        elif key == ord('1'):
            self.mode_mapping()
        elif key == ord('2'):
            self.mode_nav()
        elif key == ord('0'):
            self.mode_stop()
        elif key in (ord('g'), ord('G')):
            self.go_toggle()
        elif key in (ord('i'), ord('I')):
            self.robot_here()
        elif key in (ord('r'), ord('R')):
            self.toggle_place()
        elif key in (ord('l'), ord('L')):
            self.global_localize()
        elif key in (ord('t'), ord('T')):
            self.global_localize(around=True)
        elif key in (ord('k'), ord('K')):
            self.mark_dock()
        elif 0 < key < 128 and chr(key).upper() in [str(d['id']).upper()
                                                    for d in self.data['destinations']]:
            match = [d['id'] for d in self.data['destinations']
                     if str(d['id']).upper() == chr(key).upper()]
            self.select(match[0])
        return True


def main(args=None):
    rclpy.init(args=args)
    sigterm_as_ctrl_c()
    node = StationMarkerGui()
    spinner = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spinner.start()
    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(WINDOW, lambda e, x, y, f, p: node.on_mouse(e, x, y))
    try:
        while rclpy.ok():
            cv2.imshow(WINDOW, node.frame())
            key = cv2.waitKeyEx(80)
            if key != -1 and not node.on_key(key):
                break
            if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
    except KeyboardInterrupt:
        pass
    finally:
        had_spin = node._spin_handle is not None or node.glocal.active
        node.stop_glocal()
        cancelled = had_spin
        if node.goal_handle is not None:
            node.cancel_goal()
            cancelled = True
        if cancelled:
            time.sleep(0.3)              # let the cancel reach Nav2 before shutting down
        if node.modes.running:
            print('Đang tắt SLAM/Nav2 do cửa sổ này bật ...')
            node.modes.stop()
        missing = wp.missing_pose(node.data)
        if missing:
            print(f"Còn trạm chưa có vị trí: {', '.join(missing)}")
        cv2.destroyAllWindows()
        shutdown(node, spinner)
        time.sleep(0.1)


if __name__ == '__main__':
    main()
