"""People for the Gazebo simulation (no ROS): who stands or walks where, and where each
one is at a given simulation time. Used both to write the Gazebo world (actors walk the
same paths) and by sim_people (the ground truth sent as /person_detections).

Scenario file (yaml, map coordinates in metres):

    people:
      - name: dung_giua_A_B          # stands still (yaw: the way they face)
        stand: [2.0, 1.0, 1.57]
      - name: di_qua_lai
        walk: [[0.5, 3.0], [4.0, 3.0]]   # walks there and back again, over and over
        speed: 0.8                       # m/s (default 0.8)

auto_scenario(stations) makes one from the station file: someone standing in the middle
of the first route (A -> B), someone walking across the second route (B -> C).
"""

import math

import yaml

DEFAULT_SPEED = 0.8


class Person:
    def __init__(self, name, path, speed=DEFAULT_SPEED, yaw=0.0):
        self.name = str(name)
        self.path = [(float(x), float(y)) for x, y in path]
        self.speed = max(float(speed), 0.05)
        self.yaw = float(yaw)
        if len(self.path) > 1:
            # there and back: A B C -> A B C B A (the loop closes on the first point)
            self.loop = self.path + self.path[-2::-1]
        else:
            self.loop = self.path
        self.times = [0.0]
        for (x0, y0), (x1, y1) in zip(self.loop, self.loop[1:]):
            self.times.append(self.times[-1] + math.hypot(x1 - x0, y1 - y0) / self.speed)
        self.period = self.times[-1]

    @property
    def walking(self):
        return len(self.path) > 1

    def at(self, t):
        """(x, y, yaw, vx, vy) at simulation time t (seconds)."""
        if not self.walking or self.period <= 0:
            x, y = self.path[0]
            return x, y, self.yaw, 0.0, 0.0
        t = t % self.period
        for i in range(len(self.loop) - 1):
            t0, t1 = self.times[i], self.times[i + 1]
            if t <= t1 or i == len(self.loop) - 2:
                (x0, y0), (x1, y1) = self.loop[i], self.loop[i + 1]
                f = 0.0 if t1 <= t0 else min(max((t - t0) / (t1 - t0), 0.0), 1.0)
                yaw = math.atan2(y1 - y0, x1 - x0)
                return (x0 + f * (x1 - x0), y0 + f * (y1 - y0), yaw,
                        self.speed * math.cos(yaw), self.speed * math.sin(yaw))
        raise AssertionError('unreachable')

    def waypoints(self):
        """(time, x, y, yaw) for a Gazebo actor <trajectory> (one full loop): each point
        faces the next one, the last faces the way it came."""
        if not self.walking:
            return []
        out = []
        n = len(self.loop)
        for i, (x, y) in enumerate(self.loop):
            if i < n - 1:
                nx, ny = self.loop[i + 1]
                yaw = math.atan2(ny - y, nx - x)
            else:
                px, py = self.loop[i - 1]
                yaw = math.atan2(y - py, x - px)
            out.append((self.times[i], x, y, yaw))
        return out


def load(path):
    with open(path, encoding='utf-8') as f:
        return parse(yaml.safe_load(f))


def parse(data):
    people = []
    for i, item in enumerate((data or {}).get('people') or []):
        name = item.get('name', f'nguoi_{i + 1}')
        if 'stand' in item:
            x, y, *rest = item['stand']
            people.append(Person(name, [(x, y)], yaw=rest[0] if rest else 0.0))
        elif 'walk' in item:
            people.append(Person(name, item['walk'], speed=item.get('speed', DEFAULT_SPEED)))
        else:
            raise ValueError(f'{name}: cần "stand: [x, y, yaw]" hoặc "walk: [[x, y], ...]"')
    return people


def dump(people):
    out = []
    for p in people:
        if p.walking:
            out.append({'name': p.name, 'walk': [list(xy) for xy in p.path],
                        'speed': p.speed})
        else:
            out.append({'name': p.name, 'stand': [p.path[0][0], p.path[0][1], p.yaw]})
    return yaml.safe_dump({'people': out}, sort_keys=False, allow_unicode=True)


def auto_scenario(stations, cross_m=1.5, side_m=0.3):
    """stations: [(id, x, y)] in order (the charging station S left out). Someone stands
    in the middle of the first route (side_m to its left); someone walks across the
    second one (cross_m to each side), so both the 'person in the way' and the 'person
    crossing' cases happen."""
    pts = [(sid, x, y) for sid, x, y in stations if sid != 'S']
    people = []
    if len(pts) >= 2:
        (_, x0, y0), (_, x1, y1) = pts[0], pts[1]
        d = math.hypot(x1 - x0, y1 - y0) or 1.0
        # in the middle of the route, a little to one side: there is room to pass, the
        # question is how close the robot passes
        mx = (x0 + x1) / 2 - side_m * (y1 - y0) / d
        my = (y0 + y1) / 2 + side_m * (x1 - x0) / d
        people.append(Person(f'dung_giua_{pts[0][0]}_{pts[1][0]}', [(mx, my)],
                             yaw=math.atan2(y0 - y1, x0 - x1)))
    if len(pts) >= 3:
        (_, x0, y0), (_, x1, y1) = pts[1], pts[2]
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        d = math.hypot(x1 - x0, y1 - y0) or 1.0
        nx, ny = -(y1 - y0) / d, (x1 - x0) / d          # across the route
        people.append(Person(f'di_ngang_{pts[1][0]}_{pts[2][0]}',
                             [(mx - cross_m * nx, my - cross_m * ny),
                              (mx + cross_m * nx, my + cross_m * ny)]))
    return people
