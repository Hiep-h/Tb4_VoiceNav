import os

import pytest

fastapi = pytest.importorskip('fastapi')
from fastapi.testclient import TestClient  # noqa: E402

from mission_manager.auth import Store  # noqa: E402
from mission_manager.bridge import Bridge  # noqa: E402
from mission_manager.core import MissionCore  # noqa: E402
from mission_manager.web import create_app  # noqa: E402

STATIC = os.path.join(os.path.dirname(__file__), '..', 'mission_manager', 'static')
H = {'X-TB4': '1'}


@pytest.fixture
def setup():
    store = Store(':memory:')
    store.add_user('admin', 'admin123', 'admin')
    store.add_user('an', 'matkhau1', 'operator')
    store.add_user('xem', 'matkhau1', 'viewer')
    published = []
    core = MissionCore({'A': True, 'B': True, 'C': True}, session='w')
    bridge = Bridge(core, store, parser=lambda text: {'text': text, 'intent': 'PAUSE'},
                    publish=lambda *a: published.append(a))
    bridge.set_stations([{'id': s, 'name': f'trạm {s}', 'pose': {'x': i, 'y': 0, 'yaw': 0}}
                         for i, s in enumerate('ABC')])
    app = create_app(bridge, store, STATIC)
    return app, bridge, store, published


def client(app, user=None, password='matkhau1'):
    c = TestClient(app)
    if user:
        r = c.post('/api/login', json={'username': user, 'password': password}, headers=H)
        assert r.status_code == 200, r.text
    return c


def test_page_and_static_files_are_served(setup):
    c = client(setup[0])
    assert 'TB4 Giao hàng' in c.get('/').text
    r = c.get('/static/app.js')
    assert r.status_code == 200 and r.headers['cache-control'] == 'no-cache'
    again = c.get('/static/app.js', headers={'If-None-Match': r.headers['etag']})
    assert again.status_code == 304 and again.headers['cache-control'] == 'no-cache'


def test_everything_needs_login(setup):
    c = client(setup[0])
    for path in ('/api/state', '/api/me', '/api/history', '/api/map.png'):
        assert c.get(path).status_code == 401
    assert c.post('/api/request', json={'intent': 'PAUSE'}, headers=H).status_code == 401


def test_wrong_password_and_rate_limit(setup):
    c = client(setup[0])
    for _ in range(5):
        r = c.post('/api/login', json={'username': 'an', 'password': 'sai'}, headers=H)
        assert r.status_code == 401
    r = c.post('/api/login', json={'username': 'an', 'password': 'matkhau1'}, headers=H)
    assert r.status_code == 429


def test_login_cookie_is_httponly_and_strict(setup):
    c = TestClient(setup[0])
    r = c.post('/api/login', json={'username': 'an', 'password': 'matkhau1'}, headers=H)
    cookie = r.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie
    assert r.json()['role'] == 'operator'


def test_post_without_csrf_header_is_refused(setup):
    c = client(setup[0], 'an')
    r = c.post('/api/request', json={'intent': 'CREATE_DELIVERY', 'source_station': 'A',
                                     'destination_station': 'B'})
    assert r.status_code == 403
    r = c.post('/api/login', json={'username': 'an', 'password': 'matkhau1'})
    assert r.status_code == 403


def test_operator_creates_order_and_robot_is_commanded(setup):
    app, bridge, store, published = setup
    c = client(app, 'an')
    r = c.post('/api/request', headers=H, json={
        'intent': 'CREATE_DELIVERY', 'source_station': 'A', 'destination_station': 'B',
        'role': 'admin', 'user_id': 'admin'})          # ignored: comes from the session
    body = r.json()
    assert body['decision'] == 'ACCEPTED'
    commands = [cmd for p in published for cmd in p[0]]
    assert commands[-1] == {'request_id': commands[-1]['request_id'],
                            'action': 'NAVIGATE_TO', 'station_id': 'A'}
    state = c.get('/api/state').json()
    assert state['active']['created_by'] == 'an' and state['active']['input_channel'] == 'WEB'
    assert store.audit_log()[0]['username'] == 'an'
    assert c.get('/api/history').json()[0]['delivery_id'] == body['delivery_id']


def test_viewer_sees_but_cannot_act(setup):
    c = client(setup[0], 'xem')
    assert c.get('/api/state').status_code == 200
    r = c.post('/api/request', headers=H, json={'intent': 'CREATE_DELIVERY',
                                                'source_station': 'A', 'destination_station': 'B'})
    assert r.json()['decision'] == 'REJECTED'
    assert c.post('/api/voice/x/approve', headers=H, json={}).status_code == 403
    assert c.get('/api/users').status_code == 403


def test_voice_request_is_approved_on_the_web(setup):
    app, bridge, _, _ = setup
    bridge.feed_voice({'request_id': 'voice-1', 'intent': 'CREATE_DELIVERY',
                       'source_station': None, 'destination_station': 'B', 'text': 'mang đến B'})
    c = client(app, 'an')
    assert c.get('/api/state').json()['voice_requests'][0]['request_id'] == 'voice-1'
    r = c.post('/api/voice/voice-1/approve', headers=H, json={'source_station': 'C'})
    assert r.json()['decision'] == 'ACCEPTED'
    active = c.get('/api/state').json()['active']
    assert active['source_station'] == 'C' and active['input_channel'] == 'VOICE'


