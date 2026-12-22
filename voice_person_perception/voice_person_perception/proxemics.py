"""Proxemics layer: the space around people as costs for Nav2 (no ROS here).

Hall's zones (intimate < 0.45 m, personal < 1.2 m) as an asymmetric Gaussian around each
person, longer in front of someone who walks (where they are going), shorter behind:

    cost = peak * exp(-(a² / 2σa² + s² / 2σs²))
    a: along the person's heading (σ_front when a > 0, σ_back when a < 0), s: sideways

A person who stands has no heading: a circle of σ_side. Inside body_radius the cell is
lethal (100): the robot never drives through the person. The result is an
OccupancyGrid-like array (0..100) with exactly the /map geometry, so Nav2's StaticLayer
(trinary_costmap: false and use_maximum: true on the costmap itself) can lay it over the
map: the planner goes round people with room to spare instead of driving at them and braking.

References: Hall 1966 (zones); Kirby et al. 2009 (asymmetric Gaussian social cost);
Nahum, Edan, Oron-Gilad 2025, "Advancing a taxonomy for proxemics in robot social
navigation" (a proxemics layer in the navigation stack); Singamaneni et al., IJRR 2024
(survey of socially aware navigation).
"""

import math

import numpy as np

INTIMATE_M = 0.45
PERSONAL_M = 1.2


class Params:
    def __init__(self, peak=90, body_radius=0.25, sigma_side=0.40, sigma_back=0.35,
                 sigma_front=0.45, front_per_speed=0.8, walking_speed=0.15, reach=2.0,
                 min_cost=4):
        self.peak = int(peak)                    # 0..99 (100 = lethal)
        self.body_radius = float(body_radius)    # m: lethal
        self.sigma_side = float(sigma_side)      # m
        self.sigma_back = float(sigma_back)      # m
        self.sigma_front = float(sigma_front)    # m, standing still
        self.front_per_speed = float(front_per_speed)   # +σ_front per m/s of walking
        self.walking_speed = float(walking_speed)       # m/s: slower = standing
        self.reach = float(reach)                # m: nothing beyond this
        self.min_cost = int(min_cost)            # below: 0


def person_cost(dx, dy, vx, vy, p):
    """Cost (float array, 0..100) at offsets (dx, dy) from one person moving (vx, vy)."""
    speed = math.hypot(vx, vy)
    if speed >= p.walking_speed:
        hx, hy = vx / speed, vy / speed
        a = dx * hx + dy * hy
        s = -dx * hy + dy * hx
        front = p.sigma_front + p.front_per_speed * speed
        sa = np.where(a >= 0, front, p.sigma_back)
        cost = p.peak * np.exp(-(a * a / (2 * sa * sa) + s * s / (2 * p.sigma_side ** 2)))
    else:
        r2 = dx * dx + dy * dy
        cost = p.peak * np.exp(-r2 / (2 * p.sigma_side ** 2))
    cost = np.where(dx * dx + dy * dy <= p.body_radius ** 2, 100.0, cost)
    return np.where(cost < p.min_cost, 0.0, cost)


def render(meta, people, params=None, out=None):
    """meta: dict(width, height, resolution, origin_x, origin_y) of /map.
    people: [(x, y, vx, vy)] in the map frame. Returns int8 array (height, width), row 0
    = bottom (like OccupancyGrid.data), and the changed window (r0, r1, c0, c1) or None."""
    p = params or Params()
    w, h, res = int(meta['width']), int(meta['height']), float(meta['resolution'])
    ox, oy = float(meta['origin_x']), float(meta['origin_y'])
    grid = out if out is not None else np.zeros((h, w), np.int8)
    grid[:] = 0
    window = None
    n = int(math.ceil(p.reach / res))
    for x, y, vx, vy in people:
        ci, ri = int((x - ox) / res), int((y - oy) / res)
        r0, r1 = max(ri - n, 0), min(ri + n + 1, h)
        c0, c1 = max(ci - n, 0), min(ci + n + 1, w)
        if r0 >= r1 or c0 >= c1:
            continue                              # off the map
        cols = ox + (np.arange(c0, c1) + 0.5) * res - x
        rows = oy + (np.arange(r0, r1) + 0.5) * res - y
        dx, dy = np.meshgrid(cols, rows)
        cost = person_cost(dx, dy, vx, vy, p).astype(np.int8)
        grid[r0:r1, c0:c1] = np.maximum(grid[r0:r1, c0:c1], cost)
        window = (r0, r1, c0, c1) if window is None else (
            min(window[0], r0), max(window[1], r1), min(window[2], c0), max(window[3], c1))
    return grid, window


class Tracks:
    """Map positions of people over time -> smoothed velocity per track (for the heading).
    People without a track id keep no velocity (treated as standing)."""

    def __init__(self, ttl_s=1.5, alpha=0.4):
        self.ttl_s, self.alpha = ttl_s, alpha
        self._t = {}

    def update(self, now, seen):
        """seen: [(track_id or None, x, y)]. Returns [(x, y, vx, vy)] incl. people not
        seen this frame for up to ttl_s (they do not vanish when YOLO blinks)."""
        out = []
        for tid, x, y in seen:
            if tid is None:
                out.append((x, y, 0.0, 0.0))
                continue
            tr = self._t.get(tid)
            if tr is None:
                self._t[tid] = {'x': x, 'y': y, 'vx': 0.0, 'vy': 0.0, 't': now}
            else:
                dt = now - tr['t']
                if dt > 1e-3:
                    vx, vy = (x - tr['x']) / dt, (y - tr['y']) / dt
                    tr['vx'] = self.alpha * vx + (1 - self.alpha) * tr['vx']
                    tr['vy'] = self.alpha * vy + (1 - self.alpha) * tr['vy']
                tr.update(x=x, y=y, t=now)
        for tid in list(self._t):
            tr = self._t[tid]
            if now - tr['t'] > self.ttl_s:
                del self._t[tid]
            else:
                out.append((tr['x'], tr['y'], tr['vx'], tr['vy']))
        return out


def zone(distance_m):
    """Hall's zone name for a distance (for the metrics)."""
    if distance_m is None:
        return None
    if distance_m < INTIMATE_M:
        return 'intimate'
    if distance_m < PERSONAL_M:
        return 'personal'
    return 'social'
