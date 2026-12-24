"""voice_policy 'voice': ordering only by voice, and the recipient's face at the drop-off."""

import pytest

from mission_manager import core as c
from mission_manager import hmi
from mission_manager.core import Actor, MissionCore

ADMIN = Actor('admin', c.ADMIN)
AN = Actor('an', c.OPERATOR)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def mm(clock):
    m = MissionCore({'A': True, 'B': True, 'C': True}, clock=clock, session='t',
                    voice_policy=c.VOICE_ONLY)
    return m


_n = [0]


def voice(mm, intent, src=None, dst=None, confirm=False, recipient=None, text=''):
    _n[0] += 1
    return mm.handle_voice({'request_id': f'v{_n[0]}', 'intent': intent,
                            'source_station': src, 'destination_station': dst,
                            'needs_confirm': confirm, 'recipient': recipient, 'text': text})


def nav_done(mm):
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'SUCCEEDED'})


def active(mm):
    return mm.orders[mm.active]


def said(mm):
    out, mm.speech = list(mm.speech), []
    return ' | '.join(out)


def test_clear_order_starts_at_once_without_the_web(mm):
    r = voice(mm, 'CREATE_DELIVERY', 'A', 'B')
    assert r['decision'] == c.ACCEPTED and mm.active
    assert active(mm).state == c.TO_PICKUP
    assert not mm.voice_requests                    # nothing waits on the web
    assert 'Đã nhận đơn từ trạm A tới trạm B' in said(mm)


def test_unsure_order_is_asked_back_and_yes_starts_it(mm):
    r = voice(mm, 'CREATE_DELIVERY', 'A', 'C', confirm=True)
    assert r['status'] == 'ASKING' and mm.active is None
    assert said(mm) == 'Lấy hàng ở trạm A, giao tới trạm C, đúng không?'
    r = voice(mm, 'YES')
    assert r['decision'] == c.ACCEPTED and active(mm).destination == 'C'
    assert mm.voice_question is None


def test_no_drops_the_question(mm):
    voice(mm, 'CREATE_DELIVERY', 'A', 'C', confirm=True)
    said(mm)
    r = voice(mm, 'NO')
    assert r['decision'] == c.REJECTED and mm.active is None and mm.voice_question is None
    assert 'Mời nói lại' in said(mm)


def test_question_expires(mm, clock):
    voice(mm, 'CREATE_DELIVERY', 'A', 'C', confirm=True)
    clock.t += c.VOICE_ANSWER_S + 1
    r = voice(mm, 'YES')
    assert r['decision'] == c.INVALID and mm.active is None


def test_missing_pickup_is_asked_and_the_next_station_fills_it(mm):
    r = voice(mm, 'CREATE_DELIVERY', None, 'B', recipient='Lan')
    assert r['status'] == 'ASKING'
    assert said(mm) == 'Giao tới trạm B. Lấy hàng ở trạm nào?'
    r = voice(mm, 'CREATE_DELIVERY', None, 'A')         # "trạm A"
    assert r['decision'] == c.ACCEPTED
    o = active(mm)
    assert (o.source, o.destination, o.recipient) == ('A', 'B', 'Lan')


def test_goods_confirmed_by_voice_and_by_yes(mm):
    voice(mm, 'CREATE_DELIVERY', 'A', 'B')
    nav_done(mm)
    assert active(mm).state == c.WAIT_LOADING
    r = voice(mm, 'CONFIRM_LOADED')
    assert r['decision'] == c.ACCEPTED and active(mm).state == c.TO_DROPOFF
    nav_done(mm)
    r = voice(mm, 'YES')                                 # "xong rồi"
    assert r['decision'] == c.ACCEPTED and r['confirmed'] == 'CONFIRM_UNLOADED'
    assert mm.orders['order-t-001'].state == c.COMPLETED