def test_parse_endpoint(setup):
    c = client(setup[0], 'xem')
    assert c.post('/api/parse', headers=H, json={'text': 'dừng lại'}).json()['intent'] == 'PAUSE'


def test_map_and_camera(setup):
    app, bridge, _, _ = setup
    c = client(app, 'an')
    assert c.get('/api/map.png').status_code == 404
    bridge.set_map([0, 100, -1, 50], 2, 2, 0.05, -1.0, -2.0)
    r = c.get('/api/map.png')
    assert r.status_code == 200 and r.content[:4] == b'\x89PNG'
    assert c.get('/api/state').json()['map']['resolution'] == 0.05
    import numpy as np
    bridge.set_camera(np.zeros((4, 6, 3), dtype=np.uint8))
    r = c.get('/api/camera.jpg')
    assert r.status_code == 200 and r.content[:2] == b'\xff\xd8'


def test_persons_get_map_positions(setup):
    app, bridge, _, _ = setup
    bridge.set_robot(1.0, 2.0, 0.0)
    bridge.feed_persons({'healthy': True, 'persons': [
        {'distance_m': 2.0, 'bearing_deg': 90.0}, {'distance_m': None, 'bearing_deg': 0.0}]})
    persons = client(app, 'an').get('/api/state').json()['persons']
    assert persons[0]['world'] == {'x': 1.0, 'y': 4.0} and persons[1]['world'] is None


def test_admin_manages_accounts(setup):
    app = setup[0]
    a = client(app, 'admin', 'admin123')
    new = {'username': 'binh', 'password': 'matkhau1', 'role': 'viewer'}
    r = a.post('/api/users', headers=H, json=new)
    assert r.status_code == 200 and r.json()['role'] == 'viewer'
    b = client(app, 'binh')
    a.patch('/api/users/binh', headers=H, json={'role': 'operator'})
    assert b.get('/api/me').status_code == 401          # role changed: log in again
    assert client(app, 'binh').get('/api/me').json()['role'] == 'operator'
    r = a.post('/api/users', headers=H, json=dict(new, password='x'))
    assert r.status_code == 400
    assert a.delete('/api/users/admin', headers=H).status_code == 400   # self
    assert a.delete('/api/users/binh', headers=H).status_code == 200
    assert a.get('/api/audit').status_code == 200


def test_change_own_password(setup):
    c = client(setup[0], 'an')
    r = c.post('/api/me/password', headers=H, json={'old': 'sai', 'new': 'moimoi12'})
    assert r.status_code == 400
    r = c.post('/api/me/password', headers=H, json={'old': 'matkhau1', 'new': 'moimoi12'})
    assert r.status_code == 200
    assert c.get('/api/me').status_code == 200            # this session stays
    client(setup[0], 'an', 'moimoi12')


def test_logout(setup):
    c = client(setup[0], 'an')
    assert c.post('/api/logout', headers=H).status_code == 200
    assert c.get('/api/me').status_code == 401


def test_initial_pose_from_web(setup):
    app, bridge, _, _ = setup
    sent = []
    bridge.on_initial_pose = lambda x, y, yaw: sent.append((x, y, yaw))
    viewer = client(app, 'xem')
    r = viewer.post('/api/robot/initial_pose', headers=H, json={'station': 'B'})
    assert r.status_code == 403
    c = client(app, 'an')
    assert c.post('/api/robot/initial_pose', headers=H, json={'station': 'b'}).status_code == 200
    assert sent == [(1, 0, 0)]
    assert c.post('/api/robot/initial_pose', headers=H, json={'station': 'Z'}).status_code == 400


def test_voice_order_without_pickup_uses_station_robot_stands_at(setup):
    app, bridge, _, _ = setup
    bridge.set_robot(1.2, 0.3, 0.0)                      # next to B (x=1)
    bridge.feed_voice({'request_id': 'v1', 'intent': 'CREATE_DELIVERY',
                       'destination_station': 'C', 'text': 'giao tới C'})
    assert bridge.core.voice_requests['v1']['source_station'] == 'B'
    bridge.set_robot(9.0, 9.0, 0.0)                      # far from every station
    bridge.default_source = 'A'
    bridge.feed_voice({'request_id': 'v2', 'intent': 'CREATE_DELIVERY',
                       'destination_station': 'C', 'text': 'giao tới C'})
    assert bridge.core.voice_requests['v2']['source_station'] == 'A'


def test_voice_only_answer_to_which_pickup_is_not_overwritten_by_robot_position(setup):
    _, bridge, _, _ = setup
    bridge.core.voice_policy = 'voice'
    bridge.set_robot(9.0, 9.0, 0.0)                      # far from every station
    bridge.feed_voice({'request_id': 'v1', 'intent': 'CREATE_DELIVERY',
                       'destination_station': 'C', 'text': 'giao tới C'})
    assert bridge.core.voice_question['kind'] == 'source'
    bridge.set_robot(1.1, 0.0, 0.0)                      # robot now next to B
    bridge.feed_voice({'request_id': 'v2', 'intent': 'CREATE_DELIVERY',
                       'destination_station': 'A', 'text': 'trạm A'})
    o = bridge.core.orders[bridge.core.active]
    assert (o.source, o.destination) == ('A', 'C')      # the answer, not where it stands


