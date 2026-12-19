"""schema.sql on a plain Postgres with the Supabase stub: triggers, RLS, column grants.

Runs only where `psql` reaches a local Postgres as superuser (skipped in CI):
    runuser -u postgres -- true && python3 -m pytest -q cloud/tests
The same checks against the real Supabase project: cloud/tools/rls_check.py.
"""

import os
import shutil
import subprocess
import uuid

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(HERE, '..', 'supabase', 'schema.sql')
STUB = os.path.join(HERE, 'supabase_stub.sql')


def _psql_cmd():
    if os.geteuid() == 0 and shutil.which('runuser'):
        return ['runuser', '-u', 'postgres', '--', 'psql']
    return ['psql']


def _run(db, sql, uid=None):
    """-> (ok, output). uid: act as that Supabase user (role authenticated)."""
    if uid is not None:
        sql = (f"set role authenticated; set request.jwt.claim.sub = '{uid}';\n" + sql)
    p = subprocess.run(_psql_cmd() + ['-X', '-q', '-t', '-A', '-v', 'ON_ERROR_STOP=1',
                                      '-d', db, '-c', sql],
                       capture_output=True, text=True, timeout=30)
    return p.returncode == 0, (p.stdout + p.stderr).strip()


def _available():
    if not shutil.which('psql'):
        return False
    try:
        ok, _ = _run('postgres', 'select 1')
    except (OSError, subprocess.SubprocessError):
        return False
    return ok


pytestmark = pytest.mark.skipif(not _available(), reason='không có Postgres cục bộ')


@pytest.fixture(scope='module')
def db():
    name = 'tb4_cloud_' + uuid.uuid4().hex[:8]
    assert _run('postgres', f'create database {name}')[0]
    try:
        for f in (STUB, SCHEMA):
            p = subprocess.run(_psql_cmd() + ['-X', '-q', '-v', 'ON_ERROR_STOP=1', '-d', name],
                               stdin=open(f), capture_output=True, text=True, timeout=60)
            assert p.returncode == 0, p.stderr
        yield name
    finally:
        _run('postgres', f'drop database if exists {name} with (force)')


def user(db, email, role=None):
    uid = str(uuid.uuid4())
    ok, out = _run(db, f"insert into auth.users(id, email) values ('{uid}', '{email}')")
    assert ok, out
    if role:
        assert _run(db, f"update profiles set vai_tro = '{role}' where id = '{uid}'")[0]
    return uid


@pytest.fixture(scope='module')
def people(db):
    p = {
        'a': user(db, 'a@x.vn'), 'b': user(db, 'b@x.vn'), 'op': user(db, 'op@x.vn', 'van_hanh'),
        'r1': user(db, 'r1@nhom.local', 'robot'), 'r2': user(db, 'r2@nhom.local', 'robot'),
    }
    assert _run(db, f"""insert into robots(id, ten, tai_khoan) values
        ('r1', 'Robot 1', '{p['r1']}'), ('r2', 'Robot 2', '{p['r2']}')""")[0]
    ok, out = _run(db, """insert into stations(id, ten, x, y, robot_id) values
        ('A', 'Phòng lab', 0, 0, 'r1'), ('B', 'Phòng 301', 5, 1, 'r1'),
        ('C', 'Thư viện', 9, 3, 'r1')""", p['r1'])
    assert ok, out
    return p


def order(db, uid, src='A', dst='B', email='b@x.vn'):
    ok, out = _run(db, f"""insert into orders(ten_nguoi_nhan, email_nguoi_nhan, tram_lay,
        tram_giao) values ('Bình', '{email}', '{src}', '{dst}')
        returning id, trang_thai, nguoi_nhan""", uid)
    return ok, out


def one(db, sql, uid=None):
    ok, out = _run(db, sql, uid)
    assert ok, out
    return out


def test_profile_created_and_role_fixed(db, people):
    assert one(db, f"select vai_tro from profiles where id = '{people['a']}'") == 'nguoi_dung'
    ok, _ = _run(db, f"update profiles set vai_tro = 'van_hanh' where id = '{people['a']}'",
                 people['a'])
    assert not ok                                           # no grant on vai_tro
    assert _run(db, f"update profiles set ten = 'An' where id = '{people['a']}'", people['a'])[0]