def test_yes_with_nothing_to_confirm(mm):
    assert voice(mm, 'YES')['decision'] == c.INVALID
    assert voice(mm, 'NO')['decision'] == c.INVALID


def test_stop_and_cancel_still_work(mm):
    voice(mm, 'CREATE_DELIVERY', 'A', 'B')
    assert voice(mm, 'PAUSE')['decision'] == c.ACCEPTED
    assert active(mm).state == c.PAUSED
    assert voice(mm, 'CANCEL')['decision'] == c.ACCEPTED


def test_unknown_sentence_is_answered(mm):
    r = voice(mm, 'UNKNOWN', text='hôm nay trời đẹp')
    assert r['decision'] == c.INVALID and 'chưa hiểu' in said(mm)


# ----- recipient and the order's code (QR / PIN) -----

def to_dropoff(mm, recipient='Hùng'):
    voice(mm, 'CREATE_DELIVERY', 'A', 'B', recipient=recipient)
    nav_done(mm)
    voice(mm, 'CONFIRM_LOADED')
    nav_done(mm)
    return active(mm)


@pytest.fixture
def vm(clock):
    return MissionCore({'A': True, 'B': True, 'C': True}, clock=clock, session='t',
                       voice_policy=c.VOICE_ONLY, verify_recipient=True)


def test_every_order_gets_a_pin_and_a_qr(vm):
    voice(vm, 'CREATE_DELIVERY', 'A', 'B', recipient='Hùng')
    o = active(vm)
    assert o.verify_required and not o.verified
    assert len(o.pin) == 4 and o.pin.isdigit()
    assert o.qr_text == f'TB4:{o.delivery_id}:{o.pin}'
    assert f'Mã nhận hàng là {" ".join(o.pin)}.' in said(vm)
    assert o.status()['recipient'] == 'Hùng'


def test_goods_only_after_the_right_qr(vm):
    o = to_dropoff(vm)
    assert 'đưa mã QR' in said(vm)
    assert hmi.camera_mode(vm.snapshot()) == 'qr'
    r = voice(vm, 'CONFIRM_UNLOADED')
    assert r['decision'] == c.REJECTED and 'Chưa xác thực' in r['reason']
    vm.on_qr({'text': 'TB4:order-other-001:1111'})
    assert not o.verified and said(vm).endswith('Mã đơn không khớp.')
    vm.on_qr({'text': o.qr_text})
    assert o.verified and 'Xác thực thành công' in said(vm)
    assert hmi.camera_mode(vm.snapshot()) == 'gesture'
    assert voice(vm, 'CONFIRM_UNLOADED')['decision'] == c.ACCEPTED
    assert o.state == c.COMPLETED


def test_wrong_qr_said_at_most_every_few_seconds(vm, clock):
    to_dropoff(vm)
    said(vm)
    for _ in range(3):
        vm.on_qr({'text': 'xyz'})
    assert said(vm) == 'Mã đơn không khớp.'
    clock.t += 7
    vm.on_qr({'text': 'xyz'})
    assert said(vm) == 'Mã đơn không khớp.'


def test_pin_by_voice_and_web(vm):
    o = to_dropoff(vm)
    r = vm.handle_voice({'request_id': 'p1', 'intent': 'VERIFY_PIN', 'pin': '0000'
                         if o.pin != '0000' else '1111'})
    assert r['decision'] == c.REJECTED and not o.verified
    r = vm.verify_pin(o.delivery_id, o.pin, Actor('lan', c.VIEWER, 'WEB'))
    assert r['decision'] == c.ACCEPTED and o.verified


def test_too_many_wrong_pins_lock(vm, clock):
    o = to_dropoff(vm)
    wrong = '0000' if o.pin != '0000' else '1111'
    for _ in range(5):
        vm.verify_pin(o.delivery_id, wrong, AN)
    r = vm.verify_pin(o.delivery_id, o.pin, AN)
    assert r['decision'] == c.REJECTED and 'quá nhiều' in r['reason']
    clock.t += 61
    assert vm.verify_pin(o.delivery_id, o.pin, AN)['decision'] == c.ACCEPTED


