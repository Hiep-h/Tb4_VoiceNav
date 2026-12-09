import math

import numpy as np
import pytest

from voice_person_perception import gui_render as gr
from voice_person_perception import station_gui as sg

STATIONS = [
    {'id': 'A', 'name': 'trạm A', 'aliases': ['cửa lab'],
     'pose': {'x': 0.4, 'y': 0.1, 'yaw': 0.0}},
    {'id': 'B', 'name': 'trạm B', 'aliases': []},
    {'id': 'C', 'name': 'trạm C'},
    {'id': 'D', 'name': 'trạm D'},
]


def test_layout_rows_and_buttons_do_not_overlap():
    rects = sg.layout(['A', 'B', 'C', 'D'])
    order = ['station:A', 'station:B', 'station:C', 'station:D', 'save_pose', 'save_map']
    for upper, lower in zip(order, order[1:]):
        assert rects[upper].y1 < rects[lower].y0
    assert rects['pick'].x1 < rects['clear'].x0
    assert all(r.y1 < sg.PANEL_H - 60 for r in rects.values())


def test_layout_many_stations_still_fits():
    rects = sg.layout([str(i) for i in range(8)])
    assert rects['save_map'].y1 < sg.PANEL_H - 60


def test_hit():
    rects = sg.layout(['A', 'B'])
    r = rects['station:B']
    assert sg.hit(rects, (r.x0 + r.x1) // 2, (r.y0 + r.y1) // 2) == 'station:B'
    assert sg.hit(rects, rects['save_pose'].x0 + 5, rects['save_pose'].y0 + 5) == 'save_pose'
    assert sg.hit(rects, 1, 1) is None


def test_occupancy_to_image_orientation_and_colours():
    w, h = 4, 3
    data = [-1] * (w * h)
    data[0] = 100      # row 0 = bottom-left in the grid
    data[w * h - 1] = 0  # top-right
    img = np.array(sg.occupancy_to_image(data, w, h))
    assert img.shape == (3, 4)
    assert img[2, 0] == 0      # bottom-left in the image
    assert img[0, 3] == 254    # top-right free
    assert img[1, 1] == 205    # unknown


def test_map_view_round_trip():
    from PIL import Image
    mv = gr.MapView(Image.new('L', (200, 100)), 0.05, (-1.0, -2.0), max_w=400, max_h=400)
    for x, y in ((0.0, 0.0), (3.5, 1.25), (-1.0, -2.0)):
        assert mv.to_world(*mv.to_px(x, y)) == pytest.approx((x, y))


def test_drag_yaw():
    assert sg.drag_yaw((1.0, 1.0), (1.05, 1.0)) is None          # a click
    assert sg.drag_yaw((0.0, 0.0), (0.0, 1.0)) == pytest.approx(math.pi / 2)
    assert sg.drag_yaw((0.0, 0.0), (-1.0, 0.0)) == pytest.approx(math.pi)


def test_station_line():
    assert sg.station_line(STATIONS[0]) == ('✓ x=0.40  y=0.10  hướng 0°', gr.GREEN)
    assert sg.station_line(STATIONS[1]) == ('chưa đánh dấu', gr.RED)


@pytest.mark.parametrize('pick, saving', [(False, False), (True, True)])
def test_render(pick, saving):
    left, rects = sg.render_left({'stations': STATIONS, 'selected': 'B', 'robot_ok': True,
                                  'pick_mode': pick, 'saving_map': saving,
                                  'message': 'Đã lưu trạm A', 'message_colour': gr.GREEN,
                                  'map_target': '~/maps/' + 'x' * 80})
    assert left.size == (sg.PANEL_W, sg.PANEL_H) and 'save_pose' in rects
    grid = sg.occupancy_to_image([0] * 100 * 80, 100, 80)
    mv = gr.MapView(grid, 0.05, (0.0, 0.0), max_w=sg.MAP_W, max_h=sg.PANEL_H - 34)
    right = sg.render_right(mv, STATIONS, (1.0, 1.0, 0.3), 'B', preview=(2.0, 2.0, 1.0),
                            note='Bấm vào map')
    assert right.size[1] >= sg.PANEL_H
    assert sg.render_right(None, STATIONS, None, 'B').size == (sg.MAP_W, sg.PANEL_H)
    frame = gr.to_bgr(sg.compose(left, right))
    assert frame.shape[1] == sg.PANEL_W + right.size[0]


def test_saver_error_picks_the_useful_line():
    out = ('[INFO] [1.0] [map_saver]: Saving map from map topic\n'
           '[WARN] [2.0] [map_saver]: Failed to spin map subscription\n'
           '[INFO] [3.0] [map_saver]: Destroying\n')
    assert sg.saver_error(out, 1) == 'Failed to spin map subscription'
    assert sg.saver_error('[INFO] x: Destroying', 1) == 'map_saver_cli kết thúc với mã 1'


def test_wall_clearance_and_warning():
    import numpy as np
    from PIL import Image
    grey = np.full((60, 60), 254, np.uint8)
    grey[:, 0:2] = 0                                     # wall on the left
    grey[50:, :] = 205                                   # unknown strip at the bottom
    view = gr.MapView(Image.fromarray(grey, 'L'), 0.05, (0.0, 0.0))
    d, cell = sg.wall_clearance(view, 0.3, 2.0)          # 0.3 m right of x=0
    assert cell == 'free' and 0.15 < d < 0.3
    assert 'cách tường' in sg.clearance_warning('A', view, {'x': 0.3, 'y': 2.0})
    assert sg.clearance_warning('B', view, {'x': 2.0, 'y': 2.0}) is None
    assert 'vùng xám' in sg.clearance_warning('C', view, {'x': 2.0, 'y': 0.2})
    assert 'ngoài map' in sg.clearance_warning('D', view, {'x': 9.0, 'y': 9.0})


def test_special_keys_are_not_commands():
    for k in (0xFF51, 0xFF52, 0xFF50, 0xFF67, 0x01000012, -1):   # Left Up Home Menu QtLeft none
        assert not sg.is_char_key(k)
    for c in 'qQ g12 ':
        assert sg.is_char_key(ord(c))
    assert sg.is_char_key(0x100000 | ord('q'))                   # with a modifier flag


def test_battery_chip():
    assert sg.battery_chip(None) == ('Pin ?', (150, 150, 150))
    assert sg.battery_chip(80, age_s=1)[1] == sg.GREEN
    assert sg.battery_chip(30, age_s=1)[1] == sg.AMBER
    assert sg.battery_chip(12, age_s=1) == ('Pin 12%', sg.RED)
    assert sg.battery_chip(12, charging=True, age_s=1) == ('Sạc 12%', sg.GREEN)
    assert sg.battery_chip(80, age_s=60)[0] == 'Pin ?'       # robot gone quiet


def test_rows_keep_one_height_unless_aliases_are_shown():
    four = sg.layout(['A', 'B', 'C', 'D'])
    five = sg.layout(['A', 'B', 'C', 'D', 'S'])
    h = lambda r: r.y1 - r.y0                                       # noqa: E731
    assert h(four['station:A']) == h(five['station:A']) == 46
    assert h(sg.layout(['A', 'B'], tall_rows=True)['station:A']) > 46


def test_buttons_greyed_when_they_cannot_be_used():
    seen = []
    real = sg._button

    def spy(d, rect, text, kind='normal', size=17):
        seen.append((text, kind))
        real(d, rect, text, kind, size)
    sg._button = spy
    try:
        sg.render_left({'stations': [{'id': 'A', 'name': 'trạm A', 'pose': None}],
                        'selected': None, 'robot_ok': False, 'has_map': False, 'mode': 'IDLE'})
    finally:
        sg._button = real
    kinds = dict(seen)
    assert kinds['Chọn trạm trước (bấm dòng / phím chữ)'] == 'disabled'
    assert kinds['Xóa vị trí  [Del]'] == 'disabled'
    assert kinds['Chọn trên map  [P]'] == 'disabled'
    assert kinds['Dừng  [0]'] == 'disabled'
    assert [k for k in kinds.values() if k == 'primary'] == []


def test_long_message_gets_an_ellipsis_not_cut_silently():
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    f = gr.font(14, True)
    msg = 'chữ dài ' * 60
    lines = sg.message_lines(d, msg, f, sg.PANEL_W - 30)
    assert len(lines) == 3 and lines[2].endswith('…')
    assert all(gr.text_w(d, line, f) <= sg.PANEL_W - 30 for line in lines)
    short = 'Đã lưu trạm A'
    assert sg.message_lines(d, short, f, sg.PANEL_W - 30) == [short]
    left, _ = sg.render_left({'stations': STATIONS, 'selected': 'A', 'message': msg,
                              'message_colour': gr.RED})
    assert left.size == (sg.PANEL_W, sg.PANEL_H)


def test_go_and_here_need_a_marked_station():
    seen = []
    real = sg._button

    def spy(d, rect, text, kind='normal', size=17):
        seen.append((text, kind))
        real(d, rect, text, kind, size)
    sg._button = spy
    try:
        sg.render_left({'stations': [{'id': 'A', 'name': 'trạm A', 'pose': None}],
                        'selected': 'A', 'robot_ok': True, 'mode': 'NAV_READY',
                        'nav_ready': True})
    finally:
        sg._button = real
    kinds = dict(seen)
    assert kinds['Đi tới A  [G]'] == 'disabled' and kinds['Ở trạm A  [I]'] == 'disabled'


def test_laser_dots_stay_inside_the_map():
    grid = sg.occupancy_to_image([0] * 100 * 80, 100, 80)
    mv = gr.MapView(grid, 0.05, (0.0, 0.0), max_w=sg.MAP_W, max_h=sg.PANEL_H - 34)
    far = np.array([[2.5, -0.05]] * 50)                        # just below the map
    img = np.array(sg.render_right(mv, STATIONS, (1.0, 1.0, 0.0), 'A', scan=far))
    img = img[:mv.base.size[1] + 8]                    # the map and just below (not the legend)
    assert not ((img[..., 0] == sg.SCAN_RED[0]) & (img[..., 1] == sg.SCAN_RED[1])
                & (img[..., 2] == sg.SCAN_RED[2])).any()
