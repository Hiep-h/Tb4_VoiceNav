"""Whose face the robot camera sees, while the robot waits at the drop-off.

    ros2 run voice_person_perception face_node      (demo.launch.py face:=true)

Reads the camera only when mission_manager asks for it (/hri/camera_mode = face: an
order for someone with face data waits at its drop-off), or always with
follow_mode:=false. Several times a second it takes the biggest face in the picture and
publishes on /hri/face {"name": registered person or null, "score", "face_px"}.
mission_manager lets the recipient take the goods after seeing them twice in a row.

Face data: <faces_dir>/<Tên>/*.jpg + faces.npz (face_enroll). faces.npz is re-read when
it changes; if it is missing but there are photos, it is built at start.
"""

import os
import threading

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String

from voice_person_perception import contract, face_id, robot_ns
from voice_person_perception.ros_image import image_to_numpy


class FaceNode(Node):

    def __init__(self):
        super().__init__('face_node')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('faces_dir', face_id.FACES_DIR)
        self.declare_parameter('model_dir', face_id.MODEL_DIR)
        self.declare_parameter('rate_hz', 3.0)
        self.declare_parameter('threshold', face_id.COSINE_MATCH)
        # smaller faces are reported as nobody (too few pixels to tell people apart)
        self.declare_parameter('min_face_px', 36)
        self.declare_parameter('follow_mode', True)
        self.declare_parameter('verbose', False)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self._faces_dir = os.path.expanduser(get('faces_dir'))
        self._threshold = float(get('threshold'))
        self._min_px = int(get('min_face_px'))
        self._verbose = bool(get('verbose'))
        self._engine = face_id.FaceEngine(*face_id.ensure_models(
            get('model_dir'), log=self.get_logger().info))
        self._db, self._db_mtime = face_id.FaceDB(), None
        self._load_db(build=True)
        self._frame = None
        self._lock = threading.Lock()
        self._mode = None if not get('follow_mode') else contract.MODE_PERSON
        if get('follow_mode'):
            latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(String, contract.CAMERA_MODE_TOPIC, self._on_mode,
                                     latched)
        topic = robot_ns.name(robot_ns.resolve(get('robot_ns')), get('image_topic'))
        self.create_subscription(Image, topic, self._on_image, qos_profile_sensor_data)
        self._pub = self.create_publisher(String, contract.FACE_TOPIC, 10)
        self.create_timer(1.0 / max(float(get('rate_hz')), 0.5), self._step)
        self.create_timer(3.0, self._load_db)
        self.get_logger().info(f'face_node: ảnh {topic}; {len(self._db.names)} người có dữ '
                               f'liệu khuôn mặt ({", ".join(self._db.names) or "chưa có"})')

    def _load_db(self, build=False):
        path = face_id.db_path(self._faces_dir)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            if build and face_id.photos(self._faces_dir):
                self.get_logger().info(f'Chưa có {path}: tạo từ ảnh trong {self._faces_dir}')
                db, _ = face_id.enroll(self._engine, self._faces_dir)
                db.save(path)
                self._db, self._db_mtime = db, os.path.getmtime(path)
            return
        if mtime != self._db_mtime:
            self._db, self._db_mtime = face_id.FaceDB.load(path), mtime
            self.get_logger().info(f'Đọc lại {path}: {", ".join(self._db.names)}')

    def _on_mode(self, msg):
        if msg.data != self._mode:
            on = msg.data == contract.MODE_FACE
            self.get_logger().info('Xác minh khuôn mặt: ' + ('BẬT' if on else 'tắt'))
        self._mode = msg.data

    def active(self):
        return self._mode is None or self._mode == contract.MODE_FACE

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
        if frame.ndim != 3:
            return
        found = self._engine.faces(frame)
        if not found:
            return
        face = found[0]
        size = int(face[2])
        name, score = None, 0.0
        if size >= self._min_px:
            name, score = self._db.match(self._engine.feature(frame, face), self._threshold)
        stamp = self.get_clock().now().nanoseconds * 1e-9
        self._pub.publish(String(data=contract.dumps(
            contract.make_face(stamp, name, score, size))))
        if self._verbose or name:
            small = ' (mặt nhỏ, lại gần hơn)' if size < self._min_px else ''
            self.get_logger().info(f'Mặt: {name or "không rõ"} {score:.2f} {size}px{small}')


def main(args=None):
    rclpy.init(args=args)
    node = FaceNode()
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
