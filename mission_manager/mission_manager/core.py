"""Mission Manager logic (no ROS): orders, queue, permissions, robot commands.

Follows docs/interfaces.md 0.1:
  - requests {request_id, intent, delivery_id?, source_station?, destination_station?,
    input_channel} -> response {request_id, decision, reason, delivery_id}
    decision: ACCEPTED | REJECTED | INVALID | FAILED
  - order status {delivery_id, source_station, destination_station, state,
    navigation_state, last_event}; state: PENDING, TO_PICKUP, WAIT_LOADING, TO_DROPOFF,
    WAIT_UNLOADING, PAUSED, BLOCKED, COMPLETED, FAILED, CANCELLED
  - the robot only moves through the Navigation Client, after this class accepts.

The ROS node feeds it messages (voice intents, navigation status, people) and the web
feeds it requests with the user taken from the login session; it answers with
responses and puts navigation commands in `outbox` for the node to publish.
Not thread safe: the caller holds one lock around every call.
"""

from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field

# order states (interfaces.md section 6)
PENDING = 'PENDING'
TO_PICKUP = 'TO_PICKUP'
WAIT_LOADING = 'WAIT_LOADING'
TO_DROPOFF = 'TO_DROPOFF'
WAIT_UNLOADING = 'WAIT_UNLOADING'
PAUSED = 'PAUSED'
BLOCKED = 'BLOCKED'
COMPLETED = 'COMPLETED'
FAILED = 'FAILED'
CANCELLED = 'CANCELLED'
FINAL = (COMPLETED, FAILED, CANCELLED)
MOVING = (TO_PICKUP, TO_DROPOFF)

# decisions (interfaces.md section 4)
ACCEPTED = 'ACCEPTED'
REJECTED = 'REJECTED'
INVALID = 'INVALID'
FAILED_DECISION = 'FAILED'

# intents: the six of the contract plus the two confirmations the web needs
CREATE_DELIVERY = 'CREATE_DELIVERY'
GET_STATUS = 'GET_STATUS'
PAUSE = 'PAUSE'
RESUME = 'RESUME'
CHANGE_DESTINATION = 'CHANGE_DESTINATION'
CANCEL = 'CANCEL'
CONFIRM_LOADED = 'CONFIRM_LOADED'
CONFIRM_UNLOADED = 'CONFIRM_UNLOADED'
EMERGENCY_STOP = 'EMERGENCY_STOP'   # latch: nothing moves until RELEASE_STOP
RELEASE_STOP = 'RELEASE_STOP'
GO_DOCK = 'GO_DOCK'                 # go to the charging dock
GET_BATTERY = 'GET_BATTERY'         # asked by voice: how much battery is left
CAMERA_ON = 'CAMERA_ON'             # button 4 at a station: look for 👍 / the QR code now
INSPECT_ITEM = 'INSPECT_ITEM'       # button 3 at the pickup: check the goods (inspect_item)
UNDOCK = 'UNDOCK'
INTENTS = (CREATE_DELIVERY, GET_STATUS, PAUSE, RESUME, CHANGE_DESTINATION, CANCEL,
           CONFIRM_LOADED, CONFIRM_UNLOADED, EMERGENCY_STOP, RELEASE_STOP, GO_DOCK, UNDOCK,
           GET_BATTERY, CAMERA_ON, INSPECT_ITEM)

# roles
ADMIN = 'admin'
OPERATOR = 'operator'
VIEWER = 'viewer'
VOICE = 'voice'      # someone talking to the robot: not logged in
SYSTEM = 'system'    # trusted ROS node on /delivery/request
ROLES = (ADMIN, OPERATOR, VIEWER)
ROLE_NAMES = {ADMIN: 'Quản trị', OPERATOR: 'Nhân viên', VIEWER: 'Người xem',
              VOICE: 'Giọng nói', SYSTEM: 'Hệ thống'}

# who may ask for what; owner rules are checked separately
PERMISSIONS = {
    GET_STATUS: {ADMIN, OPERATOR, VIEWER, VOICE, SYSTEM},
    GET_BATTERY: {ADMIN, OPERATOR, VIEWER, VOICE, SYSTEM},
    PAUSE: {ADMIN, OPERATOR, VOICE, SYSTEM},  # stopping is always allowed
    CREATE_DELIVERY: {ADMIN, OPERATOR, SYSTEM},
    RESUME: {ADMIN, OPERATOR, SYSTEM},
    CHANGE_DESTINATION: {ADMIN, OPERATOR, SYSTEM},
    CANCEL: {ADMIN, OPERATOR, SYSTEM},
    CONFIRM_LOADED: {ADMIN, OPERATOR, SYSTEM},
    CONFIRM_UNLOADED: {ADMIN, OPERATOR, SYSTEM},
    EMERGENCY_STOP: {ADMIN, OPERATOR, VIEWER, VOICE, SYSTEM},   # anyone may stop the robot
    RELEASE_STOP: {ADMIN, OPERATOR, SYSTEM},
    GO_DOCK: {ADMIN, OPERATOR, SYSTEM},
    UNDOCK: {ADMIN, OPERATOR, SYSTEM},
    CAMERA_ON: {ADMIN, OPERATOR, SYSTEM},
    INSPECT_ITEM: {ADMIN, OPERATOR, SYSTEM},
}
TASK_TEXT = {'TO_DOCK': 'đang về trạm sạc', 'DOCKING': 'đang vào dock',
             'UNDOCKING': 'đang rời dock'}
OWNER_ONLY = (CHANGE_DESTINATION, CANCEL)  # operators: only their own orders

# voice policy
VOICE_CONFIRM = 'confirm'  # voice orders wait until a logged-in user approves them
VOICE_TRUST = 'trust'      # voice acts like an operator (demo only)
# ordering by voice only: no web. An order heard well goes at once; one heard badly (or
# without a pickup station) is asked back out loud and answered "đúng / không"; the
# goods are confirmed by voice too ("đã bỏ hàng lên", "đã nhận hàng")
VOICE_ONLY = 'voice'
VOICE_POLICIES = (VOICE_CONFIRM, VOICE_TRUST, VOICE_ONLY)
YES, NO = 'YES', 'NO'      # spoken answers (voice_person_perception intent extras)
VERIFY_PIN = 'VERIFY_PIN'  # "mã PIN 4 8 2 9" at the drop-off (any voice policy)
VOICE_NEEDS_APPROVAL = (CREATE_DELIVERY, CHANGE_DESTINATION, CANCEL, RESUME, GO_DOCK)
# what a voice message may ask for: the contract's six, plus "về sạc"
VOICE_INTENTS = INTENTS[:6] + (GO_DOCK, GET_BATTERY)
# with voice_policy 'voice' also the goods and the answers to the robot's questions
VOICE_ONLY_INTENTS = VOICE_INTENTS + (CONFIRM_LOADED, CONFIRM_UNLOADED, YES, NO)
VOICE_ANSWER_S = 20.0      # how long the robot waits for "đúng / không" to its question

# navigation (navigation_client/protocol.py)
NAV_IDLE, NAV_MOVING = 'IDLE', 'MOVING'
NAV_SUCCEEDED, NAV_FAILED, NAV_CANCELED = 'SUCCEEDED', 'FAILED', 'CANCELED'

STATE_TEXT = {
    PENDING: 'Chờ tới lượt', TO_PICKUP: 'Đang tới trạm lấy hàng',
    WAIT_LOADING: 'Chờ bỏ hàng lên', TO_DROPOFF: 'Đang chở hàng tới trạm giao',
    WAIT_UNLOADING: 'Chờ nhận hàng', PAUSED: 'Tạm dừng', BLOCKED: 'Dừng vì có người',
    COMPLETED: 'Hoàn thành', FAILED: 'Thất bại', CANCELLED: 'Đã hủy',
}
NAV_REASON_TEXT = {
    'UNKNOWN_STATION': 'trạm không có trong cấu hình điều hướng',
    'NO_POSE': 'trạm chưa được đánh dấu tọa độ',
    'NAV2_UNAVAILABLE': 'Nav2 chưa chạy',
    'GOAL_REJECTED': 'Nav2 từ chối đích',
    'NAV2_ABORTED': 'Nav2 không tìm được đường hoặc bị kẹt',
    'TIMEOUT': 'đi quá lâu chưa tới',
    'PREEMPTED': 'bị thay bằng đích khác',
    'BAD_REQUEST': 'lệnh điều hướng sai',
}


@dataclass
class Actor:
    user: str
    role: str
    channel: str = 'WEB'   # WEB | VOICE | ROS

    @property
    def label(self):
        if self.channel == 'AUTO':
            return 'tự động'
        if self.channel in ('HMI', 'GESTURE', 'ROBOT'):
            return self.user      # 'nút trên robot', 'cử chỉ tay', 'robot bị nhấc'
        if self.channel == 'VOICE' and self.role in (VOICE, SYSTEM):
            return ROLE_NAMES[VOICE]
        if self.role in (VOICE, SYSTEM):
            return ROLE_NAMES[self.role]
        return self.user


@dataclass
class Order:
    delivery_id: str
    source: str
    destination: str
    created_by: str
    channel: str
    created_at: float
    state: str = PENDING
    navigation_state: str = NAV_IDLE
    last_event: str = ''
    resume_state: str | None = None   # where to go back to after PAUSED/BLOCKED
    loaded: bool = False              # goods on the robot
    wait_since: float | None = None
    updated_at: float = 0.0
    history: list = field(default_factory=list)
    recipient: str | None = None      # who the goods are for (said with the order)
    # handing over only to whoever has the order's code (QR on the web, or the PIN)
    pin: str | None = None            # 4 digits
    verify_required: bool = False
    verified: bool = False
    # inspect_item: the goods were checked for things not allowed before loading
    inspect_required: bool = False
    inspected: bool = False

    @property
    def qr_text(self):
        """What the order's QR code says (qr_node reads it from the camera)."""
        return f'TB4:{self.delivery_id}:{self.pin}' if self.pin else None

    def status(self):
        """Message on /delivery/status: the contract keys first, then extras."""
        return {
            'delivery_id': self.delivery_id,
            'source_station': self.source,
            'destination_station': self.destination,
            'state': self.state,
            'navigation_state': self.navigation_state,
            'last_event': self.last_event,
            # extra (not in the contract)
            'state_text': STATE_TEXT[self.state],
            'resume_state': self.resume_state,
            'loaded': self.loaded,
            'wait_since': None if self.wait_since is None else round(self.wait_since, 3),
            'created_by': self.created_by,
            'input_channel': self.channel,
            'created_at': round(self.created_at, 3),
            'updated_at': round(self.updated_at, 3),
            'recipient': self.recipient,
            'verify_required': self.verify_required,
            'verified': self.verified,
            'inspect_required': self.inspect_required,
            'inspected': self.inspected,
            'history': [{'t': round(t, 3), 'text': text} for t, text in self.history[-30:]],
        }


def response(request_id, decision, reason, delivery_id=None, **extra):
    out = {'request_id': request_id, 'decision': decision, 'reason': reason,
           'delivery_id': delivery_id}
    out.update(extra)
    return out


# Create 3 light ring (6 LEDs): what the robot is doing, readable from across the room.
# None = leave the ring to Create 3 itself (idle, charging: it shows the charge level and
# its own errors, which we must not hide).
LIGHT_RGB = {'red': (255, 0, 0), 'yellow': (255, 150, 0), 'blue': (0, 70, 255),
             'green': (0, 200, 40)}
