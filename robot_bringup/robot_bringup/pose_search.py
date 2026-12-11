"""Find where the robot stands by fitting one laser scan to the map walls (no ROS).

Used by dock_localize: the robot is on its dock, so it is known roughly where it is (the
dock pose saved last time, or 0.35 m behind station S facing it). A grid search over x, y
and heading inside that window, then a finer one around the best, gives the pose whose
laser points lie closest to the map's walls. The answer is taken only when

- enough of the points touch a wall (ratio >= min_ratio, "khớp tường"), and
- no clearly different pose fits almost as well (a corridor can look the same 1 m
  further on: then it is better to say "not sure" than to give AMCL a wrong pose).

    field = DistanceField(grey, resolution, (origin_x, origin_y))
    best = search(field, points_in_base_link, center=(x, y, yaw), xy=0.6, yaw=0.5)
    best.pose, best.ratio, best.unique
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass

import numpy as np

WALL_MAX_GREY = 50        # map_saver: 0 wall, 205 unknown, 254 free
FREE_MIN_GREY = 240
CAP_M = 0.5               # a point further than this from any wall counts as 0.5 m
HIT_M = 0.15              # a point this close to a wall is a "hit"


class DistanceField:
    """Distance (m) from each map cell to the nearest wall; image row 0 = top of the map."""

    def __init__(self, grey, resolution, origin):
        import cv2
        grey = np.asarray(grey)
        self.grey = grey
        self.h, self.w = grey.shape
        self.res = float(resolution)
        self.ox, self.oy = float(origin[0]), float(origin[1])
        free = (grey > WALL_MAX_GREY).astype(np.uint8)
        self.walls = int(free.size - free.sum())
        self.dist = cv2.distanceTransform(free, cv2.DIST_L2, 5).astype(np.float32) * self.res

    @classmethod
    def from_occupancy(cls, data, width, height, resolution, origin):
        """nav_msgs/OccupancyGrid data (row 0 = bottom, -1 unknown, 0..100)."""
        occ = np.asarray(data, dtype=np.int16).reshape(height, width)[::-1]
        grey = np.full(occ.shape, 205, np.uint8)
        grey[(occ >= 0) & (occ < 50)] = 254
        grey[occ >= 50] = 0
        return cls(grey, resolution, origin)

    def lookup(self, x, y):
        """Distances at map points (any shape); off the map = CAP_M."""
        col = np.floor((x - self.ox) / self.res).astype(np.int64)
        row = np.floor(self.h - (y - self.oy) / self.res).astype(np.int64)
        inside = (col >= 0) & (col < self.w) & (row >= 0) & (row < self.h)
        out = np.full(np.shape(x), CAP_M, np.float32)
        out[inside] = self.dist[row[inside], col[inside]]
        return out

    def lookup_smooth(self, x, y):
        """Bilinear distance and its slope at map points (cell centres as samples), for
        the fine fit: smooth below one cell. -> (distance, d/dx, d/dy, inside)."""
        u = (x - self.ox) / self.res - 0.5           # column, continuous
        v = (self.h - (y - self.oy) / self.res) - 0.5  # row, continuous (down)
        c0, r0 = np.floor(u).astype(np.int64), np.floor(v).astype(np.int64)
        inside = (c0 >= 0) & (c0 < self.w - 1) & (r0 >= 0) & (r0 < self.h - 1)
        d = np.full(np.shape(x), CAP_M, np.float64)
        gx = np.zeros(np.shape(x))
        gy = np.zeros(np.shape(x))
        if inside.any():
            c, r = c0[inside], r0[inside]
            fu, fv = u[inside] - c, v[inside] - r
            d00, d01 = self.dist[r, c], self.dist[r, c + 1]
            d10, d11 = self.dist[r + 1, c], self.dist[r + 1, c + 1]
            top = d00 + (d01 - d00) * fu
            bot = d10 + (d11 - d10) * fu
            d[inside] = top + (bot - top) * fv
            ddu = (d01 - d00) * (1 - fv) + (d11 - d10) * fv
            ddv = bot - top
            gx[inside] = ddu / self.res
            gy[inside] = -ddv / self.res            # rows grow downwards
        return d, gx, gy, inside

    def free_at(self, x, y, clearance=0.08):
        """The robot's centre is on a known free cell, not touching a wall."""
        col = int(math.floor((x - self.ox) / self.res))
        row = int(math.floor(self.h - (y - self.oy) / self.res))
        if not (0 <= col < self.w and 0 <= row < self.h):
            return False
        return bool(self.grey[row, col] >= FREE_MIN_GREY and self.dist[row, col] >= clearance)


