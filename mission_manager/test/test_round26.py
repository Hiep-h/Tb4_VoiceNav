"""Round 26: phone page /m, proxemics on the web map, dock_localize from the web / on dock."""

import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from mission_manager import qrcode_svg
from mission_manager.bridge import COSTMAP_COLORS, PLAN_POINTS, Bridge
from mission_manager.core import MissionCore
from mission_manager.auth import Store
from mission_manager.web import create_app, mobile_url
from test_web import STATIC, H, client


@pytest.fixture
def setup():
    store = Store(':memory:')
    store.add_user('admin', 'admin123', 'admin')
    store.add_user('an', 'matkhau1', 'operator')
    store.add_user('xem', 'matkhau1', 'viewer')
    core = MissionCore({'A': True, 'B': True, 'C': True}, session='w', verify_recipient=True)
    bridge = Bridge(core, store, publish=lambda *a: None)
    bridge.set_stations([{'id': s, 'name': f'trạm {s}', 'pose': {'x': i, 'y': 0, 'yaw': 0}}
                         for i, s in enumerate('ABC')])
    return create_app(bridge, store, STATIC), bridge, store


def test_phone_page_and_its_qr(setup):
    app, bridge, _ = setup
    page = TestClient(app).get('/m')
    assert page.status_code == 200 and 'm.js' in page.text and 'map' not in page.text.lower()
    for f in ('m.js', 'm.css'):
        assert TestClient(app).get(f'/static/{f}').status_code == 200
    bridge.web_urls = {'local': 'http://localhost:8080', 'lan': 'http://192.168.1.20:8080'}
    assert mobile_url(bridge) == 'http://192.168.1.20:8080/m'
    svg = TestClient(app).get('/api/mobile_qr.svg')
    assert svg.status_code == 200 and svg.text.startswith('<svg')
    assert svg.text == qrcode_svg.svg('http://192.168.1.20:8080/m', scale=5)
    bridge.web_urls = {}
    assert mobile_url(bridge) == '/m'


def test_phone_order_with_recipient_shows_pin(setup):
    app, bridge, _ = setup
    an = client(app, 'an')
    r = an.post('/api/request', json={'intent': 'CREATE_DELIVERY', 'source_station': 'A',
                                      'destination_station': 'B',
                                      'recipient': '  thầy   Nam  '}, headers=H).json()
    assert r['decision'] == 'ACCEPTED'
    o = an.get('/api/state').json()['active']
    assert o['recipient'] == 'thầy Nam'
    assert len(o['pin']) == 4 and o['pin'] == bridge.core.orders[r['delivery_id']].pin
    assert 'pin' not in bridge.core.orders[r['delivery_id']].status()   # not on ROS


def test_proxemics_layer_png_and_box(setup):
    app, bridge, _ = setup
    an = client(app, 'an')
    assert not an.get('/api/state').json()['proxemics']['on']
    assert an.get('/api/proxemics.png').status_code == 404
    grid = np.zeros((40, 60), np.int8)
    bridge.set_proxemics_grid(grid.ravel().tolist(), 60, 40, 0.05, -1.0, -2.0)
    snap = an.get('/api/state').json()['proxemics']
    assert snap['on'] and snap['box'] is None                  # nobody around
    patch = np.full((4, 6), 80, np.int8)
    bridge.patch_proxemics(10, 20, 6, 4, patch.ravel().tolist())
    snap = an.get('/api/state').json()['proxemics']
    assert snap['box'] == pytest.approx([-0.5, -1.0, -0.2, -0.8])
    png = an.get('/api/proxemics.png')
    img = Image.open(io.BytesIO(png.content))
    assert img.mode == 'RGBA' and img.size == (6, 4)
    a = np.asarray(img)[..., 3]
    assert a.min() > 100                                         # high cost: opaque
    bridge.patch_proxemics(10, 20, 6, 4, [0] * 24)               # the person left
    assert an.get('/api/state').json()['proxemics']['box'] is None
    bridge.patch_proxemics(58, 38, 6, 4, [1] * 24)               # outside: ignored
    bridge.proxemics_people({'people': [{'x': 0.5, 'y': 0.2, 'vx': 0.6, 'vy': 0.0}]})
    assert an.get('/api/state').json()['proxemics']['people'][0]['vx'] == 0.6


class Runner:
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