def test_without_login_everyone_controls_the_robot(setup):
    _, bridge, store, _ = setup
    app = create_app(bridge, store, STATIC, require_login=False)
    c = TestClient(app)
    assert c.get('/api/me').json()['login'] is False
    r = c.post('/api/request', headers=H, json={'intent': 'CREATE_DELIVERY',
                                                'source_station': 'A', 'destination_station': 'B'})
    assert r.json()['decision'] == 'ACCEPTED'
    assert c.get('/api/state').json()['active']['created_by'] == 'Web'
    # still protected against other web sites
    assert c.post('/api/request', json={'intent': 'PAUSE'}).status_code == 403


def test_emergency_stop_from_web_reaches_the_robot(setup):
    app, bridge, _, published = setup
    c = client(app, 'xem')                       # even a viewer
    c2 = client(app, 'an')
    c2.post('/api/request', headers=H, json={'intent': 'CREATE_DELIVERY',
                                             'source_station': 'A', 'destination_station': 'B'})
    r = c.post('/api/request', headers=H, json={'intent': 'EMERGENCY_STOP'})
    assert r.json()['decision'] == 'ACCEPTED'
    commands = [cmd['action'] for p in published for cmd in p[0]]
    assert 'STOP_MOTION' in commands and commands[-1] in ('CANCEL', 'STOP_MOTION')
    assert c.get('/api/state').json()['estop'] is True
    speech = [t for p in published for t in p[3]]
    assert 'Dừng khẩn cấp.' in speech


def test_listen_button_and_voice_log(setup):
    app, bridge, _, _ = setup
    heard = []
    bridge.on_listen = heard.append
    c = client(app, 'an')
    assert c.post('/api/voice/listen', headers=H, json={'on': True}).status_code == 200
    assert heard == [True]
    bridge.feed_asr_status({'state': 'listening', 'level': 10, 'threshold': 50})
    bridge.feed_voice({'request_id': 'v9', 'intent': 'PAUSE', 'text': 'dừng lại'})
    st = c.get('/api/state').json()
    assert st['asr']['state'] == 'listening'
    assert st['voice_log'][0]['text'] == 'dừng lại'
    assert client(app, 'xem').post('/api/voice/listen', headers=H, json={}).status_code == 403


def test_stats_and_csv(setup):
    app, bridge, store, _ = setup
    store.save_order({'delivery_id': 'o1', 'source_station': 'A', 'destination_station': 'B',
                      'state': 'COMPLETED', 'created_at': 100.0, 'updated_at': 160.0,
                      'input_channel': 'VOICE', 'last_event': 'Đã giao xong'})
    store.save_order({'delivery_id': 'o2', 'source_station': 'A', 'destination_station': 'B',
                      'state': 'FAILED', 'created_at': 200.0, 'updated_at': 230.0,
                      'input_channel': 'WEB', 'last_event': 'Điều hướng thất bại: Nav2 chưa chạy'})
    c = client(app, 'an')
    st = c.get('/api/stats?period=all').json()
    assert st['total'] == 2 and st['success_rate'] == 50.0 and st['avg_duration_s'] == 60.0
    assert st['routes'][0] == {'route': 'A → B', 'total': 2, 'completed': 1, 'avg_s': 60.0}
    assert st['fail_reasons'][0]['reason'] == 'Điều hướng thất bại'
    assert st['channels'] == {'VOICE': 1, 'WEB': 1}
    assert c.get('/api/stats?period=today').json()['total'] == 0
    csv_text = c.get('/api/history.csv').text
    assert 'o1,A,B,COMPLETED' in csv_text and '60.0' in csv_text


# ----- review 05/12 -----

def test_without_login_accounts_cannot_be_touched(setup):
    app, bridge, store, _ = setup
    c = TestClient(create_app(bridge, store, STATIC, require_login=False))
    assert c.get('/api/state').status_code == 200            # robot control still open
    assert c.get('/api/users').status_code == 403
    r = c.post('/api/users', headers=H, json={'username': 'hack', 'password': 'x' * 8,
                                              'role': 'admin'})
    assert r.status_code == 403 and store.get_user('hack') is None
    assert c.post('/api/me/password', headers=H, json={'old': '', 'new': 'x'}).status_code == 403


def test_empty_new_password_is_refused(setup):
    c = client(setup[0], 'admin', 'admin123')
    r = c.patch('/api/users/an', headers=H, json={'password': ''})
    assert r.status_code == 400