def scan_to_base(ranges, angle_min, angle_increment, laser_x=0.0, laser_y=0.0,
                 laser_yaw=0.0, mirror=False, range_min=0.0, range_max=math.inf,
                 min_m=0.35, max_m=6.0, step=2):
    """LaserScan -> Nx2 points in base_link (laser pose in base_link from TF)."""
    r = np.asarray(ranges, dtype=float)
    a = angle_min + angle_increment * np.arange(len(r))
    ok = np.isfinite(r) & (r >= max(range_min, min_m)) & (r <= min(range_max, max_m))
    r, a = r[ok][::step], a[ok][::step]
    a = (-a if mirror else a) + laser_yaw
    return np.column_stack((laser_x + r * np.cos(a), laser_y + r * np.sin(a)))


@dataclass
class Fit:
    pose: tuple            # (x, y, yaw)
    cost: float            # mean capped distance of the points to the walls (m)
    ratio: float           # share of points within HIT_M of a wall
    unique: bool           # no clearly different pose fits about as well
    rival: tuple | None    # the best clearly different pose, if any
    free: bool             # the pose is on free space


def _costs(field, pts, xs, ys, yaws):
    """cost[k, j, i] for yaw k, y j, x i."""
    out = np.empty((len(yaws), len(ys), len(xs)), np.float32)
    for k, yaw in enumerate(yaws):
        c, s = math.cos(yaw), math.sin(yaw)
        px = c * pts[:, 0] - s * pts[:, 1]
        py = s * pts[:, 0] + c * pts[:, 1]
        gx = xs[None, :, None] + px[None, None, :]          # (1, nx, n)
        gy = ys[:, None, None] + py[None, None, :]          # (ny, 1, n)
        gx, gy = np.broadcast_arrays(gx, gy)
        out[k] = np.minimum(field.lookup(gx, gy), CAP_M).mean(axis=2)
    return out


def _grid(center, half, step):
    n = max(1, int(round(half / step)))
    return center + step * np.arange(-n, n + 1)


def cost_at(field, pts, pose):
    return float(_costs(field, pts, np.array([pose[0]]), np.array([pose[1]]),
                        np.array([pose[2]]))[0, 0, 0])


def ratio_at(field, pts, pose, hit=HIT_M):
    x, y, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    d = field.lookup(x + c * pts[:, 0] - s * pts[:, 1], y + s * pts[:, 0] + c * pts[:, 1])
    return float((d <= hit).mean()) if len(d) else 0.0


