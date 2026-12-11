import csv
import math
import xml.etree.ElementTree as ET

import pytest
import yaml

from robot_bringup import hri_eval, hri_metrics, map_to_world, sim_people, sim_scenario

STATIONS = [('S', 0.0, 0.0), ('A', 1.0, 0.0), ('B', 4.0, 0.0), ('C', 4.0, 3.0)]


# ----- scenario -----

def test_walker_goes_there_and_back():
    p = sim_scenario.Person('w', [(0, 0), (2, 0)], speed=1.0)
    assert p.walking and math.isclose(p.period, 4.0)
    x, y, yaw, vx, vy = p.at(1.0)
    assert math.isclose(x, 1.0) and vx > 0
    x, y, yaw, vx, vy = p.at(3.0)
    assert math.isclose(x, 1.0) and vx < 0
    assert math.isclose(p.at(5.0)[0], 1.0)           # loops
    wps = p.waypoints()
    assert [w[0] for w in wps] == [0.0, 2.0, 4.0]
    assert wps[0][1:3] == (0.0, 0.0) and wps[-1][1:3] == (0.0, 0.0)


def test_standing_person_does_not_move():
    p = sim_scenario.Person('s', [(1, 2)], yaw=0.5)
    assert p.at(10.0) == (1.0, 2.0, 0.5, 0.0, 0.0) and p.waypoints() == []


def test_parse_dump_round_trip():
    text = ('people:\n- {name: a, stand: [1, 2, 0.3]}\n'
            '- {name: b, walk: [[0, 0], [1, 1]], speed: 0.5}\n')
    people = sim_scenario.parse(yaml.safe_load(text))
    again = sim_scenario.parse(yaml.safe_load(sim_scenario.dump(people)))
    assert [(p.name, p.path, p.speed, p.walking) for p in again] == \
        [(p.name, p.path, p.speed, p.walking) for p in people]
    with pytest.raises(ValueError):
        sim_scenario.parse({'people': [{'name': 'x'}]})


def test_auto_scenario_uses_routes_not_the_dock():
    people = sim_scenario.auto_scenario(STATIONS)
    stand, walk = people
    assert not stand.walking and walk.walking
    x, y = stand.path[0]
    assert math.isclose(x, 2.5) and math.isclose(abs(y), 0.3)   # middle of A -> B
    (x0, y0), (x1, y1) = walk.path                                 # across B -> C
    assert math.isclose(y0, 1.5) and math.isclose(y1, 1.5)
    assert math.isclose(abs(x1 - x0), 3.0)


# ----- world -----

def write_map(tmp_path, rows, res=0.1, origin=(-1.0, -2.0), negate=0):
    from PIL import Image
    h, w = len(rows), len(rows[0])
    img = Image.new('L', (w, h))
    img.putdata([0 if c == '#' else 254 for row in rows for c in row])
    img.save(tmp_path / 'm.pgm')
    (tmp_path / 'm.yaml').write_text(yaml.safe_dump({
        'image': 'm.pgm', 'resolution': res, 'origin': [origin[0], origin[1], 0.0],
        'occupied_thresh': 0.65, 'free_thresh': 0.25, 'negate': negate}))
    return str(tmp_path / 'm.yaml')


ROWS = ['#####',
        '#...#',
        '#.#.#',
        '#####']


def test_read_map_and_rectangles_cover_exactly_the_walls(tmp_path):
    rows, res, ox, oy = map_to_world.read_map(write_map(tmp_path, ROWS))
    assert (res, ox, oy) == (0.1, -1.0, -2.0)
    assert [''.join('#' if c else '.' for c in r) for r in rows] == ROWS
    rects = map_to_world.rectangles(rows)
    covered = set()
    for r0, r1, c0, c1 in rects:
        for r in range(r0, r1):
            for c in range(c0, c1):
                assert (r, c) not in covered          # no overlap
                covered.add((r, c))
    assert covered == {(r, c) for r, row in enumerate(ROWS) for c, ch in enumerate(row)
                       if ch == '#'}
    assert len(rects) < sum(row.count('#') for row in ROWS)   # merged


def test_wall_position_in_world_matches_map_frame():
    # one cell in the bottom-left corner of a 2x2 map: centre = origin + res/2
    rows = [[False, False], [True, False]]
    sdf = map_to_world.walls_sdf(map_to_world.rectangles(rows), 0.1, -1.0, -2.0, 2)
    pose = ET.fromstring(sdf).find('.//collision/pose').text.split()
    assert math.isclose(float(pose[0]), -0.95) and math.isclose(float(pose[1]), -1.95)


def test_world_is_valid_sdf_with_people(tmp_path):
    people = sim_scenario.auto_scenario(STATIONS)
    text = map_to_world.world_sdf('lab_sim', '<model name="w"/>', people)
    world = ET.fromstring(text).find('world')
    assert world.get('name') == 'lab_sim'
    assert world.find('actor') is not None
    assert len(world.find('actor').findall('.//waypoint')) == 3
    names = [m.get('name') for m in world.findall('model')]
    assert people[0].name in names
    plugins = [p.get('filename') for p in world.findall('plugin')]
    assert 'libignition-gazebo-physics-system.so' in plugins