def test_approved_voice_request_is_no_longer_pending(setup):
    app, bridge, _, _ = setup
    bridge.feed_voice({'request_id': 'voice-9', 'intent': 'CREATE_DELIVERY',
                       'source_station': 'A', 'destination_station': 'B', 'text': 'A đến B'})
    c = client(app, 'an')
    c.post('/api/voice/voice-9/approve', headers=H, json={})
    entry = next(v for v in c.get('/api/state').json()['voice_log']
                 if v['request_id'] == 'voice-9')
    assert entry['pending'] is False and entry['decision'] == 'ACCEPTED'


def test_csv_cells_cannot_be_formulas(setup):
    from mission_manager.web import _csv_cell
    assert _csv_cell('=HYPERLINK("x")') == '\'=HYPERLINK("x")' and _csv_cell('an') == 'an'
    assert _csv_cell(-1.5) == -1.5                       # numbers stay numbers


def test_guessing_from_one_address_does_not_lock_admin_out_elsewhere(setup):
    app = setup[0]
    bad = TestClient(app, client=('10.0.0.9', 5000))
    for _ in range(6):
        bad.post('/api/login', headers=H, json={'username': 'admin', 'password': 'sai'})
    assert bad.post('/api/login', headers=H,
                    json={'username': 'admin', 'password': 'admin123'}).status_code == 429
    good = TestClient(app, client=('10.0.0.2', 5000))
    assert good.post('/api/login', headers=H,
                     json={'username': 'admin', 'password': 'admin123'}).status_code == 200


def test_security_headers(setup):
    r = TestClient(setup[0]).get('/')
    assert r.headers['X-Frame-Options'] == 'DENY' and 'frame-ancestors' in \
        r.headers['Content-Security-Policy']


def test_user_names_in_the_url_ignore_case(setup):
    c = client(setup[0], 'admin', 'admin123')
    assert c.delete('/api/users/Admin', headers=H).status_code == 400   # still "yourself"
    assert c.patch('/api/users/AN', headers=H, json={'role': 'viewer'}).status_code == 200


def test_charging_history_in_stats(setup):
    app, bridge, store, _ = setup
    core = bridge.core
    core.clock = lambda: 1000.0
    core.on_dock_status(True)
    core.on_battery(30)
    core.clock = lambda: 2800.0
    core.on_battery(75, charging=True)
    core.on_dock_status(False)
    with bridge.lock:
        bridge._flush()
    st = client(app, 'an').get('/api/stats?period=all').json()['charging']
    assert st['count'] == 1 and st['sessions'][0]['gained_pct'] == 45.0
    assert st['avg_start_pct'] == 30.0 and st['pct_per_hour'] == 90.0


def test_charge_speed_counts_only_stays_that_charged():
    """R6.9: a stay that did not charge must not pull %/hour down."""
    from mission_manager.bridge import charge_stats
    rows = [{'started_at': 0, 'ended_at': 3600, 'start_pct': 20, 'end_pct': 80},
            {'started_at': 5000, 'ended_at': 8600, 'start_pct': 50, 'end_pct': 50},
            {'started_at': 9000, 'ended_at': 12600, 'start_pct': None, 'end_pct': 70}]
    st = charge_stats(rows)
    assert st['pct_per_hour'] == 60.0 and st['avg_gained_pct'] == 30.0


# ----- U9 / U11 -----

def _order(did, state, loaded=False):
    return {'delivery_id': did, 'state': state, 'source_station': 'A',
            'destination_station': 'B', 'created_at': 100.0, 'updated_at': 110.0,
            'loaded': loaded, 'last_event': '', 'navigation_state': 'ACTIVE'}


def test_orders_left_running_are_closed_and_shown_after_a_restart():
    store = Store(':memory:')
    store.add_user('an', 'matkhau1', 'operator')
    store.add_user('xem', 'matkhau1', 'viewer')
    store.save_order(_order('d1', 'TO_DROPOFF', loaded=True))
    store.save_order(_order('d2', 'PENDING'))
    store.save_order(_order('d3', 'COMPLETED'))
    bridge = Bridge(MissionCore({'A': True, 'B': True}, session='r'), store,
                    clock=lambda: 500.0)
    assert store.unfinished_orders() == []
    rows = {o['delivery_id']: o for o in store.orders()}
    assert rows['d1']['state'] == 'FAILED' and rows['d1']['updated_at'] == 500.0
    assert rows['d1']['last_event'].startswith('INTERRUPTED') and 'khay' in rows['d1'][
        'last_event']
    assert rows['d3']['state'] == 'COMPLETED'
    app = create_app(bridge, store, STATIC)
    snap = client(app, 'xem').get('/api/state').json()
    assert [o['delivery_id'] for o in snap['interrupted']] == ['d1', 'd2']
    assert snap['interrupted'][0]['loaded'] is True
    assert client(app, 'xem').post('/api/interrupted/clear', headers=H).status_code == 403
    assert client(app, 'an').post('/api/interrupted/clear', headers=H).status_code == 200
    assert client(app, 'an').get('/api/state').json()['interrupted'] == []


