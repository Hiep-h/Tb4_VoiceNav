"""Gazebo (Ignition Fortress) world from the lab map + people, so the simulation runs on
the same map, the same stations and the same coordinates as the real robot.

    ros2 run robot_bringup map_to_world ~/maps/lab.yaml --stations $DEST \
        --out ~/maps/sim/lab_sim.sdf                # people: auto_scenario
    ros2 run robot_bringup map_to_world ~/maps/lab.yaml --people nguoi.yaml --out ...
    # a ready-made world (no walls from the map), only the people added
    ros2 run robot_bringup map_to_world warehouse.yaml --base-world warehouse.sdf \
        --stations sim_warehouse_stations.yaml --out ~/maps/sim/warehouse_hri.sdf

- Walls: every occupied cell of the map (like map_server: p = (255 - v) / 255 >=
  occupied_thresh, or v itself when negate) becomes wall, merged into rectangles (runs
  along a row, then equal runs in the rows above), 0.5 m high. World x/y = map x/y, so
  the stations file and the map are valid in the simulation as they are.
- People (sim_scenario): a walking person is a Gazebo <actor> walking its path there
  and back (mesh from Gazebo Fuel, needs internet the first time); a standing person is
  a cylinder 0.35 m wide, 1.7 m high (--fuel: the "Standing person" model from Fuel).
- --people-out writes the scenario used (to edit, and for sim_people).
"""

import argparse
import math
import os
import sys

import yaml

from robot_bringup import sim_scenario

WALL_H = 0.5
WALK_MESH = 'https://fuel.gazebosim.org/1.0/Mingfei/models/actor/tip/files/meshes/walk.dae'
STANDING_PERSON = 'https://fuel.gazebosim.org/1.0/OpenRobotics/models/Standing person'


def read_map(yaml_path):
    """-> (occupied bool rows top-first, resolution, origin_x, origin_y)."""
    from PIL import Image
    with open(yaml_path, encoding='utf-8') as f:
        meta = yaml.safe_load(f)
    image = meta['image']
    if not os.path.isabs(image):
        image = os.path.join(os.path.dirname(os.path.abspath(yaml_path)), image)
    pixels = Image.open(image).convert('L')
    w, h = pixels.size
    data = pixels.tobytes()                      # one byte per pixel, row by row
    thresh = float(meta.get('occupied_thresh', 0.65))
    negate = int(meta.get('negate', 0))
    rows = []
    for r in range(h):
        row = data[r * w:(r + 1) * w]
        if negate:
            rows.append([v / 255.0 >= thresh for v in row])
        else:
            rows.append([(255 - v) / 255.0 >= thresh for v in row])
    origin = meta.get('origin', [0.0, 0.0, 0.0])
    return rows, float(meta['resolution']), float(origin[0]), float(origin[1])


def rectangles(rows):
    """Occupied cells -> [(row0, row1, col0, col1)] (end exclusive), rows top-first."""
    out, open_runs = [], {}
    for r, row in enumerate(rows + [[]]):
        runs, c, w = set(), 0, len(row)
        while c < w:
            if row[c]:
                c0 = c
                while c < w and row[c]:
                    c += 1
                runs.add((c0, c))
            else:
                c += 1
        nxt = {}
        for run, r0 in open_runs.items():
            if run in runs:
                nxt[run] = r0                     # the rectangle goes on one row down
            else:
                out.append((r0, r, run[0], run[1]))
        for run in runs:
            nxt.setdefault(run, r)
        open_runs = nxt
    return out


