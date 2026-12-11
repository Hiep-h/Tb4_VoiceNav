import math
import time

import numpy as np
import pytest

from robot_bringup import pose_search as ps

RES = 0.05


def room(walls, w=160, h=120):
    """Free room (254) with border + extra wall rectangles (metres, origin 0,0)."""
    g = np.full((h, w), 254, np.uint8)
    g[:2, :] = g[-2:, :] = 0
    g[:, :2] = g[:, -2:] = 0
    for x0, y0, x1, y1 in walls:
        c0, c1 = int(x0 / RES), int(x1 / RES)
        r0, r1 = h - int(y1 / RES), h - int(y0 / RES)
        g[r0:r1, c0:c1] = 0
    return g


def cast(grey, pose, n=360, max_m=6.0):
    """Simulated laser at pose -> points in base_link (laser at the centre)."""
    h = grey.shape[0]
    pts = []
    for a in np.linspace(-math.pi, math.pi, n, endpoint=False):
        th = pose[2] + a
        for r in np.arange(0.36, max_m, RES / 2):
            x, y = pose[0] + r * math.cos(th), pose[1] + r * math.sin(th)
            c, row = int(x / RES), int(h - y / RES)
            if not (0 <= c < grey.shape[1] and 0 <= row < h):
                break
            if grey[row, c] <= 50:
                pts.append((r * math.cos(a), r * math.sin(a)))
                break
    return np.array(pts)


# an L-shaped room with a pillar: not symmetric
LAB = room([(3.0, 2.0, 3.5, 2.5), (5.5, 0.0, 8.0, 2.5), (0.0, 4.5, 1.5, 6.0)])


def angdiff(a, b):
    return abs(math.atan2(math.sin(a - b), math.cos(a - b)))


def test_finds_the_pose_near_the_guess():
    truth = (2.1, 1.3, math.radians(100))
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    pts = cast(LAB, truth)
    fit = ps.search(field, pts, center=(2.4, 1.6, math.radians(80)), xy=0.6, yaw=0.6)
    assert math.hypot(fit.pose[0] - truth[0], fit.pose[1] - truth[1]) < 0.05
    assert angdiff(fit.pose[2], truth[2]) < math.radians(2)
    assert fit.ratio > 0.9 and fit.unique and fit.free


def test_wide_search_any_heading():
    truth = (4.0, 3.6, math.radians(-150))
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    pts = cast(LAB, truth)
    t0 = time.monotonic()
    fit = ps.search(field, pts, center=(3.2, 2.8, 0.0), xy=1.6, yaw=math.pi,
                    xy_step=0.1, yaw_step=math.radians(4))
    assert time.monotonic() - t0 < 20
    assert math.hypot(fit.pose[0] - truth[0], fit.pose[1] - truth[1]) < 0.07
    assert angdiff(fit.pose[2], truth[2]) < math.radians(3)


def test_long_empty_corridor_is_not_unique():
    corridor = room([], w=400, h=40)               # 20 m x 2 m, nothing along it
    field = ps.DistanceField(corridor, RES, (0.0, 0.0))
    pts = cast(corridor, (10.0, 1.0, 0.0), max_m=3.0)
    fit = ps.search(field, pts, center=(10.0, 1.0, 0.0), xy=0.6, yaw=0.3)
    assert not fit.unique                           # 0.5 m further looks the same


def test_wrong_map_is_a_low_ratio():
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    other = room([(1.0, 1.0, 2.0, 2.0), (5.0, 3.5, 6.0, 4.5)], w=110, h=100)  # other room
    pts = cast(other, (3.0, 2.6, 0.3))
    fit = ps.search(field, pts, center=(4.0, 3.0, 0.3), xy=0.3, yaw=0.2)
    assert fit.ratio < 0.6


def test_occupancy_grid_rows_bottom_first():
    data = [0] * 12
    data[0] = 100                                   # bottom-left cell
    f = ps.DistanceField.from_occupancy(data, 4, 3, 1.0, (0.0, 0.0))
    assert f.grey[2, 0] == 0 and f.grey[0, 0] == 254
    assert f.lookup(np.array([0.5]), np.array([0.5]))[0] == 0.0


def test_laser_mounting_turned_90_degrees():
    # a TB4 RPLIDAR frame is turned +90 deg: its angle 0 points to the robot's left
    pts = ps.scan_to_base([1.0], 0.0, 0.1, laser_x=-0.04, laser_yaw=math.pi / 2, min_m=0.1)
    assert pts[0] == pytest.approx((-0.04, 1.0), abs=1e-9)
    flipped = ps.scan_to_base([1.0], math.pi / 2, 0.1, mirror=True, min_m=0.1)
    assert flipped[0] == pytest.approx((0.0, -1.0), abs=1e-9)


