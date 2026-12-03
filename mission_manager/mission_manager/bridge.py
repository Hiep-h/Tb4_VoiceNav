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

import numpy as np
from PIL import Image

from mission_manager.core import VOICE, Actor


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


def person_world(robot, person):
    """Map position of a person seen at (distance, bearing; left = +) from the robot."""
    if robot is None or person.get('distance_m') is None:
        return None
    ang = robot['yaw'] + math.radians(person.get('bearing_deg') or 0.0)
    return {'x': round(robot['x'] + person['distance_m'] * math.cos(ang), 3),
            'y': round(robot['y'] + person['distance_m'] * math.sin(ang), 3)}


class Bridge:
    def __init__(self, core, store, parser=None, publish=None, clock=time.time,
                 default_source=None, near_station_m=1.5):
        self.core = core
        self.store = store
        self.parser = parser          # text -> dict, or None
        self.publish = publish        # callback(nav_commands, statuses, responses)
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
        # "giao tới B" without a pickup station: the station the robot stands at, else this one
        self.default_source = default_source
        self.near_station_m = near_station_m

    # ----- from the web -----

    def request(self, req, actor):
        with self.lock:
            out = self.core.handle(req, actor)
            if not out.get('duplicate'):
                self.store.audit(actor, req, out)
            self._flush()
            return out

    def decide_voice(self, voice_id, approve, actor, overrides=None):
        with self.lock:
            item = self.core.voice_requests.get(voice_id)
            out = self.core.decide_voice(voice_id, approve, actor, overrides)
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
            if isinstance(msg, dict) and str(msg.get('intent', '')).upper() == 'CREATE_DELIVERY' \
                    and not msg.get('source_station'):
                source = self.robot_station() or self.default_source
                if source and source != msg.get('destination_station'):
                    msg = dict(msg, source_station=source)
            out = self.core.handle_voice(msg)
            if not out.get('duplicate'):
                self.store.audit(Actor('voice', VOICE, 'VOICE'), msg, out)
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

    def tick(self):
        with self.lock:
            self.core.tick()
            self._flush()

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
        with self.lock:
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
                'time': now,
            })
            return snap

    # ----- internals -----

    def _flush(self):
        commands = self.core.pop_outbox()
        statuses = self.core.pop_changed()
        responses = self.core.pop_responses()
        for status in statuses:
            self.store.save_order(status)
        if self.publish and (commands or statuses or responses):
            self.publish(commands, statuses, responses)
