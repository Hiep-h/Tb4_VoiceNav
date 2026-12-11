"""Start/stop SLAM and Nav2 from station_marker_gui (no ROS).

The GUI runs `ros2 launch` in the background, one mode at a time:
  MAPPING       robot_bringup slam.launch.py
  NAV_STARTING  robot_bringup navigation.launch.py map:=<saved map>  (AMCL + slow Nav2)
  NAV_READY     Nav2 answers and AMCL knows where the robot is
Without robot_bringup it falls back to turtlebot4_navigation's launch files (no speed
limit). Output goes to ~/.ros/robot_bringup/<mode>.log.
"""

from __future__ import annotations

import os
import signal
import functools
import subprocess
import threading
import time

IDLE = 'IDLE'
MAPPING = 'MAPPING'
SWITCHING = 'SWITCHING'
NAV_STARTING = 'NAV_STARTING'
NAV_READY = 'NAV_READY'

MODE_TEXT = {IDLE: 'Chưa chạy', MAPPING: 'Đang vẽ map (SLAM)', SWITCHING: 'Đang chuyển sang Nav2',
             NAV_STARTING: 'Nav2 đang khởi động', NAV_READY: 'Nav2 sẵn sàng'}


def have_package(name):
    try:
        from ament_index_python.packages import get_package_share_directory
        get_package_share_directory(name)
        return True
    except Exception:
        return False


def _ns_arg(ns):
    """TurtleBot 4's launch files take namespace:=/robot2 (none: nothing added)."""
    return [f'namespace:=/{ns}'] if ns else []


def mapping_commands(has=have_package, ns=''):
    pkg = 'robot_bringup' if has('robot_bringup') else 'turtlebot4_navigation'
    return [['ros2', 'launch', pkg, 'slam.launch.py'] + _ns_arg(ns)]


def navigation_commands(map_yaml, max_speed=0.15, max_turn=0.5, has=have_package, ns=''):
    if has('robot_bringup'):
        return [['ros2', 'launch', 'robot_bringup', 'navigation.launch.py', f'map:={map_yaml}',
                 f'max_speed:={max_speed}', f'max_turn:={max_turn}'] + _ns_arg(ns)]
    return [['ros2', 'launch', 'turtlebot4_navigation', 'localization.launch.py',
             f'map:={map_yaml}'] + _ns_arg(ns),
            ['ros2', 'launch', 'turtlebot4_navigation', 'nav2.launch.py'] + _ns_arg(ns)]


