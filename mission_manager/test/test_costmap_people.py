"""People are drawn red in the web costmap, walls and boxes stay blue."""
import io
from types import SimpleNamespace

import numpy as np
from PIL import Image

from mission_manager.bridge import COSTMAP_COLORS, PERSON_COLORS, Bridge
from mission_manager.costmap_people import PeopleCells, grown

FRAME = (0.05, 0.0, 0.0)


def blobs(*centres, shape=(100, 200)):
    """Laser marks (3 x 3 lethal) with a margin of cost around them, at (row, col)."""
    r, c = np.mgrid[:shape[0], :shape[1]]
    grid = np.zeros(shape, np.int8)
    for y, x in centres:
        grid = np.maximum(grid, np.where(np.hypot(r - y, c - x) < 9, 50, 0)).astype(np.int8)
        grid[y - 1:y + 2, x - 1:x + 2] = 100
    return grid


def test_the_person_is_marked_and_the_box_is_not():
    cells, grid = PeopleCells(), blobs((50, 50), (50, 90))
    assert cells.update(grid, FRAME, [(2.5, 2.5)])                # col 50, row 50
    mask = cells.mask(grid)
    assert mask[50, 50] and mask[50, 57] and not mask[50, 90] and not mask[50, 84]
    assert not mask[grid == 0].any()
    assert not cells.update(grid, FRAME, [(2.5, 2.5)])            # nothing new: same image


def test_a_person_out_of_view_stays_red_until_the_mark_goes():
    cells = PeopleCells()
    cells.update(blobs((50, 50)), FRAME, [(2.5, 2.5)])
    walked = blobs((50, 57), (50, 120))                          # and a box comes into view
    cells.update(walked, FRAME, [])
    mask = cells.mask(walked)
    assert mask[50, 57] and not mask[50, 120]
    empty = blobs((50, 120))
    cells.update(empty, FRAME, [])
    assert not cells.mask(empty).any()


def test_the_costmap_runs_behind_someone_walking():
    cells, empty = PeopleCells(), blobs()
    cells.update(empty, FRAME, [(2.5, 2.5)])
    cells.update(empty, FRAME, [(3.1, 2.5)])
    late = blobs((50, 50))                                       # where they were a second ago
    cells.update(late, FRAME, [(3.7, 2.5)], now=2.0)
    assert cells.mask(late)[50, 50]


def test_a_box_where_someone_was_long_ago_is_not_a_person():
    cells, box = PeopleCells(), blobs((50, 50))
    cells.update(blobs(), FRAME, [(2.5, 2.5)])
    cells.update(box, FRAME, [], now=10.0)
    assert not cells.mask(box).any()


def test_never_seen_means_not_a_person():
    cells, grid = PeopleCells(), blobs((50, 50))
    cells.update(grid, FRAME, [])
    assert not cells.mask(grid).any()


def test_a_wall_next_to_a_person_stays_blue():
    grid = blobs((50, 50))
    grid[:, 56] = 100
    walls = np.zeros(grid.shape, bool)
    walls[:, 56] = True
    cells = PeopleCells()
    cells.update(grid, FRAME, [(2.5, 2.5)], grown(walls, 2))
    mask = cells.mask(grid)
    assert mask[50, 50] and not mask[:, 56].any()


def test_red_in_the_image_of_the_web():
    bridge = Bridge(None, SimpleNamespace(unfinished_orders=lambda: [],
                                          setting=lambda name, default: default))
    grid = blobs((50, 50), (50, 90))
    bridge.set_map([0] * grid.size, 200, 100, *FRAME)
    bridge.robot = {'x': 0.5, 'y': 2.5, 'yaw': 0.0}
    bridge.persons = {'persons': [{'distance_m': 2.0, 'bearing_deg': 0.0}]}
    bridge.seen['person'] = bridge.clock()
    bridge.set_costmap(grid.ravel().tolist(), 200, 100, *FRAME)
    img = np.asarray(Image.open(io.BytesIO(bridge.costmap_png())))
    left, right = img[:, :17], img[:, -17:]
    assert tuple(left[8, 8][:3]) == PERSON_COLORS[1]
    assert tuple(right[8, 8][:3]) == COSTMAP_COLORS[1]


def test_in_simulation_people_behind_the_robot_are_red_too():
    bridge = Bridge(None, SimpleNamespace(unfinished_orders=lambda: [],
                                          setting=lambda name, default: default))
    grid = blobs((50, 50))
    bridge.sim_people({'people': [{'x': 2.5, 'y': 2.5}]})
    bridge.set_costmap(grid.ravel().tolist(), 200, 100, *FRAME)
    img = Image.open(io.BytesIO(bridge.costmap_png()))
    assert img.getpixel((8, 8))[:3] == PERSON_COLORS[1]