def search(field, pts, center, xy=0.6, yaw=0.5, xy_step=0.05, yaw_step=math.radians(2),
           rival_m=0.35, rival_rad=0.2, rival_margin=0.02, refine_fit=True):
    """Best pose within +-xy metres and +-yaw radians of center (yaw >= pi: any heading).
    A pose more than rival_m / rival_rad away whose cost is within rival_margin of the
    best makes the answer not unique."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 2)
    cx, cy, cyaw = center
    xs, ys = _grid(cx, xy, xy_step), _grid(cy, xy, xy_step)
    if yaw >= math.pi:
        yaws = np.arange(-math.pi, math.pi, yaw_step)
    else:
        yaws = _grid(cyaw, yaw, yaw_step)
    costs = _costs(field, pts, xs, ys, yaws)
    # the robot cannot stand inside a wall / on unknown cells
    for j, y in enumerate(ys):
        for i, x in enumerate(xs):
            if not field.free_at(x, y):
                costs[:, j, i] += CAP_M
    k, j, i = np.unravel_index(int(np.argmin(costs)), costs.shape)
    coarse = (float(xs[i]), float(ys[j]), float(yaws[k]))
    # finer around the best
    fx, fy = _grid(coarse[0], 2 * xy_step, xy_step / 5), _grid(coarse[1], 2 * xy_step, xy_step / 5)
    fyaw = _grid(coarse[2], 2 * yaw_step, yaw_step / 4)
    fine = _costs(field, pts, fx, fy, fyaw)
    for j, y in enumerate(fy):                # same rule as the coarse grid (R22.4)
        for i, x in enumerate(fx):
            if not field.free_at(x, y):
                fine[:, j, i] += CAP_M
    k2, j2, i2 = np.unravel_index(int(np.argmin(fine)), fine.shape)
    best = (float(fx[i2]), float(fy[j2]), math.atan2(math.sin(fyaw[k2]), math.cos(fyaw[k2])))
    best_cost = float(fine[k2, j2, i2])
    if refine_fit:
        sharp, rms = refine(field, pts, best)
        # keep the sharper pose only if it stays close (a bad start can run off)
        if rms is not None and field.free_at(sharp[0], sharp[1]) and \
                math.hypot(sharp[0] - best[0], sharp[1] - best[1]) < 0.1 and \
                abs(math.atan2(math.sin(sharp[2] - best[2]), math.cos(sharp[2] - best[2]))) < 0.1:
            best = sharp
            best_cost = cost_at(field, pts, sharp)
    # the best clearly different pose of the coarse grid
    X, Y = np.meshgrid(xs, ys)
    far_xy = np.hypot(X - best[0], Y - best[1]) > rival_m
    dyaw = np.abs(np.arctan2(np.sin(yaws - best[2]), np.cos(yaws - best[2])))
    far = far_xy[None, :, :] | (dyaw > rival_rad)[:, None, None]
    rival, unique = None, True
    if far.any():
        masked = np.where(far, costs, np.inf)
        rk, rj, ri = np.unravel_index(int(np.argmin(masked)), masked.shape)
        rival_cost = float(masked[rk, rj, ri])
        rival = (float(xs[ri]), float(ys[rj]), float(yaws[rk]))
        unique = rival_cost - best_cost > rival_margin
    return Fit(best, best_cost, ratio_at(field, pts, best), unique, rival,
               field.free_at(best[0], best[1]))


def refine(field, pts, pose, iterations=20, near_m=0.25):
    """Gauss-Newton on the distance field (like ICP against the map walls): moves the pose
    so the laser points sit on the walls. Only points already within near_m of a wall are
    used (a person, a chair or an open door are not on the map). -> (pose, rms metres)."""
    x, y, yaw = pose
    rms = None
    for it in range(iterations):
        near = max(0.08, near_m * 0.7 ** it)     # tighter each round: clutter drops out
        c, s = math.cos(yaw), math.sin(yaw)
        px = x + c * pts[:, 0] - s * pts[:, 1]
        py = y + s * pts[:, 0] + c * pts[:, 1]
        d, gx, gy, inside = field.lookup_smooth(px, py)
        use = inside & (d < near) & ((gx != 0) | (gy != 0))
        if use.sum() < 20:
            break
        dx_dyaw = -s * pts[use, 0] - c * pts[use, 1]
        dy_dyaw = c * pts[use, 0] - s * pts[use, 1]
        J = np.column_stack((gx[use], gy[use], gx[use] * dx_dyaw + gy[use] * dy_dyaw))
        r = d[use].astype(float)
        rms = float(np.sqrt(np.mean(r ** 2)))
        H = J.T @ J + 1e-6 * np.eye(3)
        step = -np.linalg.solve(H, J.T @ r)
        step[:2] = np.clip(step[:2], -0.05, 0.05)
        step[2] = float(np.clip(step[2], -0.05, 0.05))
        x, y, yaw = x + step[0], y + step[1], yaw + step[2]
        if abs(step[0]) + abs(step[1]) < 1e-4 and abs(step[2]) < 1e-4 and near <= 0.08:
            break
    return (x, y, math.atan2(math.sin(yaw), math.cos(yaw))), rms


def through_wall_ratio(field, pts, pose, margin=0.25, samples=8):
    """Share of laser rays that pass THROUGH a wall of the map on their way to the point
    (sampled from margin after the robot to margin before the hit). The distance field
    only checks where a ray ends: a map that shares the outer walls with the real room
    still "fits" (74 % in a test); its rays then cross walls that the real room does not
    have. A right pose gives ~0; a wrong map many."""
    x, y, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)
    px = x + c * pts[:, 0] - s * pts[:, 1]
    py = y + s * pts[:, 0] + c * pts[:, 1]
    r = np.hypot(pts[:, 0], pts[:, 1])
    ok = r > 2 * margin + field.res
    if not ok.any():
        return 0.0
    t = np.linspace(0.0, 1.0, samples)[None, :]
    frac0 = (margin / r[ok])[:, None]
    frac1 = (1.0 - margin / r[ok])[:, None]
    f = frac0 + (frac1 - frac0) * t                       # (n, samples)
    sx = x + (px[ok, None] - x) * f
    sy = y + (py[ok, None] - y) * f
    col = np.floor((sx - field.ox) / field.res).astype(np.int64)
    row = np.floor(field.h - (sy - field.oy) / field.res).astype(np.int64)
    inside = (col >= 0) & (col < field.w) & (row >= 0) & (row < field.h)
    wall = np.zeros(sx.shape, bool)
    wall[inside] = field.grey[row[inside], col[inside]] <= WALL_MAX_GREY
    return float(wall.any(axis=1).mean())


def dock_guess_from_station(sx, sy, syaw, back_m=0.35):
    """Docked pose from station S (S faces away from the dock, the docked robot faces
    the dock, back_m behind S)."""
    back = math.atan2(math.sin(syaw + math.pi), math.cos(syaw + math.pi))
    return sx - back_m * math.cos(syaw), sy - back_m * math.sin(syaw), back


# ----- the docked pose remembered per map -----

SAVE_FILE = '~/.tb4_mission/dock_pose.json'


def map_key(info, data=None):
    """Same map = same size, resolution, origin and (with data) same cells: a map drawn
    again with the same frame is another map (R22.4)."""
    o = info.origin.position
    key = f'{info.width}x{info.height}@{info.resolution:.3f}({o.x:.2f},{o.y:.2f})'
    if data is not None:
        import zlib
        key += f'#{zlib.crc32(np.asarray(data, dtype=np.int8).tobytes()):08x}'
    return key


def load_saved(key, path=SAVE_FILE):
    try:
        with open(os.path.expanduser(path), encoding='utf-8') as f:
            p = json.load(f).get(key)
        return (float(p['x']), float(p['y']), float(p['yaw'])) if p else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save(key, pose, path=SAVE_FILE):
    path = os.path.expanduser(path)
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data[key] = {'x': round(pose[0], 3), 'y': round(pose[1], 3), 'yaw': round(pose[2], 4),
                 't': time.strftime('%Y-%m-%d %H:%M')}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def stations_dock_pose(stations_file):
    """dock_pose: {x, y, yaw} at the top of the stations file (shared by the team through
    the file), or None."""
    import yaml
    try:
        with open(os.path.expanduser(stations_file), encoding='utf-8') as f:
            p = (yaml.safe_load(f) or {}).get('dock_pose')
        return (float(p['x']), float(p['y']), float(p['yaw'])) if p else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def save_to_stations(stations_file, pose):
    """Write dock_pose at the top of the stations file, keeping everything else (and a
    .bak of the first version)."""
    import shutil

    import yaml
    path = os.path.expanduser(stations_file)
    with open(path, encoding='utf-8') as f:
        text = f.read()
    data = yaml.safe_load(text) or {}
    data['dock_pose'] = {'x': round(pose[0], 3), 'y': round(pose[1], 3),
                         'yaw': round(pose[2], 4)}
    if not os.path.isfile(path + '.bak'):
        shutil.copyfile(path, path + '.bak')
    header = ''
    for line in text.splitlines():               # the comment block at the top only
        if not line.startswith('#'):
            break
        header += line + '\n'
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False,
                          default_flow_style=None, width=100)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(header + body)
    os.replace(tmp, path)


def station_s(stations_file):
    import yaml
    try:
        with open(os.path.expanduser(stations_file), encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
    except OSError:
        return None
    for item in data.get('destinations') or []:
        if str(item.get('id')).upper() == 'S' and item.get('pose'):
            p = item['pose']
            return float(p['x']), float(p['y']), float(p.get('yaw', 0.0))
    return None
