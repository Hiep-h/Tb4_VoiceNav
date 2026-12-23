"""Cloud orders <-> mission core (docs/KE_HOACH_WEB_CLOUD.md mục 5.5), no network.

FakeSupabase answers the few PostgREST / Auth / Storage calls cloud.SupaRest makes, keeping
rows in memory, so the real Bridge + MissionCore run behind CloudSync.
"""

import json
import re

import pytest

from mission_manager import cloud
from mission_manager import core as c
from mission_manager.auth import Store
from mission_manager.bridge import Bridge
from mission_manager.core import MissionCore


class Resp:
    def __init__(self, code, body=None):
        self.status_code = code
        self.content = b'' if body is None else json.dumps(body).encode()
        self.text = self.content.decode()

    def json(self):
        return json.loads(self.content)


def _match(row, query):
    for part in query.split('&'):
        if not part or '=' not in part:
            continue
        k, v = part.split('=', 1)
        if k in ('select', 'order', 'on_conflict'):
            continue
        if v.startswith('eq.'):
            if str(row.get(k)) != v[3:]:
                return False
        elif v.startswith('in.('):
            if str(row.get(k)) not in v[4:-1].split(','):
                return False
        elif v.startswith('not.in.('):
            if str(row.get(k)) in v[8:-1].split(','):
                return False
        elif v == 'is.null':
            if row.get(k) is not None:
                return False
    return True


class FakeSupabase:
    def __init__(self):
        self.down = False
        self.tables = {'robots': [{'id': 'r1', 'lenh': None, 'trang_thai': 'offline'}],
                       'stations': [], 'maps': [], 'orders': [], 'order_secrets': [],
                       'settings': [{'id': 1, 'tu_duyet': True}]}
        self.uploads = {}
        self.calls = []
        self.logins = 0
        self.expires_in = 3600

    def _net(self):
        if self.down:
            raise ConnectionError('không có mạng')

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        self._net()
        self.calls.append(('POST', url, json))
        if '/auth/v1/token' in url:
            self.logins += 1
            return Resp(200, {'access_token': f'tok{self.logins}', 'refresh_token': 'ref',
                              'expires_in': self.expires_in})
        if '/storage/v1/object/' in url:
            self.uploads[url.split('/storage/v1/object/')[1]] = data
            return Resp(200, {'Key': 'ok'})
        if '/rest/v1/rpc/nhan_don_tiep' in url:
            for o in self.tables['orders']:
                if o['trang_thai'] == 'da_xep' and o.get('robot_id') is None:
                    o['robot_id'] = json['p_robot']
                    return Resp(200, [dict(o)])
            return Resp(200, [])
        m = re.search(r'/rest/v1/(\w+)\?on_conflict=(\w+)', url)
        table, key = m.group(1), m.group(2)
        for row in json:
            old = next((r for r in self.tables[table] if r[key] == row[key]), None)
            if old:
                old.update(row)
            else:
                self.tables[table].append(dict(row))
        return Resp(201)

    def get(self, url, headers=None, timeout=None):
        self._net()
        self.calls.append(('GET', url, None))
        table, query = re.search(r'/rest/v1/(\w+)\?(.*)', url).groups()
        return Resp(200, [dict(r) for r in self.tables[table] if _match(r, query)])

    def patch(self, url, json=None, headers=None, timeout=None):
        self._net()
        self.calls.append(('PATCH', url, json))
        table, query = re.search(r'/rest/v1/(\w+)\?(.*)', url).groups()
        for r in self.tables[table]:
            if _match(r, query):
                r.update(json)
        return Resp(204)

    def patches(self, table):
        return [j for m, u, j in self.calls if m == 'PATCH' and f'/rest/v1/{table}?' in u]

    def add_order(self, oid, src='A', dst='B', state='da_xep', **kw):
        row = {'id': oid, 'trang_thai': state, 'tram_lay': src, 'tram_giao': dst,
               'robot_id': None, 'delivery_id': None, 'chi_tiet': None, 'ly_do': None,
               'ten_nguoi_gui': 'An', 'ten_nguoi_nhan': 'Bình', 'tao_luc': oid}
        row.update(kw)
        self.tables['orders'].append(row)
        return row

    def order(self, oid):
        return next(o for o in self.tables['orders'] if o['id'] == oid)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def make(verify=False, clock=None):
    clock = clock or Clock()
    core = MissionCore({'A': True, 'B': True, 'C': True, 'S': True}, session='t',
                       verify_recipient=verify, clock=clock)
    bridge = Bridge(core, Store(':memory:'), publish=lambda *a: None, clock=clock)
    bridge.set_stations([{'id': s, 'name': f'trạm {s}', 'pose': {'x': i, 'y': 0, 'yaw': 0}}
                         for i, s in enumerate('ABCS')])
    bridge.set_robot(0.5, 0.2, 0.1)
    fake = FakeSupabase()
    supa = cloud.SupaRest('https://x.supabase.co', 'sb_publishable_x', 'r1@nhom.local', 'pw',
                          http=fake, clock=clock)
    logs = []
    sync = cloud.CloudSync(supa, bridge, 'r1', clock=clock, log=logs.append)
    return sync, fake, bridge, core, clock, logs


