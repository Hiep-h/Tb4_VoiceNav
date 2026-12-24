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
  3 = goods loaded / received, 4 = pause (and go on after a pause made at the robot).
- <ns>/hmi/led (turtlebot4_msgs/UserLed): LED 1 is green only, LED 2 red/green/yellow.

Hand gestures (gesture_node, /hri/gesture) do the same as the buttons: 👍 = button 3 (or go
on after a pause made at the robot), ✋ = pause. A pause made from the web, by an emergency
stop or by the robot being lifted is never undone at the robot (R19.1).
"""

import math
import unicodedata

ROBOT_CHANNELS = ('HMI', 'GESTURE')     # someone standing at the robot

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
        on_demand = snap.get('camera_on_demand')
        cam = snap.get('camera_request')
        if state == 'WAIT_UNLOADING' and a.get('verify_required') and not a.get('verified'):
            if on_demand and cam != 'qr':
                return [title, 'CHUA XAC THUC!', 'Bam nut 4 roi', 'dua ma QR / PIN']
            return [title, 'CHUA XAC THUC!', 'Dua ma QR truoc', 'camera / doc PIN']
        if state == 'WAIT_LOADING' and a.get('inspect_required') and not a.get('inspected'):
            if snap.get('inspecting'):
                left = snap.get('inspect_prepare_left') or 0
                if left > 0:                        # round 26: time to hold the goods up
                    return [title, 'Dua hang truoc cam', f'Chup sau {math.ceil(left)}s...']
                return [title, 'DANG KIEM TRA...', 'Giu hang truoc', 'camera']
            last = snap.get('inspection_last') or {}
            if last.get('order') == a['delivery_id'] and last.get('found'):
                return [title, 'KHONG DUOC GIAO!', ascii_vi(last['found'][0]['name'])[:18],
                        'Doi hang roi', 'bam nut 3 quet lai']
            if last.get('order') == a['delivery_id'] and last.get('seen') is False:
                return [title, 'CHUA THAY HANG', 'Dua gan camera', 'roi bam nut 3']
            return [title, 'KIEM TRA HANG', 'Bam nut 3 roi dua', 'hang truoc cam']
        if state in ('WAIT_LOADING', 'WAIT_UNLOADING'):
            what = 'MOI BO HANG LEN!' if state == 'WAIT_LOADING' else 'MOI NHAN HANG!'
            if on_demand and cam == 'gesture':
                lines = [title, what, 'Gio ngon cai', 'truoc camera']
            elif on_demand:
                lines = [title, what, 'Xong: bam nut 4', 'roi gio ngon cai']
            else:
                lines = [title, what, 'Xong: bam nut 3', 'Tam dung: nut 4']
            # (the auto-confirm lines below now also show with camera_on_demand, R24.3)
            auto = snap.get('auto_confirm_s') or 0
            if auto > 0 and a.get('wait_since') is not None:
                if (snap.get('person') or {}).get('blocked'):
                    lines.append('Cho nguoi lui ra')
                else:
                    left = max(0, int(round(auto - (now - a['wait_since']))))
                    lines.append(f'Tu di sau {left}s')
            return lines
        if state == 'BLOCKED':
            return [title, 'XIN NHUONG DUONG', 'Nguoi o phia truoc']
        if state == 'PAUSED':
            if snap.get('paused_here'):
                return [title, 'DANG TAM DUNG', 'Di tiep: nut 4', 'hoac gio ngon cai']
            return [title, 'DANG TAM DUNG', 'Nhan vien da dung', 'Di tiep tren web']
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


def with_ack(lines, ack, now, show_s=2.0):
    """'Da nhan: OK' on the first line for a moment after a button / gesture worked."""
    if not ack or now - ack[1] > show_s:
        return lines
    return [f'DA NHAN: {ack[0]}'] + list(lines)[1:]


def mic_open(snap):
    """May the robot's microphone listen now? Not while it drives (motor noise, people it
    passes): only standing at a station, waiting for an order, paused or stopped.
    Sent to asr_node on /asr_gate."""
    if snap['estop']:
        return True
    state = (snap['active'] or {}).get('state')
    power = snap['power']
    return not (state in ('TO_PICKUP', 'TO_DROPOFF')
                or (power['task'] and not power.get('paused')))


def camera_mode(snap):
    """'qr' at the drop-off until the recipient showed the order's code, then
    'gesture' while someone is expected at the robot (order waiting for loading /
    unloading, or paused at the robot with button 4 / ✋, which 👍 can undo), otherwise
    'person'. Sent to the camera nodes on /hri/camera_mode: one robot camera, used for
    person detection on the way and for 👍 / ✋ at the station."""
    if snap.get('camera_on_demand'):
        # the camera stays on people until button 4 is pressed at the station; a pause
        # made at the robot (✋) keeps the gestures on so that 👍 can lift it (R24.3)
        a = snap.get('active') or {}
        if a.get('state') == 'PAUSED' and snap.get('paused_here'):
            return snap.get('camera_request') or 'gesture'
        return snap.get('camera_request') or 'person'
    active = snap.get('active') or {}
    state = active.get('state')
    if state == 'WAIT_UNLOADING' and active.get('verify_required') and \
            not active.get('verified'):
        return 'qr'          # the order's QR code first (gestures stay on as well)
    if state in ('WAIT_LOADING', 'WAIT_UNLOADING'):
        return 'gesture'
    if state == 'PAUSED' and snap.get('paused_here'):
        return 'gesture'
    return 'person'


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


def robot_request(action, active, paused_here, camera_on_demand=False):
    """What a press / gesture at the robot asks for now, or None.
    action: 'confirm' (button 3), 'toggle' (button 4), 'ok' (👍), 'wait' (✋).
    paused_here: the active order was paused at the robot (button 4 / ✋).
    camera_on_demand: at a station button 4 turns the camera on (👍 / QR code) instead
    of pausing."""
    if not active:
        return None
    did, state = active['delivery_id'], active['state']
    waiting = state in ('WAIT_LOADING', 'WAIT_UNLOADING')
    if action == 'confirm' and state == 'WAIT_LOADING' and active.get('inspect_required') \
            and not active.get('inspected'):
        return {'intent': 'INSPECT_ITEM', 'delivery_id': did}     # button 3: check goods
    if camera_on_demand and waiting and action == 'toggle':
        return {'intent': 'CAMERA_ON', 'delivery_id': did}
    if action in ('confirm', 'ok') and waiting:
        intent = 'CONFIRM_LOADED' if state == 'WAIT_LOADING' else 'CONFIRM_UNLOADED'
        return {'intent': intent, 'delivery_id': did}
    if state == 'PAUSED':
        # go on only after a pause made at the robot: a pause from the web (the
        # operator's decision), an emergency stop or a lift is not undone here
        back = active.get('resume_state')
        if action in ('confirm', 'ok') and paused_here and \
                back in ('WAIT_LOADING', 'WAIT_UNLOADING'):
            # paused while loading / unloading: button 3 / 👍 = done, go on (H4, R22.8)
            intent = 'CONFIRM_LOADED' if back == 'WAIT_LOADING' else 'CONFIRM_UNLOADED'
            return {'intent': intent, 'delivery_id': did}
        if action in ('toggle', 'ok') and paused_here:
            return {'intent': 'RESUME', 'delivery_id': did}
        return None
    if action in ('toggle', 'wait'):
        return {'intent': 'PAUSE', 'delivery_id': did}
    return None


class Buttons:
    """Rising edges of buttons 3 and 4 with a debounce."""

    def __init__(self):
        self._last = [False] * 4
        self._at = [-1e9] * 4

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

    @staticmethod
    def action(index):
        return {BTN_CONFIRM: 'confirm', BTN_PAUSE: 'toggle'}.get(index)
