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


def test_button_3_confirms_only_while_waiting_and_debounces():
    b = hmi.Buttons()
    assert b.press([False, False, True, False], 0.0) == [hmi.BTN_CONFIRM]
    assert b.press([False, False, True, False], 0.1) == []          # still held
    assert b.press([False, False, False, False], 0.2) == []
    assert b.press([False, False, True, False], 0.3) == []          # bounce
    assert b.request(hmi.BTN_CONFIRM, order('WAIT_LOADING')) == {
        'intent': 'CONFIRM_LOADED', 'delivery_id': 'D1'}
    assert b.request(hmi.BTN_CONFIRM, order('TO_PICKUP')) is None
    assert b.request(hmi.BTN_CONFIRM, None) is None
    for i in b.press([True, True, False, False], 1.0):             # Select / Back: not ours
        assert b.request(i, order('WAIT_LOADING')) is None


def test_button_4_resumes_only_its_own_pause():
    b = hmi.Buttons()
    assert b.request(hmi.BTN_PAUSE, order('TO_PICKUP'))['intent'] == 'PAUSE'
    assert b.request(hmi.BTN_PAUSE, order('PAUSED'))['intent'] == 'RESUME'
    assert b.request(hmi.BTN_PAUSE, order('PAUSED')) is None       # paused from the web


def test_leds():
    assert hmi.leds_for({'active': order('TO_PICKUP')}) == {
        hmi.LED_1: (hmi.GREEN, True), hmi.LED_2: (hmi.OFF, False)}
    assert hmi.leds_for({'active': order('WAIT_LOADING')})[hmi.LED_2] == (hmi.YELLOW, True)
    assert hmi.leds_for({'wheels': False})[hmi.LED_2] == (hmi.RED, True)
