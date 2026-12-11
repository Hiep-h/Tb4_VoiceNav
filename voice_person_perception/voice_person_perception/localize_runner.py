"""Find the robot on the map from a ROS node without a window (used by mission_manager's
web button; the station window has the same steps behind its L key).

Ties GlobalLocalizer (what to do next) and scan_match (does the laser fit the walls) to
ROS: /reinitialize_global_localization, /request_nomotion_update, Nav2 /spin, /amcl_pose,
/scan, the map->laser TF, and clears the Nav2 costmaps once the robot was found (marks
made while AMCL had it in the wrong place would otherwise block the way: "phantom
obstacles" after the robot was carried somewhere else).

    runner = LocalizeRunner(node, tf_buffer, report)   # report(state, message, match)
    runner.set_map(grid.data, w, h, res, ox, oy)        # on every /map
    ok, why = runner.start(); runner.stop()
    ok, why = runner.start(near=(x, y, yaw, 'B'))      # only search around station B
    runner.tick()                                       # timer, ~4 Hz
    runner.overlay                                      # (points, match) for the web

near: when walls look alike all over the map, a search of the whole map can settle on a
look-alike place. With a hint "the robot stands somewhere around station B, facing any
way" AMCL gets /initialpose at B with a wide spread (std NEAR_STD_XY in x/y, about
2*std radius, and any heading) instead of guesses all over the map, then the same turns
and checks follow. Look-alike places far from B are never considered.

States given to report: 'running' (progress), then one of 'ok', 'unsure', 'mismatch',
'blocked', 'failed'. A stop() asked by the caller is not reported (the caller knows).
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from voice_person_perception import scan_match as smatch
from voice_person_perception.global_localize import (NEAR_SETTLE_S, NEAR_STD_XY,
                                                     GlobalLocalizer, near_covariance,
                                                     std_from_covariance)

OVERLAY_EVERY_S = 0.4
OVERLAY_MAX_POINTS = 300
COSTMAP_SERVICES = ('/global_costmap/clear_entirely_global_costmap',
                    '/local_costmap/clear_entirely_local_costmap')

MESSAGES = {
    'ok': 'Đã tự định vị: kiểm tra chấm robot trên bản đồ đúng chỗ rồi giao hàng.',
    'unsure': 'Chưa chắc vị trí: chỗ này giống nhiều chỗ khác trên map. Đưa robot tới gần góc '
              'rẽ / cửa rồi tự dò lại, hoặc chọn "Robot đang đứng ở".',
    'mismatch': 'AMCL chắc một chỗ nhưng tia laser chỉ khớp {match:.0%} tường: có thể nhầm '
                'sang chỗ giống nhau. Đưa robot tới gần góc rẽ / cửa rồi tự dò lại.',
    'blocked': 'Không xoay được (vật cản quá gần robot): dời robot ra chỗ thoáng rồi tự dò lại.',
    'failed': 'AMCL / Nav2 không trả lời lệnh tự dò: kiểm tra Nav2 đang chạy.',
    'no_spin': 'Không có Nav2 Spin (/spin): không cho robot tự xoay được.',
}


def occupancy_to_grey(data, width, height):
    """nav_msgs/OccupancyGrid data (row 0 = bottom) -> map_saver-style grey image
    (row 0 = top): 0 wall (>= 65), 254 free, 205 unknown."""
    grid = np.asarray(data, dtype=np.int16).reshape(height, width)[::-1]
    grey = np.full(grid.shape, 254, dtype=np.uint8)
    grey[grid < 0] = 205
    grey[grid >= 65] = 0
    return grey


def amcl_listens(publisher):
    """Someone (AMCL) subscribes to this /initialpose publisher. True when rclpy cannot
    tell (old versions without get_subscription_count)."""
    count = getattr(publisher, 'get_subscription_count', None)
    return count is None or count() > 0


class LocalizeRunner:
    def __init__(self, node, tf_buffer, report, map_frame='map', spins=2, ns=''):
        """ns: robot namespace ('robot2'), see robot_ns."""
        from voice_person_perception.robot_ns import name as ns_name
        R = lambda topic: ns_name(ns, topic)  # noqa: E731
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import LaserScan
        from std_srvs.srv import Empty

        self.node, self.tf, self.report, self.map_frame = node, tf_buffer, report, map_frame
        self.glocal = GlobalLocalizer(spins=spins)
        self.lock = threading.RLock()
        self._reinit_seq = self._spin_seq = 0
        self._spin_live = self._spin_handle = None
        self._field = None
        self._scan = None
        self._overlay_t = 0.0
        self._overlay_msg = None
        self.overlay = (None, None)
        self._Empty = Empty
        self._reinit = node.create_client(Empty, R('/reinitialize_global_localization'))
        self._PoseCov = PoseWithCovarianceStamped
        self._initial_pub = node.create_publisher(PoseWithCovarianceStamped,
                                                  R('/initialpose'), 10)
        self._near = None          # (x, y, yaw, station id) of the current search, or None
        self._near_due = None      # (time, reinit seq): when AMCL has taken /initialpose
        self._nomotion = node.create_client(Empty, R('/request_nomotion_update'))
        self._spin_client = self._Spin = None
        try:
            from nav2_msgs.action import Spin
            from rclpy.action import ActionClient
            self._Spin = Spin
            self._spin_client = ActionClient(node, Spin, R('/spin'))
        except ImportError:
            pass
        self._clear = []
        try:
            from nav2_msgs.srv import ClearEntireCostmap
            self._clear = [(node.create_client(ClearEntireCostmap, name), ClearEntireCostmap)
                           for name in map(R, COSTMAP_SERVICES)]
        except ImportError:
            pass
        node.create_subscription(PoseWithCovarianceStamped, R('/amcl_pose'), self._on_pose, 10)
        node.create_subscription(LaserScan, R('/scan'), self._on_scan, qos_profile_sensor_data)

    # ----- inputs -----

    def set_map(self, data, width, height, resolution, origin_x, origin_y):
        grey = occupancy_to_grey(data, width, height)
        field = smatch.WallField(grey, resolution, (origin_x, origin_y))
        with self.lock:
            self._field = field

    def _on_pose(self, msg):
        std_xy, std_yaw = std_from_covariance(list(msg.pose.covariance))
        with self.lock:
            self.glocal.on_pose(time.monotonic(), std_xy, std_yaw)

    def _on_scan(self, msg):
        with self.lock:
            self._scan = (msg, time.monotonic())

    # ----- start / stop -----

    @property
    def active(self):
        return self.glocal.active

    def start(self, near=None):
        """near: (x, y, yaw, station id) to search only around that station, or None
        for the whole map."""
        if near is None and not self._reinit.service_is_ready():
            return False, 'AMCL chưa sẵn sàng (/reinitialize_global_localization)'
        if near is not None and not amcl_listens(self._initial_pub):
            # nobody on /initialpose: the robot would turn twice for nothing
            return False, 'AMCL chưa sẵn sàng (không ai nghe /initialpose)'
        if self._spin_client is None or not self._spin_client.server_is_ready():
            return False, MESSAGES['no_spin']
        with self.lock:
            self._near, self._near_due = near, None
            actions = self.glocal.start(time.monotonic())
        self._do(actions)
        return True, ''

    def stop(self):
        with self.lock:
            self._near_due = None
            actions = self.glocal.cancel()
        self._do(actions)

    def tick(self):
        """Timer: the localizer's clock, and the laser overlay for the web."""
        self._update_overlay()
        now = time.monotonic()
        with self.lock:
            actions = []
            due = self._near_due
            if due is not None and now >= due[0]:
                self._near_due = None
                if due[1] == self._reinit_seq:
                    actions = self.glocal.on_reinit_done(now, True)
            actions += self.glocal.tick(now)
        self._do(actions)

    def clear_costmaps(self):
        """Forget obstacles marked while the robot was placed wrong on the map."""
        for client, kind in self._clear:
            if client.service_is_ready():
                client.call_async(kind.Request())

    # ----- the laser on the map -----

    def _update_overlay(self):
        now = time.monotonic()
        if now - self._overlay_t < OVERLAY_EVERY_S:
            return
        self._overlay_t = now
        with self.lock:
            scan, field = self._scan, self._field
        if scan is None or field is None or now - scan[1] > 2.0:
            self.overlay = (None, None)
            return
        msg = scan[0]
        if msg is self._overlay_msg:
            return                                   # no new scan: nothing new to count
        try:
            from rclpy.time import Time
            tf = self.tf.lookup_transform(self.map_frame, msg.header.frame_id, Time())
        except Exception:  # noqa: BLE001 - no localization yet
            self.overlay = (None, None)
            return
        self._overlay_msg = msg
        t, q = tf.transform.translation, tf.transform.rotation
        x, y, yaw, mirror = smatch.laser_pose_from_tf(t.x, t.y, q.x, q.y, q.z, q.w)
        pts = smatch.scan_points(msg.ranges, msg.angle_min, msg.angle_increment, (x, y, yaw),
                                 msg.range_min, msg.range_max, mirror=mirror)
        ratio = field.match(pts)
        step = max(1, len(pts) // OVERLAY_MAX_POINTS)
        self.overlay = (np.round(pts[::step], 2).tolist(), ratio)
        with self.lock:
            self.glocal.on_match(now, ratio)

    # ----- talking to AMCL / Nav2 -----

    def _do(self, actions):
        for action in actions:
            if action == 'nomotion':
                if self._nomotion.service_is_ready():
                    self._nomotion.call_async(self._Empty.Request())
            elif action == 'reinit':
                with self.lock:
                    self._reinit_seq += 1
                    rseq = self._reinit_seq
                    near = self._near
                if near is not None:
                    self._send_near(near, rseq)
                    continue
                future = self._reinit.call_async(self._Empty.Request())
                future.add_done_callback(lambda fut, rseq=rseq: self._reinit_done(fut, rseq))
                self.report('running', 'Đang tự dò: AMCL rải phỏng đoán khắp map', None)
            elif action == 'spin':
                self._send_spin()
            elif action == 'cancel_spin':
                with self.lock:
                    self._spin_live = None
                    handle, self._spin_handle = self._spin_handle, None
                if handle is not None:
                    handle.cancel_goal_async()
            elif action.startswith('done_'):
                state = action[5:]
                if state == 'ok':
                    self.clear_costmaps()
                text = MESSAGES[state].format(match=self.glocal.last_match or 0.0)
                with self.lock:
                    near = self._near
                if near is not None and state in ('unsure', 'mismatch'):
                    text += f' (Đã dò quanh trạm {near[3]}: robot có thật ở gần trạm đó không?)'
                self.report(state, text, self.glocal.last_match)

    def _send_near(self, near, rseq):
        """Guesses only around the station: /initialpose there with a wide spread."""
        x, y, yaw, sid = near
        msg = self._PoseCov()
        msg.header.frame_id = self.map_frame
        msg.header.stamp = self.node.get_clock().now().to_msg()
        msg.pose.pose.position.x, msg.pose.pose.position.y = float(x), float(y)
        msg.pose.pose.orientation.z = math.sin(float(yaw) / 2.0)
        msg.pose.pose.orientation.w = math.cos(float(yaw) / 2.0)
        msg.pose.covariance = near_covariance()
        self._initial_pub.publish(msg)
        with self.lock:
            self._near_due = (time.monotonic() + NEAR_SETTLE_S, rseq)
        self.report('running', f'Đang tự dò quanh trạm {sid} '
                    f'(trong khoảng {2 * NEAR_STD_XY:.1f} m, mọi hướng)'.replace('.', ','), None)

    def _reinit_done(self, fut, rseq):
        try:
            ok = fut.result() is not None
        except Exception:  # noqa: BLE001 - AMCL gone
            ok = False
        with self.lock:
            if rseq != self._reinit_seq:
                return
            actions = self.glocal.on_reinit_done(time.monotonic(), ok)
        self._do(actions)

    def _send_spin(self):
        goal = self._Spin.Goal()
        goal.target_yaw = 2.0 * math.pi          # one turn, at Nav2's (slow) max_turn
        try:
            goal.time_allowance.sec = 60
        except AttributeError:
            pass
        with self.lock:
            if not self.glocal.active:
                return
            self._spin_seq += 1
            seq = self._spin_live = self._spin_seq
            near = self._near
            future = self._spin_client.send_goal_async(goal)
        where = f' quanh trạm {near[3]}' if near is not None else ''
        self.report('running', f'Đang tự dò{where}: robot xoay chậm tại chỗ', self.overlay[1])

        def accepted(fut):
            handle = fut.result()
            if handle is None or not handle.accepted:
                self._spin_result(seq, False)
                return
            with self.lock:
                stale = seq != self._spin_live or not self.glocal.active
                if not stale:
                    self._spin_handle = handle
            if stale:
                handle.cancel_goal_async()
                return
            handle.get_result_async().add_done_callback(
                lambda f: self._spin_result(seq, getattr(f.result(), 'status', 0) == 4))
        future.add_done_callback(accepted)

    def _spin_result(self, seq, ok):
        with self.lock:
            if seq != self._spin_live:
                return
            self._spin_live = self._spin_handle = None
            actions = self.glocal.on_spin_done(time.monotonic(), ok)
        self._do(actions)
