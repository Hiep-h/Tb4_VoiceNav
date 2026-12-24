"""Round 24: button 3 at the pickup checks the goods for things not allowed."""

import pytest

from mission_manager import core as c
from mission_manager import hmi
from mission_manager.core import Actor, MissionCore

AN = Actor('an', c.OPERATOR)
BOSS = Actor('boss', c.ADMIN)
HMI = Actor('nút trên robot', c.SYSTEM, 'HMI')
VOICE = Actor('giọng nói', c.SYSTEM, 'VOICE')


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


def make(clock, **kw):
    return MissionCore({'A': True, 'B': True}, clock=clock, session='t', inspect_item=True,
                       **kw)


def at_pickup(mm):
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, AN)
    o = mm.orders[mm.active]
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'SUCCEEDED'})
    assert o.state == c.WAIT_LOADING and o.inspect_required and not o.inspected
    assert 'Mời bấm nút 3 rồi đưa hàng trước camera' in mm.speech[-1]
    mm.pop_outbox()
    return o


def press3(mm, o):
    req = hmi.robot_request('confirm', o.status(), False)
    return req, mm.handle(req, HMI)


def check_id(mm):
    sent = [x for x in mm.pop_outbox() if x.get('action') == 'ITEM_CHECK']
    assert len(sent) == 1 and sent[0]['prepare_s'] == mm.inspect_prepare_s
    return sent[0]['request_id']


def test_button_3_checks_then_confirms(clock):
    mm = make(clock)
    o = at_pickup(mm)
    assert 'KIEM TRA HANG' in hmi.lines_for(mm.snapshot(), clock.t)
    req, r = press3(mm, o)
    assert req['intent'] == 'INSPECT_ITEM' and r['decision'] == c.ACCEPTED
    assert mm.speech[-1] == 'Mời đưa hàng trước camera.'           # round 26
    assert 'Chup sau 2s...' in hmi.lines_for(mm.snapshot(), clock.t)
    clock.t += 2.1
    assert 'DANG KIEM TRA...' in hmi.lines_for(mm.snapshot(), clock.t)
    rid = check_id(mm)
    mm.on_item_check({'request_id': rid, 'action': 'check', 'ok': True, 'found': []})
    assert o.inspected and 'Hàng hợp lệ' in mm.speech[-1]
    req, r = press3(mm, o)                                    # second press: go
    assert req['intent'] == 'CONFIRM_LOADED' and r['decision'] == c.ACCEPTED
    assert o.state == c.TO_DROPOFF and o.status()['inspected']


def test_banned_item_refused_and_rescan(clock):
    mm = make(clock)
    o = at_pickup(mm)
    press3(mm, o)
    rid = check_id(mm)
    mm.on_item_check({'request_id': rid, 'action': 'check', 'ok': False,
                      'found': [{'name': 'dao', 'source': 'coco', 'score': 0.8, 'frames': 3}]})
    assert not o.inspected and o.state == c.WAIT_LOADING
    assert mm.speech[-1] == ('Phát hiện vật không được phép giao: dao. '
                             'Robot từ chối nhận hàng.')
    lines = hmi.lines_for(mm.snapshot(), clock.t)
    assert 'KHONG DUOC GIAO!' in lines and 'dao' in lines
    req, _ = press3(mm, o)
    assert req['intent'] == 'INSPECT_ITEM'                    # press 3 again: scan again
    rid = check_id(mm)
    mm.on_item_check({'request_id': 'cu', 'ok': True})        # an old answer: ignored
    assert not o.inspected
    mm.on_item_check({'request_id': rid, 'action': 'check', 'ok': True, 'found': []})
    assert o.inspected


def test_nothing_held_up_is_not_allowed_goods(clock):
    mm = make(clock)
    o = at_pickup(mm)
    press3(mm, o)
    mm.on_item_check({'request_id': check_id(mm), 'action': 'check', 'ok': False,
                      'found': [], 'seen': False})
    assert not o.inspected and 'Chưa thấy hàng' in mm.speech[-1]
    assert 'CHUA THAY HANG' in hmi.lines_for(mm.snapshot(), clock.t)
    _, r = press3(mm, o)
    assert r['decision'] == c.ACCEPTED


def test_confirm_blocked_until_inspected_except_admin(clock):
    mm = make(clock)
    o = at_pickup(mm)
    r = mm.handle({'intent': 'CONFIRM_LOADED'}, VOICE)        # "đã bỏ hàng lên"
    assert r['decision'] == c.REJECTED and o.state == c.WAIT_LOADING
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, AN)['decision'] == c.REJECTED
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, BOSS)['decision'] == c.ACCEPTED
    assert o.state == c.TO_DROPOFF
    assert any('chưa kiểm tra hàng' in t for _, t in o.history)


def test_auto_confirm_waits_for_inspection(clock):
    mm = make(clock, auto_confirm_s=5)
    o = at_pickup(mm)
    clock.t += 30
    mm.tick()
    assert o.state == c.WAIT_LOADING


def test_no_answer_is_an_error_not_a_hang(clock):
    mm = make(clock)
    o = at_pickup(mm)
    press3(mm, o)
    check_id(mm)
    clock.t += 7
    mm.tick()
    assert mm.snapshot()['inspecting']                        # first YOLO load (R24.6)
    clock.t += 14                                             # 21 s > 20 s
    mm.tick()
    assert not mm.snapshot()['inspecting']
    assert 'camera không trả lời' in mm.speech[-1]
    assert 'KIEM TRA HANG' in hmi.lines_for(mm.snapshot(), clock.t)
    req, r = press3(mm, o)
    assert r['decision'] == c.ACCEPTED


def test_camera_on_demand_needs_inspection_first(clock):
    mm = make(clock, camera_on_demand=True)
    o = at_pickup(mm)
    req = hmi.robot_request('toggle', o.status(), False, camera_on_demand=True)
    assert req['intent'] == 'CAMERA_ON'
    assert mm.handle(req, HMI)['decision'] == c.REJECTED
    press3(mm, o)
    mm.on_item_check({'request_id': check_id(mm), 'action': 'check', 'ok': True})
    assert 'nút 4' in mm.speech[-1]
    assert mm.handle(req, HMI)['decision'] == c.ACCEPTED


def test_off_by_default(clock):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t')
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, AN)
    o = mm.orders[mm.active]
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'SUCCEEDED'})
    assert not o.inspect_required
    assert hmi.robot_request('confirm', o.status(), False)['intent'] == 'CONFIRM_LOADED'


def test_cancel_during_check_frees_the_next_order(clock):
    mm = make(clock)
    o = at_pickup(mm)
    press3(mm, o)
    check_id(mm)
    mm.handle({'intent': 'CANCEL', 'delivery_id': o.delivery_id}, AN)
    assert not mm.snapshot()['inspecting']                    # R24.6
    o2 = at_pickup(mm)
    _, r = press3(mm, o2)
    assert r['decision'] == c.ACCEPTED