def test_charges_csv(setup):
    app, bridge, store, _ = setup
    store.save_charge({'start': 1000.0, 'end': 1000.0 + 1800, 'start_pct': 40.0,
                       'end_pct': 70.0})
    store.save_charge({'start': 5000.0, 'end': 5600.0, 'start_pct': None, 'end_pct': 90.0})
    r = client(app, 'xem').get('/api/charges.csv')
    assert r.status_code == 200 and 'sac_pin.csv' in r.headers['content-disposition']
    lines = r.text.lstrip('﻿').strip().splitlines()
    assert lines[0].startswith('started_at,ended_at,duration_min')
    assert lines[1].endswith('30.0,40.0,70.0,30.0,60.0')
    assert lines[2].endswith('10.0,,90.0,,')


# ----- find the robot on the map (web button) -----

def test_localize_button(setup):
    app, bridge, store, _ = setup
    calls = []
    assert client(app, 'an').post('/api/robot/localize', json={'on': True},
                                  headers=H).status_code == 400        # no AMCL/Spin hook
    bridge.on_localize = lambda on: calls.append(on)
    assert client(app, 'xem').post('/api/robot/localize', json={'on': True},
                                   headers=H).status_code == 403       # viewer
    bridge.set_nav2('inactive')
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 400 and 'Nav2' in r.json()['detail']
    bridge.set_nav2('active')
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 200 and calls == [True]
    snap = client(app, 'xem').get('/api/state').json()
    assert snap['localize']['state'] == 'running' and snap['localize_available']
    assert client(app, 'an').post('/api/robot/localize', json={'on': True},
                                  headers=H).status_code == 400        # already running
    bridge.set_localize('ok', 'Đã tự định vị', 0.8)
    snap = client(app, 'xem').get('/api/state').json()
    assert snap['localize']['state'] == 'ok' and not bridge.core.localizing
    client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    r = client(app, 'an').post('/api/robot/localize', json={'on': False}, headers=H)
    assert r.status_code == 200 and calls == [True, True, False]
    assert bridge.localize['state'] == 'stopped'
    bridge.set_localize('ok', 'muộn', 0.9)                   # late result after a stop
    assert bridge.localize['state'] == 'stopped'
    assert any(row['intent'] == 'LOCALIZE' for row in store.audit_log())


def test_localize_near_a_station(setup):
    """Walls that look alike: search only around the station the robot was put near."""
    app, bridge, store, _ = setup
    calls = []
    bridge.on_localize = lambda on, near=None: calls.append((on, near))
    r = client(app, 'an').post('/api/robot/localize', json={'on': True, 'near': 'Z'}, headers=H)
    assert r.status_code == 400 and 'Z' in r.json()['detail'] and calls == []
    assert not bridge.core.localizing
    r = client(app, 'an').post('/api/robot/localize', json={'on': True, 'near': 'b'}, headers=H)
    assert r.status_code == 200 and 'quanh trạm B' in r.json()['reason']
    (on, near), = calls
    pose = next(s for s in bridge.stations if s['id'] == 'B')['pose']
    assert on is True and near == (pose['x'], pose['y'], pose['yaw'], 'B')
    assert 'quanh trạm B' in bridge.localize['message']
    client(app, 'an').post('/api/robot/localize', json={'on': False}, headers=H)
    r = client(app, 'an').post('/api/robot/localize', json={'on': True, 'near': ''}, headers=H)
    assert r.status_code == 200 and calls[-1] == (True, None)       # blank: the whole map
    assert any(row['reason'] == 'quanh trạm B' for row in store.audit_log())
    from mission_manager.core import VIEWER, Actor
    out = bridge.start_localize(Actor('xem', VIEWER), 'Z')     # R17.3: the role comes first
    assert not out['ok'] and 'nhân viên' in out['reason']


def test_localize_refused_on_the_dock_and_when_start_fails(setup):
    app, bridge, _, _ = setup
    bridge.on_localize = lambda on: (False, 'AMCL chưa sẵn sàng') if on else None
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 400 and 'AMCL' in r.json()['detail']
    assert not bridge.core.localizing and bridge.localize['state'] == 'failed'
    bridge.feed_dock_status(True)
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 400 and 'dock' in r.json()['detail']


def test_localize_stops_for_estop_and_people(setup):
    app, bridge, _, _ = setup
    calls = []
    bridge.on_localize = lambda on: calls.append(on)
    bridge.start_localize(c_actor())
    bridge.feed_persons({'healthy': True, 'persons': [
        {'distance_m': 0.45, 'bearing_deg': 0.0, 'approaching': False}]})
    bridge.tick()
    assert calls == [True, False] and 'người' in bridge.localize['message']
    bridge.feed_persons({'healthy': True, 'persons': []})
    bridge.start_localize(c_actor())
    bridge.request({'intent': 'EMERGENCY_STOP'}, c_actor())
    bridge.tick()
    assert calls[-1] is False and 'dừng khẩn' in bridge.localize['message']


def test_scan_and_nav2_state_in_snapshot(setup):
    app, bridge, _, _ = setup
    bridge.set_scan([[1.0, 2.0], [1.1, 2.0]], 0.77)
    bridge.set_nav2('inactive')
    snap = client(app, 'xem').get('/api/state').json()
    assert snap['scan'] == [[1.0, 2.0], [1.1, 2.0]] and snap['match'] == 0.77
    assert snap['nav2'] == 'inactive'