STAFF = c.Actor('nv Hiệp', c.OPERATOR)


def take(sync, *ids):
    """New cloud orders wait for a staff member on the laptop web: approve, then create."""
    sync.step()
    for i in ids:
        assert sync.decide(i, True, STAFF)['ok']
    sync.step()


def arrive(core):
    core.on_nav_status({'request_id': core.nav['request_id'], 'state': 'SUCCEEDED'})


def test_login_and_token_refresh():
    sync, fake, _b, _c, clock, _l = make()
    fake.expires_in = 120
    assert sync.step() and fake.logins == 1
    clock.t += 30
    sync.step()
    assert fake.logins == 1                             # still valid
    clock.t += 40                                       # < 60 s left
    sync.step()
    assert fake.logins == 2
    assert any('grant_type=refresh_token' in u for m, u, j in fake.calls if m == 'POST')


def test_stations_pushed_without_dock_and_hidden_when_gone():
    sync, fake, bridge, *_ = make()
    sync.step()
    assert sorted(s['id'] for s in fake.tables['stations']) == ['A', 'B', 'C']
    assert fake.tables['stations'][0]['robot_id'] == 'r1'
    n = len(fake.calls)
    sync.step()
    assert not any('stations?on_conflict' in u for m, u, j in fake.calls[n:])   # unchanged
    bridge.set_stations([s for s in bridge.stations if s['id'] != 'C'])
    sync.step()
    assert next(s for s in fake.tables['stations'] if s['id'] == 'C')['an'] is True


def test_map_uploaded_once_per_version():
    sync, fake, bridge, *_ = make()
    bridge.set_map([0] * 12, 4, 3, 0.05, -1.0, -2.0)
    sync.step()
    assert list(fake.uploads) == ['maps/r1/map-1.png']
    assert fake.tables['maps'][0]['origin_x'] == -1.0
    sync.step()
    assert len(fake.uploads) == 1


