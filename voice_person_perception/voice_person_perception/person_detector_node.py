"""OAK-D RGB + depth -> /person_detections (distance and bearing of each person).

Without a depth camera (laptop webcam: depth_topic:=none) the distance is a
rough estimate from the box size (size_fallback). debug_image publishes the
camera image with boxes, distance and bearing on /person_detections/image.
"""

import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image
from std_msgs.msg import String

from voice_person_perception import contract
from voice_person_perception.person_math import (
    PersonSmoother,
    bearing_deg,
    depth_median_m,
    fx_from_hfov,
    scale_bbox,
    size_distance_m,
)
from voice_person_perception import robot_ns
from voice_person_perception.ros_image import image_to_numpy, numpy_to_image


class PersonDetectorNode(Node):

    def __init__(self):
        super().__init__('person_detector_node')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        # Defaults are a guess: run camera_check on the robot and pass the topics it prints.
        self.declare_parameter('depth_topic', '/oakd/stereo/image_raw')
        self.declare_parameter('camera_info_topic', '/oakd/rgb/preview/camera_info')
        self.declare_parameter('model', 'yolov8n.pt')
        self.declare_parameter('device', '')
        self.declare_parameter('conf', 0.4)
        # NMS overlap: higher keeps two people standing side by side as two boxes
        self.declare_parameter('iou', 0.8)
        self.declare_parameter('imgsz', 640)
        self.declare_parameter('use_tracker', True)
        self.declare_parameter('infer_rate_hz', 5.0)
        # while the robot waits at a station (/hri/camera_mode = gesture) the same camera
        # reads 👍 / ✋: YOLO slows down to leave the CPU to MediaPipe, but keeps running
        # (someone still in front when the robot leaves, auto-confirm waits for people
        # to step back); 0 = same rate as on the way
        self.declare_parameter('station_infer_rate_hz', 2.0)
        self.declare_parameter('publish_rate_hz', 10.0)
        self.declare_parameter('depth_scale', 0.001)
        self.declare_parameter('hfov_deg', 69.0)
        self.declare_parameter('min_depth_m', 0.2)
        self.declare_parameter('max_depth_m', 8.0)
        self.declare_parameter('result_ttl_s', 0.5)
        self.declare_parameter('stale_after_s', 1.0)
        self.declare_parameter('approach_speed', 0.2)
        self.declare_parameter('size_fallback', True)
        self.declare_parameter('person_height_m', 1.7)
        # camera lens height above the floor (TB4 OAK-D, measure yours); 0 = off
        self.declare_parameter('camera_height_m', 0.24)
        self.declare_parameter('debug_image', False)
        # auto: stay quiet while the OAK-D publishes its own detections (oakd_person_node)
        self.declare_parameter('defer_to_oakd', False)
        self.declare_parameter('oakd_topic', '/oakd/nn/spatial_detections')
        # TurtleBot 4 started with namespace:=/robot2: '' = $ROBOT_NAMESPACE, 'none' = none.
        # Only the camera topics move under it; /person_detections stays where it is.
        self.declare_parameter('robot_ns', '')

        get = lambda name: self.get_parameter(name).value  # noqa: E731
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError('Cài ultralytics: pip install ultralytics') from exc
        self._model = YOLO(get('model'))
        self._smoother = PersonSmoother(approach_speed=float(get('approach_speed')))

        self._depth = None
        self._depth_scale = float(get('depth_scale'))
        self._depth_rx = 0.0
        self._fx = None
        self._info_width = None
        self._last_frame_rx = None
        self._last_infer = 0.0
        self._persons = []
        self._persons_rx = 0.0

        ns = robot_ns.resolve(get('robot_ns'))
        R = lambda topic: robot_ns.name(ns, topic)  # noqa: E731
        self._fx_warned = False
        self.create_subscription(Image, R(get('image_topic')), self._on_image,
                                 qos_profile_sensor_data)
        if get('depth_topic') not in ('', 'none'):
            self.create_subscription(Image, R(get('depth_topic')), self._on_depth,
                                     qos_profile_sensor_data)
        else:
            self.get_logger().info('Không có depth: khoảng cách ước lượng theo kích thước '
                                   'khung người (chỉ để thử, sai số lớn)')
        self._debug_pub = (self.create_publisher(Image, contract.PERSON_TOPIC + '/image', 2)
                           if get('debug_image') else None)
        self.create_subscription(CameraInfo, R(get('camera_info_topic')), self._on_info,
                                 qos_profile_sensor_data)
        self._pub = self.create_publisher(String, contract.PERSON_TOPIC, 10)
        self._mode = contract.MODE_PERSON
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, contract.CAMERA_MODE_TOPIC,
                                 lambda m: setattr(self, '_mode', m.data), latched)
        self.create_timer(1.0 / float(get('publish_rate_hz')), self._publish)
        # person_backend auto: the OAK-D's own detector answers -> this node stays quiet
        # (no YOLO on the laptop); it takes over as soon as the camera's answers stop
        self._oakd_rx = None
        self._deferring = False
        if get('defer_to_oakd'):
            try:
                from vision_msgs.msg import Detection3DArray
                self.create_subscription(
                    Detection3DArray, R(get('oakd_topic')),
                    lambda _m: setattr(self, '_oakd_rx', time.monotonic()),
                    qos_profile_sensor_data)  # R24.4: BEST_EFFORT or RELIABLE publisher
            except ImportError:
                self.get_logger().warn('Không có vision_msgs: không nhường cho OAK-D được')
        self.get_logger().info(f"person_detector_node sẵn sàng (model {get('model')})")

    def deferring(self):
        """The OAK-D detects people itself right now (its detections are recent)."""
        on = self._oakd_rx is not None and time.monotonic() - self._oakd_rx < 2.0
        if on != self._deferring:
            self._deferring = on
            self.get_logger().info('Nhận diện người: ' + (
                'chip OAK-D đang làm, YOLO trên máy này nghỉ' if on
                else 'OAK-D không trả lời, YOLO trên máy này làm thay'))
        return on

    def _rate(self):
        rate = float(self.get_parameter('infer_rate_hz').value)
        slow = float(self.get_parameter('station_infer_rate_hz').value)
        if self._mode != contract.MODE_PERSON and slow > 0:
            rate = min(rate, slow)
        return max(rate, 0.1)

    def _on_info(self, msg):
        if msg.k[0] > 0:
            self._fx = float(msg.k[0])
            self._info_width = int(msg.width)

    def _on_depth(self, msg):
        try:
            self._depth = image_to_numpy(msg)
        except ValueError as exc:
            self.get_logger().warn(str(exc), throttle_duration_sec=10.0)
            return
        self._depth_scale = 1.0 if msg.encoding == '32FC1' else float(
            self.get_parameter('depth_scale').value)
        self._depth_rx = time.monotonic()

    def _on_image(self, msg):
        now_mono = time.monotonic()
        self._last_frame_rx = now_mono
        if self.deferring():
            return
        if now_mono - self._last_infer < 1.0 / self._rate():
            return
        self._last_infer = now_mono
        try:
            frame = image_to_numpy(msg)
        except ValueError as exc:
            self.get_logger().warn(str(exc), throttle_duration_sec=10.0)
            return
        try:
            self._persons = self._detect(frame, msg.header)
        except Exception as exc:  # noqa: BLE001 - one bad frame/library must not kill the node
            # e.g. numpy 2 installed by another pip package: torch built for numpy 1 fails
            # only when there IS a person (boxes.numpy()), so the node used to die exactly
            # then and the web kept showing the last empty frame. Keep running, report it,
            # and leave _persons_rx old so the message reads "detector not healthy".
            self.get_logger().error(
                f'Lỗi nhận diện người: {type(exc).__name__}: {exc}. Nếu báo Numpy / '
                "_ARRAY_API: pip install 'numpy<2' (xem HUONG_DAN_CHAY mục 13)",
                throttle_duration_sec=10.0)
            self._persons = []
            self._publish_debug_error(frame, msg.header)
            return
        self._persons_rx = time.monotonic()

    def _detect(self, frame, header=None):
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        kwargs = dict(classes=[0], conf=float(get('conf')), iou=float(get('iou')),
                      imgsz=int(get('imgsz')),
                      verbose=False)
        if get('device'):
            kwargs['device'] = get('device')
        if get('use_tracker'):
            result = self._model.track(frame, persist=True, **kwargs)[0]
        else:
            result = self._model.predict(frame, **kwargs)[0]

        boxes = result.boxes
        if boxes is None or len(boxes) == 0:
            self._publish_debug(frame, [], [], header)
            return []
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().numpy()
        ids = (boxes.id.cpu().numpy().astype(int).tolist()
               if boxes.id is not None else [None] * len(xyxy))

        height, width = frame.shape[:2]
        if self._fx is not None and self._info_width:
            fx = self._fx * width / self._info_width
        else:
            fx = fx_from_hfov(width, float(get('hfov_deg')))
        depth_fresh = (self._depth is not None
                       and time.monotonic() - self._depth_rx < float(get('stale_after_s')))
        now = self.get_clock().now().nanoseconds * 1e-9

        persons, drawn = [], []
        for box, conf, track_id in zip(xyxy, confs, ids):
            bearing = bearing_deg((box[0] + box[2]) / 2.0, width / 2.0, fx)
            distance, source = None, None
            if depth_fresh:
                distance = depth_median_m(
                    self._depth, scale_bbox(box, (height, width), self._depth.shape[:2]),
                    self._depth_scale, min_m=float(get('min_depth_m')),
                    max_m=float(get('max_depth_m')))
                source = 'depth' if distance is not None else None
            if distance is None and get('size_fallback'):
                # no depth, or depth has no value on this person (too close, holes)
                if self._fx is None and not self._fx_warned:
                    # the TB4 preview is a square crop: the full-frame hfov_deg makes fx too
                    # small and every distance from the box size too short
                    self._fx_warned = True
                    self.get_logger().warn(
                        'Chưa nhận CameraInfo (camera_info_topic, robot_ns?): khoảng cách theo '
                        f"khung người dùng fx đoán từ hfov_deg={get('hfov_deg')}, có thể ngắn "
                        'hơn thật nhiều (người ở xa vẫn báo gần, robot dừng)')
                distance, source = size_distance_m(
                    box, frame.shape, fx, person_height_m=float(get('person_height_m')),
                    camera_height_m=float(get('camera_height_m')))
            approaching = False
            if track_id is not None:
                distance, bearing, approaching = self._smoother.update(
                    track_id, now, distance, bearing)
            person = contract.make_person(track_id, distance, bearing, float(conf),
                                          approaching, source)
            persons.append(person)
            drawn.append(box)
        self._smoother.prune(now)
        self._publish_debug(frame, drawn, persons, header)
        order = sorted(range(len(persons)), key=lambda i: (
            persons[i]['distance_m'] is None, persons[i]['distance_m'] or 0.0))
        return [persons[i] for i in order]

    def _publish_debug(self, frame, boxes, persons, header):
        if self._debug_pub is None:
            return
        from voice_person_perception.person_draw import draw_persons
        image = draw_persons(frame, boxes, persons)
        msg = numpy_to_image(image, 'bgr8', header.frame_id if header else '',
                             header.stamp if header else None)
        self._debug_pub.publish(msg)

    def _publish_debug_error(self, frame, header):
        """The camera picture with a red 'DETECTOR ERROR' line, so the web shows that
        detection is broken instead of a normal picture with nobody in it."""
        if self._debug_pub is None:
            return
        import cv2
        image = frame.copy()
        cv2.putText(image, 'DETECTOR ERROR - see log', (8, 24), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (40, 40, 220), 2, cv2.LINE_AA)
        self._debug_pub.publish(numpy_to_image(
            image, 'bgr8', header.frame_id if header else '', header.stamp if header else None))

    def _publish(self):
        if self.deferring():
            return                      # oakd_person_node publishes /person_detections
        now_mono = time.monotonic()
        frame_age = None if self._last_frame_rx is None else now_mono - self._last_frame_rx
        result_age = now_mono - self._persons_rx
        stale = float(self.get_parameter('stale_after_s').value)
        # healthy = a detection result (not just a camera frame) is recent. A slow YOLO
        # (CPU, > result_ttl_s per frame) must read as "detector behind", never as
        # "nobody there"; results are kept for at least two inference periods.
        ttl = max(float(self.get_parameter('result_ttl_s').value),
                  2.0 / max(0.1, self._rate()))
        # a deliberately slow rate (infer_rate_hz < 2) is not "behind": allow two periods
        healthy = frame_age is not None and frame_age < stale and \
            result_age < max(stale, ttl)
        persons = self._persons if (healthy and result_age < ttl) else []
        stamp = self.get_clock().now().nanoseconds * 1e-9
        msg = String()
        msg.data = contract.dumps(contract.make_person_message(stamp, persons, healthy,
                                                               frame_age))
        self._pub.publish(msg)


def main(args=None):
    rclpy.init(args=args)
    node = PersonDetectorNode()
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
