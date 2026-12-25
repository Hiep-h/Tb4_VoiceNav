"""/speech_text -> /voice/intent (team contract, docs/interfaces.md section 2).

One message per command, each with its own request_id. The same command heard
twice within dedupe_window_s is sent once.
"""

import json
import os
import time

import rclpy
import yaml
from rclpy.node import Node
from std_msgs.msg import String

from voice_person_perception import contract
from voice_person_perception.intent import load_destinations, parse_utterance


def _default_destinations_file():
    try:
        from ament_index_python.packages import get_package_share_directory
        path = os.path.join(get_package_share_directory('voice_person_perception'),
                            'config', 'destinations.yaml')
        if os.path.isfile(path):
            return path
    except Exception:
        pass
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, '..', 'config', 'destinations.yaml')


class IntentResolverNode(Node):

    def __init__(self):
        super().__init__('intent_resolver_node')
        self.declare_parameter('destinations_file', '')
        self.declare_parameter('accept', 0.75)
        self.declare_parameter('confident', 0.97)
        self.declare_parameter('margin', 0.10)
        self.declare_parameter('min_asr_conf', 0.6)
        self.declare_parameter('dedupe_window_s', 1.5)
        # UNKNOWN is not in the team contract; on by default so the GUI/robot can
        # say "không hiểu". Mission Manager should ignore it (or answer INVALID).
        self.declare_parameter('publish_unknown', True)

        path = self.get_parameter('destinations_file').value
        if path in ('', 'auto'):
            path = _default_destinations_file()
        self._path = path
        self._mtime = os.path.getmtime(path)
        self._destinations = self._load(path)
        self.get_logger().info(
            f'Đã nạp {len(self._destinations)} điểm đến từ {os.path.abspath(path)}')
        # a station or alias added in the station window / web: used without a restart
        self.create_timer(2.0, self._reload_if_changed)

        self._seq = 0
        self._session = time.strftime('%H%M%S')  # keeps request_id unique across restarts
        self._last = (None, None, None, None, None, -1e9)
        self._pub = self.create_publisher(String, contract.VOICE_INTENT_TOPIC, 10)
        self.create_subscription(String, contract.SPEECH_TEXT_TOPIC, self._on_text, 10)

    @staticmethod
    def _load(path):
        with open(path, encoding='utf-8') as f:
            return load_destinations(yaml.safe_load(f))

    def _reload_if_changed(self):
        try:
            mtime = os.path.getmtime(self._path)
            if mtime == self._mtime:
                return
            self._destinations = self._load(self._path)
            self._mtime = mtime
            self.get_logger().info(f'Đã đọc lại file trạm: {len(self._destinations)} điểm đến')
        except Exception as exc:  # noqa: BLE001 - half-written file: keep the old list
            self.get_logger().warn(f'Đọc lại file trạm lỗi, dùng bản cũ: {exc}',
                                   throttle_duration_sec=10.0)

    def _on_text(self, msg):
        text, asr_conf = msg.data, 1.0
        try:
            payload = json.loads(msg.data)
            text = payload['text']
            asr_conf = float(payload.get('asr_conf', 1.0))
        except (ValueError, KeyError, TypeError):
            pass  # plain text, e.g. typed with `ros2 topic pub`

        p = self.get_parameter
        result = parse_utterance(
            text, self._destinations, asr_conf=asr_conf,
            accept=p('accept').value, confident=p('confident').value,
            margin=p('margin').value, min_asr_conf=p('min_asr_conf').value)

        if result.intent == contract.INTENT_UNKNOWN and not p('publish_unknown').value:
            self.get_logger().info(f'"{text}" -> không phải lệnh, bỏ qua')
            return
        now = self.get_clock().now().nanoseconds * 1e-9
        key = (result.intent, result.source, result.destination, result.recipient,
               result.pin)
        if key == self._last[:5] and now - self._last[5] < p('dedupe_window_s').value:
            return
        self._last = key + (now,)

        self._seq += 1
        request_id = f'voice-{self._session}-{self._seq:04d}'
        out = String()
        out.data = contract.dumps(contract.make_voice_intent(
            request_id, now, text, result.intent, result.source, result.destination,
            result.confidence, result.needs_confirm, result.candidates, result.recipient,
            result.pin))
        self._pub.publish(out)
        route = ''
        if result.source or result.destination:
            route = f" {result.source or '?'} -> {result.destination or '?'}"
        self.get_logger().info(
            f'"{text}" -> {result.intent}{route} '
            f'(conf {result.confidence:.2f}, xác nhận={result.needs_confirm}, {request_id})')


def main(args=None):
    rclpy.init(args=args)
    node = IntentResolverNode()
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