def test_order_created_in_core_and_states_mirrored():
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(7, 'A', 'B')
    sync.step()
    o = fake.order(7)
    assert o['robot_id'] == 'r1' and not core.orders               # waits for approval
    assert o['trang_thai'] == 'da_xep' and o['chi_tiet'] == cloud.WAIT_TEXT
    assert [p['id'] for p in sync.status()['pending']] == [7]
    assert sync.decide(7, True, STAFF)['ok']
    assert sync.status()['pending'] == []                          # hidden at once
    sync.step()
    assert o['delivery_id'] == core.active
    order = core.orders[core.active]
    assert order.source == 'A' and order.destination == 'B' and order.recipient == 'Bình'
    assert order.created_by == 'web: An'
    sync.step()
    assert o['trang_thai'] == 'dang_toi_lay'
    arrive(core)
    sync.step()
    assert o['trang_thai'] == 'cho_bo_hang'
    core.handle({'intent': 'CONFIRM_LOADED'}, c.Actor('an', c.OPERATOR))
    sync.step()
    assert o['trang_thai'] == 'dang_giao'
    arrive(core)
    sync.step()
    assert o['trang_thai'] == 'cho_nhan'
    core.handle({'intent': 'CONFIRM_UNLOADED'}, c.Actor('an', c.OPERATOR))
    sync.step()
    assert o['trang_thai'] == 'da_giao'
    assert [p['trang_thai'] for p in fake.patches('orders') if 'trang_thai' in p] == \
        ['dang_toi_lay', 'cho_bo_hang', 'dang_giao', 'cho_nhan', 'da_giao']


def test_failed_link_write_is_retried():
    """Core accepted the order but writing delivery_id failed: retried, not stuck at da_xep."""
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(7, 'A', 'B')
    real = fake.patch
    failed = []

    def flaky(url, json=None, headers=None, timeout=None):
        if json and 'delivery_id' in json and not failed:
            failed.append(1)
            return Resp(409, {'message': 'duplicate key'})
        return real(url, json=json, headers=headers, timeout=timeout)

    fake.patch = flaky
    take(sync, 7)
    assert failed and core.active and fake.order(7)['delivery_id'] is None
    clock.t += 60
    sync.step()
    o = fake.order(7)
    assert o['delivery_id'] == core.active and o['trang_thai'] == 'dang_toi_lay'
    assert len(core.orders) == 1                      # not created twice


def test_only_writes_when_something_changed():
    sync, fake, bridge, core, clock, _ = make()
    fake.add_order(1)
    take(sync, 1)
    sync.step()
    n = len(fake.patches('orders'))
    for _ in range(5):
        sync.step()
    assert len(fake.patches('orders')) == n


def test_rejected_order_becomes_loi_with_reason():
    sync, fake, *_ = make()
    fake.add_order(3, 'A', 'Z')                          # station the robot does not know
    take(sync, 3)
    o = fake.order(3)
    assert o['trang_thai'] == 'loi' and o['ly_do']


def test_paused_and_blocked_keep_state_change_detail():
    sync, fake, bridge, core, clock, _ = make()
    fake.add_order(4)
    take(sync, 4)
    sync.step()
    core.handle({'intent': 'PAUSE'}, c.Actor('an', c.OPERATOR))
    sync.step()
    o = fake.order(4)
    assert o['trang_thai'] == 'dang_toi_lay' and o['chi_tiet'].startswith('Tạm dừng')
    core.handle({'intent': 'RESUME'}, c.Actor('an', c.OPERATOR))
    sync.step()
    assert o['chi_tiet'] is None


def test_cloud_order_pin_not_said_aloud():
    sync, fake, bridge, core, clock, logs = make(verify=True)
    fake.add_order(9, 'A', 'B')
    take(sync, 9)
    order = core.orders[core.active]
    assert order.pin and all('Mã nhận hàng' not in t for _, t in core.spoken)
    assert all(order.pin not in t.replace(' ', '') for _, t in core.spoken)


def test_pin_written_once():
    sync, fake, bridge, core, clock, _ = make(verify=True)
    fake.add_order(5)
    take(sync, 5)
    sync.step()
    sec = fake.tables['order_secrets']
    order = core.orders[core.active]
    assert sec == [{'order_id': 5, 'pin': order.pin, 'qr_text': order.qr_text}]
    sync.step()
    assert sum('order_secrets' in u for m, u, j in fake.calls) == 1


