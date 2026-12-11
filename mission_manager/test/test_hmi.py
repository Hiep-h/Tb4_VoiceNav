"""vòng 19: TurtleBot 4 Standard screen, buttons and user LEDs (S1, S2, S5)."""

from mission_manager import hmi


def order(state, **kw):
    return dict({'delivery_id': 'D1', 'source_station': 'A', 'destination_station': 'C',
                 'state': state, 'state_text': state, 'wait_since': 100.0}, **kw)


def lines(text):
    return [text[i:i + hmi.WIDTH].rstrip() for i in range(0, hmi.WIDTH * hmi.LINES,
                                                          hmi.WIDTH)]


def test_screen_is_cut_back_into_the_same_lines_ascii_only():
    text = hmi.screen(['Đang giao hàng', 'A -> C', '', 'x' * 30])
    assert all(ord(c) < 127 for c in text)
    assert lines(text)[:4] == ['Dang giao hang', 'A -> C', '', 'x' * 18]


def test_waiting_screen_shows_buttons_and_countdown():
    snap = {'active': order('WAIT_UNLOADING'), 'auto_confirm_s': 30, 'person': {}}
    got = hmi.lines_for(snap, 110.0)
    assert got[1] == 'MOI NHAN HANG!' and 'nut 3' in got[2] and got[4] == 'Tu di sau 20s'
    snap['person'] = {'blocked': True}
    assert hmi.lines_for(snap, 110.0)[4] == 'Cho nguoi lui ra'


def test_safety_states_come_first_and_idle_text_is_fixed():
    snap = {'active': order('TO_DROPOFF'), 'estop': True}
    assert hmi.lines_for(snap, 0)[0] == 'DUNG KHAN CAP!'
    assert hmi.lines_for({'wheels': False}, 0)[0] == 'BANH XE BI KHOA'
    assert hmi.lines_for({'moved': True}, 0)[0] == 'ROBOT BI NHAC DI'
    idle = hmi.lines_for({'power': {'percent': 50}}, 0)
    assert idle == hmi.lines_for({'power': {'percent': 20}}, 99)   # battery not in it


def test_buttons_debounce():
    b = hmi.Buttons()
    assert b.press([False, False, True, False], 0.0) == [hmi.BTN_CONFIRM]
    assert b.press([False, False, True, False], 0.1) == []          # still held
    assert b.press([False, False, False, False], 0.2) == []
    assert b.press([False, False, True, False], 0.3) == []          # bounce
    assert [b.action(i) for i in b.press([True, True, False, False], 1.0)] == [None, None]


def test_robot_requests():
    r = hmi.robot_request
    assert r('confirm', order('WAIT_LOADING'), False) == {
        'intent': 'CONFIRM_LOADED', 'delivery_id': 'D1'}
    assert r('ok', order('WAIT_UNLOADING'), False)['intent'] == 'CONFIRM_UNLOADED'
    assert r('confirm', order('TO_PICKUP'), False) is None
    assert r('ok', order('TO_PICKUP'), False) is None              # 👍 while driving: nothing
    assert r('toggle', order('TO_PICKUP'), False)['intent'] == 'PAUSE'
    assert r('wait', order('WAIT_LOADING'), False)['intent'] == 'PAUSE'
    assert r('toggle', order('PAUSED'), True)['intent'] == 'RESUME'
    assert r('ok', order('PAUSED'), True)['intent'] == 'RESUME'
    assert r('toggle', order('PAUSED'), False) is None             # paused from the web
    assert r('wait', order('PAUSED'), True) is None
    assert r('confirm', None, False) is None


def test_paused_screen_says_who_can_go_on():
    snap = {'active': order('PAUSED'), 'paused_here': True}
    assert 'nut 4' in hmi.lines_for(snap, 0)[2]
    snap['paused_here'] = False
    assert hmi.lines_for(snap, 0)[3] == 'Di tiep tren web'


def test_every_screen_line_fits():
    states = ['TO_PICKUP', 'TO_DROPOFF', 'WAIT_LOADING', 'WAIT_UNLOADING', 'BLOCKED',
              'PAUSED']
    snaps = [{'active': order(s, wait_since=0.0), 'auto_confirm_s': 30, 'paused_here': p,
              'nav': {'distance_remaining_m': 12.3, 'eta_s': 85}, 'person': {}}
             for s in states for p in (True, False)]
    snaps += [{'estop': True}, {'wheels': False}, {'moved': True}, {},
              {'power': {'task': 'TO_DOCK'}}, {'power': {'task': 'UNDOCKING'}}]
    for snap in snaps:
        for line in hmi.with_ack(hmi.lines_for(snap, 5.0), ('NUT 3', 5.0), 5.0):
            assert len(hmi.ascii_vi(line)) <= hmi.WIDTH, line        # R19.4


def test_leds():
    assert hmi.leds_for({'active': order('TO_PICKUP')}) == {
        hmi.LED_1: (hmi.GREEN, True), hmi.LED_2: (hmi.OFF, False)}
    assert hmi.leds_for({'active': order('WAIT_LOADING')})[hmi.LED_2] == (hmi.YELLOW, True)
    assert hmi.leds_for({'wheels': False})[hmi.LED_2] == (hmi.RED, True)


def test_camera_reads_gestures_only_while_waiting_at_the_robot():
    from mission_manager.hmi import camera_mode

    def snap(state, paused_here=False):
        return {'active': {'delivery_id': 'd', 'state': state} if state else None,
                'paused_here': paused_here}
    assert camera_mode(snap(None)) == 'person'
    assert camera_mode(snap('TO_PICKUP')) == 'person'
    assert camera_mode(snap('BLOCKED')) == 'person'
    assert camera_mode(snap('WAIT_LOADING')) == 'gesture'
    assert camera_mode(snap('WAIT_UNLOADING')) == 'gesture'
    assert camera_mode(snap('PAUSED', paused_here=True)) == 'gesture'     # 👍 to go on
    assert camera_mode(snap('PAUSED', paused_here=False)) == 'person'     # paused on the web


def test_button_3_and_thumb_finish_a_pause_made_while_loading():        # R22.8
    from mission_manager.hmi import robot_request
    paused = {'delivery_id': 'd', 'state': 'PAUSED', 'resume_state': 'WAIT_LOADING'}
    done = {'intent': 'CONFIRM_LOADED', 'delivery_id': 'd'}
    assert robot_request('confirm', paused, True) == done
    assert robot_request('ok', dict(paused, resume_state='WAIT_UNLOADING'), True)['intent'] \
        == 'CONFIRM_UNLOADED'
    assert robot_request('toggle', paused, True)['intent'] == 'RESUME'
    # paused on the web / emergency stop / lifted: not from the robot (R19.1)
    assert robot_request('confirm', paused, False) is None
    assert robot_request('ok', paused, False) is None
    # paused on the way: 👍 goes on, button 3 does nothing
    moving = dict(paused, resume_state='TO_DROPOFF')
    assert robot_request('ok', moving, True)['intent'] == 'RESUME'
    assert robot_request('confirm', moving, True) is None
