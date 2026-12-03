import cv2
import numpy as np
import yaml

from voice_person_perception import map_clean as mc

RES = 0.05


def room():
    """10 x 6 m grey map: a 1 m corridor, a speck in it, a thin ray and an island."""
    img = np.full((120, 200), 205, dtype=np.uint8)
    img[50:70, 10:190] = 254          # corridor 1 m wide
    img[49, 10:190] = 0               # wall seen only on one side
    img[60, 100] = 0                  # speck in the corridor
    img[30:50, 120:122] = 254         # 10 cm wide laser ray going out of the corridor
    img[10:20, 20:30] = 254           # free island far away
    img[100:103, 150:160] = 0         # black scratch out in the grey
    return img


def test_clean_keeps_corridor_and_removes_noise():
    out, stats = mc.clean(room(), RES)
    assert out.shape == (120, 200)
    assert out[60, 100] == mc.FREE                    # speck gone
    assert (out[55:65, 20:180] == mc.FREE).all()      # corridor kept
    assert out[35, 120] != mc.FREE                    # ray gone
    assert (out[10:20, 20:30] != mc.FREE).all()       # island gone
    assert (out[100:103, 150:160] == mc.UNKNOWN).all()  # scratch gone
    assert stats['specks_removed'] == 1 and stats['islands_removed'] == 1


def test_seal_closes_the_open_side():
    out, _ = mc.clean(room(), RES)
    assert (out[70:72, 20:180] == mc.OCCUPIED).any(axis=0).all()   # wall where none was seen
    out, _ = mc.clean(room(), RES, seal_m=0)
    assert (out[71, 20:180] == mc.UNKNOWN).all()


def test_real_walls_are_not_treated_as_specks():
    img = room()
    out, _ = mc.clean(img, RES)
    # the wall stays, and the gap the ray made in it is closed again
    assert (out[48:50, 20:180] == mc.OCCUPIED).any(axis=0).all()


def test_classify_follows_map_server_thresholds():
    free, occ = mc.classify(np.array([[254, 205, 0, 80]], dtype=np.uint8))
    assert free.tolist() == [[True, False, False, False]]
    assert occ.tolist() == [[False, False, True, True]]


def test_main_writes_clean_map_with_same_geometry(tmp_path):
    cv2.imwrite(str(tmp_path / 'lab.pgm'), room())
    meta = {'image': 'lab.pgm', 'resolution': RES, 'origin': [-1.5, -2.0, 0.0], 'negate': 0,
            'occupied_thresh': 0.65, 'free_thresh': 0.196}
    (tmp_path / 'lab.yaml').write_text(yaml.safe_dump(meta))
    assert mc.main([str(tmp_path / 'lab.yaml')]) == 0
    new = yaml.safe_load((tmp_path / 'lab_clean.yaml').read_text())
    assert new['image'] == 'lab_clean.pgm' and new['origin'] == meta['origin']
    assert cv2.imread(str(tmp_path / 'lab_clean.pgm'), 0).shape == (120, 200)
    assert (tmp_path / 'lab_clean_compare.png').exists()


def test_swirls_behind_a_wall_are_removed_but_the_wall_face_stays():
    img = room()
    img[40:49, 40:60] = 0              # thick smear stuck behind the top wall
    out, stats = mc.clean(img, RES)
    assert (out[48:50, 40:60] == mc.OCCUPIED).any(axis=0).all()   # face kept
    assert (out[40:45, 40:60] == mc.UNKNOWN).all()                # smear gone
    assert stats['deep_cells_removed'] > 0
    out, _ = mc.clean(img, RES, wall_depth_m=0)
    assert (out[40:45, 40:60] == mc.OCCUPIED).all()


def test_nav2_free_thresh_does_not_turn_unknown_into_free(tmp_path):
    cv2.imwrite(str(tmp_path / 'lab.pgm'), room())
    meta = {'image': 'lab.pgm', 'mode': 'trinary', 'resolution': RES, 'origin': [0, 0, 0],
            'negate': 0, 'occupied_thresh': 0.65, 'free_thresh': 0.25}   # Nav2 map_saver
    (tmp_path / 'lab.yaml').write_text(yaml.safe_dump(meta))
    assert mc.main([str(tmp_path / 'lab.yaml')]) == 0
    out = cv2.imread(str(tmp_path / 'lab_clean.pgm'), 0)
    assert (out[100:110, 20:60] == mc.UNKNOWN).all()          # grey stays grey
    new = yaml.safe_load((tmp_path / 'lab_clean.yaml').read_text())
    assert new['free_thresh'] <= 0.196 and new['mode'] == 'trinary'