def c_actor():
    from mission_manager.core import OPERATOR, Actor
    return Actor('an', OPERATOR)


# ----- review round 12 -----

def test_r12_stop_at_once_on_estop_and_person_not_on_tick(setup):
    app, bridge, _, _ = setup
    calls = []
    bridge.on_localize = lambda on: calls.append(on)
    bridge.start_localize(c_actor())
    bridge.request({'intent': 'EMERGENCY_STOP'}, c_actor())          # no tick()
    assert calls == [True, False] and not bridge.core.localizing
    bridge.request({'intent': 'RELEASE_STOP'}, c_actor())
    bridge.start_localize(c_actor())
    bridge.feed_persons({'healthy': True, 'persons': [
        {'distance_m': 0.45, 'bearing_deg': 0.0, 'approaching': False}]})  # no tick()
    assert calls[-1] is False and not bridge.core.localizing
    r = bridge.start_localize(c_actor())                                 # person still there
    assert not r['ok'] and 'người' in r['reason']


def test_r12_no_dock_trips_or_manual_pose_while_turning(setup):
    app, bridge, _, _ = setup
    calls, poses = [], []
    bridge.on_localize = lambda on: calls.append(on)
    bridge.on_initial_pose = lambda x, y, yaw: poses.append((x, y))
    bridge.start_localize(c_actor())
    for intent in ('GO_DOCK', 'UNDOCK'):
        out = bridge.request({'intent': intent}, c_actor())
        assert out['decision'] == 'REJECTED' and 'tự dò' in out['reason']
    bridge.core.power['waiting_charge'] = True                         # low battery
    bridge.tick()
    assert bridge.core.power['task'] is None and bridge.core.localizing
    out = bridge.initial_pose('A', c_actor())
    assert out['ok'] and calls == [True, False] and poses              # stopped first
    assert bridge.localize['state'] == 'stopped'


def test_r12_stop_that_comes_before_the_start_hook_leaves_nothing_running(setup):
    app, bridge, store, _ = setup
    calls = []

    def hook(on):
        calls.append(on)
    bridge.on_localize = hook
    # a stop sneaks in after start_localize marked 'localizing' but before its hook
    real = bridge._localize_hook

    class Sneaky:
        def __enter__(self):
            if not calls:                                   # first entry = the start
                bridge._localize_hook = real
                bridge.stop_localize(c_actor(), 'giữa chừng')
            return real.__enter__()

        def __exit__(self, *a):
            return real.__exit__(*a)
    bridge._localize_hook = Sneaky()
    r = bridge.start_localize(c_actor())
    assert not r['ok'] and True not in calls and not bridge.core.localizing
    assert all(row['decision'] != 'ACCEPTED' for row in store.audit_log()
               if row['intent'] == 'LOCALIZE')


def test_r12_failed_start_is_audited_as_failed(setup):
    app, bridge, store, _ = setup
    bridge.on_localize = lambda on: (False, 'thiếu /spin') if on else None
    bridge.start_localize(c_actor())
    rows = [r for r in store.audit_log() if r['intent'] == 'LOCALIZE']
    assert rows and rows[0]['decision'] == 'FAILED'


def test_r12_no_scan_is_not_seen(setup):
    app, bridge, _, _ = setup
    bridge.set_scan(None, None)
    assert 'scan' not in bridge.seen
    bridge.set_scan([[0.0, 0.0]], 0.5)
    assert 'scan' in bridge.seen


def test_wheels_locked_shows_in_the_snapshot(setup):
    """vòng 18, F9: Create 3 wheels_enabled false (MTR off): web shows a banner."""
    app, bridge, store, _ = setup
    assert bridge.snapshot()['wheels'] is None
    bridge.set_wheels(False)
    assert bridge.snapshot()['wheels'] is False
    assert any('bị khóa' in e['text'] for e in bridge.snapshot()['events'])
    bridge.set_wheels(True)
    assert bridge.snapshot()['wheels'] is True


def test_localize_refused_while_wheels_are_locked(setup):
    """R18.4: Spin would fail as "obstacle too close"; say the real reason."""
    app, bridge, store, _ = setup
    bridge.on_localize = lambda on, near=None: None
    bridge.set_wheels(False)
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 400 and 'Bánh xe' in r.json()['detail']
    assert not bridge.core.localizing


def test_robot_ip_in_the_snapshot(setup):
    app, bridge, store, _ = setup
    assert bridge.snapshot()['robot_ip'] is None
    bridge.set_robot_ip(' 10.11.62.202 ')
    assert bridge.snapshot()['robot_ip'] == '10.11.62.202'
    bridge.set_robot_ip('')
    assert bridge.snapshot()['robot_ip'] is None


def test_robot_ip_unknown_is_hidden(setup):
    app, bridge, store, _ = setup
    bridge.set_robot_ip('UNKNOWN')
    assert bridge.snapshot()['robot_ip'] is None


