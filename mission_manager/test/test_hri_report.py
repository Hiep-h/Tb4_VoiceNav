from unittest import mock

from mission_manager import hri_report
from mission_manager.auth import Store
from mission_manager.core import Actor


def order(did, arrive_pick, arrive_drop):
    return {'delivery_id': did, 'state': 'COMPLETED', 'updated_at': arrive_drop + 30,
            'history': [{'t': arrive_pick - 20, 'text': 'Đã nhận đơn'},
                        {'t': arrive_pick, 'text': 'Đã tới trạm A, chờ bỏ hàng lên'},
                        {'t': arrive_drop, 'text': 'Đã tới trạm B, chờ nhận hàng'}]}


def confirm(store, t, intent, did, channel, decision='ACCEPTED'):
    with mock.patch('mission_manager.auth.time.time', return_value=t):
        store.audit(Actor('u', 'operator', channel), {'intent': intent},
                    {'request_id': 'r', 'decision': decision, 'reason': '', 'delivery_id': did})


def test_wait_per_channel_from_the_real_database(tmp_path, capsys):
    db = str(tmp_path / 'mission.db')
    store = Store(db)
    store.save_order(order('d1', 1000.0, 1100.0))
    store.save_order(order('d2', 2000.0, 2100.0))
    confirm(store, 1004.0, 'CONFIRM_LOADED', 'd1', 'GESTURE')
    confirm(store, 1112.0, 'CONFIRM_UNLOADED', 'd1', 'WEB')
    confirm(store, 2006.0, 'CONFIRM_LOADED', 'd2', 'GESTURE')
    confirm(store, 2101.0, 'CONFIRM_UNLOADED', 'd2', 'HMI', decision='REJECTED')
    confirm(store, 2103.0, 'CONFIRM_UNLOADED', 'd2', 'HMI')
    items = hri_report.waits(*hri_report.load(db))
    got = sorted((i['delivery_id'], i['step'], i['channel'], i['wait_s']) for i in items)
    assert got == [('d1', 'CONFIRM_LOADED', 'GESTURE', 4.0),
                   ('d1', 'CONFIRM_UNLOADED', 'WEB', 12.0),
                   ('d2', 'CONFIRM_LOADED', 'GESTURE', 6.0),
                   ('d2', 'CONFIRM_UNLOADED', 'HMI', 3.0)]      # the rejected press is not
    s = hri_report.summary(items)
    assert s['GESTURE'] == (2, 5.0, 5.0, 4.0, 6.0)
    assert hri_report.main(['--db', db, '--csv', str(tmp_path / 'x.csv')]) == 0
    assert '| GESTURE | 2 | 5.0 |' in capsys.readouterr().out


def test_voice_approved_on_the_web_counts_as_its_intent():
    orders = [order('d1', 10.0, 50.0)]
    rows = [{'t': 15.0, 'intent': 'CONFIRM_LOADED (duyệt)', 'decision': 'ACCEPTED',
             'channel': 'WEB', 'username': 'a', 'delivery_id': 'd1'}]
    assert hri_report.waits(orders, rows)[0]['wait_s'] == 5.0


def test_missing_database(tmp_path):
    assert hri_report.main(['--db', str(tmp_path / 'none.db')]) == 1
