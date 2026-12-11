import cv2
import numpy as np

from voice_person_perception import item_check as ic


def scene(patch=None, at=(80, 70), angle=0.0, size=250, seed=0):
    """A plain-ish background (a table, a wall) and maybe a printed object on it."""
    img = np.full((size, size, 3), 170, np.uint8)
    cv2.rectangle(img, (0, 180), (size, size), (120, 110, 100), -1)        # table edge
    if patch is not None:
        h, w = patch.shape[:2]
        canvas = np.zeros_like(img)
        canvas[at[1]:at[1] + h, at[0]:at[0] + w] = patch
        mask = np.zeros(img.shape[:2], np.uint8)
        mask[at[1]:at[1] + h, at[0]:at[0] + w] = 255
        if angle:
            rot = cv2.getRotationMatrix2D((at[0] + w / 2, at[1] + h / 2), angle, 1.0)
            canvas = cv2.warpAffine(canvas, rot, (size, size))
            mask = cv2.warpAffine(mask, rot, (size, size))
        img[mask > 0] = canvas[mask > 0]
    return img


def label(seed, w=100, h=90):
    """A printed label: random blocks and text (texture ORB can use)."""
    rng = np.random.default_rng(seed)
    p = np.full((h, w, 3), 240, np.uint8)
    for _ in range(25):
        x, y = rng.integers(0, w - 10), rng.integers(0, h - 10)
        cv2.rectangle(p, (int(x), int(y)), (int(x + rng.integers(4, 14)),
                                            int(y + rng.integers(4, 14))),
                      tuple(int(c) for c in rng.integers(0, 200, 3)), -1)
    cv2.putText(p, 'LiPo 3S', (5, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 180), 2)
    return p


def test_taught_item_is_found_moved_and_turned(tmp_path):
    lib = ic.Library(str(tmp_path))
    bg = scene()
    ok, text = lib.add_sample('Pin LiPo', scene(label(1)), background=bg)
    assert ok, text
    ok, _ = lib.add_sample('Pin LiPo', scene(label(1), at=(60, 60), angle=10), background=bg)
    assert ok
    assert lib.match(scene(label(1), at=(100, 80), angle=-12))[0][0] == 'Pin LiPo'
    assert lib.match(scene()) == []                          # nothing on the table
    assert lib.match(scene(label(7))) == []                  # another printed thing
    again = ic.Library(str(tmp_path))                        # saved to disk
    assert again.listing() == [{'name': 'Pin LiPo', 'samples': 2}]


def test_plain_object_is_refused_when_teaching(tmp_path):
    lib = ic.Library(str(tmp_path))
    plain = np.full((80, 80, 3), (40, 90, 200), np.uint8)
    ok, text = lib.add_sample('Hộp trơn', scene(plain), background=scene())
    assert not ok and 'điểm đặc trưng' in text


def test_bad_names_and_delete(tmp_path):
    lib = ic.Library(str(tmp_path))
    assert not lib.add_sample('../x', scene(label(1)))[0]
    assert lib.add_sample('Bật lửa', scene(label(2)), background=scene())[0]
    assert lib.delete('Bật lửa')[0] and lib.listing() == []
    assert not lib.delete('Bật lửa')[0]


def test_object_mask_from_background():
    m = ic.object_mask(scene(label(1)), scene())
    ys, xs = np.nonzero(m)
    assert 75 <= xs.min() <= 85 and 175 <= xs.max() <= 185


def test_decide_needs_two_frames():
    frames = [{'coco': {'knife': 0.7}, 'taught': []},
              {'coco': {}, 'taught': [('Pin LiPo', 30)]},
              {'coco': {'knife': 0.6, 'cup': 0.55}, 'taught': [('Pin LiPo', 25)]}]
    ok, found = ic.decide(frames)
    assert not ok
    assert [(f['name'], f['source'], f['frames']) for f in found] == \
        [('dao', 'coco', 2), ('Pin LiPo', 'taught', 2)]          # one cup frame: not enough
    assert ic.decide([{'coco': {}, 'taught': []}] * 4) == (True, [])
    assert not ic.decide([{'coco': {'bottle': 0.9}, 'taught': []}])[0]   # one frame taken


def test_coco_found_threshold_and_list():
    det = [('person', 0.9), ('knife', 0.4), ('scissors', 0.8), ('bottle', 0.6)]
    assert ic.coco_found(det) == {'scissors': 0.8, 'bottle': 0.6}
    assert ic.coco_found(det, banned={'bottle': 'chai'}) == {'bottle': 0.6}


def test_delete_cannot_leave_the_items_folder(tmp_path):
    root = tmp_path / 'banned'
    keep = tmp_path / 'mission.db'
    keep.write_text('x')
    lib = ic.Library(str(root))
    for bad in ('..', '.', '../banned', '/etc', 'a/b', 'a\\b', '', '  '):
        ok, _ = lib.delete(bad)
        assert not ok, bad
    assert keep.exists()                                     # R24.5