LIGHT_DONE_S = 5.0          # green this long after a delivery was completed


# Create 3 tunes: (frequency Hz, seconds); 0 Hz = a short pause
BEEP_TUNES = {
    'arrive': [(880, 0.15), (1175, 0.25)],          # "tinh-tinh": arrived at a station
    'warn': [(660, 0.2), (0, 0.08), (660, 0.2)],      # "bíp bíp": please make way / no charge
    'stop': [(440, 0.5)],                           # long low "bííp": emergency stop
    'low': [(784, 0.2), (659, 0.2), (523, 0.35)],   # falling: battery low, going to charge
}


def battery_beeps(percent):
    """Number of short beeps for a battery level: 1 (< 25 %) to 4 (>= 75 %)."""
    if percent is None:
        return 1
    return max(1, min(4, int(percent // 25) + 1))


class MissionCore:
    def __init__(self, stations, *, clock=time.time, session=None, voice_policy=VOICE_CONFIRM,
                 max_queue=10, loading_timeout_s=300.0, unloading_timeout_s=300.0,
                 nav_ack_timeout_s=5.0, stop_on_person=True, stop_distance_m=0.5,
                 stop_bearing_deg=35.0, clear_after_s=2.0, person_stale_s=2.0,
                 voice_ttl_s=120.0, keep_finished=50, auto_confirm_s=0.0,
                 dock_station=None, low_battery_pct=15.0, resume_battery_pct=30.0,
                 dock_when_idle_s=0.0, task_timeout_s=90.0, approach_stop_distance_m=1.2,
                 verify_recipient=False, camera_on_demand=False, complete_on_verify=False,
                 dock_after_delivery=False, dock_after_delivery_s=10.0, inspect_item=False,
                 inspect_prepare_s=2.0, detour_after_s=10.0, detour_stop_distance_m=0.3):
        if voice_policy not in VOICE_POLICIES:
            raise ValueError(f'voice_policy phải là {VOICE_POLICIES}')
        self.clock = clock
        self.session = session or time.strftime('%y%m%d-%H%M%S')   # date: ids never repeat
        self.voice_policy = voice_policy
        self.max_queue = max_queue
        self.loading_timeout_s = loading_timeout_s
        self.unloading_timeout_s = unloading_timeout_s
        self.nav_ack_timeout_s = nav_ack_timeout_s
        self.stop_on_person = stop_on_person
        self.stop_distance_m = stop_distance_m
        # someone walking towards the robot: stop earlier, a robot braking right in front
        # of a walking person feels unsafe (never closer than stop_distance_m)
        self.approach_stop_distance_m = max(approach_stop_distance_m, stop_distance_m)
        self.stop_bearing_deg = stop_bearing_deg
        # someone stands in the way this long: let Nav2 drive round them (0 = only wait),
        # and stop again when closer than detour_stop_distance_m. That one has to stay below
        # the distance the robot stops at, or it never starts: it comes to rest a little
        # closer than stop_distance_m, and the camera reads 0.3 m for anyone whose head and
        # feet are both out of the picture (person_math.size_distance_m)
        self.detour_after_s = max(0.0, float(detour_after_s))
        self.detour_stop_distance_m = min(float(detour_stop_distance_m), stop_distance_m)
        self.clear_after_s = clear_after_s
        self.person_stale_s = person_stale_s
        self.voice_ttl_s = voice_ttl_s
        # > 0: after arriving, wait this long then go on by itself (demo without buttons)
        self.auto_confirm_s = auto_confirm_s
        self.keep_finished = keep_finished
        # charging: station in front of the dock (None = call Dock where the robot is);
        # 'auto' = station S once it has a pose, else Dock where the robot is
        self._dock_setting = AUTO_DOCK if str(dock_station or '').strip().lower() == 'auto' \
            else _station(dock_station)
        self.low_battery_pct = low_battery_pct
        self.resume_battery_pct = resume_battery_pct
        self.dock_when_idle_s = dock_when_idle_s
        self.task_timeout_s = task_timeout_s

        self.stations = {}          # id -> has a pose
        self.stations_file = None   # where they come from (for messages)
        self.set_stations(stations)
        self.orders = OrderedDict()  # every order still shown, oldest first
        self.queue = []              # PENDING ids in order
        self.active = None           # id of the order the robot is working on
        self.voice_requests = OrderedDict()  # voice requests waiting for approval
        self.outbox = []             # navigation commands for the node to publish
        self.changed = []            # order ids whose status changed
        self.responses = []          # responses for the node to publish
        self.events = []             # (t, text) robot-wide log
        self._done = OrderedDict()   # request_id -> response, to answer repeats the same way
        self._seq = 0
        self._nav_seq = 0
        self.nav = {'request_id': None, 'sent_at': None, 'acked': False,
                    'state': NAV_IDLE, 'station_id': None, 'reason': None,
                    'distance_remaining_m': None, 'eta_s': None}
        self.person = {'blocked': False, 'clear_since': None, 'last_seen': None,
                       'nearest': None}
        # going round someone: 'on' while it lasts, 'clear_since' = nobody close since,
        # 'order' + 'tries' = how often in this order (or trip to the dock), 'next_at' =
        # not before
        self.detour = {'on': False, 'clear_since': None, 'order': None, 'tries': 0,
                       'next_at': 0.0}
        self.speech = []             # sentences for the robot to say (node -> /tts/say)
        self.spoken = []             # (t, text) last sentences, for the web
        self.estop = False
        self.localizing = False      # the robot turns on the spot to find itself (web)
        self.power = {'percent': None, 'charging': False, 'docked': None, 'task': None,
                      'task_since': None, 'waiting_charge': False, 'undock_failed': False,
                      'paused': False,
                      # path still to go when a person stopped the trip to the dock
                      'left_m': None,
                      # on the dock but not charging (unplugged dock, robot sitting askew)
                      'docked_since': None, 'no_charge': False,
                      # /dock_status dock_visible: Create 3 sees the dock's infrared
                      # (None = not known yet)
                      'dock_visible': None,
                      # the trip went to the dock station first (for the failure message)
                      'via_station': None}
        self.charge = None          # current charging session {'start', 'start_pct'}
        self.charges = []           # finished sessions, popped by the bridge into the DB
        self.idle_since = self.clock()
        self._dock_retry_at = 0.0
        self._auto_held = set()      # orders whose auto-confirm waited for a person
        # verify_recipient: every order gets a PIN + QR code; the goods are handed over
        # only after the robot camera read the QR (qr_node) or someone gave the PIN
        self.verify_recipient = verify_recipient
        # camera_on_demand: the robot camera only looks for 👍 / the QR code after button 4
        # at the station (CAMERA_ON) instead of all the time while waiting there
        self.camera_on_demand = camera_on_demand
        self.camera = None              # {'mode', 'order', 'state', 'until'}
        # complete_on_verify: the right QR / PIN at the drop-off ends the order at once
        self.complete_on_verify = complete_on_verify
        # dock_after_delivery: nothing left to do after an order -> back to the dock
        self.dock_after_delivery = dock_after_delivery
        # ...after this long (time to take the goods off the tray) and nobody in the way
        self.dock_after_delivery_s = dock_after_delivery_s
        self._dock_after = None             # time from which the trip home may start
        # inspect_item: at the pickup the goods are checked (button 3) before they may go
        self.inspect_item = inspect_item
        self.inspect_prepare_s = max(0.0, float(inspect_prepare_s))
        self.inspection = None              # {'request_id', 'order', 'sent_at'}
        self.inspection_last = None         # last answer, for the web
        self.verify = {'warned_at': -1e9, 'reminded_at': -1e9, 'near_since': None,
                       'wrong': 0, 'locked_until': -1e9, 'last': None}
        # voice_policy 'voice': the order the robot asked back about, waiting for an answer
        self.voice_question = None

    # ---------- configuration ----------

    def set_stations(self, stations):
        """stations: {id: has_pose} or an iterable of ids (all with a pose)."""
        if isinstance(stations, dict):
            self.stations = {str(k): bool(v) for k, v in stations.items()}
        else:
            self.stations = {str(k): True for k in stations}

    # ---------- requests ----------

    def handle(self, request, actor):
        """A request from the web, voice (after approval) or a ROS node."""
        now = self.clock()
        request = request if isinstance(request, dict) else {}
        rid = str(request.get('request_id') or self._new_request_id(actor))
        if rid in self._done:
            out = dict(self._done[rid])
            out['duplicate'] = True
            return out
        out = self._dispatch(rid, request, actor, now)
        self._remember(rid, out)
        self.responses.append(out)
        return out

    def _dispatch(self, rid, req, actor, now):
        intent = str(req.get('intent', '')).upper()
        if intent not in INTENTS:
            return response(rid, INVALID, f'Lệnh không hợp lệ: {intent or "(trống)"}')
        if actor.role not in PERMISSIONS[intent]:
            return response(rid, REJECTED,
                            f'{ROLE_NAMES.get(actor.role, actor.role)} không có quyền {intent}',
                            req.get('delivery_id'))
        handler = {
            CREATE_DELIVERY: self._create, GET_STATUS: self._get_status,
            PAUSE: self._pause, RESUME: self._resume,
            CHANGE_DESTINATION: self._change, CANCEL: self._cancel,
            CONFIRM_LOADED: self._confirm_loaded, CONFIRM_UNLOADED: self._confirm_unloaded,
            EMERGENCY_STOP: self._estop, RELEASE_STOP: self._release,
            GO_DOCK: self._go_dock, UNDOCK: self._undock_request,
            GET_BATTERY: self._get_battery, CAMERA_ON: self._camera_on,
            INSPECT_ITEM: self._inspect,
        }[intent]
        return handler(rid, req, actor, now)

    def _check_station(self, sid, what):
        if not sid:
            return f'Thiếu {what}'
        if sid not in self.stations:
            return f'Trạm {sid} không tồn tại'
        if not self.stations[sid]:
            return f'Trạm {sid} chưa được đánh dấu tọa độ trên map'
        return None

    def _create(self, rid, req, actor, now):
        src = _station(req.get('source_station'))
        dst = _station(req.get('destination_station'))
        error = self._check_station(src, 'trạm lấy hàng') or \
            self._check_station(dst, 'trạm giao hàng')
        if error:
            return response(rid, INVALID, error)
        if src == dst:
            return response(rid, INVALID, 'Trạm lấy và trạm giao trùng nhau')
        if len(self.queue) >= self.max_queue:
            return response(rid, REJECTED,
                            f'Robot đang bận, hàng đợi đã đầy ({self.max_queue} đơn)')
        self._seq += 1
        order = Order(f'order-{self.session}-{self._seq:03d}', src, dst, actor.label,
                      actor.channel, now, updated_at=now)
        order.recipient = str(req.get('recipient') or '').strip() or None
        order.inspect_required = bool(self.inspect_item)
        if self.verify_recipient:
            order.pin = f'{secrets.randbelow(10000):04d}'
            order.verify_required = True
        self.orders[order.delivery_id] = order
        self.queue.append(order.delivery_id)
        via = ' từ lệnh thoại' if actor.channel == 'VOICE' else ''
        who = f' cho {order.recipient}' if order.recipient else ''
        self._event(order, f'{actor.label} tạo đơn {src} → {dst}{who}{via}')
        self._start_next()
        if order.state == PENDING:
            reason = f'Đã tạo đơn, xếp hàng thứ {self.queue.index(order.delivery_id) + 1}'
            why = self._why_waiting()
            if why:
                reason += f' ({why})'
            rest = reason.split(', ', 1)[1]
            self._say(f'Đã nhận đơn từ trạm {src} tới trạm {dst}{who}. '
                      f'{rest[0].upper()}{rest[1:]}.')
        else:
            reason = f'Đã tạo đơn, robot đi tới trạm {src} lấy hàng'
            self._say(f'Đã nhận đơn từ trạm {src} tới trạm {dst}{who}. Robot đi tới trạm {src}.')
        if order.pin and actor.channel != 'CLOUD':
            # said digit by digit, so the sender can pass it on to the recipient. Not for a
            # cloud order: its sender is far away and sees the PIN on the phone, while whoever
            # stands by the robot would hear it (Hiệp 19/12)
            self._say(f'Mã nhận hàng là {" ".join(order.pin)}.')
        return response(rid, ACCEPTED, reason, order.delivery_id)

    def _why_waiting(self):
        if self.estop:
            return 'robot đang dừng khẩn'
        if self.power['waiting_charge']:
            return 'pin yếu, chờ sạc'
        if self.power['task']:
            return f"robot {TASK_TEXT[self.power['task']]}"
        return ''

    def _target(self, req, allow_pending=True):
        """(order, error) for a request about one order: delivery_id or the active one."""
        did = req.get('delivery_id')
        if did:
            order = self.orders.get(str(did))
            if order is None:
                return None, f'Không có đơn {did}'
            if order.state == PENDING and not allow_pending:
                return None, f'Đơn {did} chưa bắt đầu'
            return order, None
        if self.active:
            return self.orders[self.active], None
        if allow_pending and self.queue:
            return self.orders[self.queue[0]], None
        return None, 'Không có đơn nào đang chạy'

    def _owner_ok(self, order, actor):
        if actor.role in (ADMIN, SYSTEM):
            return True
        if actor.role == VOICE:
            return order.channel == 'VOICE'
        return order.created_by == actor.label or order.channel == 'VOICE'

    def _get_status(self, rid, req, actor, now):
        order, error = self._target(req)
        if order is None:
            if req.get('delivery_id'):
                return response(rid, INVALID, error, req.get('delivery_id'))
            return response(rid, ACCEPTED, 'Robot đang rảnh', status=None)
        text = f'Đơn {order.delivery_id} ({order.source} → {order.destination}): ' \
               f'{STATE_TEXT[order.state]}'
        if order.state in MOVING and self.nav['distance_remaining_m'] is not None:
            text += f", còn {self.nav['distance_remaining_m']:.1f} m"
        return response(rid, ACCEPTED, text, order.delivery_id, status=order.status())

    def battery_text(self):
        p = self.power
        if p['percent'] is None:
            return 'Chưa biết pin robot.'
        text = f"Pin còn {p['percent']:.0f} phần trăm"
        if p['charging']:
            text += ', đang sạc'
        elif p['no_charge']:
            text += ', đang trên dock nhưng không sạc'
        elif p['docked']:
            text += ', đang trên dock'
        else:
            text += ', không sạc'
        return text + '.'

    def _get_battery(self, rid, req, actor, now):
        text = self.battery_text()
        self._log(f'{actor.label} hỏi pin: {text}')
        self._say(text)
        return response(rid, ACCEPTED, text)

    def _pause(self, rid, req, actor, now):
        order, error = self._target(req, allow_pending=False)
        if order is None or order.delivery_id != self.active:
            return response(rid, REJECTED, error or 'Đơn này không phải đơn đang chạy',
                            req.get('delivery_id'))
        if order.state == PAUSED:
            return response(rid, ACCEPTED, 'Robot đã đang tạm dừng', order.delivery_id)
        if order.state in MOVING:
            self._stop_nav()
        if order.state != BLOCKED:
            order.resume_state = order.state
        order.state = PAUSED
        order.navigation_state = NAV_IDLE
        self._event(order, f'Tạm dừng ({actor.label})')
        self._say('Robot tạm dừng.')
        return response(rid, ACCEPTED, 'Đã tạm dừng robot', order.delivery_id)

    def _resume(self, rid, req, actor, now):
        order, error = self._target(req, allow_pending=False)
        if order is None or order.delivery_id != self.active:
            return response(rid, REJECTED, error or 'Đơn này không phải đơn đang chạy',
                            req.get('delivery_id'))
        if order.state != PAUSED:
            return response(rid, REJECTED, 'Robot không ở trạng thái tạm dừng',
                            order.delivery_id)
        if self.estop:
            return response(rid, REJECTED, 'Đang dừng khẩn: bấm "Bỏ dừng khẩn" trước',
                            order.delivery_id)
        self._event(order, f'Tiếp tục ({actor.label})')
        self._say('Robot đi tiếp.')
        self._continue(order, order.resume_state, now)
        return response(rid, ACCEPTED, f'Tiếp tục: {STATE_TEXT[order.state]}',
                        order.delivery_id)

    def _change(self, rid, req, actor, now):
        order, error = self._target(req)
        if order is None:
            return response(rid, REJECTED, error, req.get('delivery_id'))
        if order.state in FINAL:
            return response(rid, REJECTED, f'Đơn {order.delivery_id} đã kết thúc',
                            order.delivery_id)
        if not self._owner_ok(order, actor):
            return response(rid, REJECTED, f'{actor.label} không có quyền sửa đơn của '
                            f'{order.created_by}', order.delivery_id)
        dst = _station(req.get('destination_station'))
        error = self._check_station(dst, 'trạm đích mới')
        if error:
            return response(rid, INVALID, error, order.delivery_id)
        if dst == order.destination:
            return response(rid, ACCEPTED, f'Đích vẫn là trạm {dst}', order.delivery_id)
        if dst == order.source and not order.loaded:
            return response(rid, INVALID, 'Trạm đích mới trùng trạm lấy hàng',
                            order.delivery_id)
        old, order.destination = order.destination, dst
        self._event(order, f'Đổi đích {old} → {dst} ({actor.label})')
        self._say(f'Đã đổi trạm giao sang trạm {dst}.')
        if order.state in (TO_DROPOFF, WAIT_UNLOADING):
            self._continue(order, TO_DROPOFF, now)  # Navigation Client replaces the goal
        elif order.state in (PAUSED, BLOCKED) and order.resume_state == WAIT_UNLOADING:
            order.resume_state = TO_DROPOFF
        return response(rid, ACCEPTED, f'Đã đổi trạm đích sang {dst}', order.delivery_id)

    def _cancel(self, rid, req, actor, now):
        order, error = self._target(req)
        if order is None:
            return response(rid, REJECTED, error, req.get('delivery_id'))
        if order.state in FINAL:
            return response(rid, REJECTED, f'Đơn {order.delivery_id} đã kết thúc',
                            order.delivery_id)
        if not self._owner_ok(order, actor):
            return response(rid, REJECTED, f'{actor.label} không có quyền hủy đơn của '
                            f'{order.created_by}', order.delivery_id)
        text = f'Đã hủy ({actor.label})'
        if order.loaded:
            text += '; hàng vẫn còn trên robot, cần lấy ra'
        self._finish(order, CANCELLED, text)
        return response(rid, ACCEPTED, text, order.delivery_id)

    def _confirm_loaded(self, rid, req, actor, now):
        return self._confirm(rid, req, actor, now, WAIT_LOADING, 'bỏ hàng lên')

    def _confirm_unloaded(self, rid, req, actor, now):
        return self._confirm(rid, req, actor, now, WAIT_UNLOADING, 'nhận hàng')

    def _confirm(self, rid, req, actor, now, waiting, what):
        order, error = self._target(req, allow_pending=False)
        if order is None or order.delivery_id != self.active:
            return response(rid, REJECTED, error or 'Đơn này không phải đơn đang chạy',
                            req.get('delivery_id'))
        # paused at the station (button 4 / ✋ / web) while loading: "done" goes on directly,
        # no need to un-pause first (H4). Never during an emergency stop (R22.6), and the
        # pause is only lifted once every check below has passed (R22.7)
        from_pause = order.state == PAUSED and order.resume_state == waiting
        if from_pause and self.estop:
            return response(rid, REJECTED, 'Đang dừng khẩn: bấm "Bỏ dừng khẩn" trước',
                            order.delivery_id)
        if order.state != waiting and not from_pause:
            return response(rid, REJECTED, f'Robot chưa chờ {what} '
                            f'(đang: {STATE_TEXT[order.state]})', order.delivery_id)
        if waiting == WAIT_LOADING and order.inspect_required and not order.inspected and \
                actor.role != ADMIN:
            self._say('Chưa kiểm tra hàng. Đưa hàng trước camera rồi bấm nút 3.')
            return response(rid, REJECTED, 'Chưa kiểm tra hàng (bấm nút 3 với hàng trước '
                            'camera); quản trị có thể xác nhận thay trên web',
                            order.delivery_id)
        if waiting == WAIT_UNLOADING and order.verify_required and not order.verified and \
                actor.role != ADMIN:
            self._say('Chưa xác thực người nhận. Mời đưa mã QR trước camera, hoặc đọc mã PIN.')
            return response(rid, REJECTED, 'Chưa xác thực người nhận (quét mã QR hoặc nhập '
                            'mã PIN); quản trị có thể xác nhận thay trên web',
                            order.delivery_id)
        if from_pause:
            order.state, order.resume_state = waiting, None
            self._event(order, f'{actor.label} xác nhận xong lúc đang tạm dừng ở trạm')
        if waiting == WAIT_LOADING and order.inspect_required and not order.inspected:
            self._event(order, f'Quản trị {actor.label} cho đi, chưa kiểm tra hàng')
        if waiting == WAIT_LOADING:
            order.loaded = True
            self._event(order, f'Đã xác nhận nạp hàng ({actor.label})')
            self._say(f'Cảm ơn. Robot chở hàng tới trạm {order.destination}.')
            self._continue(order, TO_DROPOFF, now)
            return response(rid, ACCEPTED, f'Robot chở hàng tới trạm {order.destination}',
                            order.delivery_id)
        order.loaded = False
        if order.verify_required and not order.verified:
            self._event(order, f'Quản trị {actor.label} xác nhận thay, chưa xác thực người nhận')
        self._finish(order, COMPLETED, f'Đã giao xong ({actor.label} xác nhận)')
        return response(rid, ACCEPTED, 'Đã giao xong', order.delivery_id)

    def _estop(self, rid, req, actor, now):
        self.outbox.append({'action': 'STOP_MOTION'})     # zero velocity at once
        if self.estop:
            return response(rid, ACCEPTED, 'Robot đang dừng khẩn rồi', self.active)
        self.estop = True
        if self.power['task'] == 'TO_DOCK':
            self._stop_nav()
        elif self.power['task'] in ('DOCKING', 'UNDOCKING'):
            self.outbox.append({'action': 'CANCEL_DOCK'})   # Create 3 /dock, /undock
        if self.power['task']:
            self.power.update(task=None, task_since=None, paused=False)
        text = f'DỪNG KHẨN ({actor.label})'
        if self.active:
            order = self.orders[self.active]
            if order.state in MOVING:
                self._stop_nav()
            if order.state != PAUSED:
                if order.state != BLOCKED:
                    order.resume_state = order.state
                order.state = PAUSED
                order.navigation_state = NAV_IDLE
            self._event(order, text)
        else:
            self._log(text)
        self._say('Dừng khẩn cấp.')
        return response(rid, ACCEPTED, 'Đã dừng khẩn. Bấm "Bỏ dừng khẩn" rồi "Tiếp tục" '
                        'để chạy lại.', self.active)

    def _release(self, rid, req, actor, now):
        if not self.estop:
            return response(rid, REJECTED, 'Robot không ở trạng thái dừng khẩn')
        self.estop = False
        self._log(f'Bỏ dừng khẩn ({actor.label})')
        self._say('Đã bỏ dừng khẩn.')
        if self.active:
            return response(rid, ACCEPTED, 'Đã bỏ dừng khẩn; bấm "Tiếp tục" để chạy đơn đang '
                            'dừng', self.active)
        self._start_next()
        return response(rid, ACCEPTED, 'Đã bỏ dừng khẩn')

    def _go_dock(self, rid, req, actor, now):
        if self.active:
            return response(rid, REJECTED, 'Robot đang làm đơn; xong đơn mới về sạc được')
        if self.estop:
            return response(rid, REJECTED, 'Đang dừng khẩn')
        if self.localizing:
            return response(rid, REJECTED, 'Robot đang tự dò vị trí: dừng dò trước')
        if self.power['docked']:
            return response(rid, ACCEPTED, 'Robot đang ở trên dock rồi')
        if self.power['task']:
            return response(rid, ACCEPTED, f"Robot {TASK_TEXT[self.power['task']]}")
        why = self._dock_refusal()
        if why:          # refused before saying "Robot về trạm sạc" (R18.2)
            self._dock_failed(why)
            return response(rid, REJECTED, why)
        self._dock_trip(f'{actor.label} cho robot về sạc', now)
        return response(rid, ACCEPTED, 'Robot về trạm sạc')

    def _undock_request(self, rid, req, actor, now):
        if self.estop:
            return response(rid, REJECTED, 'Đang dừng khẩn')
        if self.localizing:
            return response(rid, REJECTED, 'Robot đang tự dò vị trí: dừng dò trước')
        if self.power['task']:
            return response(rid, REJECTED, f"Robot {TASK_TEXT[self.power['task']]}")
        if self.power['docked'] is False:
            return response(rid, ACCEPTED, 'Robot không ở trên dock')
        self._undock(now)
        self._log(f'{actor.label} cho robot rời dock')
        return response(rid, ACCEPTED, 'Robot rời dock')

    @property
    def dock_station(self):
        """Station in front of the dock, or None (call Dock where the robot is)."""
        if self._dock_setting == AUTO_DOCK:
            return DOCK_ID if self.stations.get(DOCK_ID) else None
        return self._dock_setting

    def _dock_refusal(self):
        """Why a dock trip cannot start now, or None."""
        station = self.dock_station
        if station and not self.stations.get(station):
            # configured but not marked: docking here would try in the middle of the room
            return (f'Trạm sạc {station} chưa có vị trí: đánh dấu nó trong cửa sổ trạm '
                    '(phím K khi robot ở trước dock)')
        if not station and self.power['dock_visible'] is False:
            # Create 3's Dock only searches the robot's surroundings: from the middle of
            # the room it turns on the spot and gives up
            where = f' ({self.stations_file})' if self.stations_file else ''
            if DOCK_ID in self.stations:     # S is in the file, without a pose
                return (f'Trạm sạc S trong file trạm{where} chưa có vị trí, nên không biết '
                        'đường về: đánh dấu S (cửa sổ trạm, phím K khi robot ở trước dock)')
            return (f'File trạm web đang dùng{where} không có trạm sạc S, nên không biết '
                    'đường về dock. Thường do chạy demo thiếu stations_file:=$DEST (hoặc '
                    '$DEST trống trong terminal đó): chạy lại với đúng file đã lưu S')
        return None

    def _dock_trip(self, why, now):
        refusal = self._dock_refusal()
        if refusal:                  # one message, not "về trạm sạc" then "không về được"
            self._dock_failed(refusal)
            return
        self._log(why)
        self._say('Robot về trạm sạc.')
        self.power.update(task_since=now, paused=False)   # a new trip: person stop armed
        station = self.dock_station
        if station:
            self.power.update(task='TO_DOCK', via_station=station, left_m=None)
            self.detour.update(on=False, order=None)          # new trip: all tries again
            if self.person['blocked'] and self.stop_on_person:
                self.power['paused'] = True                   # someone right in front now
                self.person.update(blocked_at=now, asked=1)
                self._say('Xin nhường đường cho robot.')
            else:
                self._nav_to(station, now)
        else:
            self.power.update(task='DOCKING', via_station=None)
            self.outbox.append({'action': 'DOCK'})

    def _undock(self, now):
        self.power.update(task='UNDOCKING', task_since=now, undock_failed=False, paused=False)
        self.outbox.append({'action': 'UNDOCK'})

    # ---------- voice ----------

    def handle_voice(self, msg):
        """A message from /voice/intent. With the 'confirm' policy, orders that move or
        change goods wait for a logged-in user to approve them on the web."""
        now = self.clock()
        msg = msg if isinstance(msg, dict) else {}
        rid = str(msg.get('request_id') or self._new_request_id(Actor('voice', VOICE)))
        if rid in self._done:
            out = dict(self._done[rid])
            out['duplicate'] = True
            return out
        intent = str(msg.get('intent', '')).upper()
        actor = Actor('voice', VOICE, 'VOICE')
        waiting_code = self._awaiting_code()
        code = str(msg.get('pin') or '')
        # the robot waits for a code: take it from any sentence ("4829 đã nhận hàng", or one
        # the parser did not understand); a wrong number inside a command is not a try
        if waiting_code is not None and code and intent not in (PAUSE, CANCEL) and \
                (code == waiting_code.pin or intent not in VOICE_ONLY_INTENTS):
            intent = VERIFY_PIN
        if intent == VERIFY_PIN:
            # the recipient reads the code to the robot: no approval, it only unlocks
            out = self.verify_pin(None, msg.get('pin'), Actor('giọng nói', SYSTEM, 'VOICE'))
            if waiting_code is None:
                self._say('Hiện không có đơn nào chờ mã nhận hàng.')
            out = dict(out, request_id=rid, confirmed=VERIFY_PIN)
            self._remember(rid, out)
            self.responses.append(out)
            return out
        if waiting_code is not None and intent not in VOICE_ONLY_INTENTS:
            # most likely the code, misheard or cut short: say how instead of "chưa hiểu"
            out = response(rid, INVALID, f'Chưa nghe rõ mã: "{msg.get("text", "")}"',
                           confirmed=VERIFY_PIN)
            self._say('Tôi chưa nghe rõ mã. Mời đọc liền 4 số, hoặc đưa mã QR trước camera.')
            self._remember(rid, out)
            self.responses.append(out)
            return out
        if self.voice_policy == VOICE_ONLY:
            out = self._voice_only(rid, msg, intent, now)
            self._remember(rid, out)
            self.responses.append(out)
            return out
        if intent in (CONFIRM_LOADED, CONFIRM_UNLOADED, YES) and self._waiting_at_station():
            # understood, but only voice_policy 'voice' takes it: say so instead of silence
            out = response(rid, REJECTED, 'Chế độ này không nhận xác nhận bằng giọng nói '
                           '(voice_policy phải là voice)')
            self._say('Tôi nghe rồi, nhưng bước này phải bấm xác nhận trên màn hình.')
        elif intent not in VOICE_INTENTS:
            out = response(rid, INVALID, f'Không hiểu lệnh: "{msg.get("text", "")}"')
        elif self.voice_policy == VOICE_TRUST and \
                intent not in (PAUSE, GET_STATUS, GET_BATTERY) and not msg.get('needs_confirm'):
            out = self._dispatch(rid, msg, Actor('voice', SYSTEM, 'VOICE'), now)
        elif intent in VOICE_NEEDS_APPROVAL:
            self.voice_requests[rid] = {
                'request_id': rid, 'intent': intent,
                'source_station': _station(msg.get('source_station')),
                'destination_station': _station(msg.get('destination_station')),
                'text': msg.get('text', ''), 'confidence': msg.get('confidence'),
                'received_at': now,
            }
            self._log(f'Lệnh thoại chờ xác nhận: "{msg.get("text", intent)}"')
            self._say('Đã nhận lệnh, chờ nhân viên xác nhận.')
            out = response(rid, ACCEPTED, 'Đã nhận lệnh thoại, chờ nhân viên xác nhận trên web',
                           status='NEEDS_CONFIRMATION')
        else:
            out = self._dispatch(rid, msg, actor, now)
        # answer out loud; GET_BATTERY already spoke in _get_battery
        if intent in VOICE_INTENTS and intent != GET_BATTERY and (
                intent == GET_STATUS or out['decision'] in (REJECTED, INVALID)):
            self._say(out['reason'])
        self._remember(rid, out)
        self.responses.append(out)
        return out

    def _waiting_at_station(self):
        order = self.orders.get(self.active) if self.active else None
        return order is not None and order.state in (WAIT_LOADING, WAIT_UNLOADING)

    def _voice_only(self, rid, msg, intent, now):
        """voice_policy 'voice': everything by talking to the robot, nothing on the web."""
        trusted = Actor('voice', SYSTEM, 'VOICE')
        q = self.voice_question
        if q is not None and now - q['at'] > VOICE_ANSWER_S:
            self._log(f'Hết thời gian chờ trả lời: bỏ lệnh "{q["msg"].get("text", "")}"')
            q = self.voice_question = None
        if intent not in VOICE_ONLY_INTENTS:
            out = response(rid, INVALID, f'Không hiểu lệnh: "{msg.get("text", "")}"')
            self._say('Xin lỗi, tôi chưa hiểu. Mời nói lại.')
            return out
        if intent == NO:
            if q is None:
                return response(rid, INVALID, 'Không có câu hỏi nào đang chờ trả lời')
            self.voice_question = None
            self._log(f'Bỏ lệnh thoại "{q["msg"].get("text", "")}" (trả lời: không)')
            self._say('Đã bỏ lệnh. Mời nói lại.')
            return response(rid, REJECTED, 'Người nói trả lời "không": bỏ lệnh')
        if intent == YES:
            if q is not None and q['kind'] == 'confirm':
                self.voice_question = None
                req = dict(q['msg'], request_id=f"{q['msg']['request_id']}-ok")
                return self._voice_dispatch(req['request_id'], req, trusted, now)
            if q is not None:
                self._say(q['say'])                         # still waiting for a station
                return response(rid, INVALID, 'Đang chờ trạm lấy hàng', status='ASKING')
            order = self.orders.get(self.active) if self.active else None
            if order is not None and order.state in (WAIT_LOADING, WAIT_UNLOADING):
                step = CONFIRM_LOADED if order.state == WAIT_LOADING else CONFIRM_UNLOADED
                out = self._voice_dispatch(rid, {'intent': step,
                                                 'delivery_id': order.delivery_id},
                                           trusted, now)
                return dict(out, confirmed=step)
            return response(rid, INVALID, 'Không có gì cần xác nhận')
        if intent == CREATE_DELIVERY and q is not None and q['kind'] == 'source':
            # the answer to "Lấy hàng ở trạm nào?": the one station said now
            said = [x for x in (_station(msg.get('source_station')),
                                _station(msg.get('destination_station'))) if x]
            if len(said) == 1 and said[0] != _station(q['msg'].get('destination_station')):
                self.voice_question = None
                req = dict(q['msg'], source_station=said[0])
                req['needs_confirm'] = bool(msg.get('needs_confirm'))
                return self._voice_order(req['request_id'], req, now)
        if intent in (CREATE_DELIVERY, CHANGE_DESTINATION):
            self.voice_question = None
            return self._voice_order(rid, dict(msg, request_id=rid), now)
        if msg.get('needs_confirm') and intent not in (PAUSE, GET_STATUS, GET_BATTERY):
            return self._ask(rid, dict(msg, request_id=rid), now)
        return self._voice_dispatch(rid, msg, trusted, now)

    def _voice_order(self, rid, msg, now):
        if msg.get('intent', '').upper() == CREATE_DELIVERY and \
                not _station(msg.get('source_station')):
            dest = _station(msg.get('destination_station'))
            text = f'Giao tới trạm {dest}. Lấy hàng ở trạm nào?' if dest else \
                'Lấy hàng ở trạm nào, giao tới trạm nào?'
            if not dest:
                self._say(text)
                return response(rid, INVALID, 'Thiếu trạm giao hàng')
            self.voice_question = {'kind': 'source', 'msg': msg, 'at': now, 'say': text}
            self._say(text)
            return response(rid, ACCEPTED, 'Hỏi lại trạm lấy hàng', status='ASKING')
        if msg.get('needs_confirm'):
            return self._ask(rid, msg, now)
        return self._voice_dispatch(rid, msg, Actor('voice', SYSTEM, 'VOICE'), now)

    def _ask(self, rid, msg, now):
        """Read the order back and wait for "đúng / không"."""
        intent = msg.get('intent', '').upper()
        src, dst = _station(msg.get('source_station')), _station(msg.get('destination_station'))
        who = f' cho {msg["recipient"]}' if msg.get('recipient') else ''
        text = {CREATE_DELIVERY: f'Lấy hàng ở trạm {src}, giao tới trạm {dst}{who}',
                CHANGE_DESTINATION: f'Đổi điểm giao sang trạm {dst}',
                CANCEL: 'Hủy đơn đang chạy', RESUME: 'Robot đi tiếp',
                GO_DOCK: 'Robot về sạc', CONFIRM_LOADED: 'Đã bỏ hàng lên',
                CONFIRM_UNLOADED: 'Đã nhận hàng'}.get(intent, intent)
        self.voice_question = {'kind': 'confirm', 'msg': msg, 'at': now,
                               'say': f'{text}, đúng không?'}
        self._log(f'Hỏi lại lệnh thoại: "{msg.get("text", intent)}"')
        self._say(f'{text}, đúng không?')
        return response(rid, ACCEPTED, f'Hỏi lại: {text}?', status='ASKING')

    def _voice_dispatch(self, rid, msg, actor, now):
        out = self._dispatch(rid, msg, actor, now)
        intent = str(msg.get('intent', '')).upper()
        # answer out loud what did not speak already (the battery and the code check do)
        spoke = intent in (GET_BATTERY, VERIFY_PIN) or \
            out['reason'].startswith('Chưa xác thực người nhận')
        if not spoke and (intent == GET_STATUS or out['decision'] in (REJECTED, INVALID)):
            self._say(out['reason'])
        return out

    def _awaiting_code(self):
        """The order whose code the robot waits for at the drop-off, or None. Also while
        paused there: an open hand holding the phone up reads as ✋."""
        order = self.orders.get(self.active) if self.active else None
        if order is None or not order.verify_required or order.verified:
            return None
        paused = order.state == PAUSED and order.resume_state == WAIT_UNLOADING and \
            not self.estop
        return order if order.state == WAIT_UNLOADING or paused else None

    def _verified(self, order, how):
        if order.state == PAUSED:                # the code also ends a pause at the station
            order.state, order.resume_state = WAIT_UNLOADING, None
        order.verified = True
        order.wait_since = self.clock()          # auto-confirm counts from here
        self.verify['wrong'] = 0
        self._event(order, f'Đã xác thực người nhận ({how})')
        if self.complete_on_verify:
            later = (f', robot sẽ về sạc sau {self.dock_after_delivery_s:.0f} giây'
                     if self.dock_after_delivery and not self.queue else '')
            self._say(f'Xác thực thành công. Mời lấy hàng{later}.')
            order.loaded = False                 # R24.1: handed over
            self._finish(order, COMPLETED, f'Đã giao xong (xác thực bằng {how})', quiet=True)
            return
        self._say('Xác thực thành công. Mời nhận hàng, xong thì nói "đã nhận hàng", bấm nút '
                  '3 hoặc giơ ngón cái.')

    def _camera_on(self, rid, req, actor, now):
        """Button 4 at the station: the camera looks for 👍 (pickup, or a drop-off without
        a code) or for the order's QR code (drop-off with a code) for CAMERA_ON_S."""
        order, error = self._target(req, allow_pending=False)
        if order is None or order.delivery_id != self.active or \
                order.state not in (WAIT_LOADING, WAIT_UNLOADING):
            return response(rid, REJECTED, error or 'Robot không chờ ở trạm',
                            req.get('delivery_id'))
        if order.state == WAIT_LOADING and order.inspect_required and not order.inspected:
            self._say('Chưa kiểm tra hàng. Đưa hàng trước camera rồi bấm nút 3.')
            return response(rid, REJECTED, 'Chưa kiểm tra hàng: bấm nút 3 trước',
                            order.delivery_id)
        code = order.state == WAIT_UNLOADING and order.verify_required and not order.verified
        mode = 'qr' if code else 'gesture'
        self.camera = {'mode': mode, 'order': order.delivery_id, 'state': order.state,
                       'until': now + CAMERA_ON_S}
        self._event(order, f'Bật camera ({"mã QR" if code else "cử chỉ tay"}, {actor.label})')
        self._say('Mời đưa mã QR của đơn trước camera.' if code
                  else 'Mời giơ ngón cái trước camera để xác nhận.')
        return response(rid, ACCEPTED, 'Đã bật camera', order.delivery_id)

    def _inspect(self, rid, req, actor, now):
        """Button 3 at the pickup: a few seconds of pictures, then 'allowed' or 'not allowed'."""
        order, error = self._target(req, allow_pending=False)
        if order is None or order.delivery_id != self.active or order.state != WAIT_LOADING:
            return response(rid, REJECTED, error or 'Chỉ kiểm tra hàng ở trạm lấy hàng',
                            req.get('delivery_id'))
        if self.inspection is not None:
            return response(rid, REJECTED, 'Đang kiểm tra hàng', order.delivery_id)
        self._nav_seq += 1
        check_id = f'check-{self.session}-{self._nav_seq:04d}'
        self.inspection = {'request_id': check_id, 'order': order.delivery_id, 'sent_at': now}
        # round 26: the camera waits prepare_s so the goods can be held up after the press
        self.outbox.append({'action': 'ITEM_CHECK', 'request_id': check_id,
                            'prepare_s': self.inspect_prepare_s})
        self._event(order, f'Kiểm tra hàng ({actor.label})')
        self._say('Mời đưa hàng trước camera.' if self.inspect_prepare_s > 0
                  else 'Đang kiểm tra hàng.')
        return response(rid, ACCEPTED, 'Đang kiểm tra hàng', order.delivery_id)

    def on_item_check(self, msg):
        """/hri/item_check/result for a check this core asked for."""
        if not isinstance(msg, dict) or self.inspection is None or \
                msg.get('request_id') != self.inspection['request_id']:
            return
        order = self.orders.get(self.inspection['order'])
        self.inspection_last = {'order': self.inspection['order'], 'ok': bool(msg.get('ok')),
                                'found': msg.get('found') or [],
                                'seen': msg.get('seen', True),
                                'text': msg.get('text', ''), 't': self.clock()}
        self.inspection = None
        if order is None or order.state != WAIT_LOADING:
            return
        found = msg.get('found') or []
        if msg.get('ok'):
            order.inspected = True
            order.wait_since = self.clock()
            self._event(order, 'Kiểm tra hàng: hợp lệ')
            then = 'bấm nút 4 rồi giơ ngón cái' if self.camera_on_demand else \
                'bấm nút 3 hoặc giơ ngón cái'
            self._say(f'Hàng hợp lệ. Mời bỏ hàng lên khay rồi {then}.')
            return
        if not found:                       # no pictures / an error: say what happened
            if msg.get('seen') is False:   # looked, but no goods were held up
                self._event(order, 'Kiểm tra hàng: chưa thấy hàng trước camera')
                self._say('Chưa thấy hàng. Đưa hàng lại gần camera, lắc nhẹ, rồi bấm nút 3.')
                return
            self._event(order, f"Không kiểm tra được hàng: {msg.get('text', '')}")
            self._say('Không kiểm tra được hàng. Bấm nút 3 để thử lại.')
            return
        names = ', '.join(f['name'] for f in found)
        order.inspected = False
        self._event(order, 'Phát hiện vật không được phép giao: ' + ', '.join(
            f"{f['name']} ({f.get('source')}, {f.get('score')})" for f in found))
        self._say(f'Phát hiện vật không được phép giao: {names}. Robot từ chối nhận hàng.')

    def camera_request(self, now=None):
        """'gesture' / 'qr' while a CAMERA_ON is still valid (same order, same stop),
        else None."""
        c = self.camera
        now = self.clock() if now is None else now
        order = self.orders.get(self.active) if self.active else None
        if c is None or order is None or order.delivery_id != c['order'] or \
                order.state != c['state'] or now > c['until']:
            return None
        if c['mode'] == 'qr' and order.verified:
            return None
        return c['mode']

    def on_qr(self, msg, warn_every_s=6.0):
        """/hri/qr from qr_node: {'text': what a QR code in front of the camera says}."""
        order = self._awaiting_code()
        text = str((msg or {}).get('text') or '').strip() if isinstance(msg, dict) else ''
        if order is None or not text:
            return
        now = self.clock()
        self.verify['last'] = {'text': text[:60], 't': now}
        if text == order.qr_text:
            self._verified(order, 'mã QR')
        elif now - self.verify['warned_at'] >= warn_every_s:
            self.verify['warned_at'] = now
            self._event(order, 'Camera đọc được mã QR không phải của đơn này')
            self._say('Mã đơn không khớp.')

    def verify_pin(self, delivery_id, pin, actor, max_wrong=5, lock_s=60.0):
        """The PIN typed on the web or said to the robot. Too many wrong tries lock it."""
        now = self.clock()
        order = self._awaiting_code()
        if order is None or (delivery_id and delivery_id != order.delivery_id):
            return response(f'pin-{int(now * 1000)}', REJECTED,
                            'Không có đơn nào đang chờ xác thực ở trạm giao', delivery_id)
        rid = f'pin-{order.delivery_id}-{int(now * 1000)}'
        if now < self.verify['locked_until']:
            wait = self.verify['locked_until'] - now
            self._say(f'Sai quá nhiều lần. Thử lại sau {wait:.0f} giây.')
            return response(rid, REJECTED, f'Sai mã quá nhiều lần, thử lại sau {wait:.0f} s',
                            order.delivery_id)
        digits = ''.join(ch for ch in str(pin or '') if ch.isdigit())
        if digits == order.pin:
            self._verified(order, f'mã PIN, {actor.label}')
            return response(rid, ACCEPTED, 'Đúng mã PIN', order.delivery_id)
        self.verify['wrong'] += 1
        self._event(order, f'Sai mã PIN ({actor.label}), lần {self.verify["wrong"]}')
        if self.verify['wrong'] >= max_wrong:
            self.verify.update(wrong=0, locked_until=now + lock_s)
            self._say(f'Sai mã quá nhiều lần. Thử lại sau {lock_s:.0f} giây.')
            return response(rid, REJECTED, f'Sai mã {max_wrong} lần: khoá {lock_s:.0f} s',
                            order.delivery_id)
        if actor.channel == 'VOICE':             # what was heard: misheard, or a wrong code?
            self._say(f'Tôi nghe mã {" ".join(digits)}, không đúng. Mời đọc lại.')
        else:
            self._say('Mã PIN không đúng.')
        return response(rid, REJECTED, 'Sai mã PIN', order.delivery_id)

    def decide_voice(self, voice_id, approve, actor, overrides=None):
        """A logged-in user approves (optionally fixing the stations) or rejects."""
        if actor.role not in (ADMIN, OPERATOR, SYSTEM):
            return response(f'{voice_id}-decide', REJECTED,
                            f'{ROLE_NAMES.get(actor.role, actor.role)} '
                            'không được duyệt lệnh thoại')
        item = self.voice_requests.pop(voice_id, None)
        if item is None:
            return response(f'{voice_id}-decide', REJECTED,
                            'Lệnh thoại không còn (đã xử lý hoặc hết hạn)')
        if not approve:
            self._log(f'{actor.label} bỏ lệnh thoại "{item["text"]}"')
            self._say('Lệnh thoại không được duyệt.')
            out = response(item['request_id'], REJECTED, f'{actor.label} không duyệt lệnh thoại')
            self._remember(item['request_id'], out)
            self.responses.append(out)
            return out
        req = dict(item)
        for key in ('source_station', 'destination_station', 'delivery_id'):
            if overrides and overrides.get(key):
                req[key] = overrides[key]
        req['request_id'] = f"{item['request_id']}-ok"
        approver = Actor(actor.user, actor.role, 'VOICE')
        return self.handle(req, approver)

    # ---------- robot feedback ----------

    def on_nav_response(self, msg):
        if not isinstance(msg, dict) or msg.get('request_id') != self.nav['request_id']:
            return
        self.nav['acked'] = True
        if not msg.get('accepted', False) and self.power['task'] == 'TO_DOCK':
            self.nav['request_id'] = None
            self._dock_failed('Không về trạm sạc được: ' + _nav_reason(msg.get('reason')))
            return
        if not msg.get('accepted', False) and self.active:
            order = self.orders[self.active]
            if order.state in MOVING:
                self.nav['request_id'] = None
                self._finish(order, FAILED, 'Không đi được: ' + _nav_reason(msg.get('reason')))

    def on_nav_status(self, msg):
        if not isinstance(msg, dict):
            return
        mine = msg.get('request_id') is not None and msg.get('request_id') == \
            self.nav['request_id']
        if mine or self.nav['request_id'] is None:
            self.nav.update({k: msg.get(k) for k in
                             ('state', 'station_id', 'reason', 'distance_remaining_m', 'eta_s')})
        if mine and self.power['task'] == 'TO_DOCK' and not self.active:
            self.nav['acked'] = True
            state = msg.get('state')
            if state == NAV_SUCCEEDED:
                self.nav['request_id'] = None
                self.detour['on'] = False
                self.power.update(task='DOCKING', task_since=self.clock(), paused=False)
                self.outbox.append({'action': 'DOCK'})
            elif state in (NAV_FAILED, NAV_CANCELED):
                self.nav['request_id'] = None
                if self.detour['on']:
                    self._detour_failed(None)
                    return
                self._dock_failed('Không về trạm sạc được: ' + _nav_reason(msg.get('reason')))
            return
        if not mine or not self.active:
            return
        self.nav['acked'] = True
        order = self.orders[self.active]
        state = msg.get('state')
        if order.state not in MOVING:
            return
        if state == NAV_MOVING:
            if order.navigation_state != NAV_MOVING:
                order.navigation_state = NAV_MOVING
                self._touch(order)
        elif state == NAV_SUCCEEDED:
            self.nav['request_id'] = None
            self.detour['on'] = False
            order.navigation_state = NAV_SUCCEEDED
            order.wait_since = self.clock()
            later = f' Robot sẽ đi sau {self.auto_confirm_s:.0f} giây.' \
                if self.auto_confirm_s > 0 else ''
            if order.state == TO_PICKUP:
                order.state = WAIT_LOADING
                self._event(order, f'Đã tới trạm {order.source}, chờ bỏ hàng lên')
                if order.inspect_required:
                    self._say(f'Đã tới trạm {order.source}. Mời bấm nút 3 rồi đưa hàng '
                              'trước camera để kiểm tra.')
                else:
                    self._say(f'Đã tới trạm {order.source}. Mời bỏ hàng lên robot.{later}')
            else:
                order.state = WAIT_UNLOADING
                self._event(order, f'Đã tới trạm {order.destination}, chờ nhận hàng')
                if order.verify_required and not order.verified:
                    # wrong PINs / a lock of an earlier order do not carry over (P2)
                    self.verify.update(near_since=None, reminded_at=self.clock(), wrong=0,
                                       locked_until=-1e9)
                    who = f'{order.recipient} ' if order.recipient else 'người nhận '
                    self._say(f'Đã tới trạm {order.destination}. Mời {who}đưa mã QR của đơn '
                              'trước camera robot, hoặc đọc mã PIN.')
                else:
                    self._say(f'Đã tới trạm {order.destination}. Mời nhận hàng.{later}')
        elif state in (NAV_FAILED, NAV_CANCELED):
            self.nav['request_id'] = None
            if self.detour['on']:
                self._detour_failed(order)
                return
            order.navigation_state = state
            self._finish(order, FAILED, 'Điều hướng thất bại: ' + _nav_reason(msg.get('reason')))

    def on_persons(self, msg):
        """/person_detections: stop while someone is close in front of the robot."""
        now = self.clock()
        if not isinstance(msg, dict):
            return
        if not msg.get('healthy', True):
            # detector behind (slow YOLO) or camera lost: not "nobody there". Keep the
            # current block; tick() lets it go after person_stale_s (Nav2 still avoids).
            return
        self.person['last_seen'] = now
        close = None
        anyone = False
        for p in msg.get('persons') or []:
            d = p.get('distance_m')
            if d is None or abs(p.get('bearing_deg') or 0.0) > self.stop_bearing_deg:
                continue
            limit = (self.approach_stop_distance_m if p.get('approaching')
                     else self.stop_distance_m)
            anyone = anyone or d < limit
            if self.detour['on'] and not p.get('approaching'):
                limit = self.detour_stop_distance_m       # passing them is the point
            if d < limit and (close is None or d < close['distance_m']):
                close = p
        self.person['nearest'] = close
        self._watch_detour(anyone, now)
        if close is not None:
            self.person['clear_since'] = None
            if not self.person['blocked']:
                self.person['blocked'] = True
                self._block(close)
        elif self.person['blocked']:
            self._maybe_clear(now)

    def _block(self, person):
        if not self.stop_on_person:
            return
        if not self.active and self.power['task'] == 'TO_DOCK' and not self.power.get('paused'):
            left = self.nav['distance_remaining_m']
            self._stop_nav()                       # going to the dock: stop for people too
            self.power.update(paused=True, left_m=left)
            self.person.update(blocked_at=self.clock(), asked=1)
            self._log(f"Có người cách {person['distance_m']:.1f} m, dừng đường về trạm sạc")
            self._say('Xin nhường đường cho robot.')
            return
        if not self.active:
            return
        order = self.orders[self.active]
        if order.state not in MOVING:
            return
        self._stop_nav()
        order.resume_state = order.state
        order.state = BLOCKED
        order.navigation_state = NAV_IDLE
        self.person['blocked_at'] = self.clock()
        self.person['asked'] = 1
        self._event(order, f"Có người cách {person['distance_m']:.1f} m phía trước, dừng lại")
        self._say('Xin nhường đường cho robot.')

    def _watch_detour(self, anyone, now):
        """The usual stop distance is back once nobody was close for DETOUR_CLEAR_S."""
        if not self.detour['on'] or anyone:
            self.detour['clear_since'] = None
        elif self.detour['clear_since'] is None:
            self.detour['clear_since'] = now
        elif now - self.detour['clear_since'] >= DETOUR_CLEAR_S:
            self.detour['on'] = False

    def _still_blocked(self, order, now):
        """Still in the way: ask once more, drive round, tell the staff (H6).
        order: None on the way to the dock."""
        waited = now - self.person['blocked_at']
        if waited >= BLOCK_ASK_AGAIN_S and self.person.get('asked', 0) < 2:
            self.person['asked'] = 2
            self._say('Xin lỗi, cho robot đi qua nhé.')
        elif waited >= BLOCK_TELL_STAFF_S and self.person.get('asked', 0) < 3:
            self.person['asked'] = 3
            self._trip_event(order, f'Bị chắn đường {waited:.0f} s: cần người hỗ trợ')
            self._say('Robot bị chắn đường lâu. Đã báo nhân viên.')
        else:
            self._try_detour(order, now)

    def _trip_event(self, order, text):
        if order is None:
            self._log(f'Về trạm sạc: {text}')
        else:
            self._event(order, text)

    def _try_detour(self, order, now):
        """Someone stays in the way: drive on, Nav2 plans round them. -> started?"""
        d, near = self.detour, self.person['nearest']
        if self.detour_after_s <= 0 or now - self.person['blocked_at'] < self.detour_after_s:
            return False
        if near is None or near.get('approaching') or \
                near['distance_m'] < self.detour_stop_distance_m:
            return False          # leaving, coming closer, or no room left to turn
        left = self.power['left_m']
        if order is None and left and left < DOCK_NEAR_M:
            return False          # they stand at the dock itself: no way round, only wait
        trip = DOCK_ID if order is None else order.delivery_id
        if d['order'] != trip:
            d.update(order=trip, tries=0, next_at=0.0)
        if d['tries'] >= DETOUR_TRIES or now < d['next_at']:
            return False
        d.update(on=True, clear_since=None, tries=d['tries'] + 1)
        self.person.update(blocked=False, clear_since=None)
        self._trip_event(order, 'Người vẫn đứng chắn: tự tìm đường vòng')
        self._say('Robot xin phép đi vòng qua bạn.')
        if order is None:
            self.power.update(paused=False, task_since=now)
            self._nav_to(self.dock_station, now)
        else:
            self._go(order, order.resume_state, now)
        return True

    def _detour_failed(self, order):
        """Nav2 found no way round: wait for the person again, the trip goes on."""
        now = self.clock()
        self.detour.update(on=False, next_at=now + DETOUR_RETRY_S)
        if order is None:
            self.power['paused'] = True
        else:
            order.resume_state = order.state
            order.state = BLOCKED
            order.navigation_state = NAV_IDLE
        # blocked_at stays: the staff hear about it by the whole waiting time. Nobody in
        # view any more: _maybe_clear() sends the robot on as usual
        self.person.update(blocked=True, clear_since=None)
        self._trip_event(order, 'Không có lối vòng qua người, chờ họ tránh')

    def _maybe_clear(self, now):
        if self.person['clear_since'] is None:
            self.person['clear_since'] = now
        if now - self.person['clear_since'] < self.clear_after_s:
            return
        self.person.update(blocked=False, clear_since=None, nearest=None)
        if self.power.get('paused') and self.power['task'] == 'TO_DOCK' and not self.estop:
            self.power.update(paused=False, task_since=now)
            self._log('Hết người cản, đi tiếp về trạm sạc')
            self._nav_to(self.dock_station, now)
        if self.active and self.orders[self.active].state == BLOCKED:
            order = self.orders[self.active]
            self._event(order, 'Hết người cản, đi tiếp')
            if now - self.person.get('thanked_at', -1e9) >= THANK_EVERY_S:   # H5
                self.person['thanked_at'] = now
                self._say('Cảm ơn bạn.')
            self._continue(order, order.resume_state, now)

    def on_battery(self, percent, charging=False):
        """percent 0-100 (sensor_msgs/BatteryState.percentage * 100)."""
        self.power['percent'] = None if percent is None else round(float(percent), 1)
        self.power['charging'] = bool(charging)
        if self.charge is not None and self.charge['start_pct'] is None:
            self.charge['start_pct'] = self.power['percent']   # battery came after dock

    def on_dock_status(self, docked, visible=None):
        if visible is not None:
            self.power['dock_visible'] = bool(visible)
        docked = bool(docked)
        was = self.power['docked']
        self.power['docked'] = docked
        now = self.clock()
        if docked and was is not True:
            self.power.update(docked_since=now, no_charge=False)
            self.charge = {'start': now, 'start_pct': self.power['percent']}
        elif not docked and was:
            self.power.update(docked_since=None, no_charge=False)
            if self.charge is not None:
                self.charges.append(dict(self.charge, end=now, end_pct=self.power['percent']))
                self.charge = None

    def pop_charges(self):
        out, self.charges = self.charges, []
        return out

    NO_CHARGE_AFTER_S = 60.0     # on the dock this long without charging: warn
    FULL_PCT = 95.0              # a full battery may stop charging: that is fine

    def on_dock_result(self, action, ok):
        """Result of the Dock / Undock action (action = 'DOCK' or 'UNDOCK')."""
        now = self.clock()
        expected = {'DOCK': 'DOCKING', 'UNDOCK': 'UNDOCKING'}.get(action)
        if self.power['task'] != expected:
            # cancelled (emergency stop) or timed out already: only record the dock state
            if action == 'DOCK' and ok:
                self.on_dock_status(True)
            elif action == 'UNDOCK' and ok:
                self.on_dock_status(False)
            return
        self.power.update(task=None, task_since=None)
        if action == 'DOCK':
            if ok:
                self.on_dock_status(True)            # starts the charging session too
                self._log('Đã vào dock sạc')
                self._say('Đã về trạm sạc.')
            elif self.power.get('via_station'):
                station = self.power['via_station']
                seen = {True: 'robot thấy dock', False: 'robot KHÔNG thấy tia hồng ngoại '
                        'của dock', None: 'không rõ robot có thấy dock không'}[
                            self.power['dock_visible']]
                self._dock_failed(f'Đã tới trạm {station} nhưng không vào được dock '
                                  f'({seen}): kiểm tra dock có điện, và trạm {station} còn '
                                  'ngay trước dock khoảng 0,5 m (dời dock thì đánh dấu lại)')
            else:
                self._dock_failed('Không vào được dock')
        elif ok:
            self.on_dock_status(False)               # closes the charging session
            self._log('Đã rời dock')
            self._start_next()
        else:
            self.power['undock_failed'] = True
            self._log('Không rời được dock: bấm "Rời dock" để thử lại')
            self._say('Không rời được dock.')
        self.idle_since = now

    def abort_power_task(self, why):
        """Stop a trip to / onto / off the dock (robot lifted, R19.2). True if one ran."""
        task = self.power['task']
        if not task:
            return False
        if task == 'TO_DOCK':
            self._stop_nav()
        elif task in ('DOCKING', 'UNDOCKING'):
            self.outbox.append({'action': 'CANCEL_DOCK'})   # Create 3 /dock, /undock
        self.power.update(task=None, task_since=None, paused=False)
        self._dock_retry_at = self.clock() + 60.0           # no automatic retry at once
        self._log(why)
        return True

    def _dock_failed(self, text):
        self.power.update(task=None, task_since=None, paused=False)
        self._dock_retry_at = self.clock() + 60.0
        self._log(text)
        self._say('Không về được trạm sạc.')

    def tick(self):
        """Call a few times per second: timeouts."""
        now = self.clock()
        if self.person['blocked'] and (self.person['last_seen'] is None or
                                       now - self.person['last_seen'] > self.person_stale_s):
            # detector stopped: do not stay blocked forever (Nav2 still avoids obstacles)
            self.person['clear_since'] = now - self.clear_after_s
            self._maybe_clear(now)
        for vid, item in list(self.voice_requests.items()):
            if now - item['received_at'] > self.voice_ttl_s:
                del self.voice_requests[vid]
                self._log(f'Lệnh thoại "{item["text"]}" hết hạn, không ai xác nhận')
        self._tick_power(now)
        if self.power['paused'] and self.power['task'] == 'TO_DOCK' and self.person['blocked']:
            self.power['task_since'] = now        # waiting is not "too long on the way"
            self._still_blocked(None, now)
        # R24.6: the check's own timeout, whatever happened to the order since
        if self.inspection is not None and now - self.inspection['sent_at'] > INSPECT_TIMEOUT_S:
            checked = self.orders.get(self.inspection['order'])
            self.inspection = None
            if checked is not None and checked.state == WAIT_LOADING:
                self._event(checked, 'Kiểm tra hàng: camera / item_check_node không trả lời')
                self._say('Không kiểm tra được hàng: camera không trả lời. '
                          'Bấm nút 3 để thử lại.')
        if not self.active:
            return
        order = self.orders[self.active]
        if order.state in MOVING and self.nav['request_id'] and not self.nav['acked'] and \
                now - self.nav['sent_at'] > self.nav_ack_timeout_s:
            self.nav['request_id'] = None
            self._finish(order, FAILED, 'Navigation Client không trả lời (chưa chạy?)')
            return
        if order.state == WAIT_UNLOADING and order.verify_required and not order.verified:
            # someone at the tray without the code: remind them how (at most every 10 s)
            v = self.verify
            if self.person['blocked']:
                v['near_since'] = v['near_since'] or now
                if now - v['near_since'] >= VERIFY_REMIND_AFTER_S and \
                        now - v['reminded_at'] >= VERIFY_REMIND_EVERY_S:
                    v['reminded_at'] = now
                    self._say('Chưa xác thực. Mời quét mã QR trước camera, hoặc đọc mã PIN.')
            else:
                v['near_since'] = None
        if order.state == BLOCKED and self.person.get('blocked_at') is not None:
            self._still_blocked(order, now)
        if self.auto_confirm_s > 0 and order.state in (WAIT_LOADING, WAIT_UNLOADING) and \
                order.wait_since is not None and self.person['blocked']:
            # someone right at the tray (hands on the goods?): the timer waits until they
            # step back, then gives AUTO_HOLD_S more before the robot drives off
            if now - order.wait_since > self.auto_confirm_s - AUTO_HOLD_S:
                order.wait_since = now - self.auto_confirm_s + AUTO_HOLD_S
            key = (order.delivery_id, order.state)    # loading and unloading: each noted
            if key not in self._auto_held:
                self._auto_held.add(key)
                self._event(order, 'Có người sát robot: chờ người lùi ra rồi mới tự đi')
        elif self.auto_confirm_s > 0 and order.state in (WAIT_LOADING, WAIT_UNLOADING) and \
                order.wait_since is not None and now - order.wait_since >= self.auto_confirm_s \
                and not (order.state == WAIT_UNLOADING and order.verify_required and
                         not order.verified) \
                and not (order.state == WAIT_LOADING and order.inspect_required and
                         not order.inspected):
            self._nav_seq += 1
            intent = CONFIRM_LOADED if order.state == WAIT_LOADING else CONFIRM_UNLOADED
            self.handle({'request_id': f'auto-{self.session}-{self._nav_seq:04d}',
                         'intent': intent, 'delivery_id': order.delivery_id},
                        Actor('auto', SYSTEM, 'AUTO'))
            return
        limit = {WAIT_LOADING: self.loading_timeout_s,
                 WAIT_UNLOADING: self.unloading_timeout_s}.get(order.state)
        if limit and order.wait_since is not None and now - order.wait_since > limit:
            what = 'nạp hàng' if order.state == WAIT_LOADING else 'giao hàng'
            text = f'Không nhận được xác nhận {what} sau {limit:.0f} s'
            if order.loaded:
                text += '; hàng vẫn còn trên robot'
            self._finish(order, FAILED, text)

    def _tick_power(self, now):
        p = self.power
        if p['task'] and p['task_since'] is not None and \
                now - p['task_since'] > self.task_timeout_s:
            if p['task'] == 'TO_DOCK':
                self._stop_nav()
            if p['task'] == 'UNDOCKING':
                self.outbox.append({'action': 'CANCEL_DOCK'})
                p.update(task=None, task_since=None, undock_failed=True)
                self._log('Quá lâu: robot không rời được dock. Bấm "Rời dock" để thử lại')
                self._say('Không rời được dock.')
            else:
                if p['task'] == 'DOCKING':
                    self.outbox.append({'action': 'CANCEL_DOCK'})
                self._dock_failed(f"Quá lâu: robot {TASK_TEXT[p['task']]}")
        pct = p['percent']
        if p['docked'] and p['docked_since'] is not None and pct is not None:
            stuck = not p['charging'] and pct < self.FULL_PCT and \
                now - p['docked_since'] > self.NO_CHARGE_AFTER_S
            if stuck and not p['no_charge']:
                p['no_charge'] = True
                self._log(f'Robot nằm trên dock {now - p["docked_since"]:.0f} s nhưng KHÔNG '
                          f'sạc (pin {pct:.0f}%): kiểm tra dock đã cắm điện, robot nằm đúng chỗ')
                self._say('Robot đang trên dock nhưng không sạc. Kiểm tra dock.')
            elif p['no_charge'] and p['charging']:
                p['no_charge'] = False
                self._log('Robot đã sạc lại')
        if pct is not None:
            if not p['waiting_charge'] and pct < self.low_battery_pct and not p['charging']:
                p['waiting_charge'] = True
                self._log(f'Pin yếu ({pct:.0f}%): không nhận đơn mới tới khi sạc đủ '
                          f'{self.resume_battery_pct:.0f}%')
                self._say('Pin yếu. Robot sẽ về trạm sạc.')
            elif p['waiting_charge'] and pct >= self.resume_battery_pct:
                p['waiting_charge'] = False
                self._log(f'Pin đã đủ ({pct:.0f}%), nhận đơn lại')
        if self.active or p['task'] or self.queue or self.localizing:
            self.idle_since = now
        if self.active or p['task'] or self.estop or self.localizing:
            return                         # turning on the spot: dock trips wait for it
        if self.queue:
            self._dock_after = None            # the next order first
            self._start_next()
            return
        # R24.1 / R24.2: home only after the wait for the goods, with nobody in front;
        # the wish is kept (not dropped) until then, also over a dock retry pause
        after_delivery = self._dock_after is not None and now >= self._dock_after
        if after_delivery and self.person['blocked'] and self.stop_on_person:
            after_delivery = False
        want = p['waiting_charge'] or after_delivery or (
            self.dock_when_idle_s > 0 and now - self.idle_since > self.dock_when_idle_s)
        if want and p['docked']:
            self._dock_after = None
        if want and self.dock_station and not p['docked'] and now >= self._dock_retry_at:
            self._dock_after = None
            self._dock_trip('Pin yếu, robot về sạc' if p['waiting_charge']
                            else 'Giao xong, robot về sạc' if after_delivery
                            else 'Rảnh lâu, robot về sạc', now)

    # ---------- internals ----------

    def _continue(self, order, state, now):
        """Go back to `state` after PAUSED/BLOCKED."""
        order.resume_state = None
        if state in MOVING:
            if self.person['blocked'] and self.stop_on_person:
                order.resume_state = state
                order.state = BLOCKED
                # the wait starts now: the time of an earlier block made the robot say
                # "blocked for 771 s" and drive round the person at once (23/12)
                self.person.update(blocked_at=now, asked=1)
                self._say('Xin nhường đường cho robot.')
                self._touch(order)
            else:
                self._go(order, state, now)
        else:
            order.state = state
            order.wait_since = now          # the waiting time starts again
            self._touch(order)

    def _go(self, order, state, now):
        station = order.source if state == TO_PICKUP else order.destination
        order.state = state
        order.navigation_state = NAV_MOVING
        order.resume_state = None
        self._nav_to(station, now)
        self._touch(order)

    def _nav_to(self, station, now):
        self._nav_seq += 1
        rid = f'mm-{self.session}-{self._nav_seq:04d}'
        self.nav.update(request_id=rid, sent_at=now, acked=False, state=NAV_MOVING,
                        station_id=station, reason=None, distance_remaining_m=None, eta_s=None)
        self.outbox.append({'request_id': rid, 'action': 'NAVIGATE_TO', 'station_id': station})

    def _stop_nav(self):
        self.detour['on'] = False
        if self.nav['request_id'] is None:
            return
        self._nav_seq += 1
        self.outbox.append({'request_id': f'mm-{self.session}-{self._nav_seq:04d}',
                            'action': 'CANCEL'})
        self.nav.update(request_id=None, state=NAV_IDLE, distance_remaining_m=None, eta_s=None)

    def _start_next(self):
        if self.active or not self.queue or self.estop or self.power['waiting_charge'] \
                or self.localizing:     # turning on the spot: the order waits for it
            return
        task = self.power['task']
        if task == 'TO_DOCK':
            self._stop_nav()
            self.power.update(task=None, task_since=None, paused=False)
            self._log('Có đơn mới: thôi về sạc')
        elif task in ('DOCKING', 'UNDOCKING'):
            return                      # wait for the action; tick() starts it after
        if self.power['docked']:
            if not self.power['undock_failed']:
                self._undock(self.clock())
            return
        order = self.orders[self.queue.pop(0)]
        self.active = order.delivery_id
        self._continue(order, TO_PICKUP, self.clock())
        self._event(order, f'Bắt đầu: đi tới trạm {order.source}')

    def _finish(self, order, state, text, quiet=False):
        self._auto_held -= {k for k in self._auto_held if k[0] == order.delivery_id}
        if self.inspection is not None and self.inspection['order'] == order.delivery_id:
            self.inspection = None          # R24.6: a cancelled order's check is not pending
        if order.state in MOVING:
            self._stop_nav()
        if order.delivery_id in self.queue:
            self.queue.remove(order.delivery_id)
        order.state = state
        order.resume_state = None
        if state != FAILED or order.navigation_state == NAV_MOVING:
            order.navigation_state = NAV_IDLE
        self._event(order, text)
        if state == COMPLETED and self.dock_after_delivery:
            # _tick_power: back to the dock if nothing is queued, after the goods are off
            self._dock_after = self.clock() + self.dock_after_delivery_s
        if not quiet:
            self._say({COMPLETED: 'Giao hàng xong. Cảm ơn bạn.',
                       CANCELLED: 'Đã hủy đơn.' + (' Hàng vẫn còn trên robot.' if order.loaded
                                                   else ''),
                       FAILED: f'Không giao được hàng. {text}.'}[state])
        if self.active == order.delivery_id:
            self.active = None
        self._prune()
        self._start_next()

    def _prune(self):
        finished = [k for k, o in self.orders.items() if o.state in FINAL]
        for k in finished[:-self.keep_finished] if self.keep_finished else finished:
            del self.orders[k]

    def _event(self, order, text):
        order.last_event = text
        order.history.append((self.clock(), text))
        self._touch(order)
        self._log(f'{order.delivery_id}: {text}')

    def _touch(self, order):
        order.updated_at = self.clock()
        if order.delivery_id not in self.changed:
            self.changed.append(order.delivery_id)

    def _say(self, text):
        text = ' '.join(str(text).split())
        self.speech.append(text)
        self.spoken.append((self.clock(), text))
        del self.spoken[:-20]

    def _log(self, text):
        self.events.append((self.clock(), text))
        del self.events[:-200]

    def _remember(self, rid, out):
        self._done[rid] = out
        while len(self._done) > 1000:
            self._done.popitem(last=False)

    def _new_request_id(self, actor):
        self._nav_seq += 1
        return f'{actor.channel.lower()}-{self.session}-{self._nav_seq:04d}'

    # ---------- output ----------

    def pop_outbox(self):
        out, self.outbox = self.outbox, []
        return _drop_cancel_before_new_goal(out)

    def pop_changed(self):
        ids, self.changed = self.changed, []
        return [self.orders[i].status() for i in ids if i in self.orders]

    def pop_speech(self):
        out, self.speech = self.speech, []
        return out

    def pop_responses(self):
        out, self.responses = self.responses, []
        return out

    def can_localize(self):
        """(ok, reason): may the robot turn on the spot to find itself now?"""
        if self.estop:
            return False, 'Đang dừng khẩn: bỏ dừng khẩn trước'
        if self.active:
            return False, 'Robot đang giao đơn: tự dò khi xong hoặc sau khi hủy đơn'
        if self.power['task']:
            return False, f"Robot {TASK_TEXT[self.power['task']]}"
        if self.power['docked']:
            return False, 'Robot đang trên dock: bấm "Rời dock" trước'
        if self.person.get('nearest') is not None:
            return False, 'Có người ở gần phía trước robot: tránh ra rồi bấm lại'
        return True, ''

    def light_state(self, now=None):
        """(colour, blink) for the Create 3 light ring, or None to give it back to the
        robot. Most urgent first: stop > blocked > waiting for people > moving > done."""
        now = self.clock() if now is None else now
        order = self.orders.get(self.active) if self.active else None
        state = order.state if order else None
        if self.estop:
            return 'red', True
        if self.person['blocked'] and (state in MOVING or self.power.get('paused')):
            return 'red', False                    # someone in the way: stopped for them
        if state == BLOCKED or self.power['no_charge']:
            return 'red', False
        if state in (WAIT_LOADING, WAIT_UNLOADING):
            return 'yellow', True                  # waiting for a person: come here
        if state == PAUSED or self.power.get('paused'):
            return 'yellow', False
        if self.localizing:
            return 'blue', True                    # turning on the spot by itself
        if state in MOVING or self.power['task']:
            return 'blue', False
        done = [o.updated_at for o in self.orders.values() if o.state == COMPLETED]
        if done and now - max(done) <= LIGHT_DONE_S:
            return 'green', False
        return None

    def snapshot(self):
        """Everything the web page shows."""
        active = self.orders.get(self.active) if self.active else None
        return {
            'active': active.status() if active else None,
            'queue': [self.orders[i].status() for i in self.queue],
            'finished': [o.status() for o in reversed(self.orders.values())
                         if o.state in FINAL][:20],
            'voice_requests': list(self.voice_requests.values()),
            'nav': {k: self.nav[k] for k in ('state', 'station_id', 'reason',
                                             'distance_remaining_m', 'eta_s')},
            'person': {'blocked': self.person['blocked'], 'nearest': self.person['nearest']},
            'stations': dict(self.stations),
            'events': [{'t': round(t, 3), 'text': text} for t, text in self.events[-40:]],
            'voice_policy': self.voice_policy,
            'voice_question': None if self.voice_question is None else
            self.voice_question['say'],
            'qr_last': self.verify['last'],
            'camera_on_demand': self.camera_on_demand,
            'camera_request': self.camera_request(),
            'inspecting': self.inspection is not None,
            'inspect_prepare_left': None if self.inspection is None else round(max(
                0.0, self.inspect_prepare_s - (self.clock() - self.inspection['sent_at'])), 1),
            'inspection_last': self.inspection_last,
            'auto_confirm_s': self.auto_confirm_s,
            'estop': self.estop,
            'power': {k: self.power[k] for k in ('percent', 'charging', 'docked', 'task',
                                                 'waiting_charge', 'undock_failed',
                                                 'no_charge', 'dock_visible', 'paused')},
            'power_text': TASK_TEXT.get(self.power['task']) or
            ('trên dock nhưng KHÔNG sạc' if self.power['no_charge'] else None),
            'charge': dict(self.charge) if self.charge else None,
            'dock_station': self.dock_station,
            'spoken': [{'t': round(t, 3), 'text': text} for t, text in self.spoken[-10:]],
        }


AUTO_HOLD_S = 3.0      # auto-confirm: seconds after the person at the tray stepped back
VERIFY_REMIND_AFTER_S = 3.0    # someone at the tray without the code that long: remind
VERIFY_REMIND_EVERY_S = 10.0
INSPECT_TIMEOUT_S = 20.0  # no answer from item_check_node (incl. inspect_prepare_s): say so
INSPECT_PREPARE_S = 2.0   # round 26: button 3 first, then 2 s to hold the goods up
CAMERA_ON_S = 60.0     # button 4 at a station: camera on for this long
THANK_EVERY_S = 15.0   # "Cảm ơn bạn" when people make way: at most this often
BLOCK_ASK_AGAIN_S = 5.0     # still blocked: ask once more (before detour_after_s)
BLOCK_TELL_STAFF_S = 30.0   # still blocked: event on the web for the staff
DETOUR_TRIES = 3            # ways round people tried per order, then it only waits
DETOUR_RETRY_S = 20.0       # no way round: try again after this long
DETOUR_CLEAR_S = 5.0        # nobody close this long: the detour is over
DOCK_NEAR_M = 1.5           # path left to the dock: closer than this no way round people
AUTO_DOCK = 'AUTO'
DOCK_ID = 'S'


def _station(value):
    if value is None:
        return None
    text = str(value).strip().upper()
    return text or None


def _nav_reason(reason):
    return NAV_REASON_TEXT.get(reason, reason or 'không rõ lý do')


def _drop_cancel_before_new_goal(commands):
    """CANCEL followed by NAVIGATE_TO in the same batch: send only the new goal. Nav2
    preempts the running goal by itself; a cancel still in flight makes bt_navigator
    drop the new goal as well (Humble), so the robot would stop instead of re-routing."""
    out = []
    for i, cmd in enumerate(commands):
        if cmd.get('action') == 'CANCEL' and any(
                later.get('action') == 'NAVIGATE_TO' for later in commands[i + 1:]):
            continue
        out.append(cmd)
    return out
