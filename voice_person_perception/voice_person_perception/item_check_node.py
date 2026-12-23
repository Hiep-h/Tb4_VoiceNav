"""Checks the goods for things not allowed, and learns new ones. Runs only when asked.

    ros2 run voice_person_perception item_check_node     (demo.launch.py inspect:=true)

/hri/item_check/request (std_msgs/String JSON), from mission_manager:
    {"request_id", "action": "check", "prepare_s": 2.0}
                                             button 3 at the pickup: wait prepare_s (time
                                             to hold the goods up, round 26), then 1-1.5 s
                                             of pictures
    {"action": "test"}                       the same, from the web (no order involved)
    {"action": "background"}                 teaching: picture WITHOUT the object
    {"action": "sample", "name": "Bật lửa"}  teaching: picture WITH the object (3-5 times,
                                             turned a little each time)
    {"action": "delete", "name": "Bật lửa"}  (only what was taught here, not the repo pack)
    {"action": "export"}                     everything (pack + here) -> export_file, one
                                             .npz to put in the repo (round 27)
/hri/item_check/result: {"request_id", "action", "ok", "found": [{"name", "source",
    "score", "frames"}], "frames", "text"}
/hri/banned_items (latched): {"taught": [{"name", "samples"}], "coco": {label: name},
    "own": [name]}: own = things our own detector knows

Layers (item_check.py): YOLO COCO labels (banned_coco) + our own detector (own_model, made
by item_train.py) + taught items (ORB). Nothing is computed between requests.
"""

import json
import os
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import Image
from std_msgs.msg import String

from voice_person_perception import item_check, robot_ns
from voice_person_perception.ros_image import image_to_numpy

# the last picture of a check that found something, for the web (same laptop as the web)
LAST_IMAGE = '~/.tb4_mission/item_check_last.jpg'
REQUEST_TOPIC = '/hri/item_check/request'
RESULT_TOPIC = '/hri/item_check/result'
ITEMS_TOPIC = '/hri/banned_items'


