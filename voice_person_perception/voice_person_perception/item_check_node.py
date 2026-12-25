"""Checks the goods for things not allowed, and learns new ones. Runs only when asked.

    ros2 run voice_person_perception item_check_node     (demo.launch.py inspect:=true)

/hri/item_check/request (std_msgs/String JSON), from mission_manager:
    {"request_id", "action": "check", "prepare_s": 2.0}
                                             button 3 at the pickup: wait prepare_s (time
                                             to hold the goods up, round 26), then looks
                                             window_s, counted from the end of the robot's
                                             sentence; stops early when something is found
    {"action": "test"}                       the same, from the web (no order involved)
    {"action": "background"}                 teaching: picture WITHOUT the object
    {"action": "sample", "name": "Bật lửa"}  teaching: picture WITH the object (3-5 times,
                                             turned a little each time)
    {"action": "delete", "name": "Bật lửa"}  (only what was taught here, not the repo pack)
    {"action": "export"}                     everything (pack + here) -> export_file, one
                                             .npz to put in the repo (round 27)
/hri/item_check/result: {"request_id", "action", "ok", "found": [{"name", "source",
    "score", "frames"}], "frames", "text", "seen"}; seen false: nothing was held up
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
from std_msgs.msg import Bool, String

from voice_person_perception import item_check, robot_ns
from voice_person_perception.contract import ASR_MUTE_TOPIC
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
        # JSON list: things our own detector knows but that may be delivered
        self.declare_parameter('own_allowed', json.dumps(item_check.OWN_ALLOWED,
                                                         ensure_ascii=False))
        self.declare_parameter('own_min_score', item_check.MIN_SCORE)
        self.declare_parameter('min_score', item_check.MIN_SCORE)
        self.declare_parameter('min_inliers', item_check.MIN_INLIERS)
        # our own detector on enlarged parts of the picture (small, far things); 0 = off
        self.declare_parameter('zoom_min_score', item_check.ZOOM_SCORE)
        # looks for window_s after the robot has finished speaking; found = seen in
        # min_frames of `frames` pictures in a row
        self.declare_parameter('window_s', 5.0)
        self.declare_parameter('frames', 5)
        self.declare_parameter('min_frames', 2)
        # every check is kept here (pictures + ket_qua.json), the newest keep_checks; 0 = off
        self.declare_parameter('checks_dir', item_check.CHECKS_DIR)
        self.declare_parameter('keep_checks', 100)
        # round 26: seconds between button 3 and the first picture (the request's
        # prepare_s wins; 0 in quick tests)
        self.declare_parameter('prepare_s', 2.0)
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self.banned = json.loads(get('banned_coco'))
        self.allowed = tuple(json.loads(get('own_allowed') or '[]'))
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
        self._speaking, self._spoke_at = False, None      # /asr_mute: the robot speaks
        self._lock = threading.Lock()
        self._busy = False
        self._busy_lock = threading.Lock()   # R24.6: one request at a time
        self._model_lock = threading.Lock()
        topic = robot_ns.name(robot_ns.resolve(get('robot_ns')), get('image_topic'))
        self.create_subscription(Image, topic, self._on_image, qos_profile_sensor_data)
        self.create_subscription(String, REQUEST_TOPIC, self._on_request, 10)
        self.create_subscription(Bool, ASR_MUTE_TOPIC, self._on_mute, 10)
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

    def _on_mute(self, msg):
        self._speaking, self._spoke_at = bool(msg.data), time.monotonic()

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
        return [(names[int(c)], float(s), tuple(b)) for c, s, b in zip(
            res.boxes.cls.tolist(), res.boxes.conf.tolist(), res.boxes.xyxy.tolist())]

    def _own_found(self, frame, min_score, zoom_score=None):
        if not self._own_path:
            return {}
        from voice_person_perception import item_train
        with self._model_lock:
            if self._own is None:
                from ultralytics import YOLO
                self._own = YOLO(self._own_path)
        return item_train.own_seen(self._own, frame, min_score, zoom_score, self.allowed)

    def _look(self, frame):
        """What the three layers see in one picture (see item_check.decide)."""
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        out = {'coco': {}, 'coco_boxes': {}, 'own': {}, 'own_boxes': {},
               'allowed': {}, 'allowed_boxes': {}}
        try:
            seen = self._yolo(frame)
            out['coco'] = item_check.coco_found([(n, s) for n, s, _ in seen], self.banned,
                                                float(get('min_score')))
            for n, s, box in seen:
                if out['coco'].get(n) == s:
                    out['coco_boxes'][n] = box
        except Exception as exc:  # noqa: BLE001 - no YOLO: the taught layer still runs
            self.get_logger().warn(f'YOLO lỗi ({exc}): chỉ dùng vật đã dạy',
                                   throttle_duration_sec=30.0)
        try:
            zoom = float(get('zoom_min_score'))
            for n, (s, box) in self._own_found(frame, float(get('own_min_score')),
                                               zoom if zoom > 0 else None).items():
                kind = 'allowed' if n in self.allowed else 'own'
                out[kind][n], out[kind + '_boxes'][n] = s, box
        except Exception as exc:  # noqa: BLE001 - the other layers still run
            self.get_logger().warn(f'Mô hình vật cấm lỗi: {exc}', throttle_duration_sec=30.0)
        out['taught'] = self.library.match(frame, int(get('min_inliers')))
        return out

    def _check(self, rid, action, before=None, asked=None):
        """before: a picture taken when the button was pressed; asked: that moment."""
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        window, need = float(get('window_s')), int(get('min_frames'))
        watch = item_check.Watch(int(get('frames')), need, self.banned)
        frames, sharp, blurred, last, seen, present = [], [], 0, None, None, False
        start = time.monotonic()
        asked = start if asked is None else asked
        while True:
            now = time.monotonic()
            spoke = self._spoke_at if self._spoke_at and self._spoke_at >= asked else None
            if now >= item_check.look_until(start, now, window, spoke, self._speaking):
                break
            frame, at = self._latest(after=seen)
            if frame is None:
                time.sleep(0.03)
                continue
            seen = at
            frames.append(frame)
            sharp.append(item_check.sharpness(frame))
            before = frame if before is None else before
            present = present or item_check.changed(before, frame) or \
                item_check.changed(frames[0], frame)
            if sharp[-1] < item_check.BLUR_RATIO * max(sharp):
                blurred += 1
                continue
            got = self._look(frame)
            if got['coco'] or got['own'] or got['taught']:
                last = frame
            if watch.add(got):
                break
        found, clear = watch.found(), len(watch.frames)
        if found:
            ok, seen_goods, result = False, True, 'vat-cam'
            text = 'Phát hiện: ' + ', '.join(f['name'] for f in found)
            if last is not None:
                self._save_image(last)
        elif len(frames) < need:
            # R24.7: one picture is not enough to call it either way
            ok, seen_goods, result = False, True, 'it-anh'
            text = 'Camera robot gửi quá ít ảnh (camera chậm hoặc mất kết nối)'
        elif not present:
            ok, seen_goods, result = False, False, 'chua-thay-hang'
            text = 'Chưa thấy hàng trước camera: đưa lại gần và lắc nhẹ'
        elif clear < need:
            ok, seen_goods, result = False, True, 'nhoe'
            text = 'Ảnh bị nhòe: giữ yên hàng trước camera'
        else:
            ok, seen_goods, result, text = True, True, 'hop-le', 'Hàng hợp lệ'
        self._reply(rid, action, ok, found, len(frames), text, seen_goods)
        self._save_check(frames, {
            'result': result, 'action': action, 'request_id': rid, 'text': text,
            'found': found, 'pictures': len(frames), 'blurred': blurred,
            'seconds': round(time.monotonic() - start, 1),
            'sharpness': [round(s) for s in sharp],
            'looked': [{k: f[k] for k in ('coco', 'own', 'allowed', 'taught')}
                       for f in watch.frames]})

    def _save_check(self, frames, info):
        """Every check, also "hợp lệ": to see later why something was missed."""
        folder, keep = self.get_parameter('checks_dir').value, \
            int(self.get_parameter('keep_checks').value)
        if not folder or keep <= 0 or not frames:
            return
        try:
            item_check.save_check(folder, frames, info, keep)
        except Exception as exc:  # noqa: BLE001 - the answer is already sent
            self.get_logger().warn(f'Không lưu được lần kiểm tra: {exc}')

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
                before, asked = self._latest()[0], time.monotonic()
                if prepare > 0:
                    time.sleep(prepare)
                self._check(rid, action, before, asked)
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

    def _reply(self, rid, action, ok, found, frames, text, seen=True):
        self._pub.publish(String(data=item_check.result_message(rid, action, ok, found,
                                                                frames, text, seen)))
        self.get_logger().info(f'{action}: {text}')

    def _own_names(self):
        """Things our own detector knows; empty until it is loaded (_warm_up)."""
        from voice_person_perception.item_train import OTHER
        return [n for n in self._own.names.values()
                if n != OTHER and n not in self.allowed] if self._own else []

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
