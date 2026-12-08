import math

import numpy as np

from voice_person_perception import scan_match as sm
from voice_person_perception import station_gui as sg


def room(w=100, h=80):
    """10 x 8 m room at 0.1 m/cell, origin (0, 0), walls on the border, a pillar."""
    g = np.full((h, w), 254, dtype=np.uint8)
    g[0, :] = g[-1, :] = g[:, 0] = g[:, -1] = 0
    g[30:40, 60:70] = 0           # pillar: makes the room not symmetric
    return g


def fake_scan(grey, res, pose, n=360, max_r=12.0):
    """Ray-cast the map from pose (x, y, yaw): ranges with angle_min -pi, step 2pi/n."""
    h = grey.shape[0]
    ranges = []
    for i in range(n):
        a = pose[2] - math.pi + i * 2 * math.pi / n
        r = 0.0
        while r < max_r:
            r += res / 2
            x, y = pose[0] + r * math.cos(a), pose[1] + r * math.sin(a)
            col, row = int(x / res), int(math.floor(h - y / res))
            if not (0 <= col < grey.shape[1] and 0 <= row < h):
                r = math.inf
                break
            if grey[row, col] == 0:
                break
        ranges.append(r)
    return ranges


def test_right_pose_fits_wrong_pose_does_not():
    g = room()
    field = sm.WallField(g, 0.1, (0.0, 0.0))
    true = (3.0, 2.5, 0.4)
    ranges = fake_scan(g, 0.1, true)
    good = field.match(sm.scan_points(ranges, -math.pi, 2 * math.pi / 360, true))
    assert good > 0.9
    for wrong in ((3.0, 3.0, 0.4), (3.5, 3.0, 0.4), (3.0, 2.5, 0.6), (6.0, 5.0, 2.0)):
        bad = field.match(sm.scan_points(ranges, -math.pi, 2 * math.pi / 360, wrong))
        assert bad < sm.MATCH_GOOD, (wrong, bad)
    # known limit: sliding along the long walls keeps those walls on the scan
    along = field.match(sm.scan_points(ranges, -math.pi, 2 * math.pi / 360, (4.0, 2.5, 0.4)))
    assert sm.MATCH_GOOD < along < good


def test_invalid_and_far_points_dropped_and_too_few_is_none():
    pts = sm.scan_points([math.inf, float('nan'), 0.05, 1.0, 7.0], 0.0, 0.1, (0, 0, 0),
                         range_min=0.15, range_max=12.0)
    assert len(pts) == 1 and np.allclose(pts[0], [math.cos(0.3), math.sin(0.3)])
    field = sm.WallField(room(), 0.1, (0.0, 0.0))
    assert field.match(pts) is None
    assert sm.WallField(np.full((10, 10), 254, np.uint8), 0.1, (0, 0)).match(
        np.zeros((50, 2))) is None                  # no walls: cannot say


def test_points_off_the_map_are_misses():
    field = sm.WallField(room(), 0.1, (0.0, 0.0))
    assert field.match(np.full((40, 2), -5.0)) == 0.0


def test_laser_pose_from_tf_and_upside_down_mount():
    q = (0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4))       # yaw 90 deg
    x, y, yaw, mirror = sm.laser_pose_from_tf(1.0, 2.0, *q)
    assert (x, y) == (1.0, 2.0) and math.isclose(yaw, math.pi / 2) and not mirror
    _, _, yaw, mirror = sm.laser_pose_from_tf(0, 0, 1.0, 0.0, 0.0, 0.0)   # roll 180
    assert mirror and math.isclose(abs(yaw), 0.0, abs_tol=1e-9)
    # upside down: a point at +90 deg in the laser frame is at -90 deg in the map
    pts = sm.scan_points([1.0], math.pi / 2, 0.1, (0, 0, 0), mirror=True)
    assert np.allclose(pts[0], [0.0, -1.0], atol=1e-9)


def test_pose_check():
    c = sm.PoseCheck(settle_s=2.0, samples=3, good=0.5, timeout_s=15.0)
    assert c.update(0.0, 0.1) is None              # not armed
    c.arm(10.0)
    assert c.update(11.0, 0.1) is None             # still settling
    assert c.update(12.5, 0.2) is None
    assert c.update(13.0, None) is None            # no scan: no sample
    assert c.update(13.5, 0.9) is None
    assert c.update(14.0, 0.3) == ('bad', 0.3)
    assert not c.armed
    c.arm(0.0)
    for t in (2.0, 2.5):
        c.update(t, 0.8)
    assert c.update(3.0, 0.7) == ('good', 0.8)
    c.arm(0.0)
    assert c.update(16.0, 0.9) is None and not c.armed     # gave up


def test_render_right_draws_scan_and_match_label():
    from PIL import Image
    from voice_person_perception import gui_render as gr
    view = gr.MapView(Image.fromarray(room(), mode='L'), 0.1, (0.0, 0.0),
                      max_w=sg.MAP_W, max_h=sg.PANEL_H - 34)
    pts = np.array([[5.0, 4.0]] * 10)
    img = sg.render_right(view, [], None, None, scan=pts, match=0.3)
    px, py = view.to_px(5.0, 4.0)
    assert img.getpixel((int(px), int(py))) == sg.SCAN_RED
    assert sg.match_label(0.3) == ('Khớp tường 30%', sg.AMBER)
    assert sg.match_label(0.8)[1] == sg.GREEN and sg.match_label(None) is None


def test_occupancy_grid_to_map_image():
    from voice_person_perception.localize_runner import occupancy_to_grey
    # 3 wide, 2 high; OccupancyGrid row 0 is the bottom of the map
    grey = occupancy_to_grey([0, 100, -1,
                              70, 10, 0], 3, 2)
    assert grey.tolist() == [[0, 254, 254],              # top row = grid row 1
                             [254, 0, 205]]
    field = sm.WallField(grey, 1.0, (0.0, 0.0))
    assert field.walls == 2
