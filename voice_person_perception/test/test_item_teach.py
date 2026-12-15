"""Round 27: teaching on a laptop webcam, the same 250x250 square the robot checks."""

import cv2
import numpy as np

from voice_person_perception import item_check as ic
from voice_person_perception import item_teach as it
from test_item_check import label, scene


def keys(t, seq, square):
    for k in seq:
        assert t.key(k if isinstance(k, int) else ord(k), square)


def test_guide_box_matches_the_crop():
    assert it.guide_box((480, 640, 3)) == (80, 0, 480)
    assert it.guide_box((720, 1280, 3)) == (280, 0, 720)
    assert it.ascii_text('Bật lửa Đỏ') == 'Bat lua Do'


def test_preview_then_keep_or_retake(tmp_path):
    logs = []
    lib = ic.Library(str(tmp_path / 'local'))
    t = it.Teacher(lib, '', export_path=str(tmp_path / 'banned_items.npz'), log=logs.append)
    item = scene(label(1))
    keys(t, [' '], item)                                   # no name yet
    assert t.pending is None and 'R' in t.message
    t.key(ord('r'), item, ask_name=lambda prompt: '  Pin   LiPo ')
    assert t.name == 'Pin LiPo'
    keys(t, ['b'], scene())                                # empty square first
    keys(t, [' '], item)
    assert t.pending is not None and 'DAT' in t.message
    assert lib.listing() == []                             # nothing saved yet
    keys(t, [27], item)                                    # Esc: take it again
    assert t.pending is None and lib.listing() == []
    keys(t, [' ', 13], item)                               # Space, Enter: keep it
    keys(t, [' ', 'y'], scene(label(1), angle=8))
    assert lib.listing() == [{'name': 'Pin LiPo', 'samples': 2, 'source': 'local'}]
    keys(t, [' '], scene())                                # nothing there
    assert 'QUA IT DIEM' in t.message
    keys(t, ['y'], scene())
    assert lib.listing()[0]['samples'] == 2                # refused, not saved
    keys(t, ['t'], item)
    assert t.testing
    keys(t, ['e'], item)
    pack = ic.load_pack(str(tmp_path / 'banned_items.npz'))
    assert list(pack) == ['Pin LiPo'] and len(pack['Pin LiPo']) == 2
    assert not t.key(ord('q'), item)


def test_window_picture_draws(tmp_path):
    lib = ic.Library(str(tmp_path))
    t = it.Teacher(lib, 'Pin LiPo', export_path=str(tmp_path / 'p.npz'), log=lambda m: None)
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[:, 80:560] = cv2.resize(scene(label(1)), (480, 480))
    square = ic.crop_robot_frame(frame)
    img = it.draw(cv2, frame, square, t, [], {})
    assert img.shape[0] == 500 + 70 and img.shape[1] == int(640 * 500 / 480) + 500
    t.key(ord(' '), square)
    img = it.draw(cv2, frame, square, t, [], {})          # preview with points
    t.testing, t.pending = True, None
    img = it.draw(cv2, frame, square, t, [('Pin LiPo', 30)], {'knife': 0.8})
    assert img.dtype == np.uint8


def test_export_only_from_the_command_line(tmp_path):
    lib_dir = tmp_path / 'local'
    ic.Library(str(lib_dir)).add_sample('Pin LiPo', scene(label(1)), scene())
    out = tmp_path / 'repo' / 'banned_items.npz'
    try:
        it.main(['--dir', str(lib_dir), '--pack', str(tmp_path / 'none.npz'),
                 '--export', str(out)])
    except SystemExit as e:
        assert e.code == 0
    assert list(ic.load_pack(str(out))) == ['Pin LiPo']


def test_repo_pack_path_is_in_this_source_tree():
    path = it.repo_pack_path()
    assert path.endswith('voice_person_perception/config/banned_items.npz')


def test_remove_takes_an_item_out_of_the_pack(tmp_path):
    """R27.2: --remove drops it from pack + local, then writes the pack again."""
    local = tmp_path / 'local'
    lib = ic.Library(str(local))
    lib.add_sample('Pin LiPo', scene(label(1)), scene())
    lib.add_sample('Hộp diêm', scene(label(5)), scene())
    pack = tmp_path / 'banned_items.npz'
    lib.export_pack(str(pack))
    try:
        it.main(['--dir', str(local), '--pack', str(pack), '--remove', 'Pin LiPo',
                 '--export', str(pack)])
    except SystemExit as e:
        assert e.code == 0
    assert list(ic.load_pack(str(pack))) == ['Hộp diêm']
    assert not (local / 'Pin LiPo').exists()
    msg = ic.Library(str(tmp_path / 'other'), pack=str(pack)).delete('Hộp diêm')[1]
    assert '--remove "Hộp diêm"' in msg


def test_dragged_box_keeps_only_the_object(tmp_path):
    """Points only inside the box drawn around the object, not on the face / clothes."""
    lib = ic.Library(str(tmp_path))
    busy = scene(label(3), at=(10, 10))                     # other print = "a face"
    busy[120:210, 130:230] = label(1)                       # the object, bottom right
    box = (130, 120, 100, 90)
    t = it.Teacher(lib, 'Pin LiPo', export_path=str(tmp_path / 'p.npz'),
                   log=lambda m: None, select_box=lambda sq: box)
    t.key(ord(' '), busy)
    f = t.pending[1]
    assert f['ok'] and 'khoanh' in f['how']
    x, y = f['pts'][:, 0], f['pts'][:, 1]
    assert (x >= 129).all() and (x <= 231).all() and (y >= 119).all() and (y <= 211).all()
    t.key(ord('y'), busy)
    assert lib.match(scene(label(1), at=(60, 60)))[0][0] == 'Pin LiPo'
    assert lib.match(scene(label(3), at=(60, 60))) == []    # the "face" was not learnt


def test_cancelled_drag_takes_nothing(tmp_path):
    lib = ic.Library(str(tmp_path))
    t = it.Teacher(lib, 'Pin LiPo', export_path=str(tmp_path / 'p.npz'),
                   log=lambda m: None, select_box=lambda sq: None)
    t.key(ord(' '), scene(label(1)))
    assert t.pending is None and 'Chua khoanh' in t.message


def test_saved_picture_is_black_outside_the_box(tmp_path):
    lib = ic.Library(str(tmp_path))
    busy = scene(label(3), at=(10, 10))
    busy[120:210, 130:230] = label(1)
    t = it.Teacher(lib, 'Pin LiPo', export_path=str(tmp_path / 'p.npz'),
                   log=lambda m: None, select_box=lambda sq: (130, 120, 100, 90))
    t.key(ord(' '), busy)
    view = it.draw(cv2, busy, busy, t, [], {})             # preview: black outside too
    assert view[60:180, 520:680].max() == 0                 # the "face" area, x2, right half
    t.key(ord('y'), busy)
    jpg = next((tmp_path / 'Pin LiPo').glob('*.jpg'))
    img = cv2.imread(str(jpg))
    assert img[:100, :100].max() == 0 and img[130:200, 140:220].max() > 0
