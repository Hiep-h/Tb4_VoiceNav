"""People detected ON the OAK-D (its Myriad X chip) -> /person_detections.

    ros2 launch mission_manager demo.launch.py ... person_backend:=oakd
    ros2 run voice_person_perception oakd_person_node        (alone)

Needs the robot's camera driver in spatial-NN mode (robot_bringup/config/
oakd_pro_spatial.yaml, see HUONG_DAN_CHAY section 15): then /oakd/nn/spatial_detections
carries every detection with its 3D position measured by the camera. No YOLO on the
laptop or on the Raspberry Pi, no picture over Wi-Fi for detection: only a few numbers.

Same output as person_detector_node (distance, bearing, id, approaching, healthy), so
mission_manager, proxemics and the web do not change. The web camera picture
(/person_detections/image) is the preview with the boxes drawn, a few times a second.
"""

import time

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String

from voice_person_perception import contract, robot_ns
from voice_person_perception.oakd_persons import PERSON_LABELS, SpatialPersons, box_on_image
from voice_person_perception.ros_image import image_to_numpy, numpy_to_image


class OakdPersonNode(Node):

    def __init__(self):
        super().__init__('oakd_person_node')
        self.declare_parameter('detections_topic', '/oakd/nn/spatial_detections')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        self.declare_parameter('robot_ns', '')
        # class ids of "person": YOLO (COCO) 0, MobileNet-SSD (VOC) 15
        self.declare_parameter('person_labels', list(PERSON_LABELS))
        self.declare_parameter('min_score', 0.5)
        self.declare_parameter('nn_input_size', 416)      # yolo.json 416, mobilenet 300
        self.declare_parameter('publish_rate_hz', 10.0)
        self.declare_parameter('debug_image', True)
        self.declare_parameter('debug_rate_hz', 4.0)
        self.declare_parameter('stale_after_s', 1.0)
        self.declare_parameter('result_ttl_s', 0.5)
        self.declare_parameter('approach_speed', 0.2)
        self.declare_parameter('max_depth_m', 8.0)
        # auto (with person_detector_node defer_to_oakd): say nothing while the camera
        # sends no detections, so YOLO on the laptop can answer instead
        self.declare_parameter('quiet_when_stale', False)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        try:
            from vision_msgs.msg import Detection3DArray
        except ImportError as exc:
            raise SystemExit('Thiếu vision_msgs: sudo apt install ros-humble-vision-msgs') \
                from exc
        ns = robot_ns.resolve(get('robot_ns'))
        self._persons_of = SpatialPersons(
            labels=get('person_labels'), min_score=float(get('min_score')),
            approach_speed=float(get('approach_speed')), max_m=float(get('max_depth_m')))
        self._persons, self._boxes = [], []
        self._rx = None                 # last detection message (monotonic)
        self._image = None
        self._debug_at = 0.0
        det_topic = robot_ns.name(ns, get('detections_topic'))
        self.create_subscription(Detection3DArray, det_topic, self._on_detections,
                                 qos_profile_sensor_data)   # R24.4
        self._pub = self.create_publisher(String, contract.PERSON_TOPIC, 10)
        self._debug_pub = None
        if get('debug_image'):
            self._debug_pub = self.create_publisher(Image, contract.PERSON_TOPIC + '/image', 2)
            self.create_subscription(Image, robot_ns.name(ns, get('image_topic')),
                                     self._on_image, qos_profile_sensor_data)
        self.create_timer(1.0 / max(float(get('publish_rate_hz')), 1.0), self._publish)
        self.create_timer(3.0, self._check_alive)
        self._warned = False
        self.get_logger().info(f'oakd_person_node: người do chip OAK-D nhận diện, từ {det_topic}')

    def _on_detections(self, msg):
        dets = []
        for d in msg.detections:
            if not d.results:
                continue
            r = d.results[0]
            p = r.pose.pose.position
            dets.append((r.hypothesis.class_id, float(r.hypothesis.score), p.x, p.y, p.z,
                         d.bbox))
        now = self.get_clock().now().nanoseconds * 1e-9
        found = self._persons_of.update(now, [x[:5] for x in dets])
        self._persons = [p for p, _ in found]
        self._boxes = [dets[i][5] for _, i in found]
        self._rx = time.monotonic()

    def _on_image(self, msg):
        self._image = msg
        now = time.monotonic()
        rate = float(self.get_parameter('debug_rate_hz').value)
        if now - self._debug_at < 1.0 / max(rate, 0.5):
            return
        self._debug_at = now
        try:
            frame = image_to_numpy(msg)
        except ValueError:
            return
        if frame.ndim != 3:
            return
        from voice_person_perception.person_draw import draw_persons
        h, w = frame.shape[:2]
        nn = int(self.get_parameter('nn_input_size').value)
        fresh = self._rx is not None and now - self._rx < 1.0
        if not fresh and self.get_parameter('quiet_when_stale').value:
            return                      # the YOLO node draws the picture meanwhile
        boxes, persons = [], []
        for person, bbox in zip(self._persons if fresh else [], self._boxes if fresh else []):
            box = box_on_image(bbox.center.position.x, bbox.center.position.y,
                               bbox.size.x, bbox.size.y, nn, w, h)
            if box is None:              # no 2D box: a thin mark where the person is
                import math
                cx = w / 2 - math.tan(math.radians(person['bearing_deg'])) * w / 2 / 0.6
                box = (cx - 4, 0, cx + 4, h - 1)
            boxes.append(box)
            persons.append(person)
        image = draw_persons(frame, boxes, persons)
        self._debug_pub.publish(numpy_to_image(image, 'bgr8', msg.header.frame_id,
                                               msg.header.stamp))

    def _check_alive(self):
        if self._rx is None and not self._warned:
            self._warned = True
            self.get_logger().warn(
                'Chưa nhận spatial_detections nào: camera robot chưa bật NN (cài '
                'oakd_pro_spatial.yaml trên robot, HUONG_DAN mục 15) hoặc sai robot_ns')

    def _publish(self):
        now = time.monotonic()
        age = None if self._rx is None else now - self._rx
        stale = float(self.get_parameter('stale_after_s').value)
        ttl = float(self.get_parameter('result_ttl_s').value)
        healthy = age is not None and age < stale
        if not healthy and self.get_parameter('quiet_when_stale').value:
            return
        persons = self._persons if healthy and age < max(ttl, stale) else []
        stamp = self.get_clock().now().nanoseconds * 1e-9
        self._pub.publish(String(data=contract.dumps(
            contract.make_person_message(stamp, persons, healthy, age))))


def main(args=None):
    rclpy.init(args=args)
    node = OakdPersonNode()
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
