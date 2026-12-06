"""Clean a saved SLAM map (map_saver .pgm/.yaml) without drawing it again.

    ros2 run voice_person_perception map_clean ~/maps/lab.yaml
    # -> ~/maps/lab_clean.pgm, lab_clean.yaml and lab_clean_compare.png (before | after)

Steps (sizes in metres, so they follow the map resolution):
  1. specks: small black blobs (< --speck) inside free space -> free (sensor noise,
     people walking by while mapping);
  2. thin rays: free areas narrower than --min-width -> unknown (laser rays through doors
     and glass; the robot cannot drive there anyway);
  3. islands: free areas not connected to the biggest one -> unknown;
  4. stray: black blobs out in the grey that do not touch the free area -> unknown;
  5. behind walls: black further than --wall-depth from free space -> unknown (swirls
     and smears from turning while mapping; only the face of a wall is useful);
  6. seal: unknown cells within --seal of free space -> wall, so Nav2 never plans
     through grey areas where a wall was not seen.
The image keeps its size and origin, so the stations in destinations.yaml stay valid.
Use the cleaned map with  map:=~/maps/lab_clean.yaml.
"""

from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np
import yaml

from voice_person_perception.fileio import atomic_write

FREE, UNKNOWN, OCCUPIED = 254, 205, 0


def classify(img, negate=0, occupied_thresh=0.65, free_thresh=0.196):
    """Grey image -> (free mask, occupied mask) using map_server's rule.

    map_saver writes unknown as grey 205 (occ = 0.196). Nav2's map_saver puts
    free_thresh: 0.25 in the yaml, which would count that grey as free, so the
    grey band around 205 is always unknown here.
    """
    p = img.astype(np.float32) / 255.0
    occ = p if negate else 1.0 - p
    grey = np.abs(img.astype(np.int16) - (50 if negate else 205)) <= 10
    return (occ < free_thresh) & ~grey, (occ > occupied_thresh) & ~grey


def _disc(radius_px):
    r = max(int(radius_px), 0)
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def clean(img, resolution, speck_m=0.15, min_width_m=0.3, seal_m=0.1, keep_largest=True,
          negate=0, occupied_thresh=0.65, free_thresh=0.196, drop_stray=True,
          wall_depth_m=0.15):
    """Return (clean image as uint8 with 254/205/0, stats dict)."""
    free, occ = classify(img, negate, occupied_thresh, free_thresh)
    free = free.astype(np.uint8)
    occ = occ.astype(np.uint8)
    stats = {}

    # 1. small black blobs mostly surrounded by free space -> free
    speck_px = speck_m / resolution
    n, labels, box, _ = cv2.connectedComponentsWithStats(occ, connectivity=8)
    near_free = cv2.dilate(free, _disc(2))
    removed = 0
    for i in range(1, n):
        x, y, w, h, area = box[i]
        if max(w, h) >= speck_px:
            continue
        y0, y1 = max(y - 3, 0), min(y + h + 3, occ.shape[0])
        x0, x1 = max(x - 3, 0), min(x + w + 3, occ.shape[1])
        blob = labels[y0:y1, x0:x1] == i
        ring = cv2.dilate(blob.astype(np.uint8), _disc(2)).astype(bool) & ~blob
        # mostly free around it: noise inside a room/corridor, not the end of a wall
        if ring.any() and near_free[y0:y1, x0:x1][ring].mean() > 0.6:
            occ[y0:y1, x0:x1][blob] = 0
            free[y0:y1, x0:x1][blob] = 1
            removed += 1
    stats['specks_removed'] = removed

    # 2. free areas narrower than min_width (opening = erode then dilate)
    before = int(free.sum())
    r = int(round(min_width_m / resolution / 2.0))
    if r >= 1:
        free = cv2.morphologyEx(free, cv2.MORPH_OPEN, _disc(r))
        free &= (occ == 0).astype(np.uint8)
    stats['thin_free_removed_m2'] = round((before - int(free.sum())) * resolution ** 2, 2)

    # 3. keep the biggest connected free area
    if keep_largest and free.any():
        n, labels, box, _ = cv2.connectedComponentsWithStats(free, connectivity=8)
        if n > 2:
            biggest = 1 + int(np.argmax(box[1:, cv2.CC_STAT_AREA]))
            stats['islands_removed'] = n - 2
            free = (labels == biggest).astype(np.uint8)

    # 4. black blobs out in the grey, not touching the free area -> unknown
    if drop_stray:
        n, labels, _, _ = cv2.connectedComponentsWithStats(occ, connectivity=8)
        touching = np.unique(labels[cv2.dilate(free, _disc(3)).astype(bool)])
        stray = (labels > 0) & ~np.isin(labels, touching)
        occ[stray] = 0
        stats['stray_removed'] = int(len(np.unique(labels[stray])))

    # 5. only the face of a wall matters (it is what the lidar sees and what stops the
    #    robot): black further than wall_depth from free space -> unknown. Removes the
    #    swirls and smears behind walls left by turning while mapping.
    if wall_depth_m and wall_depth_m > 0 and free.any():
        dist = cv2.distanceTransform((free == 0).astype(np.uint8), cv2.DIST_L2, 5)
        deep = occ.astype(bool) & (dist > wall_depth_m / resolution)
        occ[deep] = 0
        stats['deep_cells_removed'] = int(deep.sum())

    # 6. seal: unknown right next to free space -> wall
    out = np.full(img.shape, UNKNOWN, dtype=np.uint8)
    out[occ.astype(bool)] = OCCUPIED
    out[free.astype(bool)] = FREE
    sealed = 0
    s = int(round(seal_m / resolution))
    if s >= 1:
        border = cv2.dilate(free, _disc(s)).astype(bool) & (out == UNKNOWN)
        out[border] = OCCUPIED
        sealed = int(border.sum())
    stats['sealed_cells'] = sealed
    return out, stats