def test_dock_localize_button(setup):
    app, bridge, _ = setup
    an, xem = client(app, 'an'), client(app, 'xem')
    assert an.post('/api/localize/dock', headers=H).status_code == 409   # no runner
    run = bridge.on_dock_localize = Runner()
    r = an.post('/api/localize/dock', headers=H)
    assert r.status_code == 409 and 'không nằm trên dock' in r.json()['detail']
    bridge.feed_dock_status(True)
    assert xem.post('/api/localize/dock', headers=H).status_code == 403
    assert an.post('/api/localize/dock', headers=H).status_code == 200 and run.calls == 1
    assert an.get('/api/state').json()['dock_localize']['running']
    assert an.post('/api/localize/dock', headers=H).status_code == 409   # already running
    bridge.dock_localize_done(True, 'Đã đặt vị trí')
    d = an.get('/api/state').json()['dock_localize']
    assert not d['running'] and d['last']['ok']
    assert 'Đã lấy lại vị trí trên dock.' in bridge.core.spoken[-1][1]


def test_lifted_then_set_on_dock_relocalizes_by_itself(setup):
    _, bridge, _ = setup
    run = bridge.on_dock_localize = Runner()
    bridge.dock_relocalize = True
    bridge.feed_dock_status(False)
    bridge.set_kidnap(True)                  # lifted
    bridge.feed_dock_status(True)            # still in the air: not yet
    assert run.calls == 0
    bridge.feed_dock_status(False)
    bridge.set_kidnap(False)                 # put down
    assert bridge.moved
    bridge.feed_dock_status(True)            # set on the dock
    assert run.calls == 1
    bridge.dock_localize_done(True)
    bridge.feed_dock_status(True)            # still docked: no edge, no second run
    assert run.calls == 1


def test_no_auto_relocalize_when_not_moved_or_turned_off(setup):
    _, bridge, _ = setup
    run = bridge.on_dock_localize = Runner()
    bridge.dock_relocalize = True
    bridge.feed_dock_status(False)
    bridge.feed_dock_status(True)            # normal docking: pose was fine
    assert run.calls == 0
    bridge.dock_relocalize = False
    bridge.feed_dock_status(False)
    bridge.set_kidnap(True)
    bridge.set_kidnap(False)
    bridge.feed_dock_status(True)
    assert run.calls == 0


def test_dock_reported_before_the_wheels_are_down(setup):
    """R26.1: is_docked=True arrives while kidnap is still true; put down a moment later."""
    _, bridge, _ = setup
    run = bridge.on_dock_localize = Runner()
    bridge.dock_relocalize = True
    bridge.feed_dock_status(False)
    bridge.set_kidnap(True)
    bridge.feed_dock_status(True)            # contacts first
    assert run.calls == 0
    bridge.set_kidnap(False)                 # wheels down 50 ms later
    assert run.calls == 1
    bridge.set_kidnap(False)
    bridge.feed_dock_status(True)
    assert run.calls == 1                    # once


def test_pending_relocalize_is_dropped_when_taken_off_the_dock(setup):
    _, bridge, _ = setup
    run = bridge.on_dock_localize = Runner()
    bridge.dock_relocalize = True
    bridge.feed_dock_status(False)
    bridge.set_kidnap(True)
    bridge.feed_dock_status(True)
    bridge.feed_dock_status(False)           # changed their mind: off the dock again
    bridge.set_kidnap(False)
    assert run.calls == 0


def test_costmap_and_plan_on_the_web_map(setup):
    app, bridge, _ = setup
    an = client(app, 'an')
    state = an.get('/api/state').json()
    assert not state['costmap']['on'] and state['plan'] is None
    assert an.get('/api/costmap.png').status_code == 404
    grid = np.full((40, 60), -1, np.int8)                        # unknown: not drawn
    grid[20:24, 10:16] = 100
    bridge.set_costmap(grid.ravel().tolist(), 60, 40, 0.05, -1.0, -2.0)
    snap = an.get('/api/state').json()['costmap']
    assert snap['on'] and snap['box'] == pytest.approx([-0.5, -1.0, -0.2, -0.8])
    img = Image.open(io.BytesIO(an.get('/api/costmap.png').content))
    assert img.size == (6, 4) and img.getpixel((0, 0))[:3] == COSTMAP_COLORS[1]
    bridge.set_costmap(grid.ravel().tolist(), 60, 40, 0.05, -1.0, -2.0)
    assert an.get('/api/state').json()['costmap']['v'] == snap['v']      # same: no reload
    bridge.patch_costmap(30, 20, 1, 1, [50])                     # the laser saw a box
    assert an.get('/api/state').json()['costmap']['v'] != snap['v']

    bridge.set_plan([(i * 0.05, 1.0) for i in range(1000)])
    plan = an.get('/api/state').json()['plan']
    assert len(plan) == PLAN_POINTS and plan[0] == [0.0, 1.0] and plan[-1] == [49.95, 1.0]
    now = bridge.clock()
    bridge.clock = lambda: now + 30                              # Nav2 stopped sending
    state = an.get('/api/state').json()
    assert not state['costmap']['on'] and state['plan'] is None
