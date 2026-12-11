"""TurtleBot 4 Standard: the OLED screen, the 4 buttons and the 2 user LEDs on the robot
(no ROS here; mission_manager_node wires it).

Checked against turtlebot4_node (Humble):
- <ns>/hmi/display/message (std_msgs/String, SensorDataQoS): the text is cut every 18
  characters into 5 lines under the header (IP + battery), so every line is padded to 18.
  The font is ASCII only: Vietnamese is written without accents. Showing a message turns
  the menu off (menu_override) until "Back" (button 2) is pressed.
- <ns>/hmi/buttons (turtlebot4_msgs/UserButton, bool[4]): the default turtlebot4.yaml
  gives button 1 Select, 2 Back, 3 Scroll Up, 4 Scroll Down. Buttons 3 and 4 at most move
  the menu cursor, they never run Dock/Undock/EStop, so they are the ones used here:
  3 = goods loaded / received, 4 = pause (and go on after a pause made with it).
- <ns>/hmi/led (turtlebot4_msgs/UserLed): LED 1 is green only, LED 2 red/green/yellow.
"""

import unicodedata

LINES, WIDTH = 5, 18

BTN_CONFIRM, BTN_PAUSE = 2, 3          # index in UserButton.button: buttons 3 and 4
DEBOUNCE_S = 0.4

# UserLed colours / leds
LED_1, LED_2 = 0, 1
OFF, GREEN, RED, YELLOW = 0, 1, 2, 3


def ascii_vi(text):
    """Vietnamese without accents, ASCII only (the OLED font has nothing else)."""
    text = str(text or '').replace('đ', 'd').replace('Đ', 'D')
    text = unicodedata.normalize('NFD', text)
    text = ''.join(c for c in text if unicodedata.category(c) != 'Mn')
    return ''.join(c if 32 <= ord(c) < 127 else '?' for c in text)


def screen(lines):
    """5 lines -> one string that turtlebot4_node cuts back into the same 5 lines."""
    rows = [ascii_vi(line)[:WIDTH].ljust(WIDTH) for line in list(lines)[:LINES]]
    return ''.join(rows).rstrip()


def _distance(nav):
    d, eta = (nav or {}).get('distance_remaining_m'), (nav or {}).get('eta_s')
    if d is None:
        return ''
    return f'Con {d:.1f} m' + (f' (~{eta:.0f}s)' if eta is not None else '')


def lines_for(snap, now):
    """What the screen shows for this web snapshot (a list of up to 5 lines)."""
    if snap.get('estop'):
        return ['DUNG KHAN CAP!', 'Robot da dung.', 'Bo dung tren web']
    if snap.get('wheels') is False:
        return ['BANH XE BI KHOA', 'Den MTR tat.', 'Tat EStop (menu)', 'dat robot cham san']
    if snap.get('moved'):
        return ['ROBOT BI NHAC DI', 'Vi tri co the sai.', 'Dat lai vi tri', 'hoac tu do (web)']
    a = snap.get('active')
    if a:
        title = f"{a['source_station']} -> {a['destination_station']}"
        state = a['state']
        if state in ('WAIT_LOADING', 'WAIT_UNLOADING'):
            lines = [title, 'MOI BO HANG LEN!' if state == 'WAIT_LOADING' else 'MOI NHAN HANG!',
                     'Xong: bam nut 3', 'Tam dung: nut 4']
            auto = snap.get('auto_confirm_s') or 0
            if auto > 0 and a.get('wait_since') is not None:
                if (snap.get('person') or {}).get('blocked'):
                    lines.append('Cho nguoi lui ra')
                else:
                    left = max(0, int(round(auto - (now - a['wait_since']))))
                    lines.append(f'Tu di sau {left}s')
            return lines
        if state == 'BLOCKED':
            return [title, 'XIN NHUONG DUONG', 'Co nguoi phia truoc']
        if state == 'PAUSED':
            return [title, 'DANG TAM DUNG', 'Di tiep: nut 4', '(neu dung bang', 'nut 4) hoac web']
        if state == 'TO_PICKUP':
            return [title, 'DANG TOI LAY HANG', _distance(snap.get('nav'))]
        if state == 'TO_DROPOFF':
            return [title, 'DANG GIAO HANG', _distance(snap.get('nav'))]
        return [title, a.get('state_text') or state]
    task = (snap.get('power') or {}).get('task')
    if task in ('TO_DOCK', 'DOCKING'):
        return ['DANG VE TRAM SAC']
    if task == 'UNDOCKING':
        return ['DANG ROI DOCK']
    # idle: a fixed text, so after "Back" (button 2) the robot's menu stays
    return ['SAN SANG', 'Cho don moi', '', 'Menu robot: nut 2']


def leds_for(snap):
    """{LED_1: (colour, blink), LED_2: (colour, blink)}."""
    a = snap.get('active')
    led1 = (GREEN, bool(a and a['state'] in ('TO_PICKUP', 'TO_DROPOFF')))
    bad = snap.get('estop') or snap.get('wheels') is False or snap.get('moved') or \
        (a and a['state'] == 'BLOCKED')
    if bad:
        led2 = (RED, True)
    elif a and a['state'] in ('WAIT_LOADING', 'WAIT_UNLOADING', 'PAUSED'):
        led2 = (YELLOW, True)
    else:
        led2 = (OFF, False)
    return {LED_1: led1, LED_2: led2}


class Buttons:
    """Rising edges of buttons 3 and 4 with a debounce -> requests for the core."""

    def __init__(self):
        self._last = [False] * 4
        self._at = [-1e9] * 4
        self.paused_by_button = None       # delivery_id paused with button 4

    def press(self, buttons, now):
        """Indexes of buttons just pressed (debounced)."""
        out = []
        for i, down in enumerate(list(buttons)[:4]):
            down = bool(down)
            if down and not self._last[i] and now - self._at[i] >= DEBOUNCE_S:
                self._at[i] = now
                out.append(i)
            self._last[i] = down
        return out

    def request(self, index, active):
        """The request a press means now, or None (nothing to do)."""
        if not active:
            return None
        did, state = active['delivery_id'], active['state']
        if index == BTN_CONFIRM and state in ('WAIT_LOADING', 'WAIT_UNLOADING'):
            intent = 'CONFIRM_LOADED' if state == 'WAIT_LOADING' else 'CONFIRM_UNLOADED'
            return {'intent': intent, 'delivery_id': did}
        if index == BTN_PAUSE:
            if state == 'PAUSED':
                # go on only after a pause made with this button: a pause from the web
                # (the operator's decision) is not undone by whoever stands at the robot
                if self.paused_by_button == did:
                    self.paused_by_button = None
                    return {'intent': 'RESUME', 'delivery_id': did}
                return None
            self.paused_by_button = did
            return {'intent': 'PAUSE', 'delivery_id': did}
        return None
