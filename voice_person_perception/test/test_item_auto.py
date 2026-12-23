"""item_teach --auto: a made-up person lays a printed object on a sheet of paper."""

import json

import cv2
import numpy as np
import pytest

from voice_person_perception import item_auto as ia
from voice_person_perception import item_check as ic
from voice_person_perception import item_teach as it
from test_item_check import label
from test_item_check import scene as table

BIG = dict(w=120, h=120)


def scene(patch=None, **kw):
    """On white paper instead of the table edge."""
    img = table(patch, **kw)
    bare = table()
    img[(img == bare).all(axis=2)] = 200
    return img


class Person:
    """Follows what `say` asks for; shows() is the picture of the moment."""

    def __init__(self, patch, light=1.0, blur=0, turn=True, hand=False):
        self.hand = hand
        self.patch, self.light, self.blur, self.turn = patch, light, blur, turn
        self.rng = np.random.default_rng(0)

    def shows(self, auto):
        img = scene()
        if auto.phase in ('mau', 'thu'):
            angle = 18 * auto.saved * self.turn if auto.phase == 'mau' else -9
            img = scene(self.patch, at=(65, 65), angle=angle)
        if self.hand:                    # an arm reaches in from below
            img = img.copy()
            img[150:, 100:150] = (90, 120, 170)
        img = np.clip(img * self.light, 0, 255).astype(np.uint8)
        if self.blur:
            img = cv2.GaussianBlur(img, (self.blur, self.blur), 0)
        noise = self.rng.integers(-3, 4, img.shape)
        return np.clip(img.astype(int) + noise, 0, 255).astype(np.uint8)


def teach(tmp_path, person, seconds=90, want=4):
    logs = []
    auto = ia.AutoTeacher(ic.Library(str(tmp_path)), 'Pin LiPo', want, logs.append)
    t = 0.0
    while t < seconds and auto.step(person.shows(auto), t):
        t += 0.05
    return auto, logs


def test_teaches_by_itself(tmp_path):
    auto, logs = teach(tmp_path, Person(label(1, **BIG)))
    assert auto.phase == 'xong' and auto.result['ok'], logs
    assert auto.saved == 4 and min(auto.result['test_inliers']) >= ic.MIN_INLIERS
    lib = ic.Library(str(tmp_path))
    assert lib.listing()[0]['samples'] == 4
    assert lib.match(scene(label(1, **BIG), at=(65, 65), angle=25))
    assert not lib.match(scene(label(7, **BIG), at=(65, 65)))


@pytest.mark.parametrize('person, why', [
    (dict(blur=31), 'mờ'),
    (dict(turn=False), 'Giống ảnh'),
])
def test_says_what_is_wrong_with_the_picture(tmp_path, person, why):
    auto, logs = teach(tmp_path, Person(label(1, **BIG), **person), seconds=20)
    assert auto.phase == 'mau' and auto.saved == (1 if why == 'Giống ảnh' else 0)
    assert why in auto.say and any('CHƯA ĐƯỢC' in x and 'Thông số' in x for x in logs)


def test_dark_room_is_said_before_anything_is_taken(tmp_path):
    auto, _ = teach(tmp_path, Person(label(1, **BIG), light=0.12), seconds=6)
    assert auto.phase == 'nen' and 'Tối' in auto.say and auto.saved == 0


def test_plain_object_is_refused(tmp_path):
    auto, _ = teach(tmp_path, Person(np.full((120, 120, 3), (40, 160, 60), np.uint8)), 15)
    assert auto.saved == 0 and auto.refused


def test_nothing_is_learned_while_a_hand_or_a_person_is_there(tmp_path):
    person = Person(label(1, **BIG))
    lib = ic.Library(str(tmp_path))
    auto = ia.AutoTeacher(lib, 'Pin', 3, lambda t: None)
    t = 0.0
    while t < 20:
        person.hand = auto.phase == 'mau'
        auto.step(person.shows(auto), t)
        t += 0.05
    assert auto.saved == 0 and not auto.refused and 'Bỏ tay' in auto.say
    person.hand = False
    for _ in range(40):
        auto.step(person.shows(auto), t)
        t += 0.05
    assert auto.saved in (1, 2)
    mask = ia.find(scene(label(1, **BIG), at=(65, 65)), auto.background)[2]
    assert 0.9 < (mask > 0).sum() / 125 ** 2 < 1.1          # the object and nothing else


def test_needs_a_plain_sheet(tmp_path):
    auto = ia.AutoTeacher(ic.Library(str(tmp_path)), 'Pin', 3, lambda t: None)
    for i in range(200):
        auto.step(scene(label(3, w=200, h=200), at=(25, 25)), 0.05 * i)
    assert auto.phase == 'nen' and 'giấy trắng' in auto.say


def test_exposure_change_is_not_an_object():
    paper = scene()
    assert ia.find((paper * 0.75).astype(np.uint8), paper)[0] == 'empty'


def test_run_writes_report_and_pack(tmp_path):
    person, box = Person(label(1, **BIG)), {'t': 0.0, 'auto': None}
    real = ia.AutoTeacher

    class Cap:
        def read(self):
            box['t'] += 0.05
            return True, cv2.resize(person.shows(box['auto']), (480, 480))

    def make(*a):
        box['auto'] = real(*a)
        return box['auto']

    ia.AutoTeacher = make
    try:
        out, rep = str(tmp_path / 'c' / 'banned_items.npz'), str(tmp_path / 'r.json')
        report = it.run_auto(cv2, Cap(), ic.Library(str(tmp_path / 'l')), ['Pin LiPo'], 3,
                             out, rep, show=False, clock=lambda: box['t'])
    finally:
        ia.AutoTeacher = real
    assert report['items'][0]['ok'] and list(ic.load_pack(out)) == ['Pin LiPo']
    assert json.load(open(rep, encoding='utf-8'))['exported'] == out
    said = []
    it.run_auto(cv2, Cap(), ic.Library(str(tmp_path / 'm')), [], 3, out, rep, show=False,
                voice=said.append)
    img = it.draw_auto(cv2, scene(), box['auto'])
    assert img.shape == (640, 500, 3)
