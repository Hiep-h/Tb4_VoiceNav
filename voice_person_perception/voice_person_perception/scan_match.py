"""How well the laser scan fits the walls of the map at a pose (no ROS here).

AMCL can be sure of a wrong place: two corridors that look alike, or a last_pose.json
from a day when the robot stood somewhere else. Its covariance cannot tell; the scan
can. Each laser point is put on the map at the robot's pose and counted as a hit when
a wall cell is within `tol` metres. The share of hits ("khớp tường") is high at the
right pose and low when the walls are shifted.

    field = WallField(mapview.grey, mapview.res, mapview.origin)
    pts = scan_points(ranges, angle_min, angle_inc, laser_pose, range_min, range_max)
    ratio = field.match(pts)          # 0..1, None when too few points to say

PoseCheck uses that once after a pose was given to AMCL by the program (last pose, S):
a few samples after it settled, a low median means the guess was wrong.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

WALL_MAX_GREY = 50      # map_saver colours: 0 wall, 205 unknown, 254 free
MATCH_TOL_M = 0.15      # a point this close to a wall cell is a hit
MATCH_GOOD = 0.5        # below this the pose does not fit the map (tune on the robot)
MATCH_MAX_RANGE = 6.0   # far points move a lot with a small yaw error: not counted
MIN_POINTS = 30


class WallField:
    """Distance (metres) from every map cell to the nearest wall cell."""

    def __init__(self, grey, resolution, origin):
        grey = np.asarray(grey)
        self.h, self.w = grey.shape
        self.res = float(resolution)
        self.origin = (float(origin[0]), float(origin[1]))
        free = (grey > WALL_MAX_GREY).astype(np.uint8)      # distanceTransform: to the 0s
        self.walls = int(free.size - free.sum())
        self.dist = cv2.distanceTransform(free, cv2.DIST_L2, 5) * self.res

    def cells(self, pts):
        """(row, col) arrays and a mask of points inside the map."""
        pts = np.asarray(pts, dtype=float).reshape(-1, 2)
        col = np.floor((pts[:, 0] - self.origin[0]) / self.res).astype(int)
        row = np.floor(self.h - (pts[:, 1] - self.origin[1]) / self.res).astype(int)
        inside = (col >= 0) & (col < self.w) & (row >= 0) & (row < self.h)
        return row, col, inside

    def match(self, pts, tol=MATCH_TOL_M, min_points=MIN_POINTS):
        """Share of points with a wall within tol (points off the map count as misses).
        None when there are fewer than min_points or the map has no walls."""
        pts = np.asarray(pts, dtype=float).reshape(-1, 2)
        if len(pts) < min_points or self.walls == 0:
            return None
        row, col, inside = self.cells(pts)
        hits = np.zeros(len(pts), dtype=bool)
        hits[inside] = self.dist[row[inside], col[inside]] <= tol
        return float(hits.mean())


def laser_pose_from_tf(tx, ty, qx, qy, qz, qw):
    """(x, y, yaw, mirror) of a laser frame in the map. mirror: the laser is mounted
    upside down (its z axis points down), so its angles turn the other way."""
    r00 = 1.0 - 2.0 * (qy * qy + qz * qz)
    r10 = 2.0 * (qx * qy + qz * qw)
    r22 = 1.0 - 2.0 * (qx * qx + qy * qy)
    return tx, ty, math.atan2(r10, r00), r22 < 0.0


def scan_points(ranges, angle_min, angle_increment, laser_pose, range_min=0.0,
                range_max=math.inf, max_range=MATCH_MAX_RANGE, step=1, mirror=False):
    """LaserScan ranges -> Nx2 map points, laser at laser_pose (x, y, yaw) in the map.
    Invalid (inf/nan/out of range) and far points are dropped; step keeps every n-th."""
    r = np.asarray(ranges, dtype=float)[::step]
    a = angle_min + angle_increment * np.arange(0, len(ranges), step)[:len(r)]
    hi = min(range_max if range_max > 0 else math.inf, max_range)
    ok = np.isfinite(r) & (r >= max(range_min, 0.0)) & (r <= hi) & (r > 0)
    r, a = r[ok], (-a[ok] if mirror else a[ok]) + laser_pose[2]
    return np.column_stack((laser_pose[0] + r * np.cos(a), laser_pose[1] + r * np.sin(a)))


class PoseCheck:
    """After the program told AMCL a pose (last pose / S): wait settle_s, take samples
    of the match, then say 'good' or 'bad' once. Gives up after timeout_s."""

    def __init__(self, settle_s=2.0, samples=3, good=MATCH_GOOD, timeout_s=15.0):
        self.settle_s, self.samples, self.good, self.timeout_s = \
            settle_s, samples, good, timeout_s
        self._since = None
        self._vals = []

    @property
    def armed(self):
        return self._since is not None

    def arm(self, now):
        self._since, self._vals = now, []

    def disarm(self):
        self._since, self._vals = None, []

    def update(self, now, ratio):
        """-> None, ('good', median) or ('bad', median); disarms after an answer."""
        if self._since is None:
            return None
        if now - self._since > self.timeout_s:
            self.disarm()
            return None
        if now - self._since < self.settle_s or ratio is None:
            return None
        self._vals.append(ratio)
        if len(self._vals) < self.samples:
            return None
        med = float(np.median(self._vals))
        self.disarm()
        return ('good' if med >= self.good else 'bad'), med
