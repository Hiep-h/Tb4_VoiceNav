#!/usr/bin/env python3
"""A pretend robot for building the customer web without a robot (kế hoạch mục 5.4).

The real mission_manager core and the real cloud bridge run here, only the robot is pretend:
no ROS, no Nav2. Stations A, B, C on a small drawn map; the robot drives between them at
--speed m/s, waits --wait s at each station as if someone loaded / took the goods, then goes
on. Orders come from the cloud exactly as on the real robot.

    python3 cloud/tools/fake_robot.py --env ~/.tb4_mission/cloud.env [--verify]

--verify: orders need the recipient's QR / PIN like verify:=true; the pretend recipient
"enters" the PIN after --wait s.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..', '..')
sys.path.insert(0, os.path.join(HERE, '..', '..', 'mission_manager'))

from mission_manager import cloud  # noqa: E402
from mission_manager import core as c  # noqa: E402
from mission_manager.auth import Store  # noqa: E402
from mission_manager.bridge import Bridge  # noqa: E402

STATIONS = {'A': ('Phòng lab (giả)', 1.0, 1.0), 'B': ('Phòng 301 (giả)', 6.0, 4.0),
            'C': ('Thư viện (giả)', 8.5, 1.2), 'S': ('Dock', 0.6, 3.5)}
RES, W, H, OX, OY = 0.05, 200, 110, 0.0, 0.0


def drawn_map():
    """10 m x 5.5 m room: outer walls and one inner wall with a door."""
    grid = [0] * (W * H)
    for x in range(W):
        for y in range(H):
            wall = x < 2 or y < 2 or x >= W - 2 or y >= H - 2
            wall = wall or (x in (120, 121) and not 30 <= y <= 50)
            if wall:
                grid[y * W + x] = 100
    return grid


class PretendRobot:
    def __init__(self, bridge, speed, wait, verify):
        self.bridge, self.speed, self.wait, self.verify = bridge, speed, wait, verify
        self.goal = None          # (request_id, station)
        self.arrived_at = None
        self.x, self.y, self.yaw = STATIONS['S'][1], STATIONS['S'][2], 0.0
        self.lock = threading.Lock()
        self.acked = True

    def publish(self, commands, statuses, responses, speech):
        for cmd in commands:
            if cmd.get('action') == 'NAVIGATE_TO':
                with self.lock:
                    self.goal = (cmd['request_id'], cmd['station_id'])
                    self.acked = False
        for line in speech:
            print('  robot nói:', line)

    def step(self, dt):
        with self.lock:
            goal = self.goal
        if goal:
            _, sx, sy = STATIONS[goal[1]]
            d = math.hypot(sx - self.x, sy - self.y)
            if not self.acked:
                # like Navigation Client: accept the goal at once (core waits 5 s for this)
                self.acked = True
                self.bridge.feed_nav_response({'request_id': goal[0], 'accepted': True})
                self.bridge.feed_nav_status({'request_id': goal[0], 'state': 'MOVING',
                                             'station_id': goal[1]})
            if d < 0.05:
                with self.lock:
                    self.goal = None
                self.bridge.feed_nav_status({'request_id': goal[0], 'state': 'SUCCEEDED'})
                self.arrived_at = time.monotonic()
            else:
                step = min(d, self.speed * dt)
                self.yaw = math.atan2(sy - self.y, sx - self.x)
                self.x += step * math.cos(self.yaw)
                self.y += step * math.sin(self.yaw)
        self.bridge.set_robot(self.x, self.y, self.yaw)
        self._pretend_people()
        self.bridge.tick()

    def _pretend_people(self):
        snap = self.bridge.snapshot()
        active = snap.get('active')
        if not active or self.arrived_at is None or time.monotonic() - self.arrived_at < self.wait:
            return
        admin = c.Actor('người giả', c.ADMIN)
        if active['state'] == c.WAIT_LOADING:
            self.bridge.request({'intent': c.CONFIRM_LOADED}, admin)
            self.arrived_at = None
        elif active['state'] == c.WAIT_UNLOADING:
            with self.bridge.lock:
                order = self.bridge.core.orders[active['delivery_id']]
                pin = order.pin
            if self.verify and not active.get('verified'):
                self.bridge.verify_pin(active['delivery_id'], pin, admin)
                self.arrived_at = time.monotonic()      # then take the goods
                return
            self.bridge.request({'intent': c.CONFIRM_UNLOADED}, admin)
            self.arrived_at = None


STAFF = c.Actor('nhân viên giả', c.OPERATOR)


def start_web(bridge, port):
    """The real laptop web (no login, demo mode) to approve cloud orders like on the robot."""
    try:
        import uvicorn
        from mission_manager.web import create_app
    except ImportError as exc:
        print(f'Không mở được web laptop ({exc}); dùng --tu-duyet')
        return
    static = os.path.join(ROOT, 'mission_manager', 'mission_manager', 'static')
    app = create_app(bridge, bridge.store, static, require_login=False)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    threading.Thread(target=server.run, daemon=True).start()
    print(f'Web laptop (duyệt đơn khách): http://localhost:{port}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Robot giả cho web khách trên cloud')
    ap.add_argument('--env', required=True, help='file khoá robot (cloud/robot.env.example)')
    ap.add_argument('--speed', type=float, default=0.5, help='m/s (robot thật 0.15)')
    ap.add_argument('--wait', type=float, default=6.0, help='giây đứng ở mỗi trạm')
    ap.add_argument('--verify', action='store_true', help='đơn cần QR / PIN người nhận')
    ap.add_argument('--web', type=int, default=8080,
                    help='cổng web laptop (duyệt đơn khách ở http://localhost:CỔNG), 0 = không mở')
    ap.add_argument('--tu-duyet', action='store_true',
                    help='robot giả tự duyệt đơn khách (không cần web laptop)')
    args = ap.parse_args(argv)
    env = cloud.load_env(os.path.expanduser(args.env))
    # session = start time (core default): delivery ids never repeat across runs; a fixed
    # session reused order-...-001 after a restart and the cloud refused it (unique, 19/12)
    core = c.MissionCore({k: True for k in STATIONS},
                         verify_recipient=args.verify)
    robot = PretendRobot(None, args.speed, args.wait, args.verify)
    bridge = Bridge(core, Store(':memory:'), publish=robot.publish)
    robot.bridge = bridge
    bridge.set_stations([{'id': k, 'name': v[0], 'pose': {'x': v[1], 'y': v[2], 'yaw': 0.0}}
                         for k, v in STATIONS.items()])
    bridge.set_map(drawn_map(), W, H, RES, OX, OY)
    bridge.feed_battery(87.0, False)
    supa = cloud.SupaRest(env['SUPABASE_URL'], env['SUPABASE_KEY'], env['ROBOT_EMAIL'],
                          env['ROBOT_PASSWORD'])
    sync = cloud.CloudSync(supa, bridge, env['ROBOT_ID'], log=print)
    bridge.cloud_status, bridge.cloud_decide = sync.status, sync.decide
    if args.web:
        start_web(bridge, args.web)
    stop = threading.Event()
    threading.Thread(target=cloud.run_forever, args=(sync, stop), daemon=True).start()
    print(f"Robot giả {env['ROBOT_ID']} đang chạy (Ctrl+C để dừng). Trạm: A, B, C.")
    try:
        while True:
            robot.step(0.2)
            if args.tu_duyet:
                for o in sync.status()['pending']:
                    sync.decide(o['id'], True, STAFF)
            time.sleep(0.2)
    except KeyboardInterrupt:
        stop.set()


if __name__ == '__main__':
    main()
