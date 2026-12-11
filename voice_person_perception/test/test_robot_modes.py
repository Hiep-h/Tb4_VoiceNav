import signal
import subprocess

from voice_person_perception import robot_modes as rm


class FakePopen:
    instances = []

    def __init__(self, cmd, **kw):
        self.cmd, self.pid, self.code = cmd, 1000 + len(FakePopen.instances), None
        self.signals = []
        FakePopen.instances.append(self)

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        if self.code is None:
            raise subprocess.TimeoutExpired(self.cmd, timeout)
        return self.code


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def killpg_for(stubborn=0):
    def killpg(pid, sig):
        p = next(i for i in FakePopen.instances if i.pid == pid)
        if p.code is not None and not getattr(p, 'orphans', False):
            raise ProcessLookupError(pid)          # the whole group is gone
        p.signals.append(sig)
        if getattr(p, 'orphans', False) and p.code is not None:
            p.orphans = False                      # nodes left behind die now
        if len(p.signals) > stubborn:
            p.code = -sig
    return killpg


def modes(tmp_path, has_bringup=True, stubborn=0):
    FakePopen.instances = []
    clock = Clock()
    m = rm.RobotModes(log_dir=str(tmp_path), popen=FakePopen, killpg=killpg_for(stubborn),
                      has=lambda name: has_bringup, clock=clock)
    return m, clock


def test_commands_use_robot_bringup_or_fall_back():
    assert rm.mapping_commands(lambda n: True) == [['ros2', 'launch', 'robot_bringup',
                                                    'slam.launch.py']]
    cmds = rm.navigation_commands('/m/lab.yaml', 0.15, 0.5, lambda n: True)
    assert cmds[0][-3:] == ['map:=/m/lab.yaml', 'max_speed:=0.15', 'max_turn:=0.5']
    fallback = rm.navigation_commands('/m/lab.yaml', has=lambda n: False)
    assert [c[3] for c in fallback] == ['localization.launch.py', 'nav2.launch.py']


def test_mapping_then_navigation_stops_slam_first(tmp_path):
    m, clock = modes(tmp_path)
    m.start_mapping()
    slam = FakePopen.instances[0]
    assert m.state == rm.MAPPING and slam.cmd[3] == 'slam.launch.py'
    m.start_navigation('/m/lab.yaml', (1.0, 2.0, 0.5))
    assert slam.signals == [signal.SIGINT]              # Ctrl+C, stopped cleanly
    assert m.state == rm.NAV_STARTING and FakePopen.instances[1].cmd[3] == 'navigation.launch.py'
    assert (tmp_path / 'navigation.log').read_text().startswith('$ ros2 launch')


def test_stubborn_process_gets_killed(tmp_path):
    m, _ = modes(tmp_path, stubborn=2)
    m.start_mapping()
    m.stop()
    assert FakePopen.instances[0].signals == [signal.SIGINT, signal.SIGTERM, signal.SIGKILL]
    assert m.state == rm.IDLE and not m.running


def test_initial_pose_is_sent_until_amcl_localizes(tmp_path):
    m, clock = modes(tmp_path)
    m.start_navigation('/m/lab.yaml', (1.0, 2.0, 0.5))
    assert m.tick(False, False) == []                   # waits for the nodes first
    clock.t += 5
    assert m.tick(False, False) == ['initial_pose']
    assert m.tick(False, False) == []                   # not every frame
    clock.t += 2
    assert m.tick(False, False) == ['initial_pose']
    assert m.tick(True, True) == [] and m.state == rm.NAV_READY


def test_without_initial_pose_asks_the_user(tmp_path):
    m, clock = modes(tmp_path)
    m.start_navigation('/m/lab.yaml')
    clock.t += 10
    m.tick(True, False)
    assert 'Ở trạm' in m.detail
    m.set_initial_pose((0, 0, 0))
    assert m.tick(True, False) == ['initial_pose']


def test_launch_that_dies_is_reported(tmp_path):
    m, _ = modes(tmp_path)
    m.start_mapping()
    FakePopen.instances[0].code = 1
    m.tick(False, False)
    assert m.state == rm.IDLE and 'log' in m.detail


def test_fallback_warns_about_speed(tmp_path):
    m, _ = modes(tmp_path, has_bringup=False)
    m.start_navigation('/m/lab.yaml')
    assert len(m.procs) == 2 and 'KHÔNG giới hạn tốc độ' in m.text()


def test_nodes_left_after_the_launch_died_are_killed(tmp_path):
    m, _ = modes(tmp_path)
    m.start_mapping()
    p = FakePopen.instances[0]
    p.code, p.orphans = 1, True                # launch crashed, its nodes still running
    m.stop()
    assert p.signals == [signal.SIGTERM] and m.state == rm.IDLE


def test_tick_does_not_wait_for_a_stop_in_another_thread(tmp_path):
    m, _ = modes(tmp_path)
    m.start_mapping()
    import threading
    held, done = threading.Event(), threading.Event()

    def worker():                              # another thread busy stopping SLAM
        with m._lock:
            FakePopen.instances[0].code = -2   # looks dead half-way through the stop
            held.set()
            done.wait(2)
    t = threading.Thread(target=worker)
    t.start()
    held.wait(2)
    assert m.tick(False, False) == [] and 'launch đã tắt' not in m.detail
    done.set()
    t.join()


def test_stop_clears_the_old_warning(tmp_path):
    m, _ = modes(tmp_path)
    m.start_mapping()
    m.detail = 'không có robot_bringup: ...'
    m.stop()
    assert m.detail == ''


def test_commands_pass_the_robot_namespace():
    assert rm.mapping_commands(lambda n: True, 'robot2')[0][-1] == 'namespace:=/robot2'
    cmds = rm.navigation_commands('/m/lab.yaml', 0.15, 0.5, lambda n: True, 'robot2')
    assert cmds[0][-1] == 'namespace:=/robot2'
    fallback = rm.navigation_commands('/m/lab.yaml', has=lambda n: False, ns='robot2')
    assert all(c[-1] == 'namespace:=/robot2' for c in fallback)
    assert not any('namespace' in a for a in rm.mapping_commands(lambda n: True)[0])