class ItemCheckNode(Node):

    def __init__(self):
        super().__init__('item_check_node')
        self.declare_parameter('image_topic', '/oakd/rgb/preview/image_raw')
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('items_dir', item_check.ITEMS_DIR)
        # round 27: the repo pack (config/banned_items.npz): auto | '' (none) | a path
        self.declare_parameter('pack_file', 'auto')
        # the web's "Xuất gói" writes here (then download it / copy it into the repo)
        self.declare_parameter('export_file', '~/.tb4_mission/' + item_check.PACK_NAME)
        self.declare_parameter('model', 'yolov8n.pt')      # the person detector's model
        self.declare_parameter('banned_coco', json.dumps(item_check.BANNED_COCO,
                                                         ensure_ascii=False))
        # our own detector (config/banned_yolo.pt): auto | '' (none) | a path
        self.declare_parameter('own_model', 'auto')
        self.declare_parameter('own_min_score', item_check.MIN_SCORE)
        self.declare_parameter('min_score', item_check.MIN_SCORE)
        self.declare_parameter('min_inliers', item_check.MIN_INLIERS)
        self.declare_parameter('frames', 5)
        self.declare_parameter('window_s', 1.5)
        self.declare_parameter('min_frames', 2)
        # round 26: seconds between button 3 and the first picture (the request's
        # prepare_s wins; 0 in quick tests)
        self.declare_parameter('prepare_s', 2.0)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self.banned = json.loads(get('banned_coco'))
        pack = str(get('pack_file') or '')
        pack = item_check.default_pack() if pack == 'auto' else pack
        self.library = item_check.Library(get('items_dir'), pack=pack or None)
        if self.library.pack_error:
            self.get_logger().error(self.library.pack_error)
        elif self.library.pack:
            self.get_logger().info(f'Gói vật cấm: {pack} ({len(self.library.pack)} vật)')
        own = str(get('own_model') or '')
        own = item_check.default_pack(item_check.OWN_MODEL) if own == 'auto' else own
        self._own_path = os.path.expanduser(own) if own else ''
        if self._own_path and not os.path.isfile(self._own_path):
            if get('own_model') != 'auto':
                self.get_logger().error(f'Không có mô hình vật cấm {self._own_path}')
            self._own_path = ''
        self._own = None
        self._model = None
        self._frame, self._frame_at = None, 0.0
        self._background, self._background_at = None, 0.0
        self._lock = threading.Lock()
        self._busy = False
        self._busy_lock = threading.Lock()   # R24.6: one request at a time
        self._model_lock = threading.Lock()
        topic = robot_ns.name(robot_ns.resolve(get('robot_ns')), get('image_topic'))
        self.create_subscription(Image, topic, self._on_image, qos_profile_sensor_data)
        self.create_subscription(String, REQUEST_TOPIC, self._on_request, 10)
        self._pub = self.create_publisher(String, RESULT_TOPIC, 10)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._items_pub = self.create_publisher(String, ITEMS_TOPIC, latched)
        self._publish_items()
        # R24.6: load YOLO now, not on the first button 3 (3-6 s on the CPU)
        threading.Thread(target=self._warm_up, daemon=True).start()
        self.get_logger().info(f'item_check_node: ảnh {topic}; vật cấm COCO '
                               f'{", ".join(self.banned.values())}; đã dạy '
                               f'{len(self.library.items)} vật')

    # ----- inputs -----

    def _on_image(self, msg):
        with self._lock:
            self._frame, self._frame_at = msg, time.monotonic()

    def _latest(self, max_age=1.0, after=None):
        """-> (frame, arrival time) or (None, None); `after`: only a picture newer than that
        (R24.7: a slow camera must not count the same picture twice)."""
        with self._lock:
            msg, at = self._frame, self._frame_at
        if msg is None or time.monotonic() - at > max_age or (after is not None and at <= after):
            return None, None
        try:
            frame = image_to_numpy(msg)
        except ValueError:
            return None, None
        return (frame, at) if frame.ndim == 3 else (None, None)

    def _on_request(self, msg):
        try:
            req = json.loads(msg.data)
        except ValueError:
            return
        action = str(req.get('action', 'check'))
        rid = str(req.get('request_id', ''))
        with self._busy_lock:
            busy, self._busy = self._busy, True
        if busy:
            self._reply(rid, action, False, [], 0, 'Đang bận kiểm tra lần trước')
            return
        # the checks take ~1.5 s of pictures: not in the subscription callback
        threading.Thread(target=self._run, args=(rid, action, req), daemon=True).start()

    # ----- work -----

    def _warm_up(self):
        try:
            import numpy as np
            self._yolo(np.zeros((64, 64, 3), np.uint8))
            self._own_found(np.zeros((64, 64, 3), np.uint8), 0.5)
            self._publish_items()                # now with the names in our own detector
            self.get_logger().info('YOLO sẵn sàng cho kiểm tra hàng')
        except Exception as exc:  # noqa: BLE001 - the taught layer still works
            self.get_logger().warn(f'Chưa nạp được YOLO ({exc}): chỉ dùng vật đã dạy')

    def _yolo(self, frame):
        with self._model_lock:
            if self._model is None:
                from ultralytics import YOLO
                self._model = YOLO(self.get_parameter('model').value)
        res = self._model.predict(frame, verbose=False, conf=0.25)[0]
        names = res.names
        return [(names[int(c)], float(s))
                for c, s in zip(res.boxes.cls.tolist(), res.boxes.conf.tolist())]

    def _own_found(self, frame, min_score):
        if not self._own_path:
            return {}
        from voice_person_perception import item_train
        with self._model_lock:
            if self._own is None:
                from ultralytics import YOLO
                self._own = YOLO(self._own_path)
        return item_train.own_found(self._own, frame, min_score)

    def _check(self, rid, action):
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        n, window = int(get('frames')), float(get('window_s'))
        per_frame, taken, end, last, seen = [], 0, time.monotonic() + window, None, None
        while taken < n and time.monotonic() < end + 1.0:
            frame, at = self._latest(after=seen)
            if frame is None:
                time.sleep(0.05)
                continue
            seen = at
            try:
                coco = item_check.coco_found(self._yolo(frame), self.banned,
                                             float(get('min_score')))
            except Exception as exc:  # noqa: BLE001 - no YOLO: the taught layer still runs
                self.get_logger().warn(f'YOLO lỗi ({exc}): chỉ dùng vật đã dạy',
                                       throttle_duration_sec=30.0)
                coco = {}
            try:
                own = self._own_found(frame, float(get('own_min_score')))
            except Exception as exc:  # noqa: BLE001 - the other layers still run
                self.get_logger().warn(f'Mô hình vật cấm lỗi: {exc}',
                                       throttle_duration_sec=30.0)
                own = {}
            taught = self.library.match(frame, int(get('min_inliers')))
            if coco or own or taught:
                last = frame
            per_frame.append({'coco': coco, 'own': own, 'taught': taught})
            taken += 1
            time.sleep(max(0.0, window / n - 0.05))
        if len(per_frame) < int(get('min_frames')):
            # R24.7: one picture is not enough to call it either way
            self._reply(rid, action, False, [], len(per_frame),
                        'Camera robot gửi quá ít ảnh (camera chậm hoặc mất kết nối)')
            return
        ok, found = item_check.decide(per_frame, int(get('min_frames')), self.banned)
        text = 'Hàng hợp lệ' if ok else 'Phát hiện: ' + ', '.join(f['name'] for f in found)
        if not ok and last is not None:
            self._save_image(last)
        self._reply(rid, action, ok, found, len(per_frame), text)

    def _save_image(self, frame):
        try:
            import cv2
            path = os.path.expanduser(LAST_IMAGE)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            cv2.imwrite(path + '.tmp.jpg', frame)
            os.replace(path + '.tmp.jpg', path)
        except Exception as exc:  # noqa: BLE001 - the picture is a nicety, the answer is not
            self.get_logger().warn(f'Không lưu được ảnh: {exc}')

    def _run(self, rid, action, req):
        try:
            # R24.6: _busy was set in _on_request
            if action in ('check', 'test'):
                prepare = req.get('prepare_s', self.get_parameter('prepare_s').value
                                  if action == 'check' else 0.0)
                try:
                    prepare = min(max(float(prepare), 0.0), 5.0)
                except (TypeError, ValueError):
                    prepare = 0.0
                if prepare > 0:
                    time.sleep(prepare)
                self._check(rid, action)
            elif action == 'background':
                frame, _ = self._latest()
                if frame is None:
                    self._reply(rid, action, False, [], 0, 'Không có ảnh từ camera robot')
                    return
                self._background, self._background_at = frame, time.monotonic()
                self._reply(rid, action, True, [], 1, 'Đã chụp nền. Giờ đưa vật vào '
                            'đúng chỗ đó rồi bấm Chụp mẫu')
            elif action == 'sample':
                frame, _ = self._latest()
                if frame is None:
                    self._reply(rid, action, False, [], 0, 'Không có ảnh từ camera robot')
                    return
                bg = self._background if time.monotonic() - self._background_at < 300 \
                    else None
                ok, text = self.library.add_sample(req.get('name'), frame, bg)
                self._reply(rid, action, ok, [], 1, text)
                self._publish_items()
            elif action == 'export':
                path = os.path.expanduser(self.get_parameter('export_file').value)
                try:
                    info = self.library.export_pack(path)
                    self._reply(rid, action, True, [], 0,
                                f"Đã xuất {info['items']} vật, {info['samples']} mẫu "
                                f"({info['bytes'] // 1024} KB) ra {path}")
                except OSError as exc:
                    self._reply(rid, action, False, [], 0, f'Không xuất được gói: {exc}')
            elif action == 'delete':
                ok, text = self.library.delete(str(req.get('name', '')))
                self._reply(rid, action, ok, [], 0, text)
                self._publish_items()
            else:
                self._reply(rid, action, False, [], 0, f'Không hiểu yêu cầu {action}')
        finally:
            self._busy = False

    def _reply(self, rid, action, ok, found, frames, text):
        self._pub.publish(String(data=item_check.result_message(rid, action, ok, found,
                                                                frames, text)))
        self.get_logger().info(f'{action}: {text}')

    def _own_names(self):
        """Things our own detector knows; empty until it is loaded (_warm_up)."""
        from voice_person_perception.item_train import OTHER
        return [n for n in self._own.names.values() if n != OTHER] if self._own else []

    def _publish_items(self):
        self._items_pub.publish(String(data=json.dumps(
            {'taught': self.library.listing(), 'coco': self.banned, 'own': self._own_names(),
             # R27.1: only a pack file that is really there
             'pack': self.library.pack_path if self.library.pack_path and
             os.path.isfile(self.library.pack_path) else None,
             'pack_error': self.library.pack_error,
             'export_file': os.path.expanduser(self.get_parameter('export_file').value)},
            ensure_ascii=False)))


def main(args=None):
    rclpy.init(args=args)
    node = ItemCheckNode()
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
