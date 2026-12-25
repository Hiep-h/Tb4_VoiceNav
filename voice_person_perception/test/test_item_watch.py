"""Checking goods at the pickup: looks for some seconds, bottle/cup mistakes, saved pictures."""

import json
from types import SimpleNamespace

import cv2
import numpy as np

from voice_person_perception import item_check as ic
from voice_person_perception import item_train as it

LIGHTER = {'coco': {}, 'own': {'bật lửa': 0.8}, 'own_boxes': {'bật lửa': (80, 40, 120, 180)}}


def bottle(score=0.8, box=(75, 35, 125, 185), **own):
    return dict({'coco': {'bottle': score}, 'coco_boxes': {'bottle': box}}, **own)


def names(found):
    return [f['name'] for f in found]


def test_bottle_on_our_own_thing_is_dropped():
    both = bottle(own={'pin': 0.87}, own_boxes={'pin': (80, 40, 120, 180)})
    assert names(ic.decide([both] * 5)[1]) == ['pin']
    elsewhere = bottle(box=(180, 0, 240, 100), own={'pin': 0.87},
                       own_boxes={'pin': (20, 40, 120, 180)})
    assert names(ic.decide([elsewhere] * 5)[1]) == ['chai', 'pin']


def test_scissors_may_go_and_are_not_called_a_bottle():
    assert 'scissors' not in ic.BANNED_COCO and 'kéo' in ic.OWN_ALLOWED
    seen = bottle(own={}, allowed_boxes={'kéo': (80, 40, 120, 180)})
    assert ic.decide([seen] * 5) == (True, [])
    lighter = dict(seen, own={'bật lửa': 0.8}, own_boxes={'bật lửa': (0, 0, 30, 60)})
    assert names(ic.decide([lighter] * 5)[1]) == ['bật lửa']            # next to scissors


def test_bottle_alone_needs_a_better_score_and_more_pictures():
    assert ic.decide([bottle(0.6)] * 5)[0]
    assert ic.decide([bottle()] * 2 + [{}] * 3)[0]
    assert names(ic.decide([bottle()] * 3 + [{}] * 2)[1]) == ['chai']


def test_a_weak_own_score_does_not_hide_the_bottle():
    one = bottle(own={'pin': 0.6}, own_boxes={'pin': (80, 40, 120, 180)})
    assert names(ic.decide([one] + [bottle()] * 4)[1]) == ['chai']      # own seen only once


def test_watch_finds_a_late_thing_and_stops():
    w = ic.Watch()
    assert not any(w.add({}) for _ in range(20))
    assert not w.add(LIGHTER)
    assert w.add(LIGHTER) and names(w.found()) == ['bật lửa']


def test_watch_single_alarms_far_apart_do_not_add_up():
    w = ic.Watch()
    for _ in range(4):
        assert not any(w.add(f) for f in [LIGHTER] + [{}] * 5)
    assert w.found() == []


def test_watch_waits_for_a_better_name_than_bottle():
    w = ic.Watch()
    assert not any(w.add(bottle()) for _ in range(4))
    assert names(w.found()) == ['chai']                                 # nothing better came
    assert not w.add(dict(bottle(), **{k: LIGHTER[k] for k in ('own', 'own_boxes')}))
    assert w.add(dict(bottle(), **{k: LIGHTER[k] for k in ('own', 'own_boxes')}))
    assert names(w.found()) == ['bật lửa']


def test_look_until_counts_from_the_end_of_the_sentence():
    assert ic.look_until(10, 11, 5) == 15
    assert ic.look_until(10, 11, 5, spoke_at=12) == 17
    assert ic.look_until(10, 13, 5, speaking=True) == 18
    assert ic.look_until(10, 30, 5, speaking=True) == 19                # not for ever


def test_changed_and_sharpness():
    rng = np.random.default_rng(0)
    empty = np.full((250, 250, 3), 150, np.uint8)
    noisy = np.clip(empty + rng.normal(0, 4, empty.shape), 0, 255).astype(np.uint8)
    held = noisy.copy()
    cv2.rectangle(held, (90, 60), (130, 180), (20, 20, 190), -1)
    assert not ic.changed(empty, noisy) and ic.changed(empty, held)
    assert ic.sharpness(cv2.blur(held, (15, 15))) < ic.BLUR_RATIO * ic.sharpness(held)


def test_every_check_is_saved_and_old_ones_go(tmp_path):
    (tmp_path / 'của tôi').mkdir()                                      # not a check: stays
    for k in range(4):
        (tmp_path / f'26010{k + 1}-000000_hop-le').mkdir()
    frames = [np.zeros((50, 50, 3), np.uint8)] * 30
    folder = ic.save_check(str(tmp_path), frames, {'result': 'hop-le', 'found': []}, keep=3)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert len(left) == 4 and 'của tôi' in left and '260104-000000_hop-le' in left
    files = sorted(p.name for p in (tmp_path / folder).iterdir())
    assert len(files) == 9 and files[0] == '01.jpg' and files[-2] == '30.jpg'
    assert json.loads((tmp_path / folder / 'ket_qua.json').read_text())['result'] == 'hop-le'


class FakeYolo:
    """Sees the lighter only in enlarged parts."""

    def __init__(self, score, whole=False):
        self.score, self.whole, self.calls = score, whole, []

    def predict(self, source, **_):
        parts = source if isinstance(source, list) else [source]
        self.calls.append(len(parts))
        out = []
        for k in range(len(parts)):
            hit = self.whole or (isinstance(source, list) and k == 3)
            out.append(SimpleNamespace(names={0: 'bật lửa', 1: it.OTHER}, boxes=SimpleNamespace(
                cls=np.array([0, 1] if hit else []), conf=np.array([self.score, 0.9] if hit
                                                                   else []),
                xyxy=np.array([[10, 20, 30, 40], [0, 0, 5, 5]] if hit else []))))
        return out


def test_zoom_only_when_asked_and_with_its_own_limit():
    frame = np.zeros((250, 250, 3), np.uint8)
    assert it.own_seen(FakeYolo(0.8), frame, 0.5) == {}
    y = FakeYolo(0.8)
    assert it.own_seen(y, frame, 0.5, 0.7) == {'bật lửa': (0.8, (110, 120, 130, 140))}
    assert y.calls == [1, 5]
    allowed = it.own_seen(FakeYolo(0.8, whole=True), frame, 0.5, 0.7, ('bật lửa',))
    assert allowed['bật lửa'][1] == (10, 20, 30, 40)       # allowed: still looked closer
    assert it.own_seen(FakeYolo(0.6), frame, 0.5, 0.7) == {}