def compare_image(before, after):
    """Side by side, with a gap."""
    gap = np.full((before.shape[0], 12), 255, dtype=np.uint8)
    return np.hstack([before, gap, after])


def load_map(yaml_path):
    with open(yaml_path, encoding='utf-8') as f:
        meta = yaml.safe_load(f)
    image = meta['image']
    if not os.path.isabs(image):
        image = os.path.join(os.path.dirname(os.path.abspath(yaml_path)), image)
    img = cv2.imread(image, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(f'Không đọc được ảnh map {image}')
    return meta, img


def _strip_map_ext(path):
    root, ext = os.path.splitext(path)
    return root if ext.lower() in ('.yaml', '.yml', '.pgm', '.png') else path


def _write_image(path, image):
    """cv2.imwrite returns False instead of raising (bad folder, full disk)."""
    ok, buf = cv2.imencode(os.path.splitext(path)[1], image)
    if not ok:
        raise SystemExit(f'Không ghi được ảnh {path}')
    atomic_write(path, buf.tobytes())


def main(argv=None):
    ap = argparse.ArgumentParser(description='Làm sạch map đã lưu (không cần vẽ lại)')
    ap.add_argument('map', help='file .yaml của map (vd. ~/maps/lab.yaml)')
    ap.add_argument('--out', help='tên ra (mặc định <tên>_clean)')
    ap.add_argument('--speck', type=float, default=0.15,
                    help='xóa chấm đen nhỏ hơn (m), 0 = không xóa')
    ap.add_argument('--min-width', type=float, default=0.3,
                    help='xóa vùng trắng hẹp hơn (m): tia lidar; robot TB4 rộng 0.34 m')
    ap.add_argument('--seal', type=float, default=0.1,
                    help='bít vùng xám sát chỗ trống thành tường (m), 0 = không bít')
    ap.add_argument('--wall-depth', type=float, default=0.15,
                    help='chỉ giữ phần tường dày tới đây (m) tính từ lối đi; '
                         'xóa vệt xoay sau tường. 0 = giữ hết')
    ap.add_argument('--keep-stray', action='store_true',
                    help='giữ vệt đen nằm ngoài vùng xám (mặc định xóa)')
    ap.add_argument('--keep-islands', action='store_true',
                    help='giữ các vùng trắng rời (mặc định chỉ giữ vùng lớn nhất)')
    args = ap.parse_args(argv)

    path = os.path.expanduser(args.map)
    meta, img = load_map(path)
    res = float(meta['resolution'])
    out, stats = clean(img, res, args.speck, args.min_width, args.seal,
                       not args.keep_islands, int(meta.get('negate', 0)),
                       float(meta.get('occupied_thresh', 0.65)),
                       float(meta.get('free_thresh', 0.196)), not args.keep_stray,
                       args.wall_depth)

    base = os.path.expanduser(args.out or _strip_map_ext(path) + '_clean')
    base = _strip_map_ext(base)          # "lab_v1.2" keeps its ".2"
    _write_image(base + '.pgm', out)
    _write_image(base + '_compare.png', compare_image(img, out))
    new_meta = dict(meta)
    new_meta['image'] = os.path.basename(base + '.pgm')
    new_meta['negate'] = 0
    # make sure grey 205 is read back as unknown (see classify)
    new_meta['free_thresh'] = min(float(meta.get('free_thresh', 0.196)), 0.196)
    atomic_write(base + '.yaml', yaml.safe_dump(new_meta, sort_keys=False))

    print(f'Map {img.shape[1]}x{img.shape[0]} ô, {res} m/ô')
    print(f"  chấm đen đã xóa: {stats['specks_removed']}")
    print(f"  tia/vùng trắng hẹp đã xóa: {stats['thin_free_removed_m2']} m²")
    print(f"  vùng trắng rời đã xóa: {stats.get('islands_removed', 0)}")
    print(f"  vệt đen lạc ngoài vùng xám đã xóa: {stats.get('stray_removed', 0)}")
    print(f"  ô đen sau tường (vệt xoay) đã xóa: {stats.get('deep_cells_removed', 0)}")
    print(f"  ô xám sát lối đi đã bít thành tường: {stats['sealed_cells']}")
    print(f'Đã ghi {base}.pgm, {base}.yaml và {base}_compare.png (trước | sau)')
    print(f'Dùng: map:={base}.yaml  (tọa độ trạm giữ nguyên)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
