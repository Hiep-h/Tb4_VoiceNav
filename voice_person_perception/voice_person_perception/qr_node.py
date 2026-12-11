"""Reads a QR code held in front of the robot camera, while the robot waits at a drop-off.

    ros2 run voice_person_perception qr_node          (demo.launch.py verify:=true)

Each order has a QR code on the web page (TB4:<delivery_id>:<PIN>). At the drop-off the
recipient holds the phone (or a printout) 25-50 cm in front of the OAK-D. Reads the
camera only when mission_manager asks (/hri/camera_mode = qr), or always with
follow_mode:=false; OpenCV's QRCodeDetector, no model to download. Publishes on /hri/qr
{"v", "stamp", "text"}; mission_manager compares it with the order's code.
"""

import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String

from voice_person_perception import contract, robot_ns
from voice_person_perception.ros_image import image_to_numpy


def decode(detector, frame, upscale_below=400):
    """Text of the QR code in the picture or ''. Small pictures (the 250x250 preview) are
    enlarged first: a phone held at 40 cm is then still readable."""
    import cv2
    h, w = frame.shape[:2]
    if max(h, w) < upscale_below:
        f = upscale_below / max(h, w)
        frame = cv2.resize(frame, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    text, _, _ = detector.detectAndDecode(frame)
    if not text and frame.ndim == 3:                  # glare on a phone: try grey + contrast
        grey = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        text, _, _ = detector.detectAndDecode(grey)
    return text or ''


class QrNode(Node):

    def __init__(self):
        super().__init__('qr_node')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('rate_hz', 5.0)
        self.declare_parameter('repeat_s', 1.0)        # same text again only after this
        self.declare_parameter('follow_mode', True)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        import cv2
        self._detector = cv2.QRCodeDetector()
        self._repeat = float(get('repeat_s'))
        self._frame, self._lock = None, threading.Lock()
        self._last = ('', 0.0)
        self._mode = contract.MODE_PERSON if get('follow_mode') else None
        if get('follow_mode'):
            latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(String, contract.CAMERA_MODE_TOPIC, self._on_mode,
                                     latched)
        topic = robot_ns.name(robot_ns.resolve(get('robot_ns')), get('image_topic'))
        self.create_subscription(Image, topic, self._on_image, qos_profile_sensor_data)
        self._pub = self.create_publisher(String, contract.QR_TOPIC, 10)
        self.create_timer(1.0 / max(float(get('rate_hz')), 0.5), self._step)
        self.get_logger().info(f'qr_node: đọc mã QR từ {topic}')

    def _on_mode(self, msg):
        if msg.data != self._mode:
            on = msg.data == contract.MODE_QR
            self.get_logger().info('Đọc mã QR: ' + ('BẬT (chờ người nhận)' if on else 'tắt'))
        self._mode = msg.data

    def active(self):
        return self._mode is None or self._mode == contract.MODE_QR

    def _on_image(self, msg):
        with self._lock:
            self._frame = msg

    def _step(self):
        with self._lock:
            msg, self._frame = self._frame, None
        if msg is None or not self.active():
            return
        try:
            frame = image_to_numpy(msg)
        except ValueError as exc:
            self.get_logger().warn(f'Ảnh không đọc được: {exc}', throttle_duration_sec=10.0)
            return
        text = decode(self._detector, frame)
        now = time.monotonic()
        if not text or (text == self._last[0] and now - self._last[1] < self._repeat):
            return
        self._last = (text, now)
        stamp = self.get_clock().now().nanoseconds * 1e-9
        self._pub.publish(String(data=contract.dumps(contract.make_qr(stamp, text))))
        self.get_logger().info(f'Mã QR: {text[:60]}')


def main(args=None):
    rclpy.init(args=args)
    node = QrNode()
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
