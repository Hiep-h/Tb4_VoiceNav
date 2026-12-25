"""Camera off at the stations until button 4; right QR ends the order; back to the dock."""

import pytest

from mission_manager import core as c
from mission_manager import hmi
from mission_manager.core import Actor, MissionCore

AN = Actor('an', c.OPERATOR)
HMI = Actor('nút trên robot', c.SYSTEM, 'HMI')
GESTURE = Actor('cử chỉ tay', c.SYSTEM, 'GESTURE')


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def mm(clock):
    return MissionCore({'A': True, 'B': True, 'S': True}, clock=clock, session='t',
                       dock_station='S', verify_recipient=True, camera_on_demand=True,
                       complete_on_verify=True, dock_after_delivery=True)


def nav_done(mm):
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'SUCCEEDED'})


def snap_mode(mm):
    return hmi.camera_mode(mm.snapshot())


def test_whole_delivery_with_button_4(mm, clock):
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B', 'recipient': 'Lan'}, AN)
    o = mm.orders[mm.active]
    assert snap_mode(mm) == 'person'                    # camera on people all the way
    nav_done(mm)
    assert o.state == c.WAIT_LOADING and snap_mode(mm) == 'person'
    req = hmi.robot_request('toggle', o.status(), False, camera_on_demand=True)
    assert req == {'intent': 'CAMERA_ON', 'delivery_id': o.delivery_id}
    assert mm.handle(req, HMI)['decision'] == c.ACCEPTED
    assert snap_mode(mm) == 'gesture'
    assert 'giơ ngón cái' in mm.speech[-1]
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, GESTURE)['decision'] == c.ACCEPTED
    assert o.state == c.TO_DROPOFF and snap_mode(mm) == 'person'
    nav_done(mm)
    assert o.state == c.WAIT_UNLOADING and snap_mode(mm) == 'qr'    # no button needed
    lines = hmi.lines_for(mm.snapshot(), clock.t)
    assert 'Dua ma QR truoc' in lines
    mm.handle({'intent': 'CAMERA_ON', 'delivery_id': o.delivery_id}, HMI)
    assert snap_mode(mm) == 'qr' and 'mã QR' in mm.speech[-1]
    mm.on_qr({'text': o.qr_text})
    assert o.state == c.COMPLETED and not o.loaded      # the right code ends the order
    assert any('xác thực bằng mã QR' in t for _, t in o.history)
    assert 'về sạc sau 10 giây' in mm.speech[-1]
    mm.pop_outbox()
    mm.tick()
    assert mm.power['task'] is None                     # time to take the goods (R24.1)
    near = {'healthy': True, 'persons': [{'distance_m': 0.45, 'bearing_deg': 0.0,
                                          'approaching': False}]}
    clock.t += 11
    mm.on_persons(near)
    mm.tick()
    assert mm.power['task'] is None                     # someone in front (R24.2)
    mm.on_persons({'healthy': True, 'persons': []})
    clock.t += 2.5
    mm.on_persons({'healthy': True, 'persons': []})
    mm.tick()
    assert mm.power['task'] == 'TO_DOCK'                # and the robot goes home
    goals = [x for x in mm.pop_outbox() if x.get('station_id')]
    assert goals and goals[-1]['station_id'] == 'S'


def test_camera_on_expires_and_needs_the_station(mm, clock):
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, AN)
    o = mm.orders[mm.active]
    assert mm.handle({'intent': 'CAMERA_ON'}, HMI)['decision'] == c.REJECTED   # on the way
    nav_done(mm)
    mm.handle({'intent': 'CAMERA_ON'}, HMI)
    assert snap_mode(mm) == 'gesture'
    clock.t += c.CAMERA_ON_S + 1
    assert snap_mode(mm) == 'person'
    assert o.state == c.WAIT_LOADING


def test_pin_also_ends_the_order(mm):
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, AN)
    o = mm.orders[mm.active]
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    assert mm.verify_pin(o.delivery_id, o.pin, AN)['decision'] == c.ACCEPTED
    assert o.state == c.COMPLETED


def test_next_order_first_then_the_dock(mm):
    for dst in ('B', 'A'):
        mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A' if dst == 'B' else 'B',
                   'destination_station': dst}, AN)
    o = mm.orders[mm.active]
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    mm.on_qr({'text': o.qr_text})
    mm.tick()
    assert mm.power['task'] is None and mm.active and mm.active != o.delivery_id


def test_button_4_still_pauses_on_the_way():
    moving = {'delivery_id': 'd', 'state': 'TO_DROPOFF'}
    assert hmi.robot_request('toggle', moving, False, camera_on_demand=True)['intent'] == 'PAUSE'


