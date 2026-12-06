"""Notice when the robot leaves its dock and where it ends up (no ROS).

Create 3 publishes /dock_status (is_docked). When it goes docked -> not docked, /undock
backs the robot out ~0.3-0.5 m and stops. The pose where it stops is the charging
station S ("in front of the dock"): Nav2 drives there, Create 3's /dock does the rest.

DockWatcher.update(now, is_docked, pose) returns one event when the robot has settled
after leaving the dock:
  ('settled', (x, y, yaw))   robot stopped in front of the dock, pose known
  ('no_pose', None)          left the dock but no map pose (SLAM/AMCL not running)
"""

from __future__ import annotations

import math


class DockWatcher:
    def __init__(self, still_s=1.0, timeout_s=20.0, move_m=0.02, turn_rad=0.035,
                 no_pose_s=6.0):
        self.still_s = still_s        # pose unchanged this long = undock finished
        self.timeout_s = timeout_s    # give up waiting for a still pose
        self.no_pose_s = no_pose_s    # no map pose: /undock is over after about this long
        self.move_m = move_m
        self.turn_rad = turn_rad
        self.docked = None            # last /dock_status, None before the first one
        self._left_at = None          # time it left the dock (waiting to settle)
        self._last_pose = None
        self._still_since = None

    @property
    def waiting(self):
        return self._left_at is not None

    def update(self, now, is_docked, pose):
        """Call every frame with the latest /dock_status (None if unknown) and the
        robot's map pose (None if unknown). Returns an event tuple or None."""
        if is_docked is not None:
            if self.docked and not is_docked:
                self._left_at, self._last_pose, self._still_since = now, None, None
            elif is_docked:
                self._left_at = None              # back on the dock: nothing to save
            self.docked = is_docked
        if self._left_at is None:
            return None
        if pose is None:
            if now - self._left_at > self.no_pose_s:
                self._left_at = None
                return ('no_pose', None)
            return None
        if self._last_pose is None or self._moved(pose):
            self._last_pose, self._still_since = pose, now
        elif now - self._still_since >= self.still_s:
            self._left_at = None
            return ('settled', pose)
        if now - self._left_at > self.timeout_s:
            # still moving long after leaving the dock (driven away, drawing the map):
            # the pose is not "in front of the dock", save nothing
            self._left_at = None
        return None

    def _moved(self, pose):
        x0, y0, a0 = self._last_pose
        x, y, a = pose
        turn = abs(math.atan2(math.sin(a - a0), math.cos(a - a0)))
        return math.hypot(x - x0, y - y0) > self.move_m or turn > self.turn_rad
