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
                    voice_policy=c.VOICE_ONLY, people=['Hùng', 'Lan', 'Đức Anh'])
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


# ----- recipient and face -----

def test_person_names_match_without_accents_or_honorific(mm):
    assert mm.match_person('anh Hùng') == 'Hùng'
    assert mm.match_person('hung') == 'Hùng'
    assert mm.match_person('Đức Anh') == 'Đức Anh'
    assert mm.match_person('chị lan') == 'Lan'
    assert mm.match_person('Minh') is None


def to_dropoff(mm, recipient='Hùng'):
    voice(mm, 'CREATE_DELIVERY', 'A', 'B', recipient=recipient)
    nav_done(mm)
    voice(mm, 'CONFIRM_LOADED')
    nav_done(mm)
    return active(mm)


def test_recipient_must_show_their_face_before_taking_the_goods(mm, clock):
    o = to_dropoff(mm)
    assert o.recipient == 'Hùng' and o.face_required and not o.face_ok
    assert 'Mời Hùng cúi xuống nhìn vào camera' in said(mm)
    assert hmi.camera_mode(mm.snapshot()) == 'face'
    r = voice(mm, 'CONFIRM_UNLOADED')
    assert r['decision'] == c.REJECTED and 'Chưa xác minh' in r['reason']
    assert o.state == c.WAIT_UNLOADING
    said(mm)
    mm.on_face({'name': 'Hùng', 'score': 0.6})
    assert not o.face_ok                                  # twice in a row
    mm.on_face({'name': 'Hùng', 'score': 0.62})
    assert o.face_ok and 'Xin chào Hùng' in said(mm)
    assert hmi.camera_mode(mm.snapshot()) == 'gesture'
    assert voice(mm, 'CONFIRM_UNLOADED')['decision'] == c.ACCEPTED
    assert o.state == c.COMPLETED


def test_someone_else_is_told_and_cannot_confirm(mm, clock):
    o = to_dropoff(mm)
    said(mm)
    for _ in range(3):
        mm.on_face({'name': 'Lan', 'score': 0.7})
    assert said(mm) == ''                                 # just arrived: a moment first
    clock.t += 3
    for _ in range(3):
        mm.on_face({'name': 'Lan', 'score': 0.7})
    assert 'giao cho Hùng, không phải Lan' in said(mm)
    mm.on_face({'name': 'Hùng', 'score': 0.6})
    mm.on_face({'name': None, 'score': 0.1})              # broken streak
    mm.on_face({'name': 'Hùng', 'score': 0.6})
    assert not o.face_ok
    r = mm.handle({'intent': 'CONFIRM_UNLOADED'}, Actor('cử chỉ tay', c.SYSTEM, 'GESTURE'))
    assert r['decision'] == c.REJECTED


def test_admin_on_the_web_can_hand_over_without_the_face(mm):
    o = to_dropoff(mm)
    assert mm.handle({'intent': 'CONFIRM_UNLOADED'}, AN)['decision'] == c.REJECTED
    assert mm.handle({'intent': 'CONFIRM_UNLOADED'}, ADMIN)['decision'] == c.ACCEPTED
    assert o.state == c.COMPLETED
    assert any('xác nhận thay' in text for _, text in o.history)


def test_auto_confirm_waits_for_the_face(clock):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t',
                     voice_policy=c.VOICE_ONLY, people=['Hùng'], auto_confirm_s=5)
    o = to_dropoff(mm)
    clock.t += 30
    mm.tick()
    assert o.state == c.WAIT_UNLOADING
    mm.on_face({'name': 'Hùng', 'score': 0.6})
    mm.on_face({'name': 'Hùng', 'score': 0.6})
    clock.t += 6
    mm.tick()
    assert o.state == c.COMPLETED


def test_recipient_without_face_data_is_not_checked(mm):
    o = to_dropoff(mm, recipient='Minh')
    assert o.recipient == 'Minh' and not o.face_required
    assert voice(mm, 'CONFIRM_UNLOADED')['decision'] == c.ACCEPTED


def test_face_check_off(clock):
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t',
                     voice_policy=c.VOICE_ONLY, people=['Hùng'], face_verify=False)
    o = to_dropoff(mm)
    assert not o.face_required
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