def test_old_behaviour_when_off(clock):
    m = MissionCore({'A': True, 'B': True}, clock=clock, session='t')
    m.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
              'destination_station': 'B'}, AN)
    nav_done(m)
    assert hmi.camera_mode(m.snapshot()) == 'gesture'
    o = m.orders[m.active]
    assert hmi.robot_request('toggle', o.status(), False)['intent'] == 'PAUSE'


def test_screen_and_gestures_with_camera_on_demand(clock):                  # R24.3
    m = MissionCore({'A': True, 'B': True}, clock=clock, session='t', camera_on_demand=True,
                    auto_confirm_s=20)
    m.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
              'destination_station': 'B'}, AN)
    nav_done(m)
    lines = hmi.lines_for(m.snapshot(), clock.t)
    assert 'Xong: bam nut 4' in lines and any(x.startswith('Tu di sau') for x in lines)
    assert all(len(x) <= 18 for x in lines) and len(lines) <= 5
    m.handle({'intent': 'PAUSE'}, AN)
    snap = dict(m.snapshot(), paused_here=True)        # paused with ✋ at the robot
    assert hmi.camera_mode(snap) == 'gesture'          # so 👍 can lift it
    assert hmi.camera_mode(dict(snap, paused_here=False)) == 'person'


def test_robot_mic_opens_only_while_it_stands(mm, clock):
    def is_open():
        return hmi.mic_open(mm.snapshot())
    assert is_open()                                     # waiting for an order
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B', 'recipient': 'Lan'}, AN)
    o = mm.orders[mm.active]
    assert o.state == c.TO_PICKUP and not is_open()
    nav_done(mm)
    assert o.state == c.WAIT_LOADING and is_open()
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    assert o.state == c.TO_DROPOFF and not is_open()
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    assert is_open()


def test_robot_mic_on_the_way_to_the_dock(mm, clock):
    mm.power.update(task='TO_DOCK')
    assert not hmi.mic_open(mm.snapshot())
    mm.power.update(paused=True)                         # stopped on the way
    assert hmi.mic_open(mm.snapshot())


def at_dropoff(mm):
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    mm.speech.clear()
    return mm.orders[mm.active]


def test_qr_is_read_without_button_4_as_long_as_it_takes(mm, clock):
    o = at_dropoff(mm)
    clock.t += c.CAMERA_ON_S * 3
    assert snap_mode(mm) == 'qr'
    mm.on_qr({'text': o.qr_text})
    assert o.state == c.COMPLETED


@pytest.mark.parametrize('policy', ['confirm', 'trust', 'voice'])
@pytest.mark.parametrize('intent', ['VERIFY_PIN', 'UNKNOWN', 'CONFIRM_UNLOADED'])
def test_spoken_code_ends_the_order_in_any_sentence(mm, policy, intent):
    mm.voice_policy = policy
    o = at_dropoff(mm)
    out = mm.handle_voice({'request_id': 'v1', 'intent': intent, 'pin': o.pin, 'text': o.pin})
    assert out['decision'] == c.ACCEPTED and out['confirmed'] == 'VERIFY_PIN'
    assert o.state == c.COMPLETED and 'Xác thực thành công' in mm.speech[-1]


def test_wrong_or_unclear_code_is_said(mm):
    o = at_dropoff(mm)
    wrong = '1234' if o.pin != '1234' else '4321'
    mm.handle_voice({'request_id': 'v1', 'intent': 'UNKNOWN', 'pin': wrong, 'text': wrong})
    assert ' '.join(wrong) in mm.speech[-1] and mm.verify['wrong'] == 1
    mm.handle_voice({'request_id': 'v2', 'intent': 'UNKNOWN', 'text': '48'})
    assert 'chưa nghe rõ mã' in mm.speech[-1] and mm.verify['wrong'] == 1
    assert o.state == c.WAIT_UNLOADING


def test_code_while_paused_at_the_drop_off(mm):
    o = at_dropoff(mm)
    mm.handle({'intent': 'PAUSE'}, GESTURE)              # an open hand holding the phone
    assert o.state == c.PAUSED and snap_mode(mm) == 'qr'
    mm.on_qr({'text': o.qr_text})
    assert o.state == c.COMPLETED


def test_no_code_during_an_emergency_stop(mm):
    o = at_dropoff(mm)
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    mm.on_qr({'text': o.qr_text})
    assert o.state == c.PAUSED and not o.verified
    assert snap_mode(mm) != 'qr'


def test_code_with_nothing_waiting(mm):
    out = mm.handle_voice({'request_id': 'v1', 'intent': 'VERIFY_PIN', 'pin': '4829'})
    assert out['decision'] == c.REJECTED and 'không có đơn' in mm.speech[-1]
