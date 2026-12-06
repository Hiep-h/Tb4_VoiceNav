import os

import numpy as np

from voice_person_perception import fileio, map_clean


def test_atomic_write_replaces_and_leaves_no_temp(tmp_path):
    p = tmp_path / 'sub' / 'a.yaml'
    fileio.atomic_write(str(p), 'x: 1\n')
    fileio.atomic_write(str(p), b'x: 2\n')
    assert p.read_text() == 'x: 2\n' and os.listdir(p.parent) == ['a.yaml']


def test_map_names_with_dots_keep_their_version(tmp_path):
    assert map_clean._strip_map_ext('/m/lab_v1.2') == '/m/lab_v1.2'
    assert map_clean._strip_map_ext('/m/lab_v1.2.yaml') == '/m/lab_v1.2'
    img = np.full((10, 12), 205, np.uint8)
    map_clean._write_image(str(tmp_path / 'x.pgm'), img)
    assert (tmp_path / 'x.pgm').read_bytes().startswith(b'P5')