class Proc:
    """One `ros2 launch` in its own process group, so stopping it stops all its nodes."""

    def __init__(self, cmd, log_path, popen=subprocess.Popen, killpg=None):
        self.cmd = cmd
        self.log_path = log_path
        self._popen = popen
        self._killpg = killpg or os.killpg
        self.proc = None

    def start(self):
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        with open(self.log_path, 'w', encoding='utf-8') as log:   # closed even if Popen fails
            log.write('$ ' + ' '.join(self.cmd) + '\n')
            log.flush()
            self.proc = self._popen(self.cmd, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self, wait_s=10.0):
        """Ctrl+C first (nodes shut down cleanly), then harder."""
        if self.proc is None:
            return
        if self.running():
            for sig, wait in ((signal.SIGINT, wait_s), (signal.SIGTERM, 3.0),
                              (signal.SIGKILL, 2.0)):
                try:
                    self._killpg(self.proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    self.proc.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
        # the launch process may be gone while its nodes (same process group) live on
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                self._killpg(self.proc.pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                break
            time.sleep(0.5)


def _locked(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


class RobotModes:
    def __init__(self, log_dir='~/.ros/robot_bringup', max_speed=0.15, max_turn=0.5,
                 popen=subprocess.Popen, killpg=None, has=have_package, clock=time.time,
                 ns=''):
        self.log_dir = os.path.expanduser(log_dir)
        self.ns = ns                      # robot namespace, passed on as namespace:=/<ns>
        self.max_speed, self.max_turn = max_speed, max_turn
        self._popen, self._killpg, self._has, self.clock = popen, killpg, has, clock
        self.state = IDLE
        self.detail = ''
        self.procs = []
        self.map_yaml = None
        self.initial_pose = None
        self._next_pose = 0.0
        self._started = 0.0
        # start/stop run in a worker thread while the GUI calls tick() every frame
        self._lock = threading.RLock()

    # ----- control

    def _start(self, commands, name):
        self.procs = []
        for i, cmd in enumerate(commands):
            log = os.path.join(self.log_dir, f'{name}{i or ""}.log')
            p = Proc(cmd, log, self._popen, self._killpg)
            p.start()
            self.procs.append(p)
        self._started = self.clock()

    @_locked
    def start_mapping(self):
        self.stop()
        self._start(mapping_commands(self._has, self.ns), 'mapping')
        self.state, self.detail = MAPPING, ''
        if not self._has('robot_bringup'):
            self.detail = 'không có robot_bringup: dùng SLAM gốc của TurtleBot 4'

    @_locked
    def start_navigation(self, map_yaml, initial_pose=None):
        """initial_pose (x, y, yaw): where the robot stands on this map, sent to AMCL."""
        self.stop()
        self.map_yaml = map_yaml
        self._start(navigation_commands(map_yaml, self.max_speed, self.max_turn, self._has,
                                        self.ns),
                    'navigation')
        self.state = NAV_STARTING
        self.detail = '' if self._has('robot_bringup') else \
            'không có robot_bringup: Nav2 gốc, KHÔNG giới hạn tốc độ'
        self.initial_pose = initial_pose
        self._next_pose = self.clock() + 5.0     # give map server and AMCL time to come up

    @_locked
    def stop(self):
        for p in self.procs:
            p.stop()
        self.procs = []
        self.state = IDLE
        self.initial_pose = None
        self.detail = ''                         # no stale warning from the last mode

    @_locked
    def set_initial_pose(self, pose):
        """The robot is here (e.g. at the selected station): send it to AMCL again."""
        self.initial_pose = pose
        self._next_pose = self.clock()

    # ----- called every GUI frame

    def tick(self, nav_ready, localized):
        """Returns a list of things for the GUI to do now: 'initial_pose'."""
        # a start/stop is running in the worker thread: do not read its half-stopped
        # processes as a crash, and never wait for it here (the GUI would freeze)
        if not self._lock.acquire(blocking=False):
            return []
        try:
            return self._tick(nav_ready, localized)
        finally:
            self._lock.release()

    def _tick(self, nav_ready, localized):
        now = self.clock()
        todo = []
        if self.procs and not all(p.running() for p in self.procs):
            dead = next(p for p in self.procs if not p.running())
            self.stop()
            self.detail = f'launch đã tắt, xem log {dead.log_path}'
            return todo
        if self.state == NAV_STARTING:
            if nav_ready and localized:
                self.state, self.detail = NAV_READY, ''
                self.initial_pose = None
            else:
                if not localized and self.initial_pose is not None and now >= self._next_pose:
                    todo.append('initial_pose')
                    self._next_pose = now + 2.0
                waited = now - self._started
                if waited > 90:
                    self.detail = ('Nav2 lâu chưa sẵn sàng: chọn trạm robot đang đứng rồi bấm '
                                   '"Ở trạm" (I), hoặc bấm "Đặt robot" (R) chỉ trên map, '
                                   'hoặc xem log')
                elif not localized and self.initial_pose is None and waited > 8:
                    self.detail = 'AMCL chưa biết robot ở đâu: chọn trạm robot đang đứng, ' \
                                  'bấm "Ở trạm" (I), hoặc "Đặt robot" (R) rồi chỉ trên map'
        elif self.state == NAV_READY:
            if not localized and self.initial_pose is not None and now >= self._next_pose:
                todo.append('initial_pose')
                self._next_pose = now + 2.0
            if localized:
                self.initial_pose = None
        return todo

    @property
    def running(self):
        return bool(self.procs)

    def text(self):
        return MODE_TEXT[self.state] + (f' — {self.detail}' if self.detail else '')
