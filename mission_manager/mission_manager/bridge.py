"""Glue between MissionCore, the database, the web and ROS (no ROS imports).

The ROS node feeds messages in (feed_*), the web calls request()/snapshot(); both
run in different threads, so every call takes the same lock. After each call the
navigation commands, order statuses and responses produced by MissionCore are handed
to the `publish` callback (the node publishes them on ROS topics).
"""

from __future__ import annotations

import io
import math
import threading
import time
from collections import deque

import numpy as np
from PIL import Image

from mission_manager import hmi
from mission_manager.costmap_people import WALL_CELLS, PeopleCells, grown
from mission_manager.core import SYSTEM, VOICE, Actor


def occupancy_png(data, width, height):
    """nav_msgs/OccupancyGrid data -> PNG bytes (row 0 at the top), map_saver colours."""
    grid = np.asarray(data, dtype=np.int16).reshape(height, width)
    img = np.full((height, width), 205, dtype=np.uint8)
    img[(grid >= 0) & (grid < 25)] = 254
    img[grid >= 65] = 0
    mid = (grid >= 25) & (grid < 65)
    img[mid] = (254 - grid[mid] * 254 // 100).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(np.flipud(img), mode='L').save(buf, format='PNG', optimize=True)
    return buf.getvalue()


PROX_STALE_S = 5.0           # proxemics_node sends the full grid every 2 s, updates at 4 Hz
COSTMAP_STALE_S = 10.0       # Nav2 sends its global costmap about once a second
PLAN_STALE_S = 4.0           # Nav2 plans again about once a second while it drives
PLAN_POINTS = 150            # enough for a smooth line on the web map

PROX_COLORS = ((245, 179, 1), (217, 45, 32))         # yellow (low) to red (high)
COSTMAP_COLORS = ((56, 189, 248), (67, 56, 202))     # light blue (low) to indigo (wall)
PERSON_COLORS = ((252, 165, 165), (200, 20, 20))     # the same for people: light to deep red


def cost_png(grid, colors=PROX_COLORS, people=None):
    """Costs (int8, 0..100, unknown -1, row 0 = bottom of the map) -> RGBA PNG bytes:
    transparent where 0 or unknown, from the first to the second colour and more opaque
    with the cost. Cells in the mask `people` get PERSON_COLORS."""
    cost = np.clip(np.asarray(grid, dtype=np.int16), 0, 100).astype(np.float32) / 100.0
    rgba = np.zeros(cost.shape + (4,), dtype=np.uint8)
    lo, hi = np.array(colors[0], np.float32), np.array(colors[1], np.float32)
    rgba[..., :3] = (lo + (hi - lo) * cost[..., None]).astype(np.uint8)
    if people is not None and people.any():
        lo, hi = np.array(PERSON_COLORS, np.float32)
        rgba[people, :3] = (lo + (hi - lo) * cost[people][:, None]).astype(np.uint8)
    rgba[..., 3] = (cost * 190).astype(np.uint8)          # fades out at the edge
    buf = io.BytesIO()
    Image.fromarray(np.flipud(rgba), mode='RGBA').save(buf, format='PNG')
    return buf.getvalue()


class CostGrid:
    """One Nav2 cost layer kept for the web map: its non-zero part as an image.

    `v` changes only when the costs do, so the browser does not load the same image again.
    The caller holds the bridge lock."""

    def __init__(self, stale_s, colors):
        self.stale_s, self.colors = stale_s, colors
        self.grid = None
        self.frame = None             # (resolution, origin x, origin y)
        self.v = 0
        self.t = -1e9
        self._cut = (None, None, None)     # (v, box in map metres, the box as slices)
        self._png = (None, None)           # (v, bytes)

    def set(self, data, width, height, resolution, origin_x, origin_y, now):
        grid = np.asarray(data, dtype=np.int8).reshape(height, width)
        frame = (resolution, origin_x, origin_y)
        self.t = now
        if frame != self.frame or not np.array_equal(grid, self.grid):
            self.grid, self.frame = grid.copy(), frame
            self.v += 1

    def patch(self, x, y, width, height, data, now):
        """map_msgs/OccupancyGridUpdate: a window of the grid changed."""
        g = self.grid
        if g is None or width <= 0 or height <= 0:
            return
        if x < 0 or y < 0 or y + height > g.shape[0] or x + width > g.shape[1]:
            return
        new = np.asarray(data, dtype=np.int8).reshape(height, width)
        self.t = now
        if not np.array_equal(g[y:y + height, x:x + width], new):
            g[y:y + height, x:x + width] = new
            self.v += 1

    def _crop(self):
        if self._cut[0] != self.v:
            box = part = None
            rows, cols = np.nonzero(self.grid > 0)
            if len(rows):
                r0, r1, c0, c1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
                res, ox, oy = self.frame
                box = [round(ox + c0 * res, 3), round(oy + r0 * res, 3),
                       round(ox + c1 * res, 3), round(oy + r1 * res, 3)]
                part = (slice(r0, r1), slice(c0, c1))
            self._cut = (self.v, box, part)
        return self._cut[1:]

    def png(self, people=None):
        """people: callback(grid) -> mask of the cells to draw as people."""
        if self.grid is None or self._crop()[0] is None:
            return None
        if self._png[0] != self.v:
            part = self._crop()[1]
            mask = people(self.grid)[part] if people else None
            self._png = (self.v, cost_png(self.grid[part], self.colors, mask))
        return self._png[1]

    def snapshot(self, now):
        """{'on', 'box': [x0, y0, x1, y1] in map metres, 'v'} for the web."""
        if self.grid is None or now - self.t > self.stale_s:
            return {'on': False, 'box': None, 'v': None}
        return {'on': True, 'box': self._crop()[0], 'v': self.v}


def thin_path(points, most=PLAN_POINTS):
    """At most `most` of the points, evenly spaced, the first and the last always kept."""
    if len(points) <= most:
        return points
    return [points[i] for i in np.linspace(0, len(points) - 1, most).round().astype(int)]


def person_world(robot, person):
    """Map position of a person seen at (distance, bearing; left = +) from the robot."""
    if robot is None or person.get('distance_m') is None:
        return None
    ang = robot['yaw'] + math.radians(person.get('bearing_deg') or 0.0)
    return {'x': round(robot['x'] + person['distance_m'] * math.cos(ang), 3),
            'y': round(robot['y'] + person['distance_m'] * math.sin(ang), 3)}


AUDIO_USES = ('auto', 'robot', 'laptop')
AUDIO_STALE_S = 6.0          # robot_audio.py sends /audio/status every 2 s
# the same limits as voice_person_perception/loudness.py: never silent, the robot has to
# ask people to make way
VOLUME_MIN, VOLUME_MAX, VOLUME_DEFAULT, VOLUME_STEP = 40, 130, 100, 10
ROBOT_SPEAKER_TEST = 'Loa trên robot đã sẵn sàng.'


class Bridge:
    def __init__(self, core, store, parser=None, publish=None, clock=time.time,
                 default_source=None, near_station_m=1.5):
        self.core = core
        self.store = store
        self.parser = parser          # text -> dict, or None
        self.publish = publish        # callback(commands, statuses, responses, speech)
        self.clock = clock
        self.lock = threading.RLock()
        self.robot = None             # {'x', 'y', 'yaw'} in the map frame
        self.persons = None           # last /person_detections message
        self.stations = []            # [{'id', 'name', 'aliases', 'pose'}]
        self.map_meta = None
        self._map_png = None
        self._frame = None            # (rgb numpy array, stamp)
        self._jpeg = (None, None)     # (stamp, bytes)
        self.seen = {}                # topic -> last time a message arrived
        self.on_initial_pose = None   # callback(x, y, yaw): tell localization where the robot is
        self.on_item_request = None   # callback(dict): /hri/item_check/request (teaching)
        self.on_audio_use = None      # callback(str): /audio/use auto | robot | laptop
        self.on_say_robot = None      # callback(str): /tts/say_robot (test the robot speaker)
        self.on_volume = None         # callback(int): /audio/volume, percent
        self.volume = self._saved_volume()
        self.audio = None             # last /audio/status from robot_audio.py on the Pi
        self.audio_use = None         # what the web chose (None: as launched)
        self.item_teach = None        # last teaching / test answer from item_check_node
        self.banned = None            # /hri/banned_items: taught items + COCO labels
        # "giao tới B" without a pickup station: the station the robot stands at, else this one
        self.default_source = default_source
        self.near_station_m = near_station_m
        self.asr = None               # last /asr_status message
        self.voice_log = deque(maxlen=15)   # what the robot heard and what it did
        self.on_listen = None         # callback(bool): push-to-talk on the robot's microphone
        # find the robot on the map (AMCL spread + slow turn), started from the web;
        # callback(bool): start / stop (start may answer (False, why)). The node reports
        # back with set_localize().
        self.on_localize = None
        self._localize_hook = threading.Lock()   # start/stop hooks never run interleaved
        self._localize_session = 0
        self.localize = None          # {'state', 'message', 'match', 't'} for the web
        self.scan = None              # [[x, y], ...] laser points on the map, a few hundred
        self.match = None             # share of them on a map wall (0..1)
        self.nav2 = None              # bt_navigator lifecycle state: 'active', 'inactive', ...
        self.wheels = None            # Create 3 /wheel_status wheels_enabled (None = unknown)
        self.robot_ip = None          # TurtleBot 4 <ns>/ip: the IP on the robot's screen
        # Create 3 felt it was picked up and put down: the map pose may be wrong now
        self.moved = False
        self.on_dock_localize = None  # callback(): start dock_localize (round 26)
        self.cloud_status = None      # callback() -> dict: cloud orders (cloud.CloudSync)
        self.cloud_decide = None      # callback(order_id, approve, actor, reason) -> dict
        # round 26: Nav2's proxemics layer on the web map (proxemics_node)
        self._prox = CostGrid(PROX_STALE_S, PROX_COLORS)
        self._prox_people = None      # ([{x, y, vx, vy}], time)
        self._costmap = CostGrid(COSTMAP_STALE_S, COSTMAP_COLORS)   # Nav2's global costmap
        self._costmap_people = PeopleCells()
        self._sim_people = ([], -1e9)      # ([(x, y)], time): simulation only
        self._walls = None            # mask of the map's walls, a little grown
        self._plan = ([], -1e9)       # ([[x, y], ...], time): Nav2's path
        self.dock_relocalize = False  # run it by itself when a lifted robot is set on the dock
        self.dock_loc = {'running': False, 'last': None}
        self._was_docked = None
        self._pending_dock_reloc = False   # R26.1: set on the dock, waiting to be put down
        self._kidnapped = False
        self._bump_at = -1e9
        self.hmi = hmi.Buttons()      # TB4 Standard buttons 3 / 4 on the robot
        # (delivery_id, channel) of the last accepted PAUSE: only a pause made at the robot
        # (button 4 / ✋) may be undone at the robot (R19.1)
        self.paused_by = None
        self.hmi_ack = None           # ('OK', time): "Da nhan" on the robot's screen
        self.web_urls = {}            # {'local', 'lan'}: shown on the page for phones
        # orders left running when the program stopped: closed as FAILED, shown on the web
        # until an operator clears them (goods may still be on the tray)
        self.interrupted = self._close_interrupted()

    # ----- from the web -----

    def request(self, req, actor):
        with self.lock:
            out = self.core.handle(req, actor)
            if not out.get('duplicate'):
                self.store.audit(actor, req, out)
            self._track_pause(req.get('intent'), out, actor)
            self._flush()
        self._stop_localize_if_needed()          # an emergency stop ends /spin at once
        return out

    def decide_voice(self, voice_id, approve, actor, overrides=None):
        with self.lock:
            item = self.core.voice_requests.get(voice_id)
            out = self.core.decide_voice(voice_id, approve, actor, overrides)
            for entry in self.voice_log:
                if entry['request_id'] == voice_id:
                    entry['decision'] = out['decision']
                    entry['pending'] = False          # the web shows pending first
                    entry['reason'] = ('Đã duyệt: ' if approve else 'Không duyệt: ') + \
                        str(out.get('reason', ''))
            self.store.audit(actor, {'intent': (item or {}).get('intent', 'VOICE') +
                                     (' (duyệt)' if approve else ' (bỏ)')}, out)
            self._flush()
            return out

    def initial_pose(self, station_id, actor):
        """'The robot is standing at station X' -> /initialpose (instead of RViz)."""
        from mission_manager.core import ADMIN, OPERATOR, SYSTEM
        sid = str(station_id or '').strip().upper()
        with self.lock:
            station = next((s for s in self.stations if s['id'] == sid), None)
        if actor.role not in (ADMIN, OPERATOR, SYSTEM):
            return {'ok': False, 'reason': 'Chỉ nhân viên hoặc quản trị được đặt vị trí robot'}
        if station is None or station.get('pose') is None:
            return {'ok': False, 'reason': f'Trạm {sid} chưa có tọa độ'}
        if self.on_initial_pose is None:
            return {'ok': False, 'reason': 'Không gửi được /initialpose'}
        self.stop_localize(actor, 'đặt vị trí bằng tay')   # no-op when not running
        pose = station['pose']
        self.on_initial_pose(pose['x'], pose['y'], pose['yaw'])
        with self.lock:
            self.core._log(f'{actor.label}: robot đang đứng ở trạm {sid} (đặt lại vị trí)')
        return {'ok': True, 'reason': f'Đã báo robot đang ở trạm {sid}'}

    def robot_station(self):
        """Id of the marked station the robot is standing at (within near_station_m)."""
        if self.robot is None:
            return None
        best = None
        for s in self.stations:
            p = s.get('pose')
            if p is None:
                continue
            d = math.hypot(p['x'] - self.robot['x'], p['y'] - self.robot['y'])
            if d <= self.near_station_m and (best is None or d < best[0]):
                best = (d, s['id'])
        return best[1] if best else None

    def parse_text(self, text):
        if self.parser is None:
            return None
        return self.parser(text)

    # ----- from ROS -----

    def feed_voice(self, msg):
        with self.lock:
            self.seen['voice'] = self.clock()
            asking = (self.core.voice_question or {}).get('kind') == 'source'
            if isinstance(msg, dict) and str(msg.get('intent', '')).upper() == 'CREATE_DELIVERY' \
                    and not msg.get('source_station') and not asking:
                source = self.robot_station() or self.default_source
                if source and source != msg.get('destination_station'):
                    msg = dict(msg, source_station=source)
            out = self.core.handle_voice(msg)
            if not out.get('duplicate'):
                # "đúng rồi" / "xong rồi" at a station is logged as the step it confirmed
                logged = dict(msg, intent=out['confirmed']) if out.get('confirmed') else msg
                self.store.audit(Actor('voice', VOICE, 'VOICE'), logged, out)
                if isinstance(msg, dict):
                    self.voice_log.appendleft({
                        't': self.clock(), 'request_id': out['request_id'],
                        'text': msg.get('text', ''), 'intent': msg.get('intent'),
                        'source_station': msg.get('source_station'),
                        'destination_station': msg.get('destination_station'),
                        'confidence': msg.get('confidence'),
                        'decision': out['decision'], 'reason': out['reason'],
                        'pending': out.get('status') == 'NEEDS_CONFIRMATION'})
            self._flush()

    def feed_asr_status(self, msg):
        with self.lock:
            self.seen['asr'] = self.clock()
            self.asr = msg

    def listen(self, on):
        """Web push-to-talk button for the robot's microphone (/asr_listen)."""
        if self.on_listen is None:
            return False
        self.on_listen(bool(on))
        return True

    def feed_battery(self, percent, charging):
        with self.lock:
            self.seen['battery'] = self.clock()
            self.core.on_battery(percent, charging)

    def feed_dock_status(self, docked, visible=None):
        with self.lock:
            self.seen['dock'] = self.clock()
            self.core.on_dock_status(docked, visible)
            # round 26: lifted, put down, then set on the dock -> the dock is a known pose.
            # R26.1: the dock contacts may report before the wheels do (kidnap still true):
            # remember it and try again when the robot is down (set_kidnap)
            if bool(docked) and self._was_docked is False and self.moved:
                self._pending_dock_reloc = True
            if not docked:
                self._pending_dock_reloc = False
            self._was_docked = bool(docked)
        self._try_dock_relocalize()

    def _try_dock_relocalize(self):
        with self.lock:
            if not self.moved:
                self._pending_dock_reloc = False
            go = self._pending_dock_reloc and self.dock_relocalize and \
                bool(self.core.power.get('docked')) and not self._kidnapped and \
                self.core.active is None and not self.core.localizing and \
                not self.dock_loc['running']
            if go:
                self._pending_dock_reloc = False
        if go:
            self.dock_localize(Actor('đặt lên dock', SYSTEM, 'ROBOT'))

    # ----- find the pose again on the dock (round 26) -----

    def dock_localize(self, actor):
        """Run dock_localize (laser fit around the saved dock pose -> /initialpose)."""
        with self.lock:
            why = None
            if self.on_dock_localize is None:
                why = 'Không chạy được dock_localize ở máy này'
            elif self.dock_loc['running']:
                why = 'Đang định vị trên dock'
            elif self._kidnapped:
                why = 'Robot đang bị nhấc khỏi sàn'
            elif not self.core.power.get('docked'):
                why = 'Robot không nằm trên dock'
            elif self.core.localizing:
                why = 'Robot đang tự xoay tìm vị trí'
            if why:
                return {'ok': False, 'reason': why}
            self.dock_loc = {'running': True, 'last': self.dock_loc['last'],
                             'by': actor.label, 't': self.clock()}
            self.core._log(f'Định vị lại trên dock ({actor.label})')
            self.core._say('Đang định vị lại trên dock.')
            self._flush()
        self.on_dock_localize()
        return {'ok': True}

    def dock_localize_done(self, ok, text=''):
        with self.lock:
            last = {'ok': bool(ok), 'text': text, 't': self.clock()}
            self.dock_loc = {'running': False, 'last': last}
            if ok:
                self.core._log('Đã lấy lại vị trí trên dock')
                self.core._say('Đã lấy lại vị trí trên dock.')
            else:
                self.core._log(f'Không định vị được trên dock: {text}')
                self.core._say('Không định vị được trên dock. Đặt vị trí robot trên web.')
            self._flush()

    def feed_dock_result(self, action, ok):
        with self.lock:
            self.core.on_dock_result(action, ok)
            self._flush()

    def feed_ros_request(self, msg, actor):
        self.request(msg, actor)

    def feed_nav_status(self, msg):
        with self.lock:
            self.seen['nav'] = self.clock()
            self.core.on_nav_status(msg)
            self._flush()

    def feed_nav_response(self, msg):
        with self.lock:
            self.seen['nav'] = self.clock()
            self.core.on_nav_response(msg)
            self._flush()

    def feed_persons(self, msg):
        with self.lock:
            self.seen['person'] = self.clock()
            self.persons = msg
            self.core.on_persons(msg)
            self._flush()
        self._stop_localize_if_needed()          # someone close: stop turning now

    def tick(self):
        with self.lock:
            self.core.tick()
            self._flush()
        self._stop_localize_if_needed()

    def _stop_localize_if_needed(self):
        with self.lock:
            why = self._localize_must_stop() if self.core.localizing else None
        if why:
            self.stop_localize(Actor('hệ thống', SYSTEM, 'SYSTEM'), why)

    # ----- find the robot on the map (web button) -----

    LOCALIZE_FINAL = ('ok', 'unsure', 'mismatch', 'blocked', 'failed', 'stopped')

    def start_localize(self, actor, near=None):
        """near: a station id to search only around it (walls that look alike elsewhere
        on the map are then never considered), or None for the whole map."""
        from mission_manager.core import ADMIN, OPERATOR
        sid = str(near or '').strip().upper()
        with self.lock:
            if actor.role not in (ADMIN, OPERATOR):
                return {'ok': False, 'reason': 'Chỉ nhân viên hoặc quản trị được cho robot tự dò'}
            station = next((s for s in self.stations if s['id'] == sid), None) if sid else None
            if sid and (station is None or station.get('pose') is None):
                return {'ok': False, 'reason': f'Trạm {sid} chưa có tọa độ'}
            if self.on_localize is None:
                return {'ok': False, 'reason': 'Không có AMCL/Nav2 Spin để tự dò'}
            if self.core.localizing:
                return {'ok': False, 'reason': 'Đang tự dò rồi'}
            ok, why = self.core.can_localize()
            if ok and self.nav2 not in (None, 'active'):
                ok, why = False, f'Nav2 chưa hoạt động (bt_navigator: {self.nav2})'
            if ok and self.wheels is False:   # Spin would fail as "obstacle too close"
                ok, why = False, 'Bánh xe Create 3 đang bị khóa (đèn MTR tắt)'
            if ok and self._kidnapped:
                ok, why = False, 'Robot đang bị nhấc khỏi sàn: đặt robot xuống trước'
            if not ok:
                return {'ok': False, 'reason': why}
            self.core.localizing = True
            self._localize_session += 1
            session = self._localize_session
            where = f' quanh trạm {sid}' if sid else ''
            self.localize = {'state': 'running',
                             'message': f'Đang tự dò{where}: robot xoay chậm tại chỗ',
                             'match': None, 't': self.clock()}
            hint = None
            if station is not None:
                pose = station['pose']
                hint = (pose['x'], pose['y'], pose.get('yaw', 0.0), sid)
        # start and stop hooks one at a time: a stop that came first leaves nothing to
        # start; one that comes later finds the spin running and cancels it
        with self._localize_hook:
            with self.lock:
                stopped = not self.core.localizing or self._localize_session != session
            res = None if stopped else (                           # may answer (False, why)
                self.on_localize(True, hint) if hint else self.on_localize(True))
        if stopped:
            return {'ok': False, 'reason': 'Đã dừng trước khi robot kịp xoay'}
        if isinstance(res, tuple) and not res[0]:
            self.set_localize('failed', f'Không tự dò được: {res[1]}')
            self.store.audit(actor, {'intent': 'LOCALIZE'},
                             {'decision': 'FAILED', 'reason': res[1]})
            return {'ok': False, 'reason': res[1]}
        with self.lock:
            self.core._log(f'{actor.label}: cho robot tự dò vị trí{where}')
            self.store.audit(actor, {'intent': 'LOCALIZE'},
                             {'decision': 'ACCEPTED', 'reason': where.strip()})
        return {'ok': True, 'reason': f'Robot đang xoay chậm tại chỗ để tự dò vị trí{where}'}

    def stop_localize(self, actor, reason=''):
        with self._localize_hook:
            with self.lock:
                if not self.core.localizing:
                    return {'ok': False, 'reason': 'Không có tự dò nào đang chạy'}
            if self.on_localize is not None:
                self.on_localize(False)
            why = reason or f'{actor.label} dừng'
            self.set_localize('stopped', f'Đã dừng tự dò ({why})')
        return {'ok': True, 'reason': 'Đã dừng tự dò'}

    def set_localize(self, state, message, match=None):
        """From the node: progress ('running') or how it ended."""
        with self.lock:
            if self.localize is None or not self.core.localizing and state == 'running':
                return
            final = state in self.LOCALIZE_FINAL
            if final and not self.core.localizing:
                return                           # already ended (stop + late result)
            self.localize = {'state': state, 'message': message, 'match': match,
                             't': self.clock()}
            if final:
                self.core.localizing = False
                if state == 'ok' and not self._kidnapped:
                    self.moved = False           # found on the map again
                self.core._log(message)
                self._flush()

    def set_scan(self, points, match):
        with self.lock:
            if points is not None:               # 'seen' only for a real laser picture
                self.seen['scan'] = self.clock()
            self.scan, self.match = points, match

    def set_nav2(self, state):
        with self.lock:
            self.nav2 = state

    def set_robot_ip(self, text):
        """TurtleBot 4 publishes its wifi IP (std_msgs/String on <ns>/ip); "UNKNOWN"
        while wlan0 has no address."""
        text = str(text or '').strip()
        if text.lower() == 'unknown':
            text = ''
        with self.lock:
            self.robot_ip = text[:64] or None

    # ----- TurtleBot 4 / Create 3 HRI (vòng 19)

    def set_kidnap(self, kidnapped):
        """Create 3 <ns>/kidnap_status. Lifted: a moving order pauses (Nav2 would go on
        from the old pose); put down: the map pose may be wrong until it is set again."""
        from mission_manager.core import MOVING, SYSTEM, Actor
        kidnapped = bool(kidnapped)
        pause = None
        with self.lock:
            was, self._kidnapped = self._kidnapped, kidnapped
            lifted = kidnapped and not was
            put_down = was and not kidnapped
            if lifted:
                self.moved = True
                self._pending_dock_reloc = False
        if put_down:                            # R26.1: maybe already on the dock
            self._try_dock_relocalize()
        if not lifted:
            return
        with self.lock:
            self.core._log('Robot bị nhấc lên khỏi sàn')
            self.core._say('Robot bị nhấc lên. Đặt lại vị trí robot sau khi đặt xuống.')
            a = self.core.orders.get(self.core.active) if self.core.active else None
            if a is not None and a.state in MOVING:
                pause = a.delivery_id
            # a trip to / onto / off the dock would go on from the old pose (R19.2)
            self.core.abort_power_task('Robot bị nhấc lên: dừng chuyến về/rời dock')
            self._flush()
        if pause:
            self.request({'intent': 'PAUSE', 'delivery_id': pause},
                         Actor('robot bị nhấc', SYSTEM, 'ROBOT'))
        self._stop_localize_if_needed()         # turning on the spot ends too

    def clear_moved(self):
        """The pose was given again (/initialpose from anywhere, self-localize ok, or an
        operator said it is fine). False while the robot is still off the floor."""
        with self.lock:
            if self._kidnapped:
                return False
            self.moved = False
            return True

    def bump(self):
        """Create 3 bumper hit something (low obstacle under the laser): note it."""
        with self.lock:
            now = self.clock()
            if now - self._bump_at < 3.0:
                return
            self._bump_at = now
            self.core._log('Cản trước của robot chạm vật cản')

    def _track_pause(self, intent, out, actor):
        """Remember who paused the active order (R19.1)."""
        if out.get('decision') != 'ACCEPTED' or out.get('duplicate'):
            return
        if intent == 'PAUSE':
            self.paused_by = (out.get('delivery_id'), actor.channel)
        elif intent in ('RESUME', 'EMERGENCY_STOP', 'CANCEL'):
            self.paused_by = None

    def _paused_here(self):
        a = self.core.orders.get(self.core.active) if self.core.active else None
        if a is None or a.state != 'PAUSED':
            return False
        return bool(self.paused_by) and self.paused_by[0] == a.delivery_id and \
            self.paused_by[1] in hmi.ROBOT_CHANNELS

    def _at_robot(self, action, actor, ack):
        """A button / gesture at the robot -> request (or nothing)."""
        with self.lock:
            active = self.core.orders[self.core.active].status() if self.core.active else None
            req = hmi.robot_request(action, active, self._paused_here(),
                                    self.core.camera_on_demand)
        if req is None:
            return None
        out = self.request(req, actor)
        if out.get('decision') == 'ACCEPTED':
            with self.lock:
                self.hmi_ack = (ack, self.clock())
        return req

    def hmi_buttons(self, buttons):
        """<ns>/hmi/buttons: button 3 = goods loaded/received, 4 = pause (go on)."""
        from mission_manager.core import SYSTEM, Actor
        with self.lock:
            pressed = self.hmi.press(buttons, self.clock())
        reqs = []
        for i in pressed:
            action = self.hmi.action(i)
            if action:
                req = self._at_robot(action, Actor('nút trên robot', SYSTEM, 'HMI'),
                                     'NUT ' + str(i + 1))
                if req:
                    reqs.append(req)
        return reqs

    def qr(self, msg):
        """/hri/qr from qr_node: a QR code held in front of the robot camera."""
        with self.lock:
            self.seen['qr'] = self.clock()
            self.core.on_qr(msg)
            self._flush()

    def item_result(self, msg):
        """/hri/item_check/result: a goods check (-> the order) or a teaching step."""
        with self.lock:
            if isinstance(msg, dict) and msg.get('action') in ('check',):
                self.core.on_item_check(msg)
            elif isinstance(msg, dict):
                self.item_teach = dict(msg, t=self.clock())
            self._flush()

    def robot_audio(self, msg):
        """/audio/status: is a USB microphone / speaker plugged into the robot."""
        with self.lock:
            if isinstance(msg, dict):
                self.audio = msg
                self.seen['audio'] = self.clock()

    def set_audio_use(self, use, actor):
        if use not in AUDIO_USES or self.on_audio_use is None:
            return False
        with self.lock:
            self.audio_use = use
        self.on_audio_use(use)
        if actor is not None:
            self.store.audit(actor, {'intent': 'AUDIO_USE', 'text': use},
                             {'decision': 'ACCEPTED', 'reason': ''})
        return True

    def _saved_volume(self):
        try:
            volume = int(self.store.setting('speaker_volume', VOLUME_DEFAULT))
        except ValueError:
            return VOLUME_DEFAULT
        return min(VOLUME_MAX, max(VOLUME_MIN, volume))

    def step_volume(self, up, actor):
        """Robot's voice one step louder / quieter, kept for the next run.
        -> the new percent, or None when nothing can be sent."""
        if self.on_volume is None:
            return None
        with self.lock:
            volume = self.volume + (VOLUME_STEP if up else -VOLUME_STEP)
            self.volume = volume = min(VOLUME_MAX, max(VOLUME_MIN, volume))
            self.store.set_setting('speaker_volume', volume)
            self.on_volume(volume)
        self.store.audit(actor, {'intent': 'AUDIO_VOLUME', 'text': str(volume)},
                         {'decision': 'ACCEPTED', 'reason': ''})
        return volume

    def test_robot_speaker(self):
        if self.on_say_robot is None:
            return False
        self.on_say_robot(ROBOT_SPEAKER_TEST)
        return True

    def _audio_snapshot(self, now):
        a = self.audio or {}
        fresh = now - self.seen.get('audio', -1e9) <= AUDIO_STALE_S
        mic = a.get('mic') if fresh else None
        speaker = a.get('speaker') if fresh else None
        use = self.audio_use or 'auto'
        return {'running': fresh, 'mic': mic, 'speaker': speaker, 'use': self.audio_use,
                # what asr_node / tts_node do now (same rule as robot_audio.robot_side)
                'mic_on_robot': use == 'robot' or (use == 'auto' and bool(mic)),
                'speaker_on_robot': use == 'robot' or (use == 'auto' and bool(speaker)),
                'volume': self.volume if self.on_volume is not None else None,
                'volume_min': VOLUME_MIN, 'volume_max': VOLUME_MAX,
                'available': self.on_audio_use is not None}

    def set_proxemics_grid(self, *grid):
        """data, width, height, resolution, origin x, origin y."""
        with self.lock:
            self._prox.set(*grid, self.clock())

    def patch_proxemics(self, *window):
        """x, y, width, height, data."""
        with self.lock:
            self._prox.patch(*window, self.clock())

    def set_costmap(self, *grid):
        """Nav2's global costmap, same arguments as set_proxemics_grid."""
        with self.lock:
            self._costmap.set(*grid, self.clock())
            self._mark_people()

    def patch_costmap(self, *window):
        with self.lock:
            self._costmap.patch(*window, self.clock())
            self._mark_people()

    def sim_people(self, msg):
        """/sim/people, everyone's true position: only to colour the costmap on the web, so
        a person behind the simulated robot is red too. Does not reach the robot's behaviour."""
        if isinstance(msg, dict) and isinstance(msg.get('people'), list):
            with self.lock:
                self._sim_people = ([(p['x'], p['y']) for p in msg['people']], self.clock())

    def _mark_people(self):
        c, now = self._costmap, self.clock()
        if c.grid is None:
            return
        people = []
        if now - self.seen.get('person', -1e9) <= 2.0:
            for p in (self.persons or {}).get('persons') or []:
                at = person_world(self.robot, p)
                if at:
                    people.append((at['x'], at['y']))
        if now - self._sim_people[1] <= 2.0:
            people += self._sim_people[0]
        if self._costmap_people.update(c.grid, c.frame, people, self._walls, now):
            c.v += 1

    def set_plan(self, points):
        """[(x, y), ...] on the map: the path Nav2 follows now."""
        path = [[round(x, 2), round(y, 2)] for x, y in thin_path(points)]
        with self.lock:
            self._plan = (path, self.clock())

    def proxemics_people(self, msg):
        if isinstance(msg, dict) and isinstance(msg.get('people'), list):
            with self.lock:
                self._prox_people = (msg['people'][:20], self.clock())

    def proxemics_png(self):
        with self.lock:
            return self._prox.png()

    def costmap_png(self):
        with self.lock:
            return self._costmap.png(self._costmap_people.mask)

    def _proxemics_snapshot(self, now):
        out = dict(self._prox.snapshot(now), people=[])
        if self._prox_people and now - self._prox_people[1] <= 2.0:
            out['people'] = self._prox_people[0]
        return out

    def _plan_snapshot(self, now):
        path, t = self._plan
        return path if now - t <= PLAN_STALE_S and len(path) > 1 else None

    def banned_items(self, msg):
        with self.lock:
            self.banned = msg if isinstance(msg, dict) else None

    def item_request(self, action, name, actor):
        """Web: teach / delete / test a banned item (admin)."""
        if self.on_item_request is None:
            return {'ok': False, 'reason': 'Không gửi được tới item_check_node'}
        if action not in ('background', 'sample', 'delete', 'test', 'export'):
            return {'ok': False, 'reason': f'Không hiểu {action}'}
        if action in ('sample', 'delete') and not str(name or '').strip():
            return {'ok': False, 'reason': 'Thiếu tên vật'}
        with self.lock:
            self._item_seq = getattr(self, '_item_seq', 0) + 1
            rid = f'teach-{self._item_seq}'
            self.item_teach = {'request_id': rid, 'action': action, 'text': 'Đang làm…',
                               'pending': True, 't': self.clock()}
        self.on_item_request({'request_id': rid, 'action': action,
                              'name': str(name or '').strip()})
        self.store.audit(actor, {'intent': f'ITEM_{action.upper()}', 'text': name},
                         {'decision': 'ACCEPTED', 'reason': ''})
        return {'ok': True, 'request_id': rid}

    def verify_pin(self, delivery_id, pin, actor):
        """PIN typed on the web (recipient's phone)."""
        with self.lock:
            out = self.core.verify_pin(delivery_id, pin, actor)
            self._flush()
        self.store.audit(actor, {'intent': 'VERIFY_PIN', 'delivery_id': delivery_id}, out)
        return out

    def order_qr(self, delivery_id):
        """The QR text of an order (None if it has no code)."""
        with self.lock:
            order = self.core.orders.get(delivery_id)
            return None if order is None else order.qr_text

    def gesture(self, msg):
        """/hri/gesture from gesture_node: 👍 = OK (as button 3, or go on after a pause
        made at the robot), ✋ = wait (pause)."""
        from mission_manager.core import SYSTEM, Actor
        name = (msg or {}).get('gesture') if isinstance(msg, dict) else None
        action = {'THUMB_UP': 'ok', 'OPEN_PALM': 'wait'}.get(name)
        if action is None:
            return None
        return self._at_robot(action, Actor('cử chỉ tay', SYSTEM, 'GESTURE'),
                              'OK' if action == 'ok' else 'CHO')

    def set_wheels(self, enabled):
        """Create 3 /wheel_status: False = wheels locked (MTR light off), Nav2 drives
        nothing."""
        with self.lock:
            if enabled is False and self.wheels is not False:
                self.core._log('Bánh Create 3 bị khóa (wheels_enabled: false): robot không chạy')
            elif enabled and self.wheels is False:
                self.core._log('Bánh Create 3 đã bật lại')
            self.wheels = None if enabled is None else bool(enabled)

    def _localize_must_stop(self):
        core = self.core
        if core.estop:
            return 'dừng khẩn'
        if self._kidnapped:
            return 'robot bị nhấc lên'
        if core.power['task']:
            return f"robot {core.power['task'].lower()}"
        if core.person.get('nearest') is not None:
            return 'có người ở gần phía trước'
        return None

    def set_robot(self, x, y, yaw):
        with self.lock:
            self.seen['tf'] = self.clock()
            self.robot = {'x': round(x, 3), 'y': round(y, 3), 'yaw': round(yaw, 4)}

    def set_stations(self, items):
        with self.lock:
            self.stations = items
            self.core.set_stations({s['id']: s.get('pose') is not None for s in items})

    def set_map(self, data, width, height, resolution, origin_x, origin_y):
        png = occupancy_png(data, width, height)
        walls = grown(np.asarray(data, dtype=np.int8).reshape(height, width) >= 65, WALL_CELLS)
        with self.lock:
            self._walls = walls
            self.seen['map'] = self.clock()
            version = (self.map_meta or {}).get('version', 0) + 1
            self.map_meta = {'width': width, 'height': height, 'resolution': resolution,
                             'origin_x': origin_x, 'origin_y': origin_y, 'version': version}
            self._map_png = png

    def set_camera(self, rgb):
        with self.lock:
            self.seen['camera'] = self.clock()
            self._frame = (rgb, self.seen['camera'])

    # ----- for the web -----

    def map_png(self):
        with self.lock:
            return self._map_png

    def camera_jpeg(self, quality=70):
        with self.lock:
            frame = self._frame
            if frame is None:
                return None
            if self._jpeg[0] == frame[1]:
                return self._jpeg[1]
        buf = io.BytesIO()
        Image.fromarray(frame[0]).save(buf, format='JPEG', quality=quality)
        with self.lock:
            self._jpeg = (frame[1], buf.getvalue())
            return self._jpeg[1]

    def snapshot(self):
        with self.lock:
            snap = self.core.snapshot()
            now = self.clock()
            persons = []
            for p in (self.persons or {}).get('persons') or []:
                item = dict(p)
                item['world'] = person_world(self.robot, p)
                persons.append(item)
            snap.update({
                'robot': self.robot,
                'persons': persons,
                'station_info': self.stations,
                'map': self.map_meta,
                'camera': self._frame is not None,
                'ages': {k: round(now - t, 1) for k, t in self.seen.items()},
                'parser': self.parser is not None,
                'asr': self.asr,
                'voice_log': list(self.voice_log),
                'listen_available': self.on_listen is not None,
                'web_urls': self.web_urls,
                'mobile_url': (self.web_urls.get('lan', '').rstrip('/') + '/m')
                if self.web_urls.get('lan') else None,
                'interrupted': self.interrupted,
                'localize': self.localize,
                'localize_available': self.on_localize is not None,
                'scan': self.scan if now - self.seen.get('scan', -1e9) <= 2.0 else None,
                'match': self.match if now - self.seen.get('scan', -1e9) <= 2.0 else None,
                'nav2': self.nav2,
                'wheels': self.wheels,
                'robot_ip': self.robot_ip,
                'moved': self.moved,
                'paused_here': self._paused_here(),
                'hmi_ack': self.hmi_ack,
                'time': now,
            })
            # the PIN is not in /delivery/status (ROS); the web shows it with the QR
            for o in [snap.get('active')] + list(snap.get('queue') or []):
                order = self.core.orders.get(o['delivery_id']) if o else None
                if order is not None and order.verify_required:
                    o['pin'] = order.pin
            snap['cloud'] = self.cloud_status() if self.cloud_status else {'on': False}
            snap['robot_audio'] = self._audio_snapshot(now)
            snap['proxemics'] = self._proxemics_snapshot(now)
            snap['costmap'] = self._costmap.snapshot(now)
            snap['plan'] = self._plan_snapshot(now)
            snap['dock_localize'] = dict(self.dock_loc,
                                         available=self.on_dock_localize is not None)
            snap['item_teach'] = self.item_teach
            snap['banned'] = self.banned
            return snap

    def clear_interrupted(self):
        with self.lock:
            self.interrupted = []

    # ----- internals -----

    def _close_interrupted(self):
        out = []
        now = self.clock()
        for o in self.store.unfinished_orders():
            loaded = bool(o.get('loaded'))
            o.update(state='FAILED', updated_at=now, navigation_state='',
                     last_event='INTERRUPTED: chương trình dừng giữa chừng (đang '
                                f"{o.get('state')})" + ('; hàng có thể còn trên khay'
                                                        if loaded else ''))
            self.store.save_order(o)
            out.append({'delivery_id': o['delivery_id'], 'source': o.get('source_station'),
                        'destination': o.get('destination_station'), 'loaded': loaded})
        return out

    def _flush(self):
        commands = self.core.pop_outbox()
        statuses = self.core.pop_changed()
        responses = self.core.pop_responses()
        speech = self.core.pop_speech()
        for status in statuses:
            self.store.save_order(status)
        for charge in self.core.pop_charges():
            self.store.save_charge(charge)
        if self.publish and (commands or statuses or responses or speech):
            self.publish(commands, statuses, responses, speech)

    # ----- statistics for the report -----

    def stats(self, since=None):
        out = order_stats(self.store.orders(5000), since)
        with self.lock:
            current = dict(self.core.charge) if self.core.charge else None
            pct = self.core.power['percent']
        out['charging'] = charge_stats(self.store.charges(since), current, pct, self.clock())
        return out


def order_stats(orders, since=None):
    """Numbers for the web statistics tab, from saved order statuses."""
    if since is not None:
        orders = [o for o in orders if o.get('created_at', 0) >= since]
    final = [o for o in orders if o['state'] in ('COMPLETED', 'FAILED', 'CANCELLED')]
    done = [o for o in final if o['state'] == 'COMPLETED']
    durations = [o['updated_at'] - o['created_at'] for o in done
                 if o.get('updated_at') and o.get('created_at')]
    routes = {}
    for o in final:
        key = f"{o['source_station']} → {o['destination_station']}"
        r = routes.setdefault(key, {'route': key, 'total': 0, 'completed': 0, 'durations': []})
        r['total'] += 1
        if o['state'] == 'COMPLETED':
            r['completed'] += 1
            if o.get('updated_at') and o.get('created_at'):
                r['durations'].append(o['updated_at'] - o['created_at'])
    route_rows = []
    for r in sorted(routes.values(), key=lambda r: -r['total']):
        d = r.pop('durations')
        r['avg_s'] = round(sum(d) / len(d), 1) if d else None
        route_rows.append(r)
    reasons = {}
    for o in final:
        if o['state'] == 'FAILED':
            key = (o.get('last_event') or '?').split(':')[0]
            reasons[key] = reasons.get(key, 0) + 1
    channels = {}
    for o in orders:
        ch = o.get('input_channel') or '?'
        channels[ch] = channels.get(ch, 0) + 1
    return {
        'total': len(orders),
        'finished': len(final),
        'completed': len(done),
        'failed': sum(o['state'] == 'FAILED' for o in final),
        'cancelled': sum(o['state'] == 'CANCELLED' for o in final),
        'success_rate': round(100.0 * len(done) / len(final), 1) if final else None,
        'avg_duration_s': round(sum(durations) / len(durations), 1) if durations else None,
        'min_duration_s': round(min(durations), 1) if durations else None,
        'max_duration_s': round(max(durations), 1) if durations else None,
        'routes': route_rows,
        'fail_reasons': sorted(({'reason': k, 'count': v} for k, v in reasons.items()),
                               key=lambda r: -r['count']),
        'channels': channels,
    }


def charge_stats(sessions, current=None, percent=None, now=None):
    """Stays on the dock for the statistics tab: how often, how long, % gained."""
    rows = [{'started_at': c['started_at'], 'ended_at': c['ended_at'],
             'duration_s': round(c['ended_at'] - c['started_at'], 1),
             'start_pct': c['start_pct'], 'end_pct': c['end_pct'],
             'gained_pct': (round(c['end_pct'] - c['start_pct'], 1)
                            if c['start_pct'] is not None and c['end_pct'] is not None
                            else None)} for c in sessions]
    durations = [r['duration_s'] for r in rows]
    gains = [r['gained_pct'] for r in rows if r['gained_pct'] is not None]
    starts = [r['start_pct'] for r in rows if r['start_pct'] is not None]
    # charging speed only from stays that really charged (known % and a gain)
    charged = [r for r in rows if r['gained_pct'] is not None and r['gained_pct'] > 0]
    charged_hours = sum(r['duration_s'] for r in charged) / 3600.0
    return {
        'count': len(rows),
        'total_s': round(sum(durations), 1),
        'avg_s': round(sum(durations) / len(durations), 1) if durations else None,
        'avg_start_pct': round(sum(starts) / len(starts), 1) if starts else None,
        'avg_gained_pct': round(sum(gains) / len(gains), 1) if gains else None,
        # charging speed: % per hour on the dock (only sessions that gained something)
        'pct_per_hour': (round(sum(r['gained_pct'] for r in charged) / charged_hours, 1)
                         if charged and charged_hours > 0 else None),
        'sessions': rows[:50],
        'current': None if current is None else {
            'started_at': current['start'], 'start_pct': current['start_pct'],
            'duration_s': round((now or current['start']) - current['start'], 1),
            'percent': percent},
    }
