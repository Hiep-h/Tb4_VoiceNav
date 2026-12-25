"""Mission Manager node: orders + permissions + web server, on top of ROS 2.

In:  /voice/intent (voice_person_perception), /navigation/status + /navigation/response
     (navigation_client), /person_detections, /map, TF map->base_link, camera image,
     /delivery/request (JSON from other ROS nodes, trusted as role `ros_request_role`).
     /asr_status (microphone), /battery_state, /dock_status (TurtleBot 4).
Out: /navigation/command, /delivery/status (each change + active order every second),
     /delivery/response (one per request), /tts/say (sentences for tts_node),
     /asr_listen (web push-to-talk), /cmd_vel zero on emergency stop, /cmd_audio beeps,
     Dock/Undock actions, and the web page on http://<laptop>:8080.

All messages are JSON in std_msgs/String until ARCH-01 fixes the message types.
"""

from __future__ import annotations

import json
import math
import os
import signal
import socket
import threading
import time

import numpy as np
import rclpy
import yaml
from nav_msgs.msg import OccupancyGrid, Path
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from geometry_msgs.msg import PoseWithCovarianceStamped, Twist, TwistStamped
from sensor_msgs.msg import BatteryState, Image
from std_msgs.msg import Bool, Int32, String

from mission_manager.auth import LoginLimiter, Sessions, Store
from mission_manager.bridge import Bridge
from mission_manager import hmi, robot_ns
from mission_manager.core import (BEEP_TUNES, LIGHT_RGB, ROLES, SYSTEM, VOICE_POLICIES,
                                  Actor, MissionCore, battery_beeps)

VOICE_INTENT_TOPIC = '/voice/intent'
NAV_COMMAND_TOPIC = '/navigation/command'
NAV_RESPONSE_TOPIC = '/navigation/response'
NAV_STATUS_TOPIC = '/navigation/status'
PERSON_TOPIC = '/person_detections'
DELIVERY_REQUEST_TOPIC = '/delivery/request'
DELIVERY_STATUS_TOPIC = '/delivery/status'
DELIVERY_RESPONSE_TOPIC = '/delivery/response'


def _bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def dumps(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def default_stations_file():
    try:
        from ament_index_python.packages import get_package_share_directory
        path = os.path.join(get_package_share_directory('voice_person_perception'),
                            'config', 'destinations.yaml')
        if os.path.isfile(path):
            return path
    except Exception:
        pass
    return None


def static_dir():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
    if os.path.isfile(os.path.join(here, 'index.html')):
        return here
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(get_package_share_directory('mission_manager'), 'static')


def read_stations(data):
    """destinations.yaml -> [{'id', 'name', 'aliases', 'pose'}] (pose None if not marked)."""
    out = []
    for item in (data or {}).get('destinations', []):
        pose = item.get('pose')
        out.append({
            'id': str(item['id']).upper(),
            'name': item.get('name', str(item['id'])),
            'aliases': list(item.get('aliases', [])),
            'pose': None if not pose else {'x': float(pose['x']), 'y': float(pose['y']),
                                           'yaw': float(pose.get('yaw', 0.0))},
        })
    return out


def image_to_rgb(msg):
    """sensor_msgs/Image (bgr8, rgb8, mono8, bgra8, rgba8) -> HxWx3 uint8, or None."""
    channels = {'bgr8': 3, 'rgb8': 3, 'mono8': 1, 'bgra8': 4, 'rgba8': 4}.get(msg.encoding)
    if channels is None:
        return None
    arr = np.frombuffer(bytes(msg.data), dtype=np.uint8)
    arr = arr.reshape(msg.height, msg.step)[:, :msg.width * channels]
    arr = arr.reshape(msg.height, msg.width, channels)
    if channels == 1:
        return np.repeat(arr, 3, axis=2)
    if msg.encoding.startswith('bgr'):
        return np.ascontiguousarray(arr[:, :, 2::-1])
    return np.ascontiguousarray(arr[:, :, :3])


def lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('10.255.255.255', 1))
            return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'


def make_parser(stations_path):
    """Text -> intent with the voice package's parser, or None if it is not installed."""
    try:
        from voice_person_perception.intent import load_destinations, parse_utterance
    except ImportError:
        return None
    state = {'mtime': None, 'dest': None}

    def parse(text):
        mtime = os.path.getmtime(stations_path)
        if state['mtime'] != mtime:
            with open(stations_path, encoding='utf-8') as f:
                state['dest'] = load_destinations(yaml.safe_load(f))
            state['mtime'] = mtime
        r = parse_utterance(text, state['dest'])
        return {'text': text, 'intent': r.intent, 'source_station': r.source,
                'destination_station': r.destination, 'confidence': round(r.confidence, 3),
                'needs_confirm': r.needs_confirm, 'candidates': r.candidates, 'pin': r.pin}
    return parse