def test_dock_guess_from_station():
    x, y, yaw = ps.dock_guess_from_station(1.0, 2.0, 0.0)
    assert (x, y) == pytest.approx((0.65, 2.0)) and abs(yaw) == pytest.approx(math.pi)


class Info:
    width, height, resolution = 100, 80, 0.05

    class origin:
        class position:
            x, y = -1.0, -2.0


def test_saved_pose_per_map(tmp_path):
    path = str(tmp_path / 'dock.json')
    key = ps.map_key(Info)
    assert key == '100x80@0.050(-1.00,-2.00)'
    assert ps.load_saved(key, path) is None
    ps.save(key, (0.04, -0.09, 1.83), path)
    ps.save('other', (9, 9, 0), path)
    assert ps.load_saved(key, path) == (0.04, -0.09, 1.83)


def test_station_s(tmp_path):
    f = tmp_path / 'dest.yaml'
    f.write_text('destinations:\n- {id: A, pose: {x: 1, y: 1, yaw: 0}}\n'
                 '- {id: s, pose: {x: 0.4, y: -0.1, yaw: -1.3}}\n')
    assert ps.station_s(str(f)) == (0.4, -0.1, -1.3)
    assert ps.station_s(str(tmp_path / 'none.yaml')) is None


def test_refine_sits_the_points_on_the_walls_below_one_cell():
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    rng = np.random.default_rng(1)
    for truth in [(2.113, 1.287, math.radians(101.3)), (4.03, 3.31, math.radians(-148.7))]:
        pts = cast(LAB, truth, n=720)
        pts = pts * (1 + rng.normal(0, 0.01, (len(pts), 1)))       # ~1 % range noise
        start = (truth[0] + 0.03, truth[1] - 0.025, truth[2] + math.radians(1.5))
        pose, rms = ps.refine(field, pts, start)
        assert math.hypot(pose[0] - truth[0], pose[1] - truth[1]) < 0.02
        assert angdiff(pose[2], truth[2]) < math.radians(0.5)
        assert rms < 0.05


def test_refine_ignores_points_far_from_walls():
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    truth = (2.1, 1.3, 0.4)
    pts = cast(LAB, truth)
    clutter = np.array([[0.8, 0.1], [0.9, 0.12], [1.0, 0.1]] * 20)   # a person / chair
    clean, _ = ps.refine(field, pts, (2.12, 1.31, 0.41))
    pose, _ = ps.refine(field, np.vstack([pts, clutter]), (2.12, 1.31, 0.41))
    assert math.hypot(pose[0] - clean[0], pose[1] - clean[1]) < 0.005
    assert math.hypot(pose[0] - truth[0], pose[1] - truth[1]) < 0.03


def test_through_wall_catches_the_wrong_map_that_shares_outer_walls():
    # the room of test_wrong_map: same outer walls, other inside -> its rays cross the
    # pillar / L-block of LAB
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    truth = (2.1, 1.3, math.radians(100))
    assert ps.through_wall_ratio(field, cast(LAB, truth), truth) < 0.02
    other = room([(1.0, 1.0, 7.0, 1.2)])                 # shares outer walls (74 % fit)
    pts = cast(other, (4.0, 3.0, 0.3))
    assert ps.through_wall_ratio(field, pts, (4.0, 3.0, 0.3)) > 0.15


class Info2:
    width, height, resolution = 4, 3, 0.05

    class origin:
        class position:
            x, y = 0.0, 0.0


def test_map_key_changes_with_the_cells():
    a = ps.map_key(Info2, [0] * 12)
    b = ps.map_key(Info2, [0] * 11 + [100])
    assert a != b and a.startswith('4x3@0.050') and ps.map_key(Info2, [0] * 12) == a


def test_dock_pose_in_the_stations_file(tmp_path):
    f = tmp_path / 'dest.yaml'
    f.write_text('# trạm lab\n# map lab.yaml\ndestinations:\n'
                 '- {id: S, name: trạm sạc, pose: {x: 0.4, y: -0.1, yaw: -1.3}}\n')
    assert ps.stations_dock_pose(str(f)) is None
    ps.save_to_stations(str(f), (0.04, -0.09, 1.8312))
    assert ps.stations_dock_pose(str(f)) == (0.04, -0.09, 1.8312)
    text = f.read_text()
    assert text.startswith('# trạm lab\n# map lab.yaml\n')
    assert ps.station_s(str(f)) == (0.4, -0.1, -1.3)        # stations kept
    assert (tmp_path / 'dest.yaml.bak').exists()


def test_fine_search_does_not_land_inside_a_wall():
    field = ps.DistanceField(LAB, RES, (0.0, 0.0))
    truth = (2.6, 2.25, 0.0)                    # 0.4 m in front of the pillar's left side
    fit = ps.search(field, cast(LAB, truth), center=truth, xy=0.4, yaw=0.3)
    assert fit.free and field.free_at(*fit.pose[:2])