def test_cancel_on_cloud_cancels_in_core():
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(6)
    take(sync, 6)
    did = fake.order(6)['delivery_id']
    fake.order(6)['trang_thai'] = 'huy'                  # customer cancelled (huy_don)
    sync.step()
    assert core.orders[did].state == c.CANCELLED
    assert any('huỷ trên web' in m for m in logs)


def test_emergency_stop_command_then_cleared():
    sync, fake, bridge, core, *_ = make()
    fake.tables['robots'][0]['lenh'] = 'dung_khan'
    sync.step()
    assert core.estop and fake.tables['robots'][0]['lenh'] is None
    sync._beat_at = -1e9
    sync.step()
    assert fake.tables['robots'][0]['trang_thai'] == 'dung_khan'
    fake.tables['robots'][0]['lenh'] = 'tiep_tuc'
    sync.step()
    assert not core.estop and fake.tables['robots'][0]['lenh'] is None


def test_offline_does_not_crash_and_catches_up():
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(8)
    take(sync, 8)
    sync.step()
    fake.down = True
    arrive(core)                                          # the robot keeps working offline
    assert sync.step() is False and not sync.online
    assert sum('mất kết nối' in m for m in logs) == 1
    clock.t += 1
    assert sync.step() is False                          # waiting for the retry time
    assert sum('mất kết nối' in m for m in logs) == 1    # said once
    fake.down = False
    clock.t += 6
    assert sync.step() and sync.online
    assert fake.order(8)['trang_thai'] == 'cho_bo_hang'
    assert sync.status()['online']


def test_restart_recovery():
    sync, fake, bridge, core, clock, _ = make()
    fake.add_order(9, robot_id='r1')                     # taken, not approved yet (crash)
    fake.add_order(10, 'B', 'C', state='dang_giao', robot_id='r1', delivery_id='order-old-1')
    sync.step()
    assert [p['id'] for p in sync.status()['pending']] == [9] and not core.orders
    o10 = fake.order(10)
    assert o10['trang_thai'] == 'loi' and 'khởi động lại' in o10['ly_do']


def test_approval_list_reject_cancel_and_limit():
    sync, fake, bridge, core, clock, logs = make()
    for i in range(1, cloud.PENDING_MAX + 3):
        fake.add_order(i, 'A', 'B')
    sync.step()
    assert len(sync.status()['pending']) == cloud.PENDING_MAX and not core.orders
    assert fake.order(cloud.PENDING_MAX + 1)['robot_id'] is None          # not taken yet
    # only staff decide; a customer / viewer cannot
    assert not sync.decide(1, True, c.Actor('khách', c.VIEWER))['ok']
    assert not sync.decide(999, True, STAFF)['ok']
    assert sync.decide(1, False, STAFF, 'Hết giờ làm')['ok']
    assert not sync.decide(1, True, STAFF)['ok']                        # already decided
    sync.step()
    o1 = fake.order(1)
    assert o1['trang_thai'] == 'huy' and o1['ly_do'] == 'Nhân viên không duyệt: Hết giờ làm'
    assert not core.orders
    fake.order(2)['trang_thai'] = 'huy'                  # the customer cancelled while waiting
    sync.step()
    ids = [p['id'] for p in sync.status()['pending']]
    assert 1 not in ids and 2 not in ids and len(ids) == cloud.PENDING_MAX  # refilled
    assert any('không còn chờ duyệt' in m for m in logs)


def test_decision_kept_when_cloud_write_fails():
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(4)
    sync.step()
    sync.decide(4, False, STAFF)
    fake.down = True
    assert sync.step() is False
    fake.down = False
    clock.t += 6
    sync.step()
    assert fake.order(4)['trang_thai'] == 'huy'


def test_heartbeat_reports_robot():
    sync, fake, bridge, core, clock, _ = make()
    bridge.feed_battery(76.4, True)
    sync.step()
    r = fake.tables['robots'][0]
    assert r['trang_thai'] == 'sac_pin' and r['pin'] == 76
    assert (r['x'], r['y']) == (0.5, 0.2)


