"""Drawing and layout for station_marker_gui (no ROS).

Left panel: the stations with their state and the buttons. Right panel: the
live map (/map) or a grid, the robot, the stations. Everything is drawn with
PIL so Vietnamese text keeps its accents.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

from voice_person_perception import gui_render as gr

PANEL_W = gr.PANEL_W
PANEL_H = 700          # taller than voice_gui: room for the SLAM / Nav2 buttons
MAP_W = 700

GREEN, BLUE, AMBER, RED, GREY, DARK = gr.GREEN, gr.BLUE, gr.AMBER, gr.RED, gr.GREY, gr.DARK
ROW_BG, SEL_BG = (255, 255, 255), (228, 236, 255)


@dataclass(frozen=True)
class Rect:
    x0: int
    y0: int
    x1: int
    y1: int

    def contains(self, x, y):
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1


def layout(station_ids, tall_rows=False):
    """Clickable areas of the left panel: {'station:A': Rect, 'save_pose': Rect, ...}.
    Rows are one fixed height (52) so the list does not jump when a station is added;
    tall_rows (some station has spoken aliases to show) allows up to 68."""
    rects = {}
    top, bottom = 66, 330
    row_h = min(68 if tall_rows else 52, max(36, (bottom - top) // max(1, len(station_ids))))
    for i, sid in enumerate(station_ids):
        y = top + i * row_h
        rects[f'station:{sid}'] = Rect(14, y, PANEL_W - 14, y + row_h - 6)
    y = max(top + len(station_ids) * row_h + 4, 336)
    rects['save_pose'] = Rect(14, y, PANEL_W - 14, y + 46)
    y += 54
    half = (PANEL_W - 14 * 2 - 10) // 2
    rects['pick'] = Rect(14, y, 14 + half, y + 40)
    rects['clear'] = Rect(PANEL_W - 14 - half, y, PANEL_W - 14, y + 40)
    y += 48
    rects['save_map'] = Rect(14, y, PANEL_W - 14, y + 40)
    # robot: SLAM / Nav2 / stop, then test drive, "robot is here", place it, search
    y += 66
    third = (PANEL_W - 14 * 2 - 2 * 8) // 3
    for i, name in enumerate(('mode_map', 'mode_nav', 'mode_stop')):
        x0 = 14 + i * (third + 8)
        rects[name] = Rect(x0, y, x0 + third, y + 38)
    y += 44
    for i, name in enumerate(('go', 'here', 'place')):
        x0 = 14 + i * (third + 8)
        rects[name] = Rect(x0, y, x0 + third, y + 36)
    y += 42
    # find the robot: over the whole map [L] | only around the selected station [T]
    rects['localize'] = Rect(14, y, 14 + half, y + 32)
    rects['localize_near'] = Rect(PANEL_W - 14 - half, y, PANEL_W - 14, y + 32)
    return rects


MODE_PILL = {'IDLE': ((210, 214, 222), DARK), 'MAPPING': ((31, 95, 191), (255, 255, 255)),
             'SWITCHING': (AMBER, (255, 255, 255)), 'NAV_STARTING': (AMBER, (255, 255, 255)),
             'NAV_READY': (GREEN, (255, 255, 255)),
             'NAV_BROKEN': ((192, 38, 27), (255, 255, 255))}
MODE_SHORT = {'IDLE': 'chưa chạy', 'MAPPING': 'SLAM', 'SWITCHING': 'đang chuyển',
              'NAV_STARTING': 'Nav2 khởi động', 'NAV_READY': 'Nav2 sẵn sàng',
              'NAV_BROKEN': 'Nav2 lỗi'}


def hit(rects, x, y):
    for name, rect in rects.items():
        if rect.contains(x, y):
            return name
    return None


def occupancy_to_image(data, width, height):
    """nav_msgs/OccupancyGrid data (row 0 = bottom) -> greyscale PIL image (row 0 = top),
    with map_saver colours: free 254, occupied 0, unknown 205."""
    grid = np.asarray(data, dtype=np.int16).reshape(height, width)
    img = np.full((height, width), 205, dtype=np.uint8)
    img[(grid >= 0) & (grid < 25)] = 254
    img[grid >= 65] = 0
    mid = (grid >= 25) & (grid < 65)
    img[mid] = (254 - grid[mid] * 254 // 100).astype(np.uint8)
    return Image.fromarray(np.flipud(img), mode='L')


def is_char_key(key):
    """True for a plain character from cv2.waitKeyEx. Special keys (X11 keysyms
    0xFF00-0xFFFF: arrows, Home, Menu; Qt codes 0x01000000+) must be ignored: masked to
    a byte, Left (0xFF51) would read as 'Q' (quit, stops SLAM/Nav2) and Menu as 'g'."""
    if key is None or key < 0:
        return False
    if key >= 0x01000000 or (key & 0xFF00) == 0xFF00:
        return False
    return True


BATTERY_LOW = 20        # % : red, "charge before a long trip"
BATTERY_WARN = 40       # % : amber
BATTERY_STALE_S = 15.0  # no /battery_state for this long: unknown


def battery_chip(pct, charging=False, age_s=None):
    """(label, background) for the header. pct 0-100 or None (no robot / no data)."""
    if pct is None or age_s is None or age_s > BATTERY_STALE_S:
        return 'Pin ?', (150, 150, 150)
    label = f"{'Sạc' if charging else 'Pin'} {pct:.0f}%"
    if charging or pct >= BATTERY_WARN:
        return label, GREEN
    return label, (AMBER if pct >= BATTERY_LOW else RED)


WALL_WARN_M = 0.4   # robot radius 0.17 m + Nav2 inflation: closer stations are hard to reach


def wall_clearance(view, x, y, max_m=1.0):
    """(distance to the nearest wall in metres or None if farther than max_m, cell)
    for a station at (x, y). cell: 'free' / 'unknown' / 'wall' / 'outside'."""
    grey = getattr(view, 'grey', None)
    if grey is None:
        return None, None
    h, w = grey.shape
    col = int((x - view.origin[0]) / view.res)
    row = int(h - (y - view.origin[1]) / view.res)
    if not (0 <= row < h and 0 <= col < w):
        return None, 'outside'
    v = int(grey[row, col])
    cell = 'wall' if v < 100 else ('free' if v > 230 else 'unknown')
    r = int(math.ceil(max_m / view.res))
    r0, r1, c0, c1 = max(0, row - r), min(h, row + r + 1), max(0, col - r), min(w, col + r + 1)
    rows, cols = np.nonzero(grey[r0:r1, c0:c1] < 100)
    if rows.size == 0:
        return None, cell
    dist = np.hypot(rows + r0 - row, cols + c0 - col).min() * view.res
    return (float(dist) if dist <= max_m else None), cell


def clearance_warning(sid, view, pose):
    """Text when station sid is too close to a wall (or not on free floor), else None."""
    dist, cell = wall_clearance(view, pose['x'], pose['y'])
    if cell == 'outside':
        return f'Trạm {sid} nằm ngoài map.'
    if cell in ('wall', 'unknown'):
        return f'Trạm {sid} nằm trên {"tường" if cell == "wall" else "vùng xám"}: ' \
               'Nav2 không tới được, đặt lại.'
    if dist is not None and dist < WALL_WARN_M:
        return f'Trạm {sid} cách tường {dist:.2f} m (nên ≥ {WALL_WARN_M} m): Nav2 khó tới, ' \
               'dời ra giữa.'
    return None


def drag_yaw(start, end, min_m=0.15):
    """Heading from a mouse drag on the map (world coords), or None for a click."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    if math.hypot(dx, dy) < min_m:
        return None
    return math.atan2(dy, dx)