def test_pin_only_at_the_drop_off(vm):
    voice(vm, 'CREATE_DELIVERY', 'A', 'B')
    o = active(vm)
    assert vm.verify_pin(o.delivery_id, o.pin, AN)['decision'] == c.REJECTED
    assert not o.verified


def test_admin_on_the_web_can_hand_over_without_the_code(vm):
    o = to_dropoff(vm)
    assert vm.handle({'intent': 'CONFIRM_UNLOADED'}, AN)['decision'] == c.REJECTED
    assert vm.handle({'intent': 'CONFIRM_UNLOADED'}, ADMIN)['decision'] == c.ACCEPTED
    assert any('xác nhận thay' in text for _, text in o.history)


def test_auto_confirm_waits_for_the_code(clock):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t',
                     voice_policy=c.VOICE_ONLY, verify_recipient=True, auto_confirm_s=5)
    o = to_dropoff(mm)
    clock.t += 30
    mm.tick()
    assert o.state == c.WAIT_UNLOADING
    mm.on_qr({'text': o.qr_text})
    clock.t += 6
    mm.tick()
    assert o.state == c.COMPLETED


def test_someone_at_the_tray_without_the_code_is_reminded(vm, clock):
    to_dropoff(vm)
    said(vm)
    near = {'healthy': True, 'persons': [{'distance_m': 0.45, 'bearing_deg': 0.0,
                                          'approaching': False}]}
    vm.on_persons(near)
    vm.tick()
    clock.t += 11
    vm.on_persons(near)
    vm.tick()
    clock.t += 3.5
    vm.on_persons(near)
    vm.tick()
    assert 'Chưa xác thực' in said(vm)


def test_without_verify_nothing_changes(mm):
    o = to_dropoff(mm)
    assert not o.verify_required and o.pin is None and o.qr_text is None
    assert voice(mm, 'CONFIRM_UNLOADED')['decision'] == c.ACCEPTED


def test_other_policies_unchanged(clock):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t',
                     voice_policy=c.VOICE_TRUST)
    r = mm.handle_voice({'request_id': 'x1', 'intent': 'CREATE_DELIVERY',
                         'source_station': 'A', 'destination_station': 'B',
                         'needs_confirm': True})
    assert r.get('status') == 'NEEDS_CONFIRMATION' and mm.voice_requests
    r = mm.handle_voice({'request_id': 'x2', 'intent': 'CONFIRM_UNLOADED'})
    assert r['decision'] == c.INVALID                     # not a voice command there


def test_wrong_pins_of_an_earlier_order_do_not_carry_over(vm, clock):
    o = to_dropoff(vm)
    wrong = '0000' if o.pin != '0000' else '1111'
    for _ in range(5):
        vm.verify_pin(o.delivery_id, wrong, AN)                    # locked now
    vm.handle({'intent': 'CANCEL'}, ADMIN)
    o2 = to_dropoff(vm)
    assert vm.verify_pin(o2.delivery_id, o2.pin, AN)['decision'] == c.ACCEPTED


@pytest.mark.parametrize('policy', [c.VOICE_CONFIRM, c.VOICE_TRUST])
def test_refused_confirmation_is_said_out_loud(clock, policy):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t', voice_policy=policy)
    voice(mm, 'YES')
    assert said(mm) == ''                       # nothing waits: a stray "xác nhận" is ignored
    mm.handle({'request_id': 'o1', 'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, ADMIN)
    nav_done(mm)
    assert active(mm).state == c.WAIT_LOADING
    said(mm)
    for intent in ('YES', 'CONFIRM_LOADED'):
        assert voice(mm, intent)['decision'] == c.REJECTED
        assert 'bấm xác nhận trên màn hình' in said(mm)
    assert active(mm).state == c.WAIT_LOADING
