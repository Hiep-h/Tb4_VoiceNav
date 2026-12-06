import hashlib

import yaml

from voice_person_perception import import_stations as imp
from voice_person_perception import waypoints

DEST = """destinations:
- id: A
  name: trạm A
  aliases: [điểm A]
- id: B
  name: bếp
  aliases: [nhà bếp]
  pose: {x: 9.0, y: 9.0, yaw: 0.0}
- id: C
  name: trạm C
"""


def write(tmp_path, stations, sha=None, map_yaml='/home/duc/maps/lab_v1.yaml'):
    duc = {'version': 1, 'frame_id': 'map', 'mode': 'real', 'map_yaml': map_yaml,
           'map_sha256': sha, 'stations': stations}
    p = tmp_path / 'stations.humble.real.yaml'
    p.write_text(yaml.safe_dump(duc))
    d = tmp_path / 'destinations.yaml'
    d.write_text(DEST)
    return str(p), str(d)


def test_poses_are_copied_and_names_kept(tmp_path):
    duc, dest = write(tmp_path, {'A': {'x': 1.2, 'y': -0.35, 'yaw': 1.5708,
                                       'captured_at_utc': 'x'},
                                 'B': {'x': 2, 'y': 3, 'yaw': 0}, 'C': None, 'D': None})
    assert imp.main([duc, '--into', dest]) == 0
    data = waypoints.load(dest)
    a, b, c = (waypoints.find(data, s) for s in 'ABC')
    assert a['pose'] == {'x': 1.2, 'y': -0.35, 'yaw': 1.571} and a['aliases'] == ['điểm A']
    assert b['name'] == 'bếp' and b['aliases'] == ['nhà bếp'] and b['pose']['x'] == 2.0
    assert 'pose' not in c                       # null: untouched
    assert waypoints.find(data, 'D') is None     # null and unknown: not added
    assert data['map'] == 'lab_v1'
    assert (tmp_path / 'destinations.yaml.bak').exists()


def test_new_station_is_added(tmp_path):
    duc, dest = write(tmp_path, {'D': {'x': 0.5, 'y': 0.5, 'yaw': 0}})
    imp.main([duc, '--into', dest])
    assert waypoints.find(waypoints.load(dest), 'D')['name'] == 'trạm D'


def test_nothing_measured_is_an_error(tmp_path):
    duc, dest = write(tmp_path, {'A': None, 'B': None})
    assert imp.main([duc, '--into', dest]) == 1
    assert (tmp_path / 'destinations.yaml').read_text() == DEST


def test_dry_run_and_only(tmp_path):
    duc, dest = write(tmp_path, {'A': {'x': 1, 'y': 1, 'yaw': 0}, 'B': {'x': 2, 'y': 2, 'yaw': 0}})
    assert imp.main([duc, '--into', dest, '--dry-run']) == 0
    assert (tmp_path / 'destinations.yaml').read_text() == DEST
    imp.main([duc, '--into', dest, '--only', 'b'])
    data = waypoints.load(dest)
    assert 'pose' not in waypoints.find(data, 'A') and waypoints.find(data, 'B')['pose']['x'] == 2


def test_bad_values_are_skipped(tmp_path):
    duc, dest = write(tmp_path, {'A': {'x': 'abc', 'y': 1}, 'B': {'x': 1, 'y': 1, 'yaw': 0}})
    assert imp.main([duc, '--into', dest]) == 0
    assert 'pose' not in waypoints.find(waypoints.load(dest), 'A')


def make_map(tmp_path):
    (tmp_path / 'lab_v1.pgm').write_bytes(b'P5 2 2 255 \x00\x00\xfe\xfe')
    y = tmp_path / 'lab_v1.yaml'
    y.write_text('image: lab_v1.pgm\nresolution: 0.05\norigin: [0, 0, 0]\n')
    return str(y), hashlib.sha256(y.read_bytes() + (tmp_path / 'lab_v1.pgm').read_bytes())


def test_map_hash_match_and_mismatch(tmp_path):
    map_yaml, digest = make_map(tmp_path)
    duc, dest = write(tmp_path, {'A': {'x': 1, 'y': 1, 'yaw': 0}}, sha=digest.hexdigest())
    assert imp.main([duc, '--into', dest, '--map', map_yaml]) == 0
    duc, dest = write(tmp_path, {'A': {'x': 1, 'y': 1, 'yaw': 0}}, sha='0' * 64)
    assert imp.main([duc, '--into', dest, '--map', map_yaml]) == 3
    assert imp.main([duc, '--into', dest, '--map', map_yaml, '--force']) == 0


def test_file_without_stations_is_refused(tmp_path):
    p = tmp_path / 'x.yaml'
    p.write_text('version: 1\n')
    assert imp.main([str(p), '--into', str(tmp_path / 'd.yaml')]) == 2


def test_hash_of_only_one_file_is_not_accepted(tmp_path):
    import hashlib
    from voice_person_perception.import_stations import map_hashes
    (tmp_path / 'm.pgm').write_bytes(b'P5 1 1 255\n\x00')
    (tmp_path / 'm.yaml').write_text('image: m.pgm\nresolution: 0.05\n')
    hashes = map_hashes(str(tmp_path / 'm.yaml'))
    assert hashlib.sha256((tmp_path / 'm.pgm').read_bytes()).hexdigest() not in hashes
    assert hashlib.sha256((tmp_path / 'm.yaml').read_bytes()).hexdigest() not in hashes
    both = (tmp_path / 'm.yaml').read_bytes() + (tmp_path / 'm.pgm').read_bytes()
    assert hashlib.sha256(both).hexdigest() in hashes
