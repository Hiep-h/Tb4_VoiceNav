import math

import numpy as np

from voice_person_perception import proxemics as px

META = {'width': 100, 'height': 80, 'resolution': 0.05, 'origin_x': -1.0, 'origin_y': -2.0}


def cost_at(grid, x, y):
    c = int((x - META['origin_x']) / META['resolution'])
    r = int((y - META['origin_y']) / META['resolution'])
    return int(grid[r, c])


def test_body_is_lethal_and_far_is_free():
    p = px.Params()
    assert px.person_cost(np.array(0.1), np.array(0.0), 0, 0, p) == 100
    assert px.person_cost(np.array(1.8), np.array(0.0), 0, 0, p) == 0


def test_standing_person_is_round():
    p = px.Params()
    a = px.person_cost(np.array(0.6), np.array(0.0), 0, 0, p)
    b = px.person_cost(np.array(0.0), np.array(-0.6), 0, 0, p)
    assert math.isclose(float(a), float(b))
    assert 0 < a < p.peak


def test_walking_person_needs_more_room_in_front():
    p = px.Params()
    front = px.person_cost(np.array(0.7), np.array(0.0), 0.8, 0.0, p)
    back = px.person_cost(np.array(-0.7), np.array(0.0), 0.8, 0.0, p)
    side = px.person_cost(np.array(0.0), np.array(0.7), 0.8, 0.0, p)
    assert front > side and front > back


def test_slow_drift_counts_as_standing():
    p = px.Params()
    a = px.person_cost(np.array(0.7), np.array(0.0), 0.05, 0.0, p)
    b = px.person_cost(np.array(-0.7), np.array(0.0), 0.05, 0.0, p)
    assert math.isclose(float(a), float(b))


def test_render_places_person_in_map_cells_row0_bottom():
    grid, window = px.render(META, [(1.0, 0.0, 0.0, 0.0)])
    assert grid.shape == (80, 100) and grid.dtype == np.int8
    assert cost_at(grid, 1.0, 0.0) == 100
    assert cost_at(grid, 1.0 + 0.6, 0.0) > 0
    assert cost_at(grid, -0.9, -1.9) == 0
    r0, r1, c0, c1 = window
    assert r0 <= 40 < r1 and c0 <= 40 < c1
    assert not grid[:r0].any() and not grid[r1:].any()
    assert not grid[:, :c0].any() and not grid[:, c1:].any()


def test_render_takes_maximum_of_two_people_and_clears_old():
    out = np.full((80, 100), 50, np.int8)
    grid, _ = px.render(META, [(0.5, 0.0, 0, 0), (1.5, 0.0, 0, 0)], out=out)
    assert grid is out
    assert cost_at(grid, -0.9, 1.9) == 0            # old content cleared
    mid = cost_at(grid, 1.0, 0.0)
    single, _ = px.render(META, [(0.5, 0.0, 0, 0)])
    assert mid >= cost_at(single, 1.0, 0.0)


def test_render_ignores_people_off_the_map():
    grid, window = px.render(META, [(50.0, 50.0, 0, 0)])
    assert window is None and grid.max() == 0


def test_tracks_velocity_and_ttl():
    tr = px.Tracks(ttl_s=1.0, alpha=1.0)
    tr.update(0.0, [(7, 0.0, 0.0)])
    out = tr.update(0.5, [(7, 0.5, 0.0)])
    (x, y, vx, vy), = out
    assert math.isclose(vx, 1.0, abs_tol=1e-6) and abs(vy) < 1e-6
    assert len(tr.update(1.2, [])) == 1             # kept for ttl
    assert tr.update(2.0, []) == []                 # then dropped


def test_tracks_without_id_have_no_velocity():
    tr = px.Tracks()
    assert tr.update(0.0, [(None, 1.0, 2.0)]) == [(1.0, 2.0, 0.0, 0.0)]


def test_zones():
    assert px.zone(0.3) == 'intimate'
    assert px.zone(1.0) == 'personal'
    assert px.zone(2.0) == 'social'