def test_order_flow_and_rls(db, people):
    a, b, op, r1, r2 = (people[k] for k in ('a', 'b', 'op', 'r1', 'r2'))
    ok, out = order(db, a)
    assert ok, out
    oid, st, rcpt = out.splitlines()[0].split('|')
    assert st == 'cho_duyet' and rcpt == b                  # recipient found by email
    assert one(db, f'select ten_nguoi_gui from orders where id = {oid}') == 'An'
    # who sees it
    assert one(db, 'select count(*) from orders', b) == '1'          # recipient
    assert one(db, 'select count(*) from orders', r2) == '0'         # other robot
    other = user(db, 'c@x.vn')
    assert one(db, 'select count(*) from orders', other) == '0'
    # customer cannot change status / robot directly
    assert not _run(db, f"update orders set trang_thai = 'da_xep' where id = {oid}", a)[0] \
        or one(db, f'select trang_thai from orders where id = {oid}') == 'cho_duyet'
    # robot cannot take it before approval
    assert one(db, "select count(*) from nhan_don_tiep('r1')", r1) == '0'
    # operator approves
    assert _run(db, f'select duyet_don({oid}, true)', op)[0]
    assert not _run(db, "select * from nhan_don_tiep('r1')", r2)[0]  # not its robot id
    got = one(db, "select id, trang_thai, robot_id from nhan_don_tiep('r1')", r1)
    assert got == f'{oid}|da_xep|r1'
    assert one(db, "select count(*) from nhan_don_tiep('r1')", r1) == '0'   # taken once
    # robot moves forward, may skip, never back
    assert _run(db, f"update orders set delivery_id = 'order-t-001', trang_thai = 'dang_toi_lay'"
                    f" where id = {oid}", r1)[0]
    assert not _run(db, f"update orders set delivery_id = 'x' where id = {oid}", r1)[0]
    assert _run(db, f"update orders set trang_thai = 'dang_giao', chi_tiet = 'Đang tránh người'"
                    f" where id = {oid}", r1)[0]
    assert not _run(db, f"update orders set trang_thai = 'cho_bo_hang' where id = {oid}", r1)[0]
    assert not _run(db, f"update orders set trang_thai = 'cho_nhan' where id = {oid}", r2)[0] \
        or one(db, f'select trang_thai from orders where id = {oid}') == 'dang_giao'
    # PIN: robot writes, only the sender reads (passes it on); recipient / operator do not
    assert _run(db, f"insert into order_secrets values ({oid}, '4829', 'TB4:order-t-001:4829')",
                r1)[0]
    assert one(db, 'select pin from order_secrets', a) == '4829'
    assert one(db, 'select count(*) from order_secrets', b) == '0'
    assert one(db, 'select count(*) from order_secrets', people['op']) == '0'
    assert one(db, 'select count(*) from order_secrets', other) == '0'
    assert one(db, 'select count(*) from order_secrets', r2) == '0'
    assert not _run(db, f"insert into order_secrets values ({oid}, '1111', 'x')", r2)[0]
    # customer can no longer cancel (picked up)
    assert not _run(db, f'select huy_don({oid})', a)[0]
    assert _run(db, f"update orders set trang_thai = 'da_giao' where id = {oid}", r1)[0]
    assert not _run(db, f"update orders set trang_thai = 'loi' where id = {oid}", op)[0]
    events = one(db, f'select trang_thai from order_events where order_id = {oid} order by id',
                 a).split()
    assert events == ['cho_duyet', 'da_xep', 'dang_toi_lay', 'dang_giao', 'da_giao']


def test_customer_cancel_and_limits(db, people):
    a = user(db, 'd@x.vn')
    ok, out = order(db, a, 'B', 'C', email='')
    assert ok, out
    oid = out.split('|')[0]
    assert out.split('|')[2] == ''                          # no recipient account
    assert _run(db, f'select huy_don({oid})', a)[0]
    assert one(db, f'select trang_thai, ly_do from orders where id = {oid}') == \
        'huy|Người gửi huỷ'
    assert not _run(db, f'select huy_don({oid})', a)[0]    # already over
    assert order(db, a)[0] and order(db, a)[0]
    ok, out = order(db, a)
    assert not ok and '2 đơn chưa xong' in out
    ok, out = order(db, a, 'A', 'A')
    assert not ok
    ok, out = order(db, people['r1'])
    assert not ok and 'không đặt đơn' in out                # robots do not order


