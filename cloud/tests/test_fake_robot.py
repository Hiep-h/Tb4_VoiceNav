"""The pretend robot must answer goals like Navigation Client (core gives up after 5 s)."""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'tools'))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'mission_manager'))

import fake_robot as fr  # noqa: E402
from mission_manager import core as c  # noqa: E402
from mission_manager.auth import Store  # noqa: E402
from mission_manager.bridge import Bridge  # noqa: E402


def test_long_legs_finish(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(fr, 'time', types.SimpleNamespace(monotonic=lambda: t[0]))
    core = c.MissionCore({k: True for k in fr.STATIONS}, session='gia',
                         verify_recipient=True, clock=lambda: t[0])
    robot = fr.PretendRobot(None, 0.5, 6.0, True)
    bridge = Bridge(core, Store(':memory:'), publish=robot.publish)
    robot.bridge = bridge
    bridge.set_stations([{'id': k, 'name': v[0], 'pose': {'x': v[1], 'y': v[2], 'yaw': 0.0}}
                         for k, v in fr.STATIONS.items()])
    out = bridge.request({'intent': c.CREATE_DELIVERY, 'source_station': 'A',
                          'destination_station': 'C'}, c.Actor('web: x', c.OPERATOR))
    assert out['decision'] == c.ACCEPTED
    order = next(iter(core.orders.values()))
    seen = []
    for _ in range(3000):           # 10 min at most; A -> C is ~7.5 m at 0.5 m/s
        t[0] += 0.2
        robot.step(0.2)
        if not seen or seen[-1] != order.state:
            seen.append(order.state)
        if order.state in (c.COMPLETED, c.FAILED):
            break
    assert seen == [c.TO_PICKUP, c.WAIT_LOADING, c.TO_DROPOFF, c.WAIT_UNLOADING, c.COMPLETED]