def walls_sdf(rects, res, ox, oy, height_rows):
    parts = []
    for i, (r0, r1, c0, c1) in enumerate(rects):
        sx, sy = (c1 - c0) * res, (r1 - r0) * res
        cx = ox + (c0 + c1) / 2 * res
        cy = oy + (height_rows - (r0 + r1) / 2) * res       # image row 0 = top of the map
        box = f'<box><size>{sx:.3f} {sy:.3f} {WALL_H}</size></box>'
        parts.append(
            f'<collision name="c{i}"><pose>{cx:.3f} {cy:.3f} {WALL_H / 2} 0 0 0</pose>'
            f'<geometry>{box}</geometry></collision>'
            f'<visual name="v{i}"><pose>{cx:.3f} {cy:.3f} {WALL_H / 2} 0 0 0</pose>'
            f'<geometry>{box}</geometry><material><ambient>0.6 0.6 0.65 1</ambient>'
            f'<diffuse>0.6 0.6 0.65 1</diffuse></material></visual>')
    return ('<model name="lab_walls"><static>true</static><link name="walls">'
            + ''.join(parts) + '</link></model>')


def person_sdf(p, fuel=False):
    if p.walking:
        wps = ''.join(f'<waypoint><time>{t:.3f}</time><pose>{x:.3f} {y:.3f} 1.0 0 0 '
                      f'{yaw:.4f}</pose></waypoint>' for t, x, y, yaw in p.waypoints())
        return (f'<actor name="{p.name}"><skin><filename>{WALK_MESH}</filename>'
                f'<scale>1.0</scale></skin><animation name="walk"><filename>{WALK_MESH}'
                '</filename><interpolate_x>true</interpolate_x></animation>'
                '<script><loop>true</loop><auto_start>true</auto_start>'
                f'<trajectory id="0" type="walk">{wps}</trajectory></script></actor>')
    x, y = p.path[0]
    if fuel:
        return (f'<include><name>{p.name}</name><uri>{STANDING_PERSON}</uri>'
                f'<pose>{x:.3f} {y:.3f} 0 0 0 {p.yaw:.4f}</pose></include>')
    geo = '<cylinder><radius>0.175</radius><length>1.7</length></cylinder>'
    return (f'<model name="{p.name}"><static>true</static><pose>{x:.3f} {y:.3f} 0.85 0 0 '
            f'{p.yaw:.4f}</pose><link name="body"><collision name="c"><geometry>{geo}'
            f'</geometry></collision><visual name="v"><geometry>{geo}</geometry><material>'
            '<ambient>0.85 0.45 0.2 1</ambient><diffuse>0.85 0.45 0.2 1</diffuse>'
            '</material></visual></link></model>')


def world_sdf(name, walls, people, fuel=False):
    persons = ''.join(person_sdf(p, fuel) for p in people)
    return f"""<?xml version="1.0"?>
<sdf version="1.8">
  <world name="{name}">
    <physics name="1ms" type="ignored">
      <max_step_size>0.003</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>
    <plugin name="ignition::gazebo::systems::Physics" filename="libignition-gazebo-physics-system.so"/>
    <plugin name="ignition::gazebo::systems::UserCommands" filename="libignition-gazebo-user-commands-system.so"/>
    <plugin name="ignition::gazebo::systems::SceneBroadcaster" filename="libignition-gazebo-scene-broadcaster-system.so"/>
    <light name="sun" type="directional">
      <cast_shadows>true</cast_shadows>
      <pose>0 0 10 0 0 0</pose>
      <diffuse>0.8 0.8 0.8 1</diffuse>
      <specular>0.2 0.2 0.2 1</specular>
      <direction>-0.5 0.1 -0.9</direction>
    </light>
    <gravity>0 0 -9.8</gravity>
    <scene><ambient>0.5 0.5 0.5 1</ambient><background>0.7 0.7 0.7 1</background></scene>
    <model name="ground_plane"><static>true</static><link name="link">
      <collision name="collision"><geometry><plane><normal>0 0 1</normal><size>200 200</size></plane></geometry></collision>
      <visual name="visual"><geometry><plane><normal>0 0 1</normal><size>200 200</size></plane></geometry>
        <material><ambient>0.8 0.8 0.8 1</ambient><diffuse>0.8 0.8 0.8 1</diffuse></material></visual>
    </link></model>
    {walls}
    {persons}
  </world>
</sdf>
"""  # noqa: E501 - SDF plugin lines


