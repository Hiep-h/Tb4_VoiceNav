"""Find the robot on an existing map by itself (no ROS here, see station_marker_gui).

AMCL's global localization spreads thousands of pose guesses over the free space of
the map; each laser scan keeps the guesses that explain it. Turning on the spot lets
the laser see every wall around, so the guesses collapse onto the real pose. Corridors
that look alike can keep two clusters alive: then the spread (AMCL's covariance) stays
large and we say so instead of trusting a wrong place.

GlobalLocalizer drives that:
    start(now)                      -> ['reinit']   (wait for the service to answer)
    on_reinit_done(now, ok)         -> ['spin'] or ['done_failed']
    on_pose(now, std_xy, std_yaw)   from /amcl_pose covariance (metres, radians); ignored
                                    until the reinit answered (an old, wrong but tight
                                    pose must not read as "found")
    on_spin_done(now, ok)           the Nav2 Spin behaviour finished
    tick(now)                       -> actions: 'spin', 'cancel_spin', 'done_ok',
                                       'done_unsure', 'done_blocked'

"Found" needs min_good_samples fresh /amcl_pose messages in a row, all tight, the last
one at most stale_s old, held for settle_s: one lucky sample then silence is not enough.
"""

from __future__ import annotations

IDLE, SPINNING, DONE = 'IDLE', 'SPINNING', 'DONE'


class GlobalLocalizer:
    def __init__(self, spins=2, good_xy=0.25, good_yaw=0.25, settle_s=2.0, timeout_s=90.0,
                 min_good_samples=3, stale_s=1.5, reinit_timeout_s=5.0):
        self.spins = spins            # full turns at most
        self.good_xy = good_xy        # localized when std x/y below this (m)...
        self.good_yaw = good_yaw      # ...and std yaw below this (rad)
        self.settle_s = settle_s      # ...for this long
        self.timeout_s = timeout_s
        self.min_good_samples = min_good_samples
        self.stale_s = stale_s
        self.reinit_timeout_s = reinit_timeout_s
        self.state = IDLE
        self.result = None            # 'ok' | 'unsure' | 'blocked'
        self._reset()

    def _reset(self):
        self._spins_done = 0
        self._good_since = None
        self._started = None
        self._spinning = False
        self._reinit_ok = False       # AMCL answered: guesses are spread now
        self._good_count = 0
        self._last_pose_t = None
        self.last_std = None          # (std_xy, std_yaw) of the latest /amcl_pose

    @property
    def active(self):
        return self.state == SPINNING

    def start(self, now):
        self._reset()
        self.state, self.result, self._started = SPINNING, None, now
        return ['reinit']

    def on_reinit_done(self, now, ok):
        if self.state != SPINNING or self._reinit_ok:
            return []
        if not ok:
            return self._finish('failed')
        self._reinit_ok, self._spinning = True, True
        return ['spin']

    def cancel(self):
        was = self.state == SPINNING
        self.state = IDLE
        return ['cancel_spin'] if was and self._spinning else []

    def converged(self):
        if self.last_std is None:
            return False
        std_xy, std_yaw = self.last_std
        return std_xy <= self.good_xy and std_yaw <= self.good_yaw

    def on_pose(self, now, std_xy, std_yaw):
        if self.state != SPINNING or not self._reinit_ok:
            return
        self.last_std, self._last_pose_t = (std_xy, std_yaw), now
        if self.converged():
            self._good_count += 1
            if self._good_since is None:
                self._good_since = now
        else:
            self._good_since, self._good_count = None, 0

    def _found(self, now):
        return (self._good_since is not None and now - self._good_since >= self.settle_s
                and self._good_count >= self.min_good_samples
                and now - self._last_pose_t <= self.stale_s)

    def on_spin_done(self, now, ok):
        """ok False: the Spin behaviour aborted (obstacle too close to turn)."""
        if self.state != SPINNING:
            return []
        self._spinning = False
        self._spins_done += 1
        if not ok and not self.converged():
            return self._finish('blocked')
        return []

    def tick(self, now):
        if self.state != SPINNING:
            return []
        if not self._reinit_ok:
            if now - self._started > self.reinit_timeout_s:
                return self._finish('failed')       # AMCL never answered
            return []
        if self._good_since is not None and now - self._last_pose_t > self.stale_s:
            self._good_since, self._good_count = None, 0   # went quiet: not proven
        if self._found(now):
            out = ['cancel_spin'] if self._spinning else []
            return out + self._finish('ok')
        if now - self._started > self.timeout_s:
            out = ['cancel_spin'] if self._spinning else []
            return out + self._finish('unsure')
        if not self._spinning:
            if self._spins_done < self.spins:
                self._spinning = True
                return ['spin']
            if self._good_since is not None:      # good, still settling: wait for it
                return []
            return self._finish('unsure')
        return []

    def _finish(self, result):
        self.state, self.result = DONE, result
        return [f'done_{result}']


def std_from_covariance(cov):
    """(std of x/y in metres, std of yaw in radians) from a 6x6 row-major covariance."""
    var_x, var_y, var_yaw = cov[0], cov[7], cov[35]
    return max(var_x, var_y, 0.0) ** 0.5, max(var_yaw, 0.0) ** 0.5
