"""Proxemics layer for Nav2: people from /person_detections -> a cost grid over /map.

    ros2 run voice_person_perception proxemics_node
    (demo.launch.py proxemics:=true starts it and adds the layer to Nav2's costmaps)

Publishes nav_msgs/OccupancyGrid <ns>/proxemics_grid (same size/origin/resolution as
/map, transient local, sent again every full_period_s) and map_msgs/OccupancyGridUpdate
<ns>/proxemics_grid_updates (only the window that changed, rate_hz). Nav2 reads it with
a StaticLayer named proxemics_layer (robot_bringup nav_params.add_proxemics). The costs
are in proxemics.py.

Also <ns>/proxemics/people (std_msgs/String JSON, rate_hz, round 26): the people it costs
around, {"stamp", "people": [{"x", "y", "vx", "vy"}]} in the map frame, for the web map
(person icon + walking direction).

People are placed on the map from the robot pose (TF map -> base_link) and the
detection's distance / bearing, like the web map does. Someone not seen for ttl_s is
dropped.
"""

import json
import math

import rclpy
from nav_msgs.msg import OccupancyGrid
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

from voice_person_perception import contract, proxemics, robot_ns


class ProxemicsNode(Node):

    def __init__(self):
        super().__init__('proxemics_node')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('map_topic', '/map')
        self.declare_parameter('grid_topic', '/proxemics_grid')
        self.declare_parameter('map_frame', 'map')
        self.declare_parameter('base_frame', 'base_link')
        self.declare_parameter('rate_hz', 4.0)
        self.declare_parameter('full_period_s', 2.0)
        self.declare_parameter('ttl_s', 1.5)
        self.declare_parameter('max_distance_m', 6.0)    # detections further: ignored
        self.declare_parameter('peak', 90)
        self.declare_parameter('sigma_side', 0.40)
        self.declare_parameter('sigma_front', 0.45)
        self.declare_parameter('sigma_back', 0.35)
        self.declare_parameter('body_radius', 0.25)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        ns = robot_ns.resolve(get('robot_ns'))
        R = lambda topic: robot_ns.name(ns, topic)  # noqa: E731
        self._p = proxemics.Params(peak=get('peak'), sigma_side=get('sigma_side'),
                                   sigma_front=get('sigma_front'),
                                   sigma_back=get('sigma_back'),
                                   body_radius=get('body_radius'))
        self._tracks = proxemics.Tracks(ttl_s=float(get('ttl_s')))
        self._max_d = float(get('max_distance_m'))
        self._map_frame, self._base_frame = get('map_frame'), get('base_frame')
        self._full_period = float(get('full_period_s'))
        self._meta = self._grid = None
        self._last_window = None
        self._full_at = -1e9
        self._seen = []

        from tf2_ros import Buffer
        self._tf = Buffer()
        self._tf_listener = robot_ns.listen_tf(self._tf, self, ns)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(OccupancyGrid, R(get('map_topic')), self._on_map, latched)
        self.create_subscription(String, contract.PERSON_TOPIC, self._on_persons, 10)
        topic = R(get('grid_topic'))
        self._pub = self.create_publisher(OccupancyGrid, topic, latched)
        self._people_pub = self.create_publisher(String, R('/proxemics/people'), 10)
        try:
            from map_msgs.msg import OccupancyGridUpdate
            self._Update = OccupancyGridUpdate
            self._upd = self.create_publisher(OccupancyGridUpdate, topic + '_updates', 10)
        except ImportError:                       # no map_msgs: full grid every time
            self._upd = None
        self.create_timer(1.0 / max(float(get('rate_hz')), 0.5), self._step)
        self.get_logger().info(f'proxemics_node: {topic} (vùng riêng quanh người cho Nav2)')

    def _on_map(self, msg):
        info = msg.info
        self._meta = {'width': info.width, 'height': info.height,
                      'resolution': info.resolution,
                      'origin_x': info.origin.position.x, 'origin_y': info.origin.position.y}
        self._header_info = info
        import numpy as np
        self._grid = np.zeros((info.height, info.width), np.int8)
        self._full_at = -1e9                       # send the new geometry now

    def _robot(self):
        try:
            from rclpy.time import Time
            t = self._tf.lookup_transform(self._map_frame, self._base_frame, Time())
        except Exception:
            return None
        q = t.transform.rotation
        yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
        return t.transform.translation.x, t.transform.translation.y, yaw

    def _on_persons(self, msg):
        try:
            data = json.loads(msg.data)
        except (TypeError, ValueError):
            return
        robot = self._robot()
        if robot is None:
            return
        rx, ry, ryaw = robot
        seen = []
        for p in data.get('persons') or []:
            d = p.get('distance_m')
            if d is None or d > self._max_d:
                continue
            ang = ryaw + math.radians(p.get('bearing_deg') or 0.0)
            seen.append((p.get('id'), rx + d * math.cos(ang), ry + d * math.sin(ang)))
        self._seen = seen

    def _step(self):
        if self._grid is None:
            return
        now = self.get_clock().now().nanoseconds * 1e-9      # sim time in Gazebo
        people = self._tracks.update(now, self._seen)
        self._seen = []
        self._people_pub.publish(String(data=json.dumps({
            'stamp': now, 'people': [{'x': round(x, 3), 'y': round(y, 3),
                                      'vx': round(vx, 3), 'vy': round(vy, 3)}
                                     for x, y, vx, vy in people]})))
        _, window = proxemics.render(self._meta, people, self._p, out=self._grid)
        if self._upd is None or now - self._full_at >= self._full_period:
            self._full_at = now
            self._publish_full()
        else:
            # the window to send: where people are now plus where they were (to clear it)
            box = _union(window, self._last_window)
            if box is not None:
                self._publish_update(box)
        self._last_window = window

    def _publish_full(self):
        msg = OccupancyGrid()
        msg.header.frame_id = self._map_frame
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.info = self._header_info
        msg.data = self._grid.ravel().tolist()
        self._pub.publish(msg)

    def _publish_update(self, box):
        r0, r1, c0, c1 = box
        msg = self._Update()
        msg.header.frame_id = self._map_frame
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.x, msg.y = int(c0), int(r0)
        msg.width, msg.height = int(c1 - c0), int(r1 - r0)
        msg.data = self._grid[r0:r1, c0:c1].ravel().tolist()
        self._upd.publish(msg)


def _union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return min(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3])


def main(args=None):
    rclpy.init(args=args)
    node = ProxemicsNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