def add_people(world_text, people, fuel=False):
    """A ready-made Gazebo world (e.g. TurtleBot 4's warehouse.sdf) + the virtual people,
    put just before </world>; the world keeps its name (the ROS-Gazebo bridge uses it)."""
    at = world_text.rfind('</world>')
    if at < 0:
        raise ValueError('không thấy </world> trong file world')
    persons = ''.join(person_sdf(p, fuel) for p in people)
    return world_text[:at] + persons + '\n  ' + world_text[at:]


def world_name(world_text):
    import re
    m = re.search(r"<world\s+name=['\"]([^'\"]+)['\"]", world_text)
    return m.group(1) if m else None


def stations_from(path):
    with open(os.path.expanduser(path), encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    out = []
    for item in data.get('destinations') or []:
        pose = item.get('pose')
        if pose:
            out.append((str(item['id']).upper(), float(pose['x']), float(pose['y'])))
    return out


def dock_spawn(stations_path, back_m=0.40):
    """Where to put the robot (docked) so it is in front of the dock at S after Undock:
    S faces away from the dock, the docked robot faces the dock, back_m behind S."""
    with open(os.path.expanduser(stations_path), encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    for item in data.get('destinations') or []:
        if str(item.get('id')).upper() == 'S' and item.get('pose'):
            p = item['pose']
            yaw = float(p.get('yaw', 0.0))
            back = math.atan2(math.sin(yaw + math.pi), math.cos(yaw + math.pi))
            return (float(p['x']) - back_m * math.cos(yaw),
                    float(p['y']) - back_m * math.sin(yaw), back)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description='Thế giới Gazebo từ map + người ảo')
    ap.add_argument('map_yaml')
    ap.add_argument('--out', required=True, help='file .sdf (tên file = tên world)')
    ap.add_argument('--stations', help='file trạm: người ảo tự đặt theo các trạm')
    ap.add_argument('--people', help='kịch bản người (yaml), thay cho tự đặt')
    ap.add_argument('--people-out', help='ghi kịch bản người đã dùng ra file này')
    ap.add_argument('--no-people', action='store_true')
    ap.add_argument('--fuel', action='store_true', help='người đứng = mô hình người từ Fuel')
    ap.add_argument('--base-world', help='dùng world Gazebo có sẵn (vd. warehouse.sdf của TB4) '
                    'thay cho tường dựng từ map; chỉ thêm người ảo vào')
    args = ap.parse_args(argv)

    people = []
    if not args.no_people:
        if args.people:
            people = sim_scenario.load(os.path.expanduser(args.people))
        elif args.stations:
            people = sim_scenario.auto_scenario(stations_from(args.stations))
    out = os.path.expanduser(args.out)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if args.base_world:
        with open(os.path.expanduser(args.base_world), encoding='utf-8') as f:
            text = add_people(f.read(), people, args.fuel)
        rects = []
    else:
        rows, res, ox, oy = read_map(os.path.expanduser(args.map_yaml))
        rects = rectangles(rows)
        name = os.path.splitext(os.path.basename(out))[0]
        text = world_sdf(name, walls_sdf(rects, res, ox, oy, len(rows)), people, args.fuel)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    people_out = args.people_out or os.path.splitext(out)[0] + '_people.yaml'
    with open(people_out, 'w', encoding='utf-8') as f:
        f.write(sim_scenario.dump(people))
    walls = f'world {args.base_world}' if args.base_world else f'{len(rects)} khối tường'
    print(f'{out}: {walls}, {len(people)} người ảo; kịch bản người: {people_out}')
    if args.stations:
        spawn = dock_spawn(args.stations)
        if spawn:
            print(f'Robot (nằm trên dock, trước S): x:={spawn[0]:.3f} y:={spawn[1]:.3f} '
                  f'yaw:={spawn[2]:.3f}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
