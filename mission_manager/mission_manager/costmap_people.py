"""Which part of Nav2's costmap is a person, so the web can draw it in red.

The costmap only says "occupied". A cell belongs to a person when the camera sees someone
there; it stays theirs after they leave the camera's view, while the laser still sees them
or the old mark is still in the costmap. Someone the camera never saw is not known to be a
person. In simulation their true positions are known, so all of them are red."""
from __future__ import annotations

import numpy as np

LETHAL = 100
BODY_M = 0.45          # laser marks this close to a seen person are that person
REACH_M = 1.5          # how far the costs around a person go (inflation, proxemics layer)
TRAIL_S = 5.0          # a person's last positions count too: the costmap runs behind them
WALL_CELLS = 2         # laser marks this close to a map wall are the wall


def grown(mask, cells):
    """The mask and everything up to `cells` cells away (square)."""
    out = mask.copy()
    for _ in range(cells):
        out[1:] |= out[:-1].copy()
        out[:-1] |= out[1:].copy()
        out[:, 1:] |= out[:, :-1].copy()
        out[:, :-1] |= out[:, 1:].copy()
    return out


def _nearest(cells, others):
    """Distance in cells from each of `cells` (n, 2) to the closest of `others` (m, 2)."""
    best = np.full(len(cells), np.inf, np.float32)
    for part in np.array_split(others, max(1, len(others) // 64)):
        if len(part):
            d = cells[:, None, :].astype(np.float32) - part[None, :, :]
            best = np.minimum(best, np.sqrt((d ** 2).sum(-1)).min(1))
    return best


class PeopleCells:
    def __init__(self):
        self._marks = None            # laser marks that are people (mask over the grid)
        self._lethal = None
        self._seen = np.empty((0, 2), np.float32)     # (row, col) of people seen now
        self._trail = []              # [(time, seen)] of the last TRAIL_S
        self._res = 0.05

    def update(self, grid, frame, people, walls=None, now=0.0):
        """people: [(x, y), ...] on the map; walls: mask of the map's walls, same shape.
        True if what mask() answers may have changed."""
        res, ox, oy = frame
        lethal = grid >= LETHAL
        if walls is not None and walls.shape == grid.shape:
            lethal &= ~walls
        if self._marks is None or self._marks.shape != grid.shape:
            self._marks = np.zeros(grid.shape, bool)
            self._lethal = np.zeros(grid.shape, bool)
        seen = np.array([[(y - oy) / res, (x - ox) / res] for x, y in people],
                        np.float32).reshape(-1, 2).round()
        self._trail = [q for q in self._trail if now - q[0] <= TRAIL_S] + [(now, seen)]
        reach = BODY_M / res
        marks = self._marks & lethal
        cells = np.argwhere(lethal & ~marks)
        if len(cells):
            mine = _nearest(cells, np.concatenate([q[1] for q in self._trail])) <= reach
            # a new mark next to an old one: the person walked on, out of the camera's view
            fresh = ~self._lethal[cells[:, 0], cells[:, 1]]
            mine |= fresh & (_nearest(cells, np.argwhere(self._marks)) <= reach)
            marks[tuple(cells[mine].T)] = True
        changed = not (np.array_equal(marks, self._marks) and np.array_equal(seen, self._seen))
        self._marks, self._lethal, self._seen, self._res = marks, lethal, seen, res
        return changed

    def mask(self, grid):
        """The cells whose cost comes from a person: closer to one than to anything else."""
        out = np.zeros(grid.shape, bool)
        if self._marks is None or self._marks.shape != grid.shape:
            return out
        sources = np.concatenate([np.argwhere(self._marks), self._seen])
        if not len(sources):
            return out
        reach = REACH_M / self._res
        lo = np.maximum(sources.min(0) - reach, 0).astype(int)
        hi = (sources.max(0) + reach + 1).astype(int)
        near = np.argwhere(grid[lo[0]:hi[0], lo[1]:hi[1]] > 0) + lo
        d = _nearest(near, sources)
        near, d = near[d <= reach], d[d <= reach]
        others = np.argwhere((grid >= LETHAL) & ~self._marks)
        others = others[((others >= lo - reach) & (others <= hi + reach)).all(1)]
        out[tuple(near[d < _nearest(near, others)].T)] = True
        return out
