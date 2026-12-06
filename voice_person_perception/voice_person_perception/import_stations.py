"""Copy the station poses Đức measured (robot_deployment_duc) into destinations.yaml.

    ros2 run voice_person_perception import_stations \
        ~/tb4-hri-delivery/robot_deployment_duc/stations/stations.humble.real.yaml \
        --into $DEST --map ~/tb4-hri-delivery/robot_deployment_duc/maps/humble/real/lab_v1.yaml

Đức's file (written by his `capture_station`):

    version: 1
    frame_id: map
    mode: real
    map_yaml: /home/duc/.../lab_v1.yaml
    map_sha256: 3f2a...
    stations:
      A: {x: 1.20, y: -0.35, yaw: 1.571, captured_at_utc: '...'}
      B: null                      # not measured yet

destinations.yaml (read by voice, Navigation Client, Mission Manager) keeps its names and
aliases; only `pose` of the measured stations changes, and `map` is set to the map's name.
A station that is null in Đức's file keeps its old pose (and is reported). With --map,
the map files are hashed and compared with map_sha256 so poses are not used on another map.
The old destinations.yaml is kept as destinations.yaml.bak the first time.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import os
import sys

import yaml

from voice_person_perception import waypoints


class ImportErrorStations(ValueError):
    pass


def read_duc(path):
    with open(os.path.expanduser(path), encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data.get('stations'), dict):
        raise ImportErrorStations(f'{path}: không có mục "stations:" dạng A: {{x, y, yaw}}')
    return data


def map_hashes(map_yaml):
    """Possible sha256 of a map, each covering BOTH the yaml and the image.

    Đức hashes "the YAML bytes and the image"; the exact recipe is not written down, so the
    usual ways of combining the two are tried. A hash of only one file is not accepted:
    an edited image with the old yaml (or the reverse) must not pass.
    """
    map_yaml = os.path.expanduser(map_yaml)
    with open(map_yaml, 'rb') as f:
        yaml_bytes = f.read()
    meta = yaml.safe_load(yaml_bytes) or {}
    image = meta.get('image', '')
    if image and not os.path.isabs(image):
        image = os.path.join(os.path.dirname(os.path.abspath(map_yaml)), image)
    with open(image, 'rb') as f:
        image_bytes = f.read()
    h = hashlib.sha256
    yh, ih = h(yaml_bytes).hexdigest(), h(image_bytes).hexdigest()
    return {h(yaml_bytes + image_bytes).hexdigest(), h(image_bytes + yaml_bytes).hexdigest(),
            h((yh + ih).encode()).hexdigest(), h((yh + '\n' + ih + '\n').encode()).hexdigest()}


def plan(duc, dest_data, only=None):
    """[(station id, pose or None, note)] for what would change."""
    out = []
    for sid, value in duc['stations'].items():
        sid = str(sid).upper()
        if only and sid not in only:
            continue
        if value is None:
            old = waypoints.find(dest_data, sid)
            note = 'chưa đo bên Đức, giữ vị trí cũ' if old and old.get('pose') \
                else 'chưa đo bên Đức, trạm vẫn chưa có vị trí'
            out.append((sid, None, note))
            continue
        try:
            x, y = float(value['x']), float(value['y'])
            yaw = float(value.get('yaw', 0.0))
        except (TypeError, KeyError, ValueError):
            out.append((sid, None, f'dữ liệu sai: {value!r}'))
            continue
        if not all(math.isfinite(v) for v in (x, y, yaw)):
            out.append((sid, None, f'dữ liệu sai: {value!r}'))
            continue
        out.append((sid, waypoints.make_pose(x, y, yaw), ''))
    return out


def apply(dest_data, changes, map_name=None):
    n = 0
    for sid, pose, _ in changes:
        if pose is None:
            continue
        waypoints.upsert(dest_data, sid, name=None if waypoints.find(dest_data, sid)
                         else f'trạm {sid}', pose=pose)
        n += 1
    if n and map_name:
        dest_data['map'] = map_name
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description='Chép tọa độ trạm Đức đo vào destinations.yaml')
    ap.add_argument('duc_file', help='stations.<distro>.<mode>.yaml của Đức')
    ap.add_argument('--into', required=True, help='destinations.yaml cần cập nhật ($DEST)')
    ap.add_argument('--map', help='map .yaml đang dùng, để so mã băm với map_sha256')
    ap.add_argument('--only', help='chỉ các trạm này, vd. A,B')
    ap.add_argument('--force', action='store_true', help='vẫn ghi khi mã băm map không khớp')
    ap.add_argument('--dry-run', action='store_true', help='chỉ in, không ghi')
    args = ap.parse_args(argv)

    try:
        duc = read_duc(args.duc_file)
    except (OSError, yaml.YAMLError, ImportErrorStations) as exc:
        print(f'Lỗi: {exc}', file=sys.stderr)
        return 2
    if str(duc.get('frame_id', 'map')) != 'map':
        print(f"Cảnh báo: frame_id là {duc.get('frame_id')}, không phải map", file=sys.stderr)

    map_name = None
    if args.map:
        map_name = os.path.splitext(os.path.basename(args.map))[0]
        expected = str(duc.get('map_sha256') or '').lower()
        try:
            hashes = map_hashes(args.map)
        except OSError as exc:
            print(f'Lỗi đọc map: {exc}', file=sys.stderr)
            return 2
        if not expected:
            print('Cảnh báo: file của Đức không có map_sha256, không kiểm tra được map.')
        elif expected in hashes:
            print('Map khớp với map Đức dùng khi đo trạm (map_sha256).')
        else:
            print(f'Mã băm map KHÔNG khớp: tọa độ đo trên map khác ({duc.get("map_yaml")}).',
                  file=sys.stderr)
            if not args.force:
                print('Dùng đúng map Đức đã dùng, hoặc thêm --force nếu chắc chắn.',
                      file=sys.stderr)
                return 3
    elif duc.get('map_yaml'):
        map_name = os.path.splitext(os.path.basename(str(duc['map_yaml'])))[0]
        print('Nhắc: thêm --map <map.yaml> để kiểm tra trạm được đo trên đúng map.')

    dest_path = os.path.expanduser(args.into)
    dest = waypoints.load(dest_path)
    only = {s.strip().upper() for s in args.only.split(',')} if args.only else None
    changes = plan(duc, dest, only)
    for sid, pose, note in changes:
        if pose:
            print(f"  {sid}: x={pose['x']:.3f} y={pose['y']:.3f} "
                  f"hướng {math.degrees(pose['yaw']):.0f}°")
        else:
            print(f'  {sid}: {note}')
    n = sum(1 for _, pose, _ in changes if pose)
    if not n:
        print('Không có trạm nào đã đo để chép.', file=sys.stderr)
        return 1
    if args.dry_run:
        print(f'(thử) sẽ cập nhật {n} trạm trong {dest_path}')
        return 0
    apply(dest, changes, map_name)
    waypoints.save(dest_path, dest)
    print(f'Đã cập nhật {n} trạm trong {dest_path}' + (f' (map: {map_name})' if map_name else ''))
    missing = waypoints.missing_pose(dest)
    if missing:
        print(f"Còn thiếu vị trí: {', '.join(missing)}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