def test_main_writes_world_and_people(tmp_path):
    m = write_map(tmp_path, ROWS)
    st = tmp_path / 'dest.yaml'
    st.write_text(yaml.safe_dump({'destinations': [
        {'id': sid, 'pose': {'x': x, 'y': y, 'yaw': 0.0}} for sid, x, y in STATIONS]}))
    out = tmp_path / 'sim' / 'lab_sim.sdf'
    assert map_to_world.main([m, '--out', str(out), '--stations', str(st)]) == 0
    ET.parse(out)
    people = sim_scenario.load(str(tmp_path / 'sim' / 'lab_sim_people.yaml'))
    assert len(people) == 2
    x, y, yaw = map_to_world.dock_spawn(str(st))
    assert math.isclose(x, -0.4) and math.isclose(y, 0.0) and math.isclose(abs(yaw), math.pi)


# ----- simulated camera -----

def test_detections_only_inside_the_camera_view():
    people = [(1, 2.0, 0.0, 0.0, 0.0),      # straight ahead
              (2, -2.0, 0.0, 0.0, 0.0),     # behind
              (3, 1.0, 1.0, 0.0, 0.0),      # 45 deg: outside a 70 deg view
              (4, 9.0, 0.0, 0.0, 0.0),      # too far
              (5, 1.0, 0.0, -1.0, 0.0)]     # walking towards the robot
    out = sim_people.detections(people, (0.0, 0.0, 0.0))
    assert [p['id'] for p in out] == [5, 1]
    assert out[0]['approaching'] and not out[1]['approaching']
    assert out[1]['bearing_deg'] == 0.0 and out[1]['distance_m'] == 2.0
    turned = sim_people.detections(people, (0.0, 0.0, math.pi))
    assert [p['id'] for p in turned] == [2]
    assert abs(turned[0]['bearing_deg']) < 1e-6


# ----- metrics -----

def test_recorder_zones_path_stops_and_orders():
    rec = hri_metrics.Recorder('x', dt=0.1)
    rec.order(0.0, 'd1', 'TO_PICKUP')
    t = 0.0
    for i in range(10):                              # drive 1 m, person 1 m to the side
        rec.sample(t, (i * 0.1, 0.0), [(0.5, 1.0)])
        t += 0.1
    for _ in range(15):                              # stand still 1.5 s next to someone
        rec.sample(t, (0.9, 0.0), [(0.9, 0.4)])
        t += 0.1
    rec.order(t, 'd1', 'BLOCKED')
    rec.order(t, 'd1', 'TO_DROPOFF')
    rec.order(t + 5, 'd1', 'COMPLETED')
    s = rec.summary('now')
    assert math.isclose(s['path_m'], 0.9, abs_tol=1e-6)
    assert s['min_person_m'] == 0.4
    assert math.isclose(s['time_intimate_s'], 1.5, abs_tol=1e-6)
    assert s['time_personal_s'] >= 1.5
    assert s['stops'] == 1 and s['blocked_events'] == 1
    assert s['orders_done'] == 1 and s['delivery_s_mean'] == pytest.approx(t + 5, abs=0.1)


def test_write_and_eval_table(tmp_path):
    for label, near in (('proxemics', 1.3), ('proxemics', 1.1), ('stop_only', 0.5)):
        rec = hri_metrics.Recorder(label)
        rec.sample(0.0, (0.0, 0.0), [(near, 0.0)])
        rec.sample(0.1, (0.1, 0.0), [(near, 0.0)])
        hri_metrics.write(rec, str(tmp_path), 0)
    with open(tmp_path / 'summary.csv', newline='') as f:
        rows = list(csv.DictReader(f))
    assert [r['label'] for r in rows] == ['proxemics', 'proxemics', 'stop_only']
    table = hri_eval.table(rows)
    assert 'proxemics (n=2)' in table and 'stop_only (n=1)' in table
    line = next(x for x in table.splitlines() if x.startswith('| Gần người nhất'))
    assert '**1.10 ± 0.14**' in line                  # larger distance is better


def test_ready_made_world_gets_the_people_and_keeps_its_name(tmp_path):
    base = tmp_path / 'warehouse.sdf'
    base.write_text("<?xml version='1.0'?>\n<sdf version='1.8'>\n  <world name='warehouse'>\n"
                    "    <model name='shelf'/>\n  </world>\n</sdf>\n")
    st = tmp_path / 'dest.yaml'
    st.write_text(yaml.safe_dump({'destinations': [
        {'id': sid, 'pose': {'x': x, 'y': y, 'yaw': 0.0}} for sid, x, y in STATIONS]}))
    out = tmp_path / 'warehouse_hri.sdf'
    assert map_to_world.main(['unused.yaml', '--base-world', str(base), '--out', str(out),
                              '--stations', str(st)]) == 0
    world = ET.parse(out).getroot().find('world')
    assert world.get('name') == 'warehouse'
    assert map_to_world.world_name(out.read_text()) == 'warehouse'
    assert world.find("model[@name='shelf']") is not None
    assert world.find('actor') is not None and world.find("model[@name='lab_walls']") is None


def test_warehouse_stations_spawn_at_the_simulator_default_pose():
    import os
    path = os.path.join(os.path.dirname(__file__), '..', 'config', 'sim_warehouse_stations.yaml')
    ids = [s[0] for s in map_to_world.stations_from(path)]
    assert ids == ['S', 'A', 'B', 'C', 'D']
    x, y, yaw = map_to_world.dock_spawn(path)
    assert abs(x) < 1e-3 and abs(y) < 1e-3 and abs(yaw) < 1e-3   # TB4 sim default (0, 0, 0)
