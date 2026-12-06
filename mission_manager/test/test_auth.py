import pytest

from mission_manager.auth import (AuthError, LoginLimiter, Sessions, Store, hash_password,
                                  verify_password)
from mission_manager.core import Actor


@pytest.fixture
def store():
    return Store(':memory:')


def test_password_hash_roundtrip_and_salt():
    a, b = hash_password('secret1', 1000), hash_password('secret1', 1000)
    assert a != b and 'secret1' not in a
    assert verify_password('secret1', a) and not verify_password('secret2', a)
    assert not verify_password('x', 'garbage')


def test_first_run_creates_admin(store):
    pw = store.ensure_admin()
    assert pw and store.check_login('admin', pw) == 'admin'
    assert store.ensure_admin() is None


def test_login_checks_password_and_ignores_case_of_name(store):
    store.add_user('An', 'matkhau1', 'operator')
    assert store.check_login('an', 'matkhau1') == 'operator'
    assert store.check_login(' AN ', 'matkhau1') == 'operator'
    assert store.check_login('an', 'sai') is None
    assert store.check_login('ai', 'matkhau1') is None


@pytest.mark.parametrize('name,pw,role', [
    ('x', 'matkhau1', 'operator'), ('nguyễn', 'matkhau1', 'operator'),
    ('binh', '123', 'operator'), ('binh', 'matkhau1', 'boss')])
def test_bad_accounts_are_refused(store, name, pw, role):
    with pytest.raises(AuthError):
        store.add_user(name, pw, role)


def test_duplicate_user(store):
    store.add_user('an', 'matkhau1', 'viewer')
    with pytest.raises(AuthError):
        store.add_user('an', 'matkhau2', 'viewer')


def test_last_admin_is_protected(store):
    store.ensure_admin('matkhau1')
    with pytest.raises(AuthError):
        store.delete_user('admin')
    with pytest.raises(AuthError):
        store.set_role('admin', 'viewer')
    store.add_user('boss', 'matkhau1', 'admin')
    store.set_role('admin', 'viewer')
    assert store.get_user('admin')['role'] == 'viewer'


def test_change_password_and_delete(store):
    store.add_user('an', 'matkhau1', 'operator')
    store.set_password('an', 'moimoi12')
    assert store.check_login('an', 'moimoi12') == 'operator'
    store.delete_user('an')
    assert store.list_users() == []
    with pytest.raises(AuthError):
        store.delete_user('an')


def test_history_and_audit(store):
    store.save_order({'delivery_id': 'o1', 'state': 'PENDING', 'updated_at': 1.0})
    store.save_order({'delivery_id': 'o1', 'state': 'COMPLETED', 'updated_at': 2.0})
    assert [o['state'] for o in store.orders()] == ['COMPLETED']
    store.audit(Actor('an', 'operator'), {'intent': 'PAUSE'},
                {'request_id': 'r1', 'decision': 'ACCEPTED', 'reason': 'ok'})
    log = store.audit_log()
    assert log[0]['username'] == 'an' and log[0]['intent'] == 'PAUSE'


def test_sessions_expire_and_extend():
    t = [0.0]
    s = Sessions(ttl_s=10, clock=lambda: t[0])
    tok = s.create('an', 'operator')
    t[0] = 9
    assert s.get(tok) == ('an', 'operator')
    t[0] = 18                       # extended at 9
    assert s.get(tok)
    t[0] = 40
    assert s.get(tok) is None
    assert s.get('') is None and s.get('nope') is None


def test_drop_user_logs_out_everywhere():
    s = Sessions()
    a, b, c = s.create('an', 'operator'), s.create('an', 'operator'), s.create('binh', 'viewer')
    s.drop_user('an', keep=b)
    assert s.get(a) is None and s.get(b) and s.get(c)


def test_login_limiter():
    t = [0.0]
    lim = LoginLimiter(attempts=3, window_s=60, clock=lambda: t[0])
    for _ in range(3):
        assert lim.blocked_for('an') == 0
        lim.failed('an')
    assert lim.blocked_for('an') > 0
    t[0] = 61
    assert lim.blocked_for('an') == 0


# ----- review 05/12 -----

def test_sessions_have_an_absolute_limit():
    t = [0.0]
    s = Sessions(ttl_s=100, max_age_s=250, clock=lambda: t[0])
    tok = s.create('an', 'operator')
    for _ in range(4):                 # a tab polling all the time keeps extending it...
        t[0] += 60
        assert s.get(tok)
    t[0] += 60                         # ...but not past max_age_s
    assert s.get(tok) is None


def test_first_password_file_is_removed_after_change(tmp_path):
    st = Store(str(tmp_path / 'mission.db'))
    pw = st.ensure_admin()
    note = st.first_password_file()
    open(note, 'w').write(pw)
    st.set_password('ADMIN', 'moi-mat-khau')          # any case
    assert not (tmp_path / 'admin_password.txt').exists()
    assert st.check_login('admin', 'moi-mat-khau') == 'admin'
    assert oct((tmp_path / 'mission.db').stat().st_mode)[-3:] == '600'


def test_too_long_password_is_refused(store):
    with pytest.raises(AuthError):
        store.add_user('dai', 'x' * 500, 'viewer')
    assert store.check_login('admin', 'x' * 100000) is None


def test_limiter_forgets_old_keys():
    t = [0.0]
    lim = LoginLimiter(attempts=2, window_s=10, clock=lambda: t[0])
    for i in range(1100):
        lim.failed(('ip', str(i)))
    t[0] += 11
    lim.blocked_for(('ip', 'x'))
    assert len(lim._fails) == 0


def test_set_role_keeps_one_admin_and_checks_the_name(store):
    with pytest.raises(AuthError):
        store.set_role('admin', 'viewer')
    with pytest.raises(AuthError):
        store.set_role('khong-co', 'viewer')
