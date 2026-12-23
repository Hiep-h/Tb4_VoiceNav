"""item_train.py: the pictures made for the training (no model needed)."""

import json
import os
import random

import cv2
import numpy as np

from voice_person_perception import item_train as it


def _recording(tmp_path):
    out = tmp_path / '_train'
    (out / 'masks').mkdir(parents=True)
    entries = []
    for thing, colour in (('pin', (40, 40, 200)), (None, (200, 40, 40))):
        for k in range(6):
            img = np.full((250, 250, 3), 120, np.uint8)
            mask = np.zeros((250, 250), np.uint8)
            cv2.rectangle(mask, (90, 60), (150, 180), 255, -1)
            img[mask > 0] = colour
            name = f'{thing}_{k}'
            cv2.imwrite(str(out / 'masks' / (name + '.png')), img)
            cv2.imwrite(str(out / 'masks' / (name + '.mask.png')), mask)
            entries.append({'picture': name + '.png', 'mask': name + '.mask.png',
                            'thing': thing, 'test': k >= 4, 'folder': str(thing)})
    (out / 'labels.json').write_text(json.dumps(entries), encoding='utf-8')
    back = tmp_path / 'back'
    back.mkdir()
    cv2.imwrite(str(back / 'a.jpg'), np.full((300, 400, 3), 90, np.uint8))
    return back


def test_folders_same_and_other(tmp_path):
    for name in ('0_tay không', '1_bật lửa', '2_điện thoại', '_train'):
        (tmp_path / name).mkdir()
    got = it.folders(str(tmp_path), {'tay không': 'bật lửa'}, ('điện thoại',))
    assert [t for _, t in got] == ['bật lửa', 'bật lửa', None]


def test_paste_box_is_where_the_thing_is():
    thing = np.zeros((60, 30, 4), np.uint8)
    thing[:] = (0, 0, 255, 255)
    canvas = np.zeros((320, 320, 3), np.uint8)
    x, y, w, h = it.paste(canvas, thing, random.Random(3), 0.4)
    ys, xs = np.nonzero(canvas[:, :, 2] > 60)
    assert abs((xs.min() + xs.max()) / 2 / 320 - x) < 0.02
    assert abs((ys.max() - ys.min()) / 320 - h) < 0.03


def test_held_out_pictures_are_not_trained_on(tmp_path):
    back = _recording(tmp_path)
    data, names = it.write_set([str(tmp_path)], str(back), 24, repeat=2)
    assert names == ['pin', it.OTHER]
    base = os.path.join(os.path.dirname(data), 'images')
    train = {f[:4] for f in os.listdir(os.path.join(base, 'train')) if f[0] == 'r'}
    held = {f[:4] for f in os.listdir(os.path.join(base, 'val')) if f[0] == 'r'}
    assert len(train) == 8 and len(held) == 4 and not train & held


def test_keep_sizes_drops_the_odd_outline():
    ones = {k: np.full((10, 10), 255, np.uint8) for k in range(4)}
    ones['whole arm'] = np.full((40, 40), 255, np.uint8)
    assert 'whole arm' not in it.keep_sizes(ones)


def test_scissors_seen_in_pieces_are_put_together():
    class Box:
        cls = np.array([0, 1, 0])
        conf = np.array([0.7, 0.3, 0.3])
        xywhn = np.array([[0.4, 0.5, 0.2, 0.1], [0.6, 0.5, 0.2, 0.1], [0.5, 0.8, 0.1, 0.1]])

    class Seen:
        orig_shape = (100, 100)
        boxes = Box
        masks = type('M', (), {'xy': [
            np.array([[30, 45], [50, 45], [50, 55], [30, 55]]),
            np.array([[51, 45], [70, 45], [70, 55], [51, 55]]),
            np.array([[45, 75], [55, 75], [55, 85], [45, 85]])]})

    names = {0: 'scissors', 1: 'knife'}
    one = it.outline(Seen, names, ('scissors', 'knife'))
    both = it.outline(Seen, names, ('scissors', 'knife'), join=True)
    assert cv2.boundingRect(one)[2] == 21
    assert cv2.boundingRect(both) == (30, 45, 41, 11)


def test_own_detector_counts_and_a_thing_is_said_once():
    from voice_person_perception import item_check as ic
    frames = [{'coco': {'scissors': 0.6}, 'own': {'kéo': 0.9, 'pin': 0.8}, 'taught': []},
              {'coco': {'scissors': 0.7}, 'own': {'kéo': 0.9}, 'taught': []}]
    ok, found = ic.decide(frames, 2)
    assert not ok
    assert [f['name'] for f in found] == ['kéo']       # pin: only in one picture


def test_empty_hand_pictures_have_no_frame(tmp_path):
    back = _recording(tmp_path)
    path = tmp_path / '_train' / 'labels.json'
    entries = json.loads(path.read_text(encoding='utf-8'))
    for e in entries:
        if e['thing'] is None:
            e['mask'] = None
    path.write_text(json.dumps(entries), encoding='utf-8')
    data, names = it.write_set([str(tmp_path)], str(back), 12, repeat=1)
    labels = os.path.join(os.path.dirname(data), 'labels', 'train')
    empty = [f for f in os.listdir(labels) if f.startswith('r')
             and not os.path.getsize(os.path.join(labels, f))]
    assert len(empty) == 4


def test_outline_drawn_by_hand():
    drawn = {'3_kéo/01.jpg': [[[0.1, 0.1], [0.5, 0.1], [0.5, 0.3], [0.1, 0.3]]]}
    mask = it.by_hand(drawn, '3_kéo/01.jpg', 100)
    assert cv2.boundingRect(mask) == (10, 10, 41, 21)
    assert it.by_hand(drawn, '3_kéo/02.jpg', 100) is None