def test_kidnap_pauses_a_moving_order_and_asks_to_place_again(setup):
    """vòng 19 (S3): lifted while driving: pause; put down: pose may be wrong."""
    app, bridge, store, _ = setup
    client(app, 'an').post('/api/request', json={
        'intent': 'CREATE_DELIVERY', 'source_station': 'A', 'destination_station': 'B'},
        headers=H)
    assert bridge.core.orders[bridge.core.active].state == 'TO_PICKUP'
    bridge.set_kidnap(True)
    assert bridge.core.orders[bridge.core.active].state == 'PAUSED'
    bridge.set_kidnap(False)
    assert bridge.snapshot()['moved'] is True
    bridge.clear_moved()                         # any /initialpose
    assert bridge.snapshot()['moved'] is False


def test_hmi_button_confirms_loading(setup):
    """vòng 19 (S2): button 3 on the robot = goods loaded, logged as 'HMI'."""
    app, bridge, store, _ = setup
    client(app, 'an').post('/api/request', json={
        'intent': 'CREATE_DELIVERY', 'source_station': 'A', 'destination_station': 'B'},
        headers=H)
    core = bridge.core
    o = core.orders[core.active]
    bridge.feed_nav_status({'request_id': core.nav['request_id'], 'state': 'SUCCEEDED',
                            'station_id': 'A'})
    assert o.state == 'WAIT_LOADING'
    reqs = bridge.hmi_buttons([False, False, True, False])
    assert reqs[0]['intent'] == 'CONFIRM_LOADED' and o.state == 'TO_DROPOFF'
    assert any(row['channel'] == 'HMI' for row in store.audit_log())


def start_order(app, bridge):
    client(app, 'an').post('/api/request', json={
        'intent': 'CREATE_DELIVERY', 'source_station': 'A', 'destination_station': 'B'},
        headers=H)
    return bridge.core.orders[bridge.core.active]


def test_button_4_never_undoes_a_web_pause(setup):
    """R19.1: button pause -> web resume -> web pause: button 4 must not resume."""
    app, bridge, store, _ = setup
    o = start_order(app, bridge)
    bridge.hmi_buttons([False, False, False, True])
    bridge.hmi_buttons([False, False, False, False])
    assert o.state == 'PAUSED' and bridge.snapshot()['paused_here']
    client(app, 'an').post('/api/request', json={'intent': 'RESUME'}, headers=H)
    client(app, 'an').post('/api/request', json={'intent': 'PAUSE'}, headers=H)
    assert o.state == 'PAUSED' and not bridge.snapshot()['paused_here']
    bridge.clock = lambda: 1e9                    # past the debounce
    assert bridge.hmi_buttons([False, False, False, True]) == []
    assert o.state == 'PAUSED'


def test_gesture_wait_then_ok_goes_on(setup):
    app, bridge, store, _ = setup
    o = start_order(app, bridge)
    assert bridge.gesture({'gesture': 'OPEN_PALM'})['intent'] == 'PAUSE'
    assert o.state == 'PAUSED'
    assert bridge.gesture({'gesture': 'THUMB_UP'})['intent'] == 'RESUME'
    assert o.state == 'TO_PICKUP'
    assert bridge.gesture({'gesture': 'THUMB_UP'}) is None        # driving: 👍 does nothing
    assert any(row['channel'] == 'GESTURE' for row in store.audit_log())
    assert bridge.snapshot()['hmi_ack'][0] == 'OK'
    assert any('cử chỉ tay' in t for _, t in o.history)          # shown in the activity


def test_lift_stops_a_dock_trip_and_localize(setup):
    """R19.2: lifted while going to the dock: the trip ends; localize is refused."""
    app, bridge, store, _ = setup
    core = bridge.core
    core.power.update(task='TO_DOCK', task_since=0.0)
    bridge.set_kidnap(True)
    assert core.power['task'] is None
    bridge.on_localize = lambda on, near=None: None
    r = client(app, 'an').post('/api/robot/localize', json={'on': True}, headers=H)
    assert r.status_code == 400 and 'nhấc' in r.json()['detail']
    r = client(app, 'an').post('/api/robot/moved/clear', headers=H)
    assert r.status_code == 409                    # R19.5: still in the air
    bridge.set_kidnap(False)
    assert client(app, 'an').post('/api/robot/moved/clear', headers=H).status_code == 200


def test_order_qr_and_pin_on_the_web(setup):
    app, bridge, store, _ = setup
    bridge.core.verify_recipient = True
    c = client(app, 'an')
    r = c.post('/api/request', json={'intent': 'CREATE_DELIVERY', 'source_station': 'A',
                                     'destination_station': 'B'}, headers=H)
    did = r.json()['delivery_id']
    o = bridge.core.orders[did]
    svg = c.get(f'/api/order/{did}/qr.svg')
    assert svg.status_code == 200 and svg.text.startswith('<svg')
    assert svg.headers['content-type'].startswith('image/svg+xml')
    assert c.get('/api/order/none/qr.svg').status_code == 404
    # at the drop-off
    nav = bridge.core
    for _ in range(2):
        nav.on_nav_status({'request_id': nav.nav['request_id'], 'state': 'SUCCEEDED'})
        if o.state == 'WAIT_LOADING':
            nav.handle({'intent': 'CONFIRM_LOADED'}, nav_actor())
    assert o.state == 'WAIT_UNLOADING'
    wrong = '0000' if o.pin != '0000' else '1111'
    v = client(app, 'xem')                                   # the recipient: viewer is enough
    assert v.post(f'/api/order/{did}/verify', json={'pin': wrong}, headers=H).status_code == 400
    assert v.post(f'/api/order/{did}/verify', json={'pin': o.pin}, headers=H).status_code == 200
    assert o.verified
    rows = store._db.execute("SELECT decision FROM audit WHERE intent='VERIFY_PIN'").fetchall()
    assert [r[0] for r in rows] == ['REJECTED', 'ACCEPTED']


