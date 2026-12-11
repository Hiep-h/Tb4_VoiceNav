import os

import numpy as np
import pytest

from voice_person_perception import contract, face_id


def unit(*v):
    x = np.zeros(128, np.float32)
    x[:len(v)] = v
    return x


def test_match_threshold_and_margin():
    db = face_id.FaceDB()
    db.add('Hùng', unit(1, 0))
    db.add('Hùng', unit(0.9, 0.1))
    db.add('Lan', unit(0, 1))
    assert db.match(unit(1, 0.05))[0] == 'Hùng'
    assert db.match(unit(0.1, 1))[0] == 'Lan'
    assert db.match(unit(0, 0, 1))[0] is None                 # nobody registered
    twins = face_id.FaceDB()
    twins.add('A', unit(1, 0))
    twins.add('B', unit(0, 1))
    assert twins.match(unit(1, 1))[0] is None                 # as close to both: rather no


def test_empty_db():
    assert face_id.FaceDB().match(unit(1)) == (None, 0.0)


def test_save_load(tmp_path):
    db = face_id.FaceDB()
    db.add('Đức Anh', unit(1, 2))
    path = str(tmp_path / 'faces.npz')
    db.save(path)
    again = face_id.FaceDB.load(path)
    assert again.names == ['Đức Anh'] and len(again) == 1
    assert again.match(unit(1, 2))[0] == 'Đức Anh'


class FakeEngine:
    """'images' are dicts: faces = list of (w, h); feature = the person's vector."""

    def faces(self, image):
        return [np.array([0, 0, w, h] + [0] * 11, np.float32) for w, h in image['faces']]

    def feature(self, image, face):
        return image['vec']


def test_enroll_from_folders(tmp_path):
    for name, files in {'Hùng': ['1.jpg', '2.png', 'note.txt'], 'Lan': ['a.jpg', 'b.jpg'],
                        '.hidden': ['x.jpg']}.items():
        os.makedirs(tmp_path / name)
        for f in files:
            (tmp_path / name / f).write_text('x')
    images = {
        'Hùng/1.jpg': {'faces': [(120, 120)], 'vec': unit(1, 0)},
        'Hùng/2.png': {'faces': [(40, 40)], 'vec': unit(1, 0.1)},      # small: used, warned
        'Lan/a.jpg': {'faces': [], 'vec': unit(0, 1)},                 # no face
        'Lan/b.jpg': {'faces': [(100, 100), (90, 90)], 'vec': unit(0, 1)},  # two people
    }

    def read(path):
        return images.get(os.path.relpath(path, tmp_path))

    db, report = face_id.enroll(FakeEngine(), str(tmp_path), read=read)
    assert set(face_id.photos(str(tmp_path))) == {'Hùng', 'Lan'}
    assert report['Hùng'][0] == 2 and 'mặt nhỏ' in report['Hùng'][1][0]
    assert report['Lan'][0] == 0 and len(report['Lan'][1]) == 2
    assert db.names == ['Hùng'] and len(db) == 2


def test_face_message():
    m = contract.make_face(12.3456, 'Hùng', 0.61234, 88.7)
    assert m == {'v': contract.SCHEMA_VERSION, 'stamp': 12.346, 'name': 'Hùng',
                 'score': 0.612, 'face_px': 88}


@pytest.mark.skipif(not hasattr(__import__('cv2'), 'FaceDetectorYN'),
                    reason='OpenCV < 4.5.4')
def test_opencv_has_the_face_api():
    import cv2
    assert hasattr(cv2, 'FaceRecognizerSF')
