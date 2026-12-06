from voice_person_perception.dock_watch import DockWatcher


def run(w, steps):
    """steps: (time, is_docked, pose) -> list of events."""
    return [e for e in (w.update(t, d, p) for t, d, p in steps) if e]


def test_saves_the_pose_where_the_robot_stops_after_undock():
    w = DockWatcher(still_s=1.0)
    steps = [(0.0, True, (0.0, 0.0, 0.0)), (0.5, True, (0.0, 0.0, 0.0)),
             (1.0, False, (0.0, 0.0, 0.0))]                 # /undock starts
    steps += [(1.0 + 0.2 * i, False, (-0.05 * i, 0.0, 0.0)) for i in range(1, 8)]  # backs out
    steps += [(2.6 + 0.2 * i, False, (-0.35, 0.0, 0.0)) for i in range(1, 8)]      # stopped
    assert run(w, steps) == [('settled', (-0.35, 0.0, 0.0))]


def test_nothing_while_docked_or_when_status_unknown():
    w = DockWatcher()
    assert run(w, [(t, True, (0, 0, 0)) for t in range(5)]) == []
    w2 = DockWatcher()
    assert run(w2, [(t, None, (0, 0, 0)) for t in range(5)]) == []   # no /dock_status


def test_started_away_from_the_dock_is_not_a_departure():
    w = DockWatcher()
    assert run(w, [(t, False, (1, 1, 0)) for t in range(30)]) == []


def test_no_map_pose_is_reported_once():
    w = DockWatcher(no_pose_s=5.0)
    steps = [(0, True, None), (1, False, None)] + [(t, False, None) for t in range(2, 12)]
    assert run(w, steps) == [('no_pose', None)]


def test_back_on_the_dock_cancels():
    w = DockWatcher()
    steps = [(0, True, None), (1, False, (0, 0, 0)), (1.2, True, (0, 0, 0))]
    steps += [(t, True, (0, 0, 0)) for t in range(2, 6)]
    assert run(w, steps) == []


def test_driven_away_without_stopping_saves_nothing():
    """R6.5: undock, then drive off drawing the map for 30 s without stopping."""
    w = DockWatcher(timeout_s=20.0)
    steps = [(0.0, True, (0, 0, 0)), (1.0, False, (0, 0, 0))]
    steps += [(1.0 + 0.2 * i, False, (0.1 * i, 0.0, 0.0)) for i in range(1, 160)]
    assert run(w, steps) == []