def nav_actor():
    from mission_manager.core import ADMIN, Actor
    return Actor('admin', ADMIN)


def test_teaching_banned_items_is_admin_only(setup):
    app, bridge, store, _ = setup
    sent = []
    bridge.on_item_request = sent.append
    an = client(app, 'an')
    assert an.post('/api/banned/sample', json={'name': 'Bật lửa'}, headers=H).status_code == 403
    admin = client(app, 'admin', 'admin123')
    r = admin.post('/api/banned/sample', json={'name': 'Bật lửa'}, headers=H)
    assert r.status_code == 200 and sent[-1]['action'] == 'sample'
    assert sent[-1]['name'] == 'Bật lửa'
    assert admin.post('/api/banned/sample', json={}, headers=H).status_code == 400
    assert admin.post('/api/banned/xoa_het', json={}, headers=H).status_code == 400
    bridge.item_result({'request_id': sent[-1]['request_id'], 'action': 'sample', 'ok': True,
                        'text': 'Đã lưu mẫu 1 của "Bật lửa"'})
    bridge.banned_items({'taught': [{'name': 'Bật lửa', 'samples': 1}], 'coco': {}})
    snap = admin.get('/api/state').json()
    assert snap['item_teach']['ok'] and snap['banned']['taught'][0]['name'] == 'Bật lửa'


def test_robot_audio_status_switch_and_test_speaker(setup):
    app, bridge, store, _ = setup
    used, said = [], []
    bridge.on_audio_use = used.append
    bridge.on_say_robot = said.append
    an = client(app, 'an')
    snap = an.get('/api/state').json()['robot_audio']
    assert not snap['running'] and not snap['mic_on_robot']        # Pi not running
    bridge.robot_audio({'v': 1, 'connected': True, 'mic': 'plughw:2,0', 'speaker': None})
    snap = an.get('/api/state').json()['robot_audio']
    assert snap['running'] and snap['mic_on_robot'] and not snap['speaker_on_robot']
    assert an.post('/api/audio/use', json={'use': 'laptop'}, headers=H).status_code == 200
    assert used == ['laptop']
    assert not an.get('/api/state').json()['robot_audio']['mic_on_robot']
    assert an.post('/api/audio/use', json={'use': 'loa'}, headers=H).status_code == 400
    assert an.post('/api/audio/test', headers=H).status_code == 200
    assert said == ['Loa trên robot đã sẵn sàng.']
    xem = client(app, 'xem')
    assert xem.post('/api/audio/use', json={'use': 'robot'}, headers=H).status_code == 403


def test_speaker_volume_steps_and_is_kept(setup):
    app, bridge, store, _ = setup
    an = client(app, 'an')
    up = lambda c, v: c.post('/api/audio/volume', json={'up': v}, headers=H)  # noqa: E731
    assert up(an, True).status_code == 503                          # no ROS node behind
    assert an.get('/api/state').json()['robot_audio']['volume'] is None
    sent = []
    bridge.on_volume = sent.append
    assert up(an, True).json()['volume'] == 110
    for _ in range(13):
        up(an, False)
    assert sent[0] == 110 and sent[-1] == 0 and min(sent) == 0      # off, not below
    assert an.get('/api/state').json()['robot_audio']['volume'] == 0
    assert Bridge(MissionCore({'A': True}, session='x'), store).volume == 0    # next run
    assert up(an, 'to').status_code == 400
    assert up(client(app, 'xem'), True).status_code == 403


def test_cloud_order_decision_endpoint(setup):
    """Cloud (web khách) orders are approved on the laptop web: staff only."""
    app, bridge, store, _ = setup
    calls = []

    def decide(oid, approve, actor, reason):
        calls.append((oid, approve, actor.user, reason))
        return {'ok': True, 'reason': f'Đã {"duyệt" if approve else "từ chối"} đơn web #{oid}'}

    off = client(app, 'an').post('/api/cloud/3/approve', json={}, headers=H).json()
    assert not off['ok'] and 'cloud_env' in off['reason']
    bridge.cloud_decide = decide
    assert client(app, 'xem').post('/api/cloud/3/approve', json={}, headers=H).status_code == 403
    an = client(app, 'an')
    assert an.post('/api/cloud/3/xoa', json={}, headers=H).status_code == 404
    assert an.post('/api/cloud/3/reject', json={'reason': 'Hết giờ'}, headers=H).json()['ok']
    assert calls == [(3, False, 'an', 'Hết giờ')]
    assert any('CLOUD #3' in (a.get('intent') or '') for a in store.audit_log())