class MissionManagerNode(Node):
    def __init__(self):
        super().__init__('mission_manager')
        # any type: `auto_confirm_s:=5` (int) and `:=5.0` (float) both work; values are cast below
        any_type = ParameterDescriptor(dynamic_typing=True)

        def p(name, default):
            self.declare_parameter(name, default, any_type)
        p('stations_file', 'auto')
        p('db_path', '~/.tb4_mission/mission.db')
        p('host', '0.0.0.0')
        p('port', 8080)
        p('ssl_certfile', 'none')
        p('ssl_keyfile', 'none')
        p('admin_password', 'none')
        p('voice_policy', 'confirm')
        # every order gets a 4-digit PIN + QR code; the goods are handed over only after
        # the robot camera read the QR (qr_node) or someone gave the PIN (web / voice)
        p('verify_recipient', False)
        # the camera looks for 👍 / the QR code only after button 4 at the station
        p('camera_on_demand', False)
        # the right QR / PIN at the drop-off ends the order (no extra "done")
        p('complete_on_verify', False)
        # after a delivery with nothing queued: back to the dock
        p('dock_after_delivery', False)
        p('dock_after_delivery_s', 10.0)      # time to take the goods off first
        # check the goods for things not allowed at the pickup (button 3, item_check_node)
        p('inspect_item', False)
        p('inspect_prepare_s', 2.0)           # round 26: button 3, then 2 s, then pictures
        # round 25B: microphone / speaker on the robot or the laptop ('' = leave as launched)
        p('robot_audio', '')
        # cloud orders (docs/KE_HOACH_WEB_CLOUD.md): '' = off, else the robot's env file
        p('cloud_env', '')
        p('max_queue', 10)
        p('loading_timeout_s', 300.0)
        p('unloading_timeout_s', 300.0)
        p('nav_ack_timeout_s', 5.0)
        p('stop_on_person', True)
        p('stop_distance_m', 0.5)
        p('approach_stop_distance_m', 1.2)   # person walking towards the robot
        p('stop_bearing_deg', 35.0)
        p('detour_after_s', 10.0)            # someone stays in the way: drive round (0 = wait)
        p('detour_stop_distance_m', 0.3)     # ...and stop when closer than this meanwhile
        p('clear_after_s', 2.0)
        p('camera_topic', '/person_detections/image')
        p('camera_rate_hz', 5.0)
        p('map_topic', '/map')
        p('map_frame', 'map')
        p('base_frame', 'base_link')
        p('ros_request_role', 'operator')
        p('auto_confirm_s', 0.0)
        p('initial_station', 'none')
        # dock_localize runs (demo localize_on_dock): on the dock it sets the pose itself
        p('dock_localize', False)
        p('default_source', 'none')
        p('require_login', False)
        p('dock_station', 'auto')
        p('low_battery_pct', 15.0)
        p('resume_battery_pct', 30.0)
        p('dock_when_idle_s', 0.0)
        p('beep', True)
        p('lightring', True)      # Create 3 LED ring shows red / yellow / blue / green
        # TurtleBot 4 Standard: OLED screen, buttons 3/4 and user LEDs on the robot
        p('robot_hmi', True)
        p('cmd_vel_topic', '/cmd_vel')
        # Humble TB4: Twist; Jazzy and later: TwistStamped. auto = from ROS_DISTRO
        p('cmd_vel_stamped', 'auto')
        p('open_browser', True)
        # TurtleBot 4 started with namespace:=/robot2: '' = $ROBOT_NAMESPACE, 'none' = none
        p('robot_ns', '')
        get = lambda name: self.get_parameter(name).value  # noqa: E731
        self._ns = robot_ns.resolve(get('robot_ns'))
        R = self._rn = lambda topic: robot_ns.name(self._ns, topic)  # noqa: E731
        if self._ns:
            self.get_logger().info(f'Robot namespace: /{self._ns}')

        policy = get('voice_policy')
        if policy not in VOICE_POLICIES:
            raise ValueError(f'voice_policy phải là {VOICE_POLICIES}, không phải {policy}')
        path = get('stations_file')
        if path in ('', 'auto'):
            path = default_stations_file()
        if not path or not os.path.isfile(os.path.expanduser(path)):
            raise FileNotFoundError(f'Không thấy file trạm: {path} (đặt stations_file:=...)')
        self._stations_path = os.path.abspath(os.path.expanduser(path))
        self._stations_mtime = None

        self.store = Store(get('db_path'))
        self._require_login = _bool(get('require_login'))
        # first admin password: env TB4_ADMIN_PASSWORD (not visible in `ps` or
        # `ros2 param get`), else the admin_password parameter, else random
        admin_pw = os.environ.get('TB4_ADMIN_PASSWORD') or get('admin_password')
        password = None
        if self._require_login:
            password = self.store.ensure_admin(None if admin_pw in ('', 'none') else admin_pw)
        if password:
            note = self.store.first_password_file()
            with open(os.open(note, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
                f.write(password + '\n')
            # never in the ROS log: the file (0600) is deleted once the password is changed
            self.get_logger().warn(
                f'Tạo tài khoản đầu tiên "admin"; mật khẩu: cat {note} '
                '(đăng nhập rồi đổi mật khẩu, file tự xóa)')

        core = MissionCore(
            [], voice_policy=policy, max_queue=int(get('max_queue')),
            loading_timeout_s=float(get('loading_timeout_s')),
            unloading_timeout_s=float(get('unloading_timeout_s')),
            nav_ack_timeout_s=float(get('nav_ack_timeout_s')),
            stop_on_person=_bool(get('stop_on_person')),
            stop_distance_m=float(get('stop_distance_m')),
            approach_stop_distance_m=float(get('approach_stop_distance_m')),
            stop_bearing_deg=float(get('stop_bearing_deg')),
            clear_after_s=float(get('clear_after_s')),
            detour_after_s=float(get('detour_after_s')),
            detour_stop_distance_m=float(get('detour_stop_distance_m')),
            auto_confirm_s=float(get('auto_confirm_s')),
            dock_station=None if str(get('dock_station')).lower() in ('', 'none')
            else get('dock_station'),
            low_battery_pct=float(get('low_battery_pct')),
            resume_battery_pct=float(get('resume_battery_pct')),
            dock_when_idle_s=float(get('dock_when_idle_s')),
            verify_recipient=_bool(get('verify_recipient')),
            camera_on_demand=_bool(get('camera_on_demand')),
            complete_on_verify=_bool(get('complete_on_verify')),
            dock_after_delivery=_bool(get('dock_after_delivery')),
            dock_after_delivery_s=float(get('dock_after_delivery_s')),
            inspect_item=_bool(get('inspect_item')),
            inspect_prepare_s=float(get('inspect_prepare_s')))
        default_source = str(get('default_source') or '').strip().upper()
        self.bridge = Bridge(core, self.store, parser=make_parser(self._stations_path),
                             publish=self._publish,
                             default_source=None if default_source in ('', 'NONE')
                             else default_source)
        self._reload_stations()
        for o in self.bridge.interrupted:
            self.get_logger().warn(
                f"Đơn {o['delivery_id']} ({o['source']} -> {o['destination']}) dừng giữa "
                'chừng lần chạy trước, đã đóng là FAILED' +
                (': HÀNG CÓ THỂ CÒN TRÊN KHAY' if o['loaded'] else ''))

        self._nav_pub = self.create_publisher(String, NAV_COMMAND_TOPIC, 10)
        self._status_pub = self.create_publisher(String, DELIVERY_STATUS_TOPIC, 10)
        self._response_pub = self.create_publisher(String, DELIVERY_RESPONSE_TOPIC, 10)
        self._say_pub = self.create_publisher(String, '/tts/say', 10)
        self._listen_pub = self.create_publisher(Bool, '/asr_listen', 10)
        self.bridge.on_listen = lambda on: self._listen_pub.publish(Bool(data=bool(on)))
        # round 25B: robot USB microphone / speaker (robot_audio.py on the Pi)
        audio_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                               durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._use_pub = self.create_publisher(String, '/audio/use', audio_qos)
        self._say_robot_pub = self.create_publisher(String, '/tts/say_robot', 10)
        self.bridge.on_audio_use = lambda use: self._use_pub.publish(String(data=use))
        self.bridge.on_say_robot = lambda text: self._say_robot_pub.publish(String(data=text))
        self.create_subscription(String, self._rn('/audio/status'),
                                 self._json(self.bridge.robot_audio), audio_qos)
        self._volume_pub = self.create_publisher(Int32, '/audio/volume', audio_qos)
        self.bridge.on_volume = lambda v: self._volume_pub.publish(Int32(data=v))
        self.bridge.on_volume(self.bridge.volume)        # what was chosen last time
        first = str(get('robot_audio')).strip().lower()
        if first:
            self.bridge.set_audio_use({'true': 'robot', 'false': 'laptop'}.get(first, first),
                                      None)
        stamped = str(get('cmd_vel_stamped')).lower()
        self._stamped = (os.environ.get('ROS_DISTRO', 'humble') not in ('humble', 'iron')
                         if stamped == 'auto' else _bool(stamped))
        self._cmd_vel_pub = self.create_publisher(TwistStamped if self._stamped else Twist,
                                                  R(get('cmd_vel_topic')), 10)
        self._zero_until = 0.0
        self._setup_create3(_bool(get('beep')), _bool(get('lightring')))
        self._setup_hmi(_bool(get('robot_hmi')))

        role = get('ros_request_role')
        if role not in ROLES + ('system',):
            raise ValueError(f'ros_request_role phải là {ROLES} hoặc system')
        self._ros_actor = Actor('ros', SYSTEM if role == 'system' else role, 'ROS')

        self.create_subscription(String, VOICE_INTENT_TOPIC,
                                 self._json(self.bridge.feed_voice), 10)
        self.create_subscription(String, NAV_STATUS_TOPIC,
                                 self._json(self.bridge.feed_nav_status), 10)
        self.create_subscription(String, NAV_RESPONSE_TOPIC,
                                 self._json(self.bridge.feed_nav_response), 10)
        self.create_subscription(String, PERSON_TOPIC,
                                 self._json(self.bridge.feed_persons), 10)
        self.create_subscription(
            String, DELIVERY_REQUEST_TOPIC,
            self._json(lambda m: self.bridge.feed_ros_request(m, self._ros_actor)), 10)
        map_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                             reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(OccupancyGrid, R(get('map_topic')), self._on_map, map_qos)
        # round 26: Nav2's proxemics layer and the people it is drawn around, on the web map;
        # then its global costmap and the path it follows
        self._on_grid(R('/proxemics_grid'), map_qos,
                      self.bridge.set_proxemics_grid, self.bridge.patch_proxemics)
        self._on_grid(R('/global_costmap/costmap'), map_qos,
                      self.bridge.set_costmap, self.bridge.patch_costmap)
        self.create_subscription(
            Path, R('/plan'), lambda m: self.bridge.set_plan(
                [(p.pose.position.x, p.pose.position.y) for p in m.poses]), 1)
        self.create_subscription(String, R('/proxemics/people'),
                                 self._json(self.bridge.proxemics_people), 10)
        self.create_subscription(String, '/sim/people', self._json(self.bridge.sim_people), 10)
        self.create_subscription(String, '/asr_status', self._json(self.bridge.feed_asr_status),
                                 10)
        # the robot's wifi IP, as on its screen (TurtleBot 4 publishes <ns>/ip)
        self.create_subscription(String, R('/ip'),
                                 lambda m: self.bridge.set_robot_ip(m.data),
                                 qos_profile_sensor_data)   # matches any publisher QoS
        self.create_subscription(BatteryState, R('/battery_state'), self._on_battery,
                                 qos_profile_sensor_data)
        self._camera_period = 1.0 / max(float(get('camera_rate_hz')), 0.1)
        self._camera_last = 0.0
        self.create_subscription(Image, get('camera_topic'), self._on_camera,
                                 qos_profile_sensor_data)

        self._tf = None
        try:
            from tf2_ros import Buffer
            self._tf = Buffer()
            self._tf_listener = robot_ns.listen_tf(self._tf, self, self._ns)
        except ImportError:
            self.get_logger().warn('Không có tf2_ros: web không hiện vị trí robot')

        self._setup_localize(get('map_frame'))
        self._cloud_stop = threading.Event()
        self._setup_cloud(str(get('cloud_env') or '').strip())
        # round 26: dock_localize again from the web, and by itself when a lifted robot is
        # put back on the dock (only where dock_localize is used: demo localize_on_dock)
        self._dock_proc = None
        self.bridge.on_dock_localize = self._start_dock_localize
        self.bridge.dock_relocalize = _bool(get('dock_localize'))
        self.create_timer(3.0, self._poll_nav2)

        self.create_timer(0.5, self.bridge.tick)
        # one robot camera: person detection on the way, 👍 / ✋ at the station
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._mode_pub = self.create_publisher(String, '/hri/camera_mode', latched)
        self._mode_last = None
        self.create_timer(0.5, self._update_camera_mode)
        self._gate_pub = self.create_publisher(Bool, '/asr_gate', latched)
        self._gate_last = None
        self.create_timer(0.5, self._update_mic_gate)
        self.create_timer(0.2, self._update_robot)
        self.create_timer(1.0, self._publish_active)
        self.create_timer(2.0, self._reload_stations)
        self.create_timer(0.1, self._zero_velocity)

        # where the robot stands at start: /initialpose instead of "2D Pose Estimate" in RViz
        self._initial_pub = self.create_publisher(PoseWithCovarianceStamped, R('/initialpose'),
                                                  10)
        self.bridge.on_initial_pose = self._send_initial_pose
        station = str(get('initial_station') or '').strip().upper()
        self._initial_station = None if station in ('', 'NONE') else station
        self._initial_tries = 0
        if self._initial_station:
            self.create_timer(2.0, self._initial_pose_at_start)

        self._server = None
        self._open_browser = _bool(get('open_browser'))
        self._start_web(get('host'), int(get('port')), get('ssl_certfile'), get('ssl_keyfile'))

    # ----- web -----

    def _start_web(self, host, port, certfile, keyfile):
        import uvicorn
        from mission_manager.web import create_app
        certfile = '' if certfile in ('', 'none') else certfile
        keyfile = '' if keyfile in ('', 'none') else keyfile
        secure = bool(certfile and keyfile)
        app = create_app(self.bridge, self.store, static_dir(), Sessions(), LoginLimiter(),
                         secure_cookie=secure, require_login=self._require_login)
        kwargs = {}
        if secure:
            kwargs = {'ssl_certfile': os.path.expanduser(certfile),
                      'ssl_keyfile': os.path.expanduser(keyfile)}
        config = uvicorn.Config(app, host=host, port=port, log_level='warning', **kwargs)
        self._server = uvicorn.Server(config)
        threading.Thread(target=self._server.run, daemon=True, name='web').start()
        scheme = 'https' if secure else 'http'
        local = f'{scheme}://localhost:{port}'
        lan = f'{scheme}://{lan_address()}:{port}'
        self.bridge.web_urls = {'local': local, 'lan': lan}
        line = '=' * 64
        self.get_logger().info(
            f'\n{line}\n  GIAO DIỆN ĐIỀU KHIỂN ROBOT\n'
            f'  Máy này:                    {local}\n'
            f'  Máy khác / điện thoại cùng wifi: {lan}\n'
            f'  Trang gửi / nhận hàng (điện thoại): {lan}/m\n{line}')
        self.get_logger().info(
            f'Trạm từ {self._stations_path}; lệnh thoại: {self.bridge.core.voice_policy}; '
            f"{'cần đăng nhập' if self._require_login else 'không cần đăng nhập'}")
        if self._open_browser:
            threading.Timer(2.0, self._browse, args=(local,)).start()

    def _browse(self, url):
        """Open the page on this computer (only when it has a screen)."""
        if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
            return
        try:
            import webbrowser
            webbrowser.open(url, new=2)
        except Exception as exc:
            self.get_logger().info(f'Không tự mở được trình duyệt ({exc}); mở {url}')

    def stop_web(self):
        if self._server is not None:
            self._server.should_exit = True

    # ----- ROS callbacks -----

    def _json(self, handler):
        def callback(msg):
            try:
                payload = json.loads(msg.data)
            except (TypeError, ValueError):
                self.get_logger().warn(f'Bỏ tin không phải JSON: {msg.data[:80]!r}')
                return
            handler(payload)
        return callback

    def _on_grid(self, topic, qos, set_grid, patch):
        """A cost grid and, where map_msgs is installed, its `_updates` topic."""
        self.create_subscription(
            OccupancyGrid, topic,
            lambda m: set_grid(m.data, m.info.width, m.info.height, m.info.resolution,
                               m.info.origin.position.x, m.info.origin.position.y), qos)
        try:
            from map_msgs.msg import OccupancyGridUpdate
        except ImportError:                 # the full grids still work
            return
        self.create_subscription(
            OccupancyGridUpdate, topic + '_updates',
            lambda m: patch(m.x, m.y, m.width, m.height, m.data), 10)

    def _on_map(self, msg):
        info = msg.info
        self.bridge.set_map(msg.data, info.width, info.height, info.resolution,
                            info.origin.position.x, info.origin.position.y)
        if self._localizer is not None:
            self._localizer.set_map(msg.data, info.width, info.height, info.resolution,
                                    info.origin.position.x, info.origin.position.y)

    # ----- find the robot on the map (web button), Nav2 health -----

    def _setup_localize(self, map_frame):
        self._localizer = None
        self._clear_due = None          # when to clear the Nav2 costmaps (ROS thread does it)
        self._nav2_pending = None       # (future, sent_at) of the bt_navigator state question
        if self._tf is None:
            return
        try:
            from voice_person_perception.localize_runner import LocalizeRunner
        except ImportError as exc:
            self.get_logger().warn(f'Không có tự dò vị trí trên web: {exc}')
            return
        self._localizer = LocalizeRunner(self, self._tf, self.bridge.set_localize,
                                         map_frame=map_frame, ns=self._ns)
        self.bridge.on_localize = self._localize_switch
        self.create_timer(0.25, self._localize_tick)

    def _setup_cloud(self, path):
        """Cloud orders: a thread running cloud.CloudSync.step() every second."""
        if not path or path.lower() in ('none', 'false'):
            return
        from mission_manager import cloud
        try:
            env = cloud.load_env(os.path.expanduser(path))
        except (OSError, cloud.CloudError) as exc:
            msg = f'không đọc được {path}: {exc}'
            self.get_logger().error(f'Cloud: {msg}')
            self.bridge.cloud_status = lambda: {'on': True, 'online': False, 'error': msg[:200]}
            return
        supa = cloud.SupaRest(env['SUPABASE_URL'], env['SUPABASE_KEY'], env['ROBOT_EMAIL'],
                              env['ROBOT_PASSWORD'])
        sync = cloud.CloudSync(supa, self.bridge, env['ROBOT_ID'],
                               log=self.get_logger().info)
        self.bridge.cloud_status = sync.status
        self.bridge.cloud_decide = sync.decide
        threading.Thread(target=cloud.run_forever, args=(sync, self._cloud_stop),
                         daemon=True, name='cloud').start()
        self.get_logger().info(f"Cloud: robot {env['ROBOT_ID']} → {env['SUPABASE_URL']}")

    def _start_dock_localize(self):
        """ros2 run robot_bringup dock_localize (same node as at start-up), in a thread."""
        import subprocess
        cmd = ['ros2', 'run', 'robot_bringup', 'dock_localize', '--ros-args',
               '-p', f'robot_ns:={self._ns or "none"}',
               '-p', f'stations_file:={self._stations_path}', '-p', 'timeout_s:=30.0',
               '-p', 'use_sim_time:=' + ('true' if _bool(self.get_parameter(
                   'use_sim_time').value) else 'false')]

        def run():
            try:
                self._dock_proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                                   stderr=subprocess.STDOUT, text=True)
                out, _ = self._dock_proc.communicate(timeout=60)
                code = self._dock_proc.returncode
            except subprocess.TimeoutExpired:
                self._dock_proc.kill()
                out, code = 'quá 60 s', 1
            except OSError as exc:
                out, code = str(exc), 1
            finally:
                self._dock_proc = None
            lines = [ln.strip() for ln in (out or '').splitlines() if ln.strip()]
            last = lines[-1][-160:] if lines else ''
            for ln in lines[-6:]:
                self.get_logger().info(f'dock_localize: {ln[-200:]}')
            self.bridge.dock_localize_done(code == 0, last)
        threading.Thread(target=run, daemon=True, name='dock_localize').start()

    def _localize_switch(self, on, near=None):
        if not on:
            self._localizer.stop()
            return None
        return self._localizer.start(near)

    def _localize_tick(self):
        self._localizer.tick()
        self.bridge.set_scan(*self._localizer.overlay)
        if self._clear_due is not None and time.monotonic() >= self._clear_due:
            self._clear_due = None
            self._localizer.clear_costmaps()

    def _clear_costmaps_soon(self, delay_s=1.0):
        """After /initialpose: AMCL moves the TF first, then the marks of the old (wrong)
        place are forgotten. Only notes the time: may be called from the web thread, the
        clearing itself runs in _localize_tick on the ROS thread."""
        self._clear_due = time.monotonic() + delay_s

    def _drop_nav2_question(self, pending):
        """Forget a get_state question that will never be answered (no build-up)."""
        if pending is not None and not pending[0].done():
            try:
                self._nav2_cli.remove_pending_request(pending[0])
            except Exception:  # noqa: BLE001 - older rclpy: just forget it
                pass
        self._nav2_pending = None

    def stop_localize_for_exit(self):
        """Shutting down while turning: cancel /spin and give the cancel time to reach
        Nav2, or an external Nav2 keeps turning the robot."""
        self._cloud_stop.set()
        proc = self._dock_proc                  # R26.2: no dock_localize left running
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001 - best effort while shutting down
                proc.kill()
        if self._localizer is not None and self._localizer.active:
            try:
                self._localizer.stop()
                time.sleep(0.3)
            except Exception as exc:  # noqa: BLE001 - best effort while shutting down
                print(f'Không hủy được /spin khi tắt: {exc}')

    def _poll_nav2(self):
        """bt_navigator not 'active' = Nav2 takes no goal (every delivery is refused)."""
        try:
            from lifecycle_msgs.srv import GetState
        except ImportError:
            return
        if getattr(self, '_nav2_cli', None) is None:
            self._nav2_cli = self.create_client(GetState, self._rn('/bt_navigator/get_state'))
        pending = getattr(self, '_nav2_pending', None)
        if not self._nav2_cli.service_is_ready():
            self._drop_nav2_question(pending)        # a restarted Nav2 gets a new question
            if self.bridge.nav2 is not None:
                self.bridge.set_nav2('missing')      # it was there: Nav2 went away
            return
        if pending is not None and not pending[0].done():
            if time.monotonic() - pending[1] <= 6.0:
                return                               # one question at a time
            if self.bridge.nav2 != 'unresponsive':   # advertised but not answering: hung
                self.get_logger().warn('Nav2 bt_navigator không trả lời get_state')
            self.bridge.set_nav2('unresponsive')
            self._drop_nav2_question(pending)        # ask again (once) next time
            return

        def done(fut):
            try:
                label = fut.result().current_state.label
            except Exception:  # noqa: BLE001
                return
            if label != self.bridge.nav2:
                # two separate call sites: rclpy fixes the severity of a call site the first
                # time and raises ValueError if the same line logs at another level later
                if label == 'active':
                    self.get_logger().info(f'Nav2 bt_navigator: {label}')
                else:
                    self.get_logger().warn(f'Nav2 bt_navigator: {label}')
            self.bridge.set_nav2(label)
        future = self._nav2_cli.call_async(GetState.Request())
        self._nav2_pending = (future, time.monotonic())
        future.add_done_callback(done)

    def _on_camera(self, msg):
        now = self.get_clock().now().nanoseconds * 1e-9
        if now - self._camera_last < self._camera_period:
            return
        self._camera_last = now
        rgb = image_to_rgb(msg)
        if rgb is not None:
            self.bridge.set_camera(rgb)

    def _update_robot(self):
        if self._tf is None:
            return
        try:
            from rclpy.time import Time
            t = self._tf.lookup_transform(self.get_parameter('map_frame').value,
                                          self.get_parameter('base_frame').value, Time())
        except Exception:
            return
        q = t.transform.rotation
        yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
        self.bridge.set_robot(t.transform.translation.x, t.transform.translation.y, yaw)

    def _reload_stations(self):
        try:
            mtime = os.path.getmtime(self._stations_path)
            if mtime == self._stations_mtime:
                return
            with open(self._stations_path, encoding='utf-8') as f:
                items = read_stations(yaml.safe_load(f))
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
            self.get_logger().warn(f'Không đọc được {self._stations_path}: {exc}')
            return
        first = self._stations_mtime is None
        self._stations_mtime = mtime
        self.bridge.set_stations(items)
        self.bridge.core.stations_file = self._stations_path
        if first and not any(s['id'] == 'S' and s['pose'] for s in items):
            self.get_logger().warn(
                f'{self._stations_path} không có trạm sạc S (có vị trí): "Về sạc" sẽ không '
                'biết đường. Đúng file đã lưu S chưa? (stations_file:=$DEST)')
        missing = [s['id'] for s in items if s['pose'] is None]
        self.get_logger().info(
            f"{'Nạp' if first else 'Nạp lại'} {len(items)} trạm"
            + (f"; chưa đánh dấu: {', '.join(missing)}" if missing else ''))

    def _send_initial_pose(self, x, y, yaw):
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = self.get_parameter('map_frame').value
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x = float(x)
        msg.pose.pose.position.y = float(y)
        msg.pose.pose.orientation.z = math.sin(yaw / 2.0)
        msg.pose.pose.orientation.w = math.cos(yaw / 2.0)
        cov = [0.0] * 36
        cov[0] = cov[7] = 0.25 ** 2           # x, y: 25 cm
        cov[35] = math.radians(15) ** 2      # yaw: 15 degrees
        msg.pose.covariance = cov
        self._initial_pub.publish(msg)
        self.get_logger().info(f'/initialpose: x={x:.2f} y={y:.2f} hướng {math.degrees(yaw):.0f}°')
        self._clear_costmaps_soon()

    def _initial_pose_at_start(self):
        """Until localization answers (TF map->base_link exists), every 2 s for up to 60 s."""
        if self._initial_station is None:
            return
        self._initial_tries += 1
        docked = self.bridge.core.power.get('docked')
        if docked is None and self._initial_tries <= 3:
            return                         # wait a moment for /dock_status
        if docked and _bool(self.get_parameter('dock_localize').value):
            # on the dock the pose is not S (0.35 m off, facing the other way):
            # dock_localize finds it from the laser
            self.get_logger().info(f'Robot đang trên dock: bỏ initial_station '
                                   f'{self._initial_station}, dock_localize sẽ dò vị trí')
            self._initial_station = None
            return
        if docked and self._initial_tries == 4:          # R22.5: said once, still sent
            self.get_logger().warn(
                f'Robot đang trên dock mà initial_station={self._initial_station}: vị trí '
                'trên dock lệch ~0,35 m và ngược hướng so với S. Nên bật localize_on_dock')
        if self.bridge.robot is not None and self.bridge.seen.get('tf') is not None or \
                self._initial_tries > 30:
            if self.bridge.robot is None:
                self.get_logger().warn('Localization chưa chạy: đặt vị trí robot trên web')
            self._initial_station = None
            return
        out = self.bridge.initial_pose(self._initial_station, Actor('khởi động', SYSTEM, 'ROS'))
        if not out['ok']:
            self.get_logger().warn(f"initial_station: {out['reason']}")
            self._initial_station = None

    # ----- publishing -----

    def _publish(self, commands, statuses, responses, speech=()):
        for cmd in commands:
            action = cmd.get('action')
            if action == 'STOP_MOTION':
                self._zero_until = self._now() + 1.5   # zero velocity for 1.5 s
                self._beep('stop')
            elif action in ('DOCK', 'UNDOCK'):
                # waiting for the action server must not hold the bridge lock (e-stop,
                # person stop and the zero-velocity loop all need it). The request number
                # is taken here, in order, so a later CANCEL_DOCK always covers it.
                self._dock_seq = getattr(self, '_dock_seq', 0) + 1
                threading.Thread(target=self._dock_action, args=(action, self._dock_seq),
                                 daemon=True).start()
            elif action == 'CANCEL_DOCK':
                self._cancel_dock()
            elif action == 'ITEM_CHECK':
                self._item_pub.publish(String(data=dumps({
                    'request_id': cmd['request_id'], 'action': 'check',
                    'prepare_s': cmd.get('prepare_s', 0.0)})))
            else:
                self._nav_pub.publish(String(data=dumps(cmd)))
                self.get_logger().info(f'→ Navigation Client: {cmd}')
        for text in speech:
            self._say_pub.publish(String(data=text))
            self.get_logger().info(f'Robot nói: {text}')
            self._beep_for(text)
        for status in statuses:
            self._status_pub.publish(String(data=dumps(status)))
        for resp in responses:
            self._response_pub.publish(String(data=dumps(resp)))
            self.get_logger().info(f"{resp['request_id']}: {resp['decision']} - {resp['reason']}")

    # ----- TurtleBot 4 (Create 3): battery, dock, beeps, stop -----

    def _now(self):
        return self.get_clock().now().nanoseconds * 1e-9

    def _on_battery(self, msg):
        pct = msg.percentage
        if pct != pct or pct < 0:       # NaN or -1: unknown (not "-100 %, battery low")
            return
        charging = msg.power_supply_status == 1   # POWER_SUPPLY_STATUS_CHARGING
        self.bridge.feed_battery(pct * 100.0 if pct <= 1.0 else pct, charging)

    def _zero_velocity(self):
        if self._now() < self._zero_until:
            if self._stamped:
                msg = TwistStamped()
                msg.header.stamp = self.get_clock().now().to_msg()
                msg.header.frame_id = self.get_parameter('base_frame').value
            else:
                msg = Twist()
            self._cmd_vel_pub.publish(msg)

    def _setup_create3(self, beep, lightring=False):
        """Dock/Undock actions, /dock_status, /cmd_audio and /cmd_lightring if
        irobot_create_msgs is there."""
        self._dock_clients = {}
        self._audio_pub = self._light_pub = None
        self._light_on = False          # we override the ring now
        self._light_blink = False
        try:
            from irobot_create_msgs.action import Dock, Undock
            from irobot_create_msgs.msg import AudioNoteVector, DockStatus
            from rclpy.action import ActionClient
        except ImportError:
            self.get_logger().warn('Không có irobot_create_msgs: tắt dock/undock và tiếng bíp')
            return
        R = self._rn
        self._dock_clients = {'DOCK': (ActionClient(self, Dock, R('/dock')), Dock),
                              'UNDOCK': (ActionClient(self, Undock, R('/undock')), Undock)}
        try:   # wheels locked (EStop, lifted, fault): the MTR light is off, nothing moves
            from irobot_create_msgs.msg import WheelStatus
            self.create_subscription(
                WheelStatus, R('/wheel_status'),
                lambda m: self.bridge.set_wheels(bool(m.wheels_enabled)),
                qos_profile_sensor_data)
        except ImportError:
            pass
        self.create_subscription(DockStatus, R('/dock_status'),
                                 lambda m: self.bridge.feed_dock_status(
                                     m.is_docked, getattr(m, 'dock_visible', None)),
                                 qos_profile_sensor_data)
        if beep:
            self._audio_pub = self.create_publisher(AudioNoteVector, R('/cmd_audio'), 10)
        if lightring:
            try:
                from irobot_create_msgs.msg import LightringLeds
            except ImportError:            # old message package: keep dock and beeps
                self.get_logger().warn('Không có LightringLeds: tắt vòng đèn')
                return
            self._light_pub = self.create_publisher(LightringLeds, R('/cmd_lightring'), 10)
            self.create_timer(0.5, self._update_light)   # also the blink rate

    def _setup_hmi(self, on):
        """TB4 Standard screen / buttons / user LEDs, Create 3 kidnap and bumper."""
        R = self._rn
        self._oled_pub = self._led_pub = None
        self._oled_last, self._led_last = None, {}
        # 👍 / ✋ in front of the camera (gesture_node, gesture:=true)
        self.create_subscription(String, '/hri/gesture', self._json(self.bridge.gesture), 10)
        # a QR code held in front of the camera at the drop-off (qr_node, verify:=true)
        self.create_subscription(String, '/hri/qr', self._json(self.bridge.qr), 10)
        # goods check / teaching banned items (item_check_node, inspect:=true)
        self._item_pub = self.create_publisher(String, '/hri/item_check/request', 10)
        self.bridge.on_item_request = lambda req: self._item_pub.publish(
            String(data=dumps(req)))
        self.create_subscription(String, '/hri/item_check/result',
                                 self._json(self.bridge.item_result), 10)
        items_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                               durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, '/hri/banned_items',
                                 self._json(self.bridge.banned_items), items_qos)
        # any /initialpose (web, station window, RViz): the pose was given again
        self.create_subscription(PoseWithCovarianceStamped, R('/initialpose'),
                                 lambda m: self.bridge.clear_moved(), 10)
        try:
            from irobot_create_msgs.msg import HazardDetection, HazardDetectionVector, \
                KidnapStatus
            self.create_subscription(KidnapStatus, R('/kidnap_status'),
                                     lambda m: self.bridge.set_kidnap(m.is_kidnapped),
                                     qos_profile_sensor_data)

            def hazards(msg):
                if any(d.type == HazardDetection.BUMP for d in msg.detections):
                    self.bridge.bump()
            self.create_subscription(HazardDetectionVector, R('/hazard_detection'), hazards,
                                     qos_profile_sensor_data)
        except ImportError:
            pass
        if not on:
            return
        self._oled_pub = self.create_publisher(String, R('/hmi/display/message'),
                                               qos_profile_sensor_data)
        try:
            from turtlebot4_msgs.msg import UserButton, UserLed
        except ImportError:            # no turtlebot4_msgs on this laptop: screen only
            self.get_logger().info('Không có turtlebot4_msgs: bỏ nút và đèn trên robot')
        else:
            self._UserLed = UserLed
            self._led_pub = self.create_publisher(UserLed, R('/hmi/led'),
                                                  qos_profile_sensor_data)
            self.create_subscription(UserButton, R('/hmi/buttons'),
                                     lambda m: self.bridge.hmi_buttons(m.button),
                                     qos_profile_sensor_data)
        self.create_timer(0.5, self._update_hmi)

    def _update_camera_mode(self):
        mode = hmi.camera_mode(self.bridge.snapshot())
        if mode != self._mode_last:
            self._mode_last = mode
            self._mode_pub.publish(String(data=mode))
            what = {'gesture': 'cử chỉ tay (đang chờ ở trạm)',
                    'qr': 'đọc mã QR người nhận + cử chỉ tay'}.get(
                        mode, 'nhận diện người')
            self.get_logger().info(f'Camera robot: {what}')

    def _update_mic_gate(self):
        is_open = hmi.mic_open(self.bridge.snapshot())
        if is_open != self._gate_last:
            self._gate_last = is_open
            self._gate_pub.publish(Bool(data=is_open))

    def _update_hmi(self):
        """Screen and user LEDs: sent only when they change (so "Back" on the robot
        gives its menu back while nothing new happens)."""
        snap = self.bridge.snapshot()
        text = hmi.screen(hmi.with_ack(hmi.lines_for(snap, snap['time']), snap['hmi_ack'],
                                       snap['time']))
        if text != self._oled_last:
            self._oled_last = text
            self._oled_pub.publish(String(data=text))
        if self._led_pub is None:
            return
        for led, (colour, blink) in hmi.leds_for(snap).items():
            if self._led_last.get(led) == (colour, blink):
                continue
            self._led_last[led] = (colour, blink)
            msg = self._UserLed(led=led, color=colour, blink_period=1000 if blink else 0,
                                duty_cycle=0.5 if blink else (1.0 if colour else 0.0))
            self._led_pub.publish(msg)

    def release_hmi(self):
        """On shutdown: user LEDs off, and say on the screen that we stopped (it keeps
        its text until "Back"). Each part on its own: a laptop without turtlebot4_msgs
        has the screen but no LEDs (R19.3)."""
        try:
            if getattr(self, '_led_pub', None) is not None:
                for led in (hmi.LED_1, hmi.LED_2):
                    self._led_pub.publish(self._UserLed(led=led, color=hmi.OFF,
                                                        blink_period=0, duty_cycle=0.0))
            if getattr(self, '_oled_pub', None) is not None:
                bye = hmi.screen(['Mission manager', 'da tat.', '', 'Menu robot: nut 2'])
                self._oled_pub.publish(String(data=bye))
        except Exception as exc:  # noqa: BLE001 - shutting down: best effort only
            print(f'Không tắt được màn hình / đèn trên robot: {exc}')

    def _send_light(self, rgb, override):
        from irobot_create_msgs.msg import LedColor, LightringLeds
        msg = LightringLeds()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.override_system = bool(override)
        msg.leds = [LedColor(red=rgb[0], green=rgb[1], blue=rgb[2]) for _ in range(6)]
        self._light_pub.publish(msg)

    def _update_light(self):
        """Re-sent every 0.5 s while overriding; given back to Create 3 when idle."""
        with self.bridge.lock:
            want = self.bridge.core.light_state()
        if want is None:
            if self._light_on:
                self._send_light((0, 0, 0), False)
                self._light_on = False
            return
        colour, blink = want
        dark = blink and self._light_blink          # blink: colour, dark, colour, ...
        self._light_blink = not self._light_blink if blink else False
        self._send_light((0, 0, 0) if dark else LIGHT_RGB[colour], True)
        self._light_on = True

    def release_light(self):
        """On shutdown: never leave the ring stuck on our last colour."""
        if self._light_pub is None or not self._light_on:
            return
        try:
            for _ in range(3):
                self._send_light((0, 0, 0), False)
                time.sleep(0.05)
        except Exception as exc:  # noqa: BLE001 - shutting down: best effort only
            print(f'Không trả được vòng đèn cho Create 3: {exc}')

    def _dock_cancelled(self, seq):
        return getattr(self, '_dock_cancel_seq', 0) >= seq

    def _dock_action(self, action, seq=None):
        seq = seq if seq is not None else getattr(self, '_dock_seq', 0)
        if action not in self._dock_clients:
            self.get_logger().warn(f'Không gửi được {action} (thiếu irobot_create_msgs)')
            self.bridge.feed_dock_result(action, False)
            return
        client, kind = self._dock_clients[action]
        if not client.wait_for_server(timeout_sec=2.0):
            self.get_logger().warn(f'Action /{action.lower()} chưa sẵn sàng')
            self.bridge.feed_dock_result(action, False)
            return
        if self._dock_cancelled(seq):          # e-stop while waiting for the server
            self.get_logger().info(f'Bỏ /{action.lower()}: đã dừng khẩn')
            return
        self.get_logger().info(f'→ /{action.lower()}')
        future = client.send_goal_async(kind.Goal())

        def accepted(fut):
            handle = fut.result()
            if handle is None or not handle.accepted:
                self.bridge.feed_dock_result(action, False)
                return
            self._dock_handle = handle
            if self._dock_cancelled(seq):          # e-stop came before the accept
                handle.cancel_goal_async()

            def finished(fut):
                if getattr(self, '_dock_handle', None) is handle:   # not a newer one
                    self._dock_handle = None
                done(fut)
            handle.get_result_async().add_done_callback(finished)

        def done(fut):
            from action_msgs.msg import GoalStatus
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001 - action server gone
                self.get_logger().warn(f'/{action.lower()} lỗi: {exc}')
                res = None
            if res is None or res.status != GoalStatus.STATUS_SUCCEEDED:
                # aborted / cancelled: is_docked defaults to False, which must not read
                # as "undocked" (the robot would drive off with Nav2 while still docked)
                self.bridge.feed_dock_result(action, False)
                return
            docked = bool(getattr(res.result, 'is_docked', action == 'DOCK'))
            self.bridge.feed_dock_result(action, docked if action == 'DOCK' else not docked)
        future.add_done_callback(accepted)

    def _cancel_dock(self):
        self._dock_cancel_seq = getattr(self, '_dock_seq', 0)   # every request so far
        handle = getattr(self, '_dock_handle', None)
        if handle is not None:
            self.get_logger().info('→ hủy /dock hoặc /undock')
            handle.cancel_goal_async()

    def _beep_for(self, text):
        """Create 3 beeps for what the robot says (its own speaker plays only tones)."""
        if text.startswith('Đã tới trạm'):
            self._beep('arrive')
        elif text.startswith('Xin nhường đường'):
            self._beep('warn')
        elif text.startswith('Robot đang trên dock nhưng không sạc'):
            self._beep('warn')
        elif text.startswith('Pin yếu'):
            self._beep('low')
        elif text.startswith('Pin còn'):
            with self.bridge.lock:
                pct = self.bridge.core.power['percent']
            self._beep('battery', level=battery_beeps(pct))

    def _beep(self, kind, level=0):
        if self._audio_pub is None:
            return
        from builtin_interfaces.msg import Duration
        from irobot_create_msgs.msg import AudioNote, AudioNoteVector
        tunes = dict(BEEP_TUNES)
        tunes['battery'] = [(988, 0.12), (0, 0.08)] * max(1, level)   # 1-4 short beeps
        msg = AudioNoteVector()
        msg.append = False
        for freq, sec in tunes[kind]:
            note = AudioNote()
            note.frequency = freq
            note.max_runtime = Duration(sec=0, nanosec=int(sec * 1e9))
            msg.notes.append(note)
        self._audio_pub.publish(msg)

    def _publish_active(self):
        with self.bridge.lock:
            core = self.bridge.core
            status = core.orders[core.active].status() if core.active else None
        if status:
            self._status_pub.publish(String(data=dumps(status)))


def _init_keep_context(args):
    """rclpy.init without rclpy's own Ctrl+C handler: that one shuts the context down
    before `finally` runs, and then the light ring can no longer be given back. Ctrl+C
    and SIGTERM (a closing launch) raise KeyboardInterrupt in spin instead (timers wake
    it every 0.1 s); cleanup runs with ROS still up, then we shut down ourselves."""
    try:
        from rclpy.signals import SignalHandlerOptions
        rclpy.init(args=args, signal_handler_options=SignalHandlerOptions.NO)
    except (ImportError, TypeError):            # older rclpy: its default handler
        rclpy.init(args=args)
        return

    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)


def main(args=None):
    _init_keep_context(args)
    node = MissionManagerNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.stop_web()
        if rclpy.ok():
            node.stop_localize_for_exit()
            node.release_light()
            node.release_hmi()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