def saver_error(output, code):
    """The useful line of map_saver_cli's output (it ends with '[INFO] Destroying')."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for word in ('ERROR', 'Failed', 'failed', 'timeout', 'Timeout', 'WARN'):
        for line in lines:
            if word in line:
                return line.split(']')[-1].lstrip(': ').strip() or line
    return f'map_saver_cli kết thúc với mã {code}'


def station_line(item):
    pose = item.get('pose')
    if not pose:
        return 'chưa đánh dấu', RED
    return (f"✓ x={pose['x']:.2f}  y={pose['y']:.2f}  hướng {math.degrees(pose['yaw']):.0f}°",
            GREEN)


# button looks, the same rules as the mission web page: one solid blue main action,
# white buttons otherwise, light blue = mode that is on, light amber = busy (press to
# cancel), solid red only for "stop" while something runs, red outline = delete
BUTTON_STYLE = {          # kind: (fill, outline, text)
    'normal': ((255, 255, 255), (220, 224, 232), (24, 32, 43)),
    'primary': ((31, 95, 191), (31, 95, 191), (255, 255, 255)),
    'active': ((230, 238, 251), (31, 95, 191), (31, 95, 191)),
    'busy': ((255, 241, 214), (161, 92, 0), (120, 70, 0)),
    'stop': ((192, 38, 27), (192, 38, 27), (255, 255, 255)),
    'delete': ((255, 255, 255), (192, 38, 27), (192, 38, 27)),
    'disabled': ((238, 240, 244), (226, 229, 235), (160, 166, 176)),
}


def _mix(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def _button(d, rect, text, kind='normal', size=17):
    """A trailing '  [X]' key hint is drawn lighter than the label."""
    fill, line, fg = BUTTON_STYLE[kind]
    d.rounded_rectangle([rect.x0, rect.y0, rect.x1, rect.y1], radius=8, fill=fill, outline=line,
                        width=1)
    label, key = text, ''
    if text.endswith(']') and '  [' in text:
        label, key = text.rsplit('  [', 1)
        key = '  [' + key
    f = gr.font(size, True)
    fk = gr.font(max(11, size - 3))
    w = gr.text_w(d, label, f) + (gr.text_w(d, key, fk) if key else 0)
    x = (rect.x0 + rect.x1 - w) / 2
    y = (rect.y0 + rect.y1) / 2 - size * 0.62
    d.text((x, y), label, font=f, fill=fg)
    if key:
        d.text((x + gr.text_w(d, label, f), y + 2), key, font=fk, fill=_mix(fg, fill, 0.4))


def _fit(d, path, max_w=300):
    """Shorten a long path from the left so the button text fits."""
    f = gr.font(15, True)
    while gr.text_w(d, path, f) > max_w and len(path) > 8:
        path = '…' + path[2:]
    return path


def message_lines(d, msg, f, max_w, max_lines=3):
    """msg wrapped to at most max_lines; a longer one ends its last line with '…'."""
    lines = gr.wrap(d, msg, f, max_w)
    if len(lines) <= max_lines:
        return lines
    lines = lines[:max_lines]
    last = lines[-1]
    while last and gr.text_w(d, last + ' …', f) > max_w:
        last = last.rsplit(' ', 1)[0] if ' ' in last else last[:-1]
    lines[-1] = last + ' …'
    return lines


def render_left(view):
    """view: stations (list of dicts), selected, pick_mode, robot_ok, message,
    message_colour, map_target (e.g. '~/maps/lab'), saving_map, mode (robot_modes state),
    mode_text, nav_ready, goal_active, battery_pct, battery_charging, battery_age_s."""
    img = Image.new('RGB', (PANEL_W, PANEL_H), gr.BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, PANEL_W, 56], fill=gr.TITLE_BG)
    d.text((14, 16), 'Map, trạm, Nav2', font=gr.font(17, True), fill=(255, 255, 255))
    mode = view.get('mode', 'IDLE')
    bg, fg = MODE_PILL.get(mode, MODE_PILL['IDLE'])
    label = MODE_SHORT.get(mode, mode)
    f = gr.font(14, True)
    w = gr.text_w(d, label, f) + 20
    d.rounded_rectangle([PANEL_W - 14 - w, 16, PANEL_W - 14, 40], radius=12, fill=bg)
    d.text((PANEL_W - 14 - w + 10, 19), label, font=f, fill=fg)
    blabel, bbg = battery_chip(view.get('battery_pct'), view.get('battery_charging', False),
                               view.get('battery_age_s'))
    fb = gr.font(13, True)
    bw = gr.text_w(d, blabel, fb) + 16
    bx1 = PANEL_W - 14 - w - 6
    d.rounded_rectangle([bx1 - bw, 16, bx1, 40], radius=12, fill=bbg)
    d.text((bx1 - bw + 8, 20), blabel, font=fb, fill=(255, 255, 255))
    stations = view.get('stations', [])
    rects = layout([s['id'] for s in stations], any(s.get('aliases') for s in stations))
    for item in stations:
        r = rects[f"station:{item['id']}"]
        sel = item['id'] == view.get('selected')
        d.rounded_rectangle([r.x0, r.y0, r.x1, r.y1], radius=8, fill=SEL_BG if sel else ROW_BG,
                            outline=BLUE if sel else (215, 218, 225), width=3 if sel else 1)
        d.text((r.x0 + 12, r.y0 + 8), str(item['id']), font=gr.font(26, True),
               fill=BLUE if sel else DARK)
        d.text((r.x0 + 56, r.y0 + 6), item.get('name', item['id']), font=gr.font(16, True),
               fill=DARK)
        text, colour = station_line(item)
        d.text((r.x0 + 56, r.y0 + 28), text, font=gr.font(14), fill=colour)
        aliases = ', '.join(item.get('aliases', []))
        if aliases and r.y1 - r.y0 > 56:
            line = gr.wrap(d, 'gọi là: ' + aliases, gr.font(12), r.x1 - r.x0 - 70)[0]
            d.text((r.x0 + 56, r.y0 + 46), line, font=gr.font(12), fill=GREY)

    sel = view.get('selected')
    sel_item = next((s for s in stations if s['id'] == sel), None)
    has_map = view.get('has_map', True)
    save_ok = bool(sel) and view.get('robot_ok')
    _button(d, rects['save_pose'], f'Lưu vị trí robot cho trạm {sel}  [Space]' if sel
            else 'Chọn trạm trước (bấm dòng / phím chữ)', 'primary' if save_ok else 'disabled',
            size=18 if sel else 16)
    _button(d, rects['pick'], 'Đang chọn trên map...' if view.get('pick_mode')
            else 'Chọn trên map  [P]', 'busy' if view.get('pick_mode')
            else ('normal' if has_map and sel else 'disabled'), size=15)
    has_pose = bool(sel_item and sel_item.get('pose'))      # Del, G and I all need it
    _button(d, rects['clear'], 'Xóa vị trí  [Del]', 'delete' if has_pose else 'disabled',
            size=15)
    _button(d, rects['save_map'], 'Đang lưu map...' if view.get('saving_map')
            else f"Lưu map → {_fit(d, view.get('map_target', '~/maps/lab'))}  [M]",
            'busy' if view.get('saving_map')
            else ('normal' if mode == 'MAPPING' else 'disabled'), size=15)

    y0 = rects['mode_map'].y0
    d.line([14, y0 - 20, PANEL_W - 14, y0 - 20], fill=(215, 218, 225), width=1)
    d.text((16, y0 - 17), 'Chạy robot: ' + (view.get('mode_text') or ''), font=gr.font(13),
           fill=GREY)
    nav = mode in ('NAV_STARTING', 'NAV_READY', 'SWITCHING', 'NAV_BROKEN')
    busy = mode == 'SWITCHING'
    _button(d, rects['mode_map'], 'Vẽ map  [1]', 'active' if mode == 'MAPPING' else 'normal',
            size=15)
    _button(d, rects['mode_nav'], 'Chạy Nav2  [2]', 'active' if nav else 'normal', size=15)
    _button(d, rects['mode_stop'], 'Dừng  [0]', 'stop' if mode != 'IDLE' or busy
            else 'disabled', size=15)
    can_go = has_pose and view.get('nav_ready')
    _button(d, rects['go'], 'Hủy đi  [G]' if view.get('goal_active')
            else f'Đi tới {sel or "?"}  [G]',
            'busy' if view.get('goal_active') else ('normal' if can_go else 'disabled'),
            size=15)
    _button(d, rects['here'], f'Ở trạm {sel or "?"}  [I]',
            'normal' if nav and has_pose else 'disabled', size=15)
    if view.get('localizing'):
        near = view.get('localizing_near')
        _button(d, rects['localize'], 'Đang dò...  [L: dừng]' if not near else 'Dò cả map  [L]',
                'busy' if not near else 'disabled', size=14)
        _button(d, rects['localize_near'], 'Đang dò...  [T: dừng]' if near
                else f'Dò quanh {sel or "?"}  [T]', 'busy' if near else 'disabled', size=14)
    else:
        _button(d, rects['localize'], 'Tự dò cả map  [L]', 'normal' if nav else 'disabled',
                size=14)
        _button(d, rects['localize_near'], f'Dò quanh {sel or "?"}  [T]',
                'normal' if nav and has_pose else 'disabled', size=14)
    placing = view.get('place_mode')
    _button(d, rects['place'], 'Đang đặt...' if placing else 'Đặt robot  [R]',
            'busy' if placing else ('normal' if nav else 'disabled'), size=15)

    # message: up to 3 lines (all the room above the key hints), '…' if longer
    y = rects['localize'].y1 + 4
    msg = view.get('message') or ''
    fm = gr.font(14, True)
    for line in message_lines(d, msg, fm, PANEL_W - 30):
        d.text((16, y), line, font=fm, fill=view.get('message_colour', DARK))
        y += 16
    d.text((16, PANEL_H - 19), 'Chọn trạm: bấm dòng / phím chữ  |  K: lưu trạm sạc  |  Q: thoát',
           font=gr.font(12), fill=GREY)
    return img, rects


SCAN_RED = (193, 21, 116)      # laser: magenta like the web page, not the people's red
SCAN_MAX_DOTS = 400


def match_label(match, good=0.5):
    """('Khớp tường 78%', colour) for the scan-to-map match, None without one."""
    if match is None:
        return None
    return f'Khớp tường {match:.0%}', (GREEN if match >= good else AMBER)


def render_right(mapview, stations, robot, selected, preview=None, note=None, scan=None,
                 match=None):
    """mapview: gr.MapView of the live map (or a plan grid). preview: (x, y, yaw) being
    placed with the mouse. scan: Nx2 laser points in map metres (red dots, like RViz);
    match: share of them on a wall (0..1), shown top right."""
    if mapview is None:
        img = Image.new('RGB', (MAP_W, PANEL_H), (250, 251, 253))
        d = ImageDraw.Draw(img)
        gr.center(d, 'Chưa có map', PANEL_H // 2 - 30, gr.font(20, True), GREY, MAP_W)
        gr.center(d, 'Chạy SLAM (slam.launch.py) hoặc localization để có /map',
                  PANEL_H // 2 + 4, gr.font(15), GREY, MAP_W)
        return img
    legend = ((gr.MAP_ROBOT, 'robot'), (gr.MAP_STATION, 'trạm'),
              (gr.MAP_TARGET, 'trạm đang chọn'), (gr.MAP_PLACING, 'vị trí đang đặt'),
              (SCAN_RED, 'tia laser'))
    img = gr.render_map_panel(mapview, stations, robot, None, selected, legend=legend)
    if img.size[1] < PANEL_H:      # the left panel is taller than voice_gui's
        tall = Image.new('RGB', (img.size[0], PANEL_H), gr.BG)
        tall.paste(img, (0, 0))
        img = tall
    d = ImageDraw.Draw(img)
    if scan is not None and len(scan) and hasattr(mapview, 'to_px'):
        step = max(1, len(scan) // SCAN_MAX_DOTS)
        mw, mh = mapview.base.size if hasattr(mapview, 'base') else img.size
        for x, y in scan[::step]:
            px, py = mapview.to_px(x, y)
            if 1 <= px < mw - 1 and 1 <= py < mh - 1:     # not over the legend / margins
                d.rectangle([px - 1, py - 1, px + 1, py + 1], fill=SCAN_RED)
    label = match_label(match)
    if label:
        f = gr.font(14, True)
        w = d.textlength(label[0], font=f)
        x0, y0 = img.size[0] - w - 18, 32          # top right, below the note strip
        d.rectangle([x0, y0, x0 + w + 12, y0 + 24], fill=(255, 255, 255), outline=label[1])
        d.text((x0 + 6, y0 + 3), label[0], font=f, fill=label[1])
    if preview is not None:
        px, py = mapview.to_px(preview[0], preview[1])
        d.ellipse([px - 11, py - 11, px + 11, py + 11], outline=gr.MAP_PLACING, width=3)
        gr._arrow(d, px, py, preview[2], 26, gr.MAP_PLACING, width=3)
    if note:
        d.rectangle([0, 0, img.size[0], 28], fill=(255, 241, 214))
        d.text((10, 6), note, font=gr.font(14, True), fill=(120, 70, 0))
    return img


def compose(left, right):
    return gr.compose(left, right)