def test_env_file_refuses_secret_key(tmp_path):
    p = tmp_path / 'cloud.env'
    p.write_text('SUPABASE_URL=https://x.supabase.co\nSUPABASE_KEY=sb_secret_abc\n'
                 'ROBOT_EMAIL=a\nROBOT_PASSWORD=b\nROBOT_ID=r1\n')
    with pytest.raises(cloud.CloudError):
        cloud.load_env(str(p))
    p.write_text('SUPABASE_URL=https://x.supabase.co\nSUPABASE_KEY=sb_publishable_abc\n'
                 'ROBOT_EMAIL=a\nROBOT_PASSWORD=b\nROBOT_ID=r1\n')
    assert cloud.load_env(str(p))['ROBOT_ID'] == 'r1'


def test_status_and_decide_safe_while_cloud_thread_changes_list():
    """R28.1: the web thread reads pending while the cloud thread adds / removes orders."""
    import threading
    sync, fake, bridge, core, clock, logs = make()
    errors, stop = [], threading.Event()

    def web():
        while not stop.is_set():
            try:
                for o in sync.status()['pending']:
                    sync.decide(o['id'], False, STAFF)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    t = threading.Thread(target=web)
    t.start()
    try:
        for i in range(1, 300):
            fake.add_order(i, 'A', 'B')
            sync.step()
            if i % 3 == 0:
                fake.order(i)['trang_thai'] = 'huy'
    finally:
        stop.set()
        t.join()
    assert not errors


def test_pin_written_before_the_state_change():
    """R28.3: the web reloads the PIN on the orders event, so order_secrets comes first."""
    sync, fake, bridge, core, clock, _ = make(verify=True)
    fake.add_order(5)
    take(sync, 5)
    sync.step()
    calls = [u for m, u, j in fake.calls if m in ('POST', 'PATCH')]
    sec = next(i for i, u in enumerate(calls) if 'order_secrets' in u)
    first_state = next(i for i, (m, u, j) in enumerate(
        (x for x in fake.calls if x[0] in ('POST', 'PATCH')))
        if 'orders?id=eq.5' in u and j and 'trang_thai' in j)
    assert sec < first_state


def test_cancel_while_link_unwritten_cancels_core():
    """R28.3: link write failed, the customer cancels before the retry: core cancels too."""
    sync, fake, bridge, core, clock, logs = make()
    fake.add_order(7, 'A', 'B')
    real = fake.patch

    def no_link(url, json=None, headers=None, timeout=None):
        if json and 'delivery_id' in json:
            return Resp(409, {'message': 'mạng lỗi'})
        return real(url, json=json, headers=headers, timeout=timeout)

    fake.patch = no_link
    take(sync, 7)
    did = core.active
    assert did and fake.order(7)['delivery_id'] is None
    fake.order(7)['trang_thai'] = 'huy'
    clock.t += 60
    sync.step()
    assert core.orders[did].state == c.CANCELLED and 7 not in sync._links


def test_says_when_the_cloud_holds_new_orders_back():
    sync, fake = make()[:2]
    fake.tables['settings'][0]['tu_duyet'] = False
    fake.add_order(1, state='cho_duyet')
    assert sync.step() and sync.status()['pending'] == []
    assert 'tu_duyet' in sync.status()['warning'] and sync.status()['online']
    fake.tables['settings'][0]['tu_duyet'] = True
    sync._settings_at = None               # 30 s later
    sync.step()
    assert sync.status()['warning'] is None


def test_unexpected_error_shows_on_the_web():
    import threading
    sync = make()[0]
    stop = threading.Event()
    sync.log = lambda text: stop.set()

    def broken():
        raise KeyError('x')
    sync.step = broken
    sync.online = True
    cloud.run_forever(sync, stop, period=0)
    assert not sync.status()['online'] and 'x' in sync.status()['error']
