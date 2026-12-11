"""Hand gestures in front of the robot's camera -> /hri/gesture (see gesture.py).

    ros2 run voice_person_perception gesture_node --ros-args \
        -p image_topic:=/oakd/rgb/preview/image_raw
    (demo.launch.py gesture:=true starts it with the same camera topic as the
     person detector)

Publishes std_msgs/String JSON {"v":1,"stamp":..,"gesture":"THUMB_UP"|"OPEN_PALM",
"score":..} once per held gesture. mission_manager turns it into "goods loaded / received"
(👍 while the robot waits at a station) or "pause" (✋).
"""

import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String

from voice_person_perception import contract, robot_ns
from voice_person_perception.gesture import DEFAULT_MODEL, GestureHold, Recognizer
from voice_person_perception.ros_image import image_to_numpy


class GestureNode(Node):

    def __init__(self):
        super().__init__('gesture_node')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('model_path', DEFAULT_MODEL)
        self.declare_parameter('rate_hz', 8.0)
        self.declare_parameter('hold_s', 1.0)
        self.declare_parameter('min_score', 0.6)
        # hand height / picture height: 0.25 = hand held ~0.5 m from the lens or closer
        self.declare_parameter('min_size', 0.25)
        # print once a second what the camera sees (gesture, score, hand size): to tune
        # min_size / light / gloves on the robot's own camera
        self.declare_parameter('verbose', False)
        # true: read gestures only while mission_manager says the robot waits at a station
        # (/hri/camera_mode = gesture); before any mode arrives (no mission running, e.g.
        # testing alone) gestures are read all the time
        self.declare_parameter('follow_mode', True)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self._period = 1.0 / max(float(get('rate_hz')), 0.5)
        self._recognize = Recognizer(get('model_path'), log=self.get_logger().info)
        self._hold = GestureHold(hold_s=float(get('hold_s')), min_score=float(get('min_score')),
                                 min_size=float(get('min_size')))
        self._frame = None
        self._lock = threading.Lock()
        self._verbose = bool(get('verbose'))
        self._said_at = 0.0
        self._min_size = float(get('min_size'))
        topic = robot_ns.name(robot_ns.resolve(get('robot_ns')), get('image_topic'))
        self.create_subscription(Image, topic, self._on_image, qos_profile_sensor_data)
        self._pub = self.create_publisher(String, contract.GESTURE_TOPIC, 10)
        self._mode = None
        if get('follow_mode'):
            latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(String, contract.CAMERA_MODE_TOPIC, self._on_mode,
                                     latched)
        self.create_timer(self._period, self._step)
        self.get_logger().info(f'gesture_node: ảnh {topic}, 👍 = xong, ✋ = chờ '
                               f"(giữ {get('hold_s')} s, tay gần camera)")

    def _on_mode(self, msg):
        if msg.data != self._mode:
            on = msg.data == contract.MODE_GESTURE
            what = 'BẬT (robot chờ ở trạm)' if on else 'tắt (robot đang đi / rảnh)'
            self.get_logger().info('Đọc cử chỉ: ' + what)
        self._mode = msg.data

    def active(self):
        return self._mode is None or self._mode == contract.MODE_GESTURE

    def _on_image(self, msg):
        with self._lock:
            self._frame = msg

    def _step(self):
        with self._lock:
            msg, self._frame = self._frame, None
        if msg is None:
            return
        if not self.active():
            # on the way: no MediaPipe (CPU for YOLO), and a 👍 held half-way is forgotten
            self._hold.feed(time.monotonic(), None, 0.0, 0.0)
            return
        try:
            frame = image_to_numpy(msg)
        except ValueError as exc:
            self.get_logger().warn(f'Ảnh không đọc được: {exc}', throttle_duration_sec=10.0)
            return
        if frame.ndim != 3:
            return
        gesture, score, size = self._recognize(frame)
        now = time.monotonic()
        fired = self._hold.feed(now, gesture, score, size)
        if self._verbose and now - self._said_at >= 1.0:
            self._said_at = now
            far = ' (xa quá, đưa tay gần hơn)' if 0 < size < self._min_size else ''
            self.get_logger().info(f'Thấy: {gesture or "-"} {score:.2f} tay={size:.2f}{far} '
                                   f'ảnh {frame.shape[1]}x{frame.shape[0]}')
        if fired:
            stamp = self.get_clock().now().nanoseconds * 1e-9
            self._pub.publish(String(data=contract.dumps(
                contract.make_gesture(stamp, fired, score))))
            self.get_logger().info(f'Cử chỉ: {fired} ({score:.2f})')


def main(args=None):
    rclpy.init(args=args)
    node = GestureNode()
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
