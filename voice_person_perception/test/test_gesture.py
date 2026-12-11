"""Cử chỉ tay: what counts as a meant 👍 / ✋ (no MediaPipe needed)."""

from types import SimpleNamespace as NS

from voice_person_perception import contract
from voice_person_perception.gesture import OPEN_PALM, THUMB_UP, GestureHold, best_hand


def run(hold, frames, dt=0.125):
    out = []
    for i, f in enumerate(frames):
        got = hold.feed(i * dt, *f)
        if got:
            out.append((round(i * dt, 3), got))
    return out


def test_held_one_second_fires_once_then_cools_down():
    h = GestureHold()
    frames = [(THUMB_UP, 0.9, 0.4)] * 40           # 5 s of 👍
    fired = run(h, frames)
    assert fired[0] == (1.0, THUMB_UP)
    assert all(t - a >= 3.0 for (a, _), (t, _) in zip(fired, fired[1:]))   # cooldown


def test_short_dropouts_are_fine_long_ones_restart():
    h = GestureHold()
    frames = [(OPEN_PALM, 0.9, 0.4)] * 4 + [(None, 0, 0)] * 2 + [(OPEN_PALM, 0.9, 0.4)] * 6
    assert run(h, frames) == [(1.0, OPEN_PALM)]   # 0.25 s gap kept the count
    h = GestureHold()
    frames = [(OPEN_PALM, 0.9, 0.4)] * 4 + [(None, 0, 0)] * 6 + [(OPEN_PALM, 0.9, 0.4)] * 6
    assert run(h, frames) == []                   # 0.75 s gap: started again, not 1 s yet


def test_far_weak_or_other_gestures_never_fire():
    assert run(GestureHold(), [(THUMB_UP, 0.9, 0.1)] * 20) == []       # hand far away
    assert run(GestureHold(), [(THUMB_UP, 0.4, 0.4)] * 20) == []       # not sure
    assert run(GestureHold(), [('VICTORY', 0.9, 0.4)] * 20) == []
    mixed = [(THUMB_UP, 0.9, 0.4), (OPEN_PALM, 0.9, 0.4)] * 10         # flickers
    assert run(GestureHold(), mixed) == []


def test_best_hand_takes_the_biggest_hand():
    def hand(name, score, y0, y1):
        return [NS(category_name=name, score=score)], [NS(x=0.5, y=y0), NS(x=0.55, y=y1)]
    small, big = hand('Open_Palm', 0.8, 0.1, 0.2), hand('Thumb_Up', 0.7, 0.2, 0.6)
    res = NS(gestures=[small[0], big[0]], hand_landmarks=[small[1], big[1]])
    g, s, size = best_hand(res)
    assert g == THUMB_UP and s == 0.7 and abs(size - 0.4) < 1e-9
    assert best_hand(NS(gestures=[], hand_landmarks=[]))[0] is None


def test_gesture_message():
    m = contract.make_gesture(12.3456, THUMB_UP, 0.876)
    assert m == {'v': contract.SCHEMA_VERSION, 'stamp': 12.346, 'gesture': THUMB_UP,
                 'score': 0.88}