def test_auto_approve_and_hidden_station(db, people):
    op = people['op']
    assert not _run(db, 'update settings set tu_duyet = true', people['a'])[0] \
        or one(db, 'select tu_duyet from settings') == 'f'
    assert _run(db, 'update settings set tu_duyet = true', op)[0]
    e = user(db, 'e@x.vn')
    ok, out = order(db, e, 'A', 'C')
    assert ok and out.split('|')[1] == 'da_xep'
    assert _run(db, "update stations set an = true where id = 'C'", people['r1'])[0]
    ok, out = order(db, e, 'A', 'C')
    assert not ok and 'tạm ẩn' in out
    assert _run(db, "update stations set an = false where id = 'C'", people['r1'])[0]
    assert _run(db, 'update settings set tu_duyet = false', op)[0]


def test_stations_only_from_robot(db, people):
    assert not _run(db, "insert into stations(id, ten, x, y, robot_id) values ('Z', 'z', 0, 0,"
                        " 'r1')", people['a'])[0]
    assert not _run(db, "insert into stations(id, ten, x, y, robot_id) values ('Z', 'z', 0, 0,"
                        " 'r1')", people['r2'])[0]
    _run(db, "update stations set x = 99 where id = 'A'", people['op'])
    assert one(db, "select x from stations where id = 'A'") == '0'


def test_robot_command_column(db, people):
    op, r1, r2, a = people['op'], people['r1'], people['r2'], people['a']
    assert _run(db, "update robots set lenh = 'dung_khan', trang_thai = 'roi' where id = 'r1'",
                op)[0]
    assert one(db, "select lenh, trang_thai from robots where id = 'r1'") == 'dung_khan|offline'
    assert _run(db, "update robots set trang_thai = 'dung_khan', pin = 80, lenh = null"
                    " where id = 'r1'", r1)[0]
    assert one(db, "select lenh, trang_thai, pin from robots where id = 'r1'") == '|dung_khan|80'
    assert not _run(db, "update robots set lenh = 'tiep_tuc' where id = 'r1'", r1)[0]
    _run(db, "update robots set pin = 1 where id = 'r1'", r2)
    _run(db, "update robots set lenh = 'dung_khan' where id = 'r1'", a)
    assert one(db, "select lenh, pin from robots where id = 'r1'") == '|80'
    assert not _run(db, "update robots set tai_khoan = null where id = 'r1'", r1)[0]


def test_anon_sees_nothing(db, people):
    ok, out = _run(db, 'set role anon; select count(*) from orders')
    assert not ok or out.endswith('0')


def test_robot_upserts_like_postgrest(db, people):
    """The bridge uses POST ... Prefer: resolution=merge-duplicates (INSERT ON CONFLICT).

    PostgREST puts EVERY sent column in DO UPDATE SET, the conflict key too (found on the
    real project 19/12: 403 'GRANT UPDATE ON stations'), so the SQL here does the same.
    """
    r1 = people['r1']
    assert _run(db, """insert into stations(id, ten, x, y, yaw, robot_id, an) values
        ('A', 'Phòng lab mới', 0.5, 0, 0, 'r1', false), ('D', 'Kho', 2, 2, 0, 'r1', false)
        on conflict (id) do update set id = excluded.id, robot_id = excluded.robot_id,
        ten = excluded.ten, x = excluded.x, y = excluded.y,
        yaw = excluded.yaw, an = excluded.an""", r1)[0]
    assert one(db, "select ten from stations where id = 'A'") == 'Phòng lab mới'
    assert _run(db, """insert into maps(robot_id, resolution, origin_x, origin_y, width, height,
        version, png_path) values ('r1', 0.05, -1, -2, 100, 80, 1, 'r1/map-1.png')
        on conflict (robot_id) do update set robot_id = excluded.robot_id,
        version = excluded.version""", r1)[0]
    assert not _run(db, """insert into maps(robot_id, resolution, origin_x, origin_y, width,
        height, version, png_path) values ('r1', 0.05, 0, 0, 1, 1, 9, 'x')
        on conflict (robot_id) do update set robot_id = excluded.robot_id,
        version = excluded.version""", people['r2'])[0]
    assert _run(db, "insert into storage.objects(bucket_id, name) values ('maps', 'r1/map-1.png')",
                r1)[0]
    assert not _run(db, "insert into storage.objects(bucket_id, name) values ('maps', 'r1/x.png')",
                    people['r2'])[0]
