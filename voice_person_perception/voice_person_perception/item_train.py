"""A small detector of our own banned things from one item_record recording (no ROS here).

    python3 -m voice_person_perception.item_train label ~/.tb4_mission/item_record/<time> \\
        --is "tay không=bật lửa" --other "điện thoại"
    (look at <time>/_train/xem.jpg: the frames must be around the things; --drop 3_pin/07.jpg,
    or draw them by hand: --polygons <file.json>)
    python3 -m voice_person_perception.item_train train ~/.tb4_mission/item_record/<time> \\
        [<another recording> ...] --backgrounds <folder of pictures>
    python3 -m voice_person_perception.item_train try ~/.tb4_mission/item_record/<time2>

label: YOLOE draws the outline of the thing in every picture, whatever it takes it for (it
calls the lighter a bottle, but it sees it). train: the recorded pictures, plus the cut-out
things pasted turned, resized, darker, blurred on other pictures, so that the room, the
shirt and the hand are not what is learned; YOLOv8n goes on from its COCO weights. The last
pictures of each thing are kept out of the training and only used for the numbers printed.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import random

import numpy as np

from voice_person_perception import item_check as ic

SIZE = 320                      # training picture; the robot's 250x250 is enlarged to it
HELD_OUT = 4                    # last pictures of each folder: not trained on
EMPTY = ('tay không',)          # folders with nothing to find: pictures without a frame
OTHER = 'khác'                  # class of things that are allowed (phone): never reported
# what YOLOE may take the thing for, when its own name does not work
SEEN_AS = {
    'bật lửa': ('cigarette lighter', 'plastic lighter', 'bottle', 'lipstick', 'marker',
                'battery', 'AA battery', 'battery pack', 'USB stick', 'cup'),
    'kéo': ('scissors', 'knife', 'key'),
    'pin': ('battery', 'AA battery', 'battery pack', 'mobile phone', 'box',
            'computer mouse', 'USB stick', 'plastic lighter'),
    None: ('mobile phone', 'box', 'book', 'bottle', 'cup', 'key', 'computer mouse')}
MODEL_NAME = ic.OWN_MODEL

JOIN = ('kéo',)                 # seen in pieces: put together


def _cv2():
    import cv2
    return cv2


def folders(root, same=None, other=()):
    """[(folder, thing or None)] of a recording; None: allowed things."""
    out = []
    for path in sorted(glob.glob(os.path.join(root, '[0-9]*_*'))):
        name = os.path.basename(path).split('_', 1)[1]
        name = (same or {}).get(name, name)
        out.append((path, None if name in other else name))
    return out


def keep_sizes(found, factor=2.5):
    """Drops outlines much larger or smaller than the usual one of that folder."""
    areas = [(m > 0).sum() for m in found.values()]
    if not areas:
        return {}
    usual = float(np.median(areas))
    return {k: m for k, m in found.items()
            if usual / factor <= (m > 0).sum() <= usual * factor}


def outline(result, names, words, join=False):
    """Mask (uint8, picture size) of the best thing seen as one of `words`, or None.
    join: with the other pieces that touch it (blades and handles of scissors come apart)."""
    cv2 = _cv2()
    if result.masks is None:
        return None
    h, w = result.orig_shape
    pieces = []
    for c, s, poly, box in zip(result.boxes.cls.tolist(), result.boxes.conf.tolist(),
                               result.masks.xy, result.boxes.xywhn.tolist()):
        area = box[2] * box[3]
        central = abs(box[0] - 0.5) < 0.38 and abs(box[1] - 0.5) < 0.38
        if names[int(c)] in words and 0.004 < area < 0.45 and central and len(poly) > 2:
            mask = np.zeros((h, w), np.uint8)
            cv2.fillPoly(mask, [np.int32(poly)], 255)
            pieces.append((s, mask))
    if not pieces:
        return None
    pieces.sort(key=lambda p: -p[0])
    score, best = pieces.pop(0)
    near = np.ones((max(3, h // 40),) * 2, np.uint8)
    while join:
        grown = cv2.dilate(best, near)
        k = next((k for k, (s, m) in enumerate(pieces)
                  if s >= 0.15 * score and (grown & m).any()), None)
        if k is None:
            break
        best = best | pieces.pop(k)[1]
    return best


def by_hand(polygons, name, side):
    """Mask drawn by hand for picture `name` (<folder>/<NN>.jpg), or None. polygons:
    {name: [polygon, ...]}, a polygon = [[x, y], ...] as shares (0-1) of the square crop."""
    if not polygons.get(name):
        return None
    mask = np.zeros((side, side), np.uint8)
    for poly in polygons[name]:
        _cv2().fillPoly(mask, [np.int32(np.array(poly, float) * side)], 255)
    return mask


def label(root, same, other, model=None, drop=(), polygons=None):
    """Outlines of everything -> <root>/_train/labels.json + masks + xem.jpg to look at."""
    cv2 = _cv2()
    from voice_person_perception.item_open import MODEL, OpenDetector
    det = OpenDetector(model or MODEL)
    out = os.path.join(root, '_train')
    os.makedirs(os.path.join(out, 'masks'), exist_ok=True)
    entries, tiles, polygons = [], [], polygons or {}
    for path, thing in folders(root, same, other):
        base = os.path.basename(path)
        words = SEEN_AS.get(thing, SEEN_AS['pin'] + SEEN_AS['bật lửa'])
        found, squares, drawn = {}, {}, {}
        empty = os.path.basename(path).split('_', 1)[1] in EMPTY and thing is None
        files = sorted(glob.glob(os.path.join(path, '*.jpg')))
        for f in files:
            img = cv2.imread(f)
            side = min(img.shape[:2])
            square = ic.crop_robot_frame(img, side)
            squares[f] = square
            name = f'{base}/{os.path.basename(f)}'
            if empty or name in drop:
                continue
            mask = by_hand(polygons, name, side)
            if mask is not None:
                drawn[f] = mask
                continue
            r = det.model.predict(square, verbose=False, conf=0.03, imgsz=640)[0]
            mask = outline(r, det.names, words, join=thing in JOIN)
            if mask is not None:
                found[f] = mask
        found = {**keep_sizes(found), **drawn}
        for k, f in enumerate(files):
            tile = cv2.resize(squares[f], (200, 200))
            if f in found:
                name = f'{base}_{os.path.basename(f)}'
                cv2.imwrite(os.path.join(out, 'masks', name + '.mask.png'), found[f])
                cv2.imwrite(os.path.join(out, 'masks', name + '.png'), squares[f])
                x, y, w, h = cv2.boundingRect(found[f])
                s = 200 / squares[f].shape[0]
                cv2.rectangle(tile, (int(x * s), int(y * s)),
                              (int((x + w) * s), int((y + h) * s)), (0, 255, 0), 2)
                entries.append({'picture': name + '.png', 'mask': name + '.mask.png',
                                'thing': thing, 'test': k >= len(files) - HELD_OUT,
                                'folder': base})
            elif empty:
                name = f'{base}_{os.path.basename(f)}.png'
                cv2.imwrite(os.path.join(out, 'masks', name), squares[f])
                entries.append({'picture': name, 'mask': None, 'thing': None,
                                'test': k >= len(files) - HELD_OUT, 'folder': base})
            cv2.putText(tile, f'{base[:2]}{os.path.basename(f)[:2]}', (4, 18),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
            tiles.append(tile)
        print(f'{base} ({thing or OTHER}): ' + ('ảnh không có vật' if empty else
              f'khoanh được {len(found)}/{len(files)}'), flush=True)
    with open(os.path.join(out, 'labels.json'), 'w', encoding='utf-8') as f:
        json.dump(entries, f, ensure_ascii=False, indent=1)
    while len(tiles) % 8:
        tiles.append(np.zeros((200, 200, 3), np.uint8))
    sheet = np.vstack([np.hstack(tiles[i:i + 8]) for i in range(0, len(tiles), 8)])
    cv2.imwrite(os.path.join(out, 'xem.jpg'), sheet)
    print(f"Xem lại: {os.path.join(out, 'xem.jpg')}")
    return entries


def cut_out(picture, mask):
    """The thing alone: BGRA, cropped."""
    cv2 = _cv2()
    x, y, w, h = cv2.boundingRect(mask)
    soft = cv2.GaussianBlur(mask, (3, 3), 0)
    return np.dstack([picture, soft])[y:y + h, x:x + w]


def paste(canvas, thing, rng, share):
    """Turned, resized to `share` of the canvas, mirrored?, darker? -> box or None."""
    cv2 = _cv2()
    size = canvas.shape[0]
    f = share * size / max(thing.shape[:2])
    img = cv2.resize(thing, None, fx=f, fy=f,
                     interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
    if rng.random() < 0.5:
        img = img[:, ::-1]
    h, w = img.shape[:2]
    d = int(np.ceil(np.hypot(h, w))) + 2
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-180, 180), 1.0)
    turn[:, 2] += [(d - w) / 2, (d - h) / 2]
    # squeezed a little: seen from the side
    turn[rng.randrange(2)] *= rng.uniform(0.75, 1.0)
    img = cv2.warpAffine(img, turn, (d, d))
    alpha = img[:, :, 3]
    if not (alpha > 128).any():
        return None
    x, y, w, h = cv2.boundingRect((alpha > 128).astype(np.uint8))
    img = img[y:y + h, x:x + w]
    if w >= size or h >= size:
        return None
    x0, y0 = rng.randrange(size - w), rng.randrange(size - h)
    a = img[:, :, 3:].astype(np.float32) / 255
    colour = img[:, :, :3].astype(np.float32) * rng.uniform(0.6, 1.35) + rng.uniform(-20, 20)
    spot = canvas[y0:y0 + h, x0:x0 + w]
    spot[:] = np.clip(spot * (1 - a) + colour * a, 0, 255)
    return ((x0 + w / 2) / size, (y0 + h / 2) / size, w / size, h / size)


def rough(img, rng):
    """What cameras do: blur, noise, few pixels, light."""
    cv2 = _cv2()
    if rng.random() < 0.5:
        img = cv2.resize(cv2.resize(img, (250, 250), interpolation=cv2.INTER_AREA),
                         img.shape[1::-1], interpolation=cv2.INTER_CUBIC)
    if rng.random() < 0.35:
        k = rng.choice((3, 5))
        img = cv2.GaussianBlur(img, (k, k), 0)
    img = img.astype(np.float32) * rng.uniform(0.6, 1.3)
    img += np.random.default_rng(rng.randrange(1 << 30)).normal(0, rng.uniform(0, 7), img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def load_labels(roots):
    """Entries of all recordings; 'dir': where their pictures are."""
    out = []
    for root in roots:
        base = os.path.join(root, '_train')
        with open(os.path.join(base, 'labels.json'), encoding='utf-8') as f:
            out += [dict(e, dir=os.path.join(base, 'masks'),
                         folder=f"{os.path.basename(os.path.normpath(root))}/{e['folder']}")
                    for e in json.load(f)]
    return out


def write_set(roots, backgrounds, count, seed=0, repeat=4):
    """<last root>/_train/set: pictures + YOLO labels. -> path of data.yaml, class names."""
    cv2 = _cv2()
    rng = random.Random(seed)
    out = os.path.join(roots[-1], '_train')
    entries = load_labels(roots)
    things = sorted({e['thing'] for e in entries if e['thing']})
    names = things + [OTHER]
    for e in entries:
        e['c'] = names.index(e['thing'] or OTHER) if e['mask'] else None
        e['img'] = cv2.imread(os.path.join(e['dir'], e['picture']))
        e['m'] = cv2.imread(os.path.join(e['dir'], e['mask']), cv2.IMREAD_GRAYSCALE) \
            if e['mask'] else None
    for part in ('train', 'val'):
        for kind in ('images', 'labels'):
            folder = os.path.join(out, 'set', kind, part)
            os.makedirs(folder, exist_ok=True)
            for old in glob.glob(os.path.join(folder, '*')):
                os.remove(old)

    def save(part, stem, img, boxes):
        base = os.path.join(out, 'set', '{}', part, stem)
        cv2.imwrite(base.format('images') + '.jpg', img)
        with open(base.format('labels') + '.txt', 'w') as f:
            f.writelines(f'{c} {x:.5f} {y:.5f} {w:.5f} {h:.5f}\n' for c, (x, y, w, h) in boxes)

    for i, e in enumerate(entries):
        box = []
        if e['mask']:
            x, y, w, h = cv2.boundingRect(e['m'])
            s = e['m'].shape[0]
            box = [(e['c'], ((x + w / 2) / s, (y + h / 2) / s, w / s, h / s))]
        img = cv2.resize(e['img'], (SIZE, SIZE), interpolation=cv2.INTER_AREA)
        if e['test']:
            save('val', f'r{i:03d}', img, box)
        else:
            for k in range(repeat):
                save('train', f'r{i:03d}_{k}', rough(img, rng) if k else img, box)
    cuts = {c: [cut_out(e['img'], e['m']) for e in entries if e['c'] == c and not e['test']]
            for c in range(len(names))}
    cuts = {c: v for c, v in cuts.items() if v}
    files = [f for ext in ('jpg', 'jpeg', 'png') for f in
             sorted(glob.glob(os.path.join(os.path.expanduser(backgrounds), '**', '*.' + ext),
                              recursive=True))]
    if not files:
        raise SystemExit(f'Không có ảnh nền trong {backgrounds}')
    back = [b for b in (cv2.imread(f) for f in files) if b is not None]
    own = [e['img'] for e in entries if not e['mask'] and not e['test']]
    for i in range(count):
        b = rng.choice(own if own and rng.random() < 0.3 else back)
        side = int(min(b.shape[:2]) * rng.uniform(0.5, 1.0))
        x0, y0 = rng.randrange(b.shape[1] - side + 1), rng.randrange(b.shape[0] - side + 1)
        canvas = cv2.resize(b[y0:y0 + side, x0:x0 + side], (SIZE, SIZE))
        boxes = []
        if rng.random() > 0.12:                    # the rest: nothing there
            for _ in range(rng.choice((1, 1, 1, 2))):
                c = rng.choice(sorted(cuts))
                box = paste(canvas, rng.choice(cuts[c]), rng, rng.uniform(0.18, 0.75))
                overlap = box and any(abs(box[0] - o[0]) < (box[2] + o[2]) / 2 and
                                      abs(box[1] - o[1]) < (box[3] + o[3]) / 2
                                      for _, o in boxes)
                if overlap:
                    boxes = []                     # half hidden: no true label, start again
                    canvas = cv2.resize(b[y0:y0 + side, x0:x0 + side], (SIZE, SIZE))
                elif box:
                    boxes.append((c, box))
        save('train' if i >= count // 12 else 'val', f's{i:04d}', rough(canvas, rng), boxes)
    data = os.path.join(out, 'set', 'data.yaml')
    with open(data, 'w', encoding='utf-8') as f:
        json.dump({'path': os.path.abspath(os.path.join(out, 'set')), 'train': 'images/train',
                   'val': 'images/val', 'names': dict(enumerate(names))}, f,
                  ensure_ascii=False)               # JSON is YAML
    return data, names


def train(roots, backgrounds, count=1100, epochs=25, model='yolov8n.pt', workers=2):
    import shutil

    from ultralytics import YOLO
    data, _ = write_set(roots, backgrounds, count)
    run = os.path.join(roots[-1], '_train')
    yolo = YOLO(model)
    yolo.train(data=data, imgsz=SIZE, epochs=epochs, batch=16, device='cpu', workers=workers,
               project=os.path.abspath(run), name='run', exist_ok=True, freeze=10, plots=False,
               mosaic=0.5, close_mosaic=5, degrees=15, translate=0.1, scale=0.3, fliplr=0.5,
               hsv_h=0.01, hsv_s=0.4, hsv_v=0.3, verbose=False, seed=0)
    best = os.path.join(run, MODEL_NAME)
    shutil.copy(os.path.join(run, 'run', 'weights', 'best.pt'), best)
    print(f'Mô hình: {best} ({os.path.getsize(best) / 1e6:.1f} MB)')
    held = {}
    for e in load_labels(roots):
        if e['test']:
            held.setdefault((e['folder'], e['thing']), []).append(
                os.path.join(e['dir'], e['picture']))
    score(best, [(k[0], k[1], v) for k, v in held.items()])
    return best


def own_found(yolo, frame, min_score):
    """{thing: score} of our own detector in one picture; allowed things left out."""
    r = yolo.predict(frame, imgsz=SIZE, conf=min(0.25, min_score), verbose=False)[0]
    out = {}
    for c, s in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist()):
        name = r.names[int(c)]
        if name != OTHER and s >= min_score:
            out[name] = max(float(s), out.get(name, 0.0))
    return out


def own_seen(yolo, frame, min_score, zoom_score=None, allowed=()):
    """{thing: (score, box)} of our own detector, box in pixels. Nothing in the whole
    picture and zoom_score given: also five enlarged parts (small or far things), which
    must reach zoom_score. `allowed` things are returned too, but do not count as something."""
    def boxes(results, offsets, limit):
        out = {}
        for r, (x0, y0) in zip(results, offsets):
            for c, s, b in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(),
                               r.boxes.xyxy.tolist()):
                name = r.names[int(c)]
                if name != OTHER and s >= limit and s > out.get(name, (0.0,))[0]:
                    out[name] = (float(s), (b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0))
        return out

    found = boxes(yolo.predict(frame, imgsz=SIZE, conf=min(0.25, min_score), verbose=False),
                  [(0, 0)], min_score)
    if zoom_score is None or any(n not in allowed for n in found):
        return found
    h, w = frame.shape[:2]
    ph, pw = int(h * 0.6), int(w * 0.6)
    offsets = [(0, 0), (w - pw, 0), (0, h - ph), (w - pw, h - ph), ((w - pw) // 2, (h - ph) // 2)]
    parts = [frame[y:y + ph, x:x + pw] for x, y in offsets]
    return {**boxes(yolo.predict(parts, imgsz=SIZE, conf=zoom_score, verbose=False), offsets,
                    zoom_score), **found}


def score(model, groups, limits=(0.4, 0.5, 0.6)):
    """groups: [(title, thing or None, files)]: how often the thing, and other things, are
    found in the robot's 250x250 picture."""
    cv2 = _cv2()
    from ultralytics import YOLO
    yolo = YOLO(model)
    for title, thing, files in groups:
        best = []
        for f in files:
            best.append(own_found(yolo, ic.crop_robot_frame(cv2.imread(f)), 0.05))
        parts = []
        for limit in limits:
            right = sum(b.get(thing, 0) >= limit for b in best)
            wrong = sum(any(s >= limit and n != thing for n, s in b.items()) for b in best)
            parts.append(f'từ {limit}: đúng {right if thing else "-"}/{len(files)}, '
                         f'nhầm {wrong}/{len(files)}')
        points = [round(b.get(thing, 0), 2) for b in best] if thing else \
            [max(b.values(), default=0).__round__(2) for b in best]
        print(f'{title} ({thing or OTHER}): {"; ".join(parts)}; điểm {points}', flush=True)


def pairs(items):
    return dict(i.split('=', 1) for i in items)


def main(argv=None):
    ap = argparse.ArgumentParser(description='Huấn luyện mô hình nhận vật cấm của nhóm')
    ap.add_argument('what', choices=('label', 'train', 'try'))
    ap.add_argument('recording', nargs='+', help='train: một hoặc nhiều lượt quay')
    ap.add_argument('--is', dest='same', nargs='*', default=[], metavar='TÊN=VẬT',
                    help='tên thư mục thật ra là vật nào')
    ap.add_argument('--other', nargs='*', default=['điện thoại', 'tay không'],
                    help='thư mục không phải vật cấm')
    ap.add_argument('--drop', nargs='*', default=[], help='label: ảnh khoanh sai, bỏ')
    ap.add_argument('--polygons', default='',
                    help='label: file .json viền vẽ tay {thư mục/NN.jpg: [[[x, y], ...]]}, '
                         'x y từ 0 đến 1 trong ảnh vuông')
    ap.add_argument('--backgrounds', default='', help='thư mục ảnh nền')
    ap.add_argument('--count', type=int, default=1100, help='số ảnh ghép')
    ap.add_argument('--epochs', type=int, default=25)
    ap.add_argument('--model', default='', help='try: mô hình để thử')
    args = ap.parse_args(argv)
    roots = [os.path.expanduser(r) for r in args.recording]
    root = roots[-1]
    same = pairs(args.same)
    other = [o for o in args.other if o not in same]
    if args.what == 'label':
        polygons = {}
        if args.polygons:
            with open(os.path.expanduser(args.polygons), encoding='utf-8') as f:
                polygons = json.load(f)
        label(root, same, other, drop=set(args.drop), polygons=polygons)
    elif args.what == 'train':
        train(roots, args.backgrounds, args.count, args.epochs)
    else:
        score(args.model, [(os.path.basename(p), t, sorted(glob.glob(os.path.join(p, '*.jpg'))))
                           for p, t in folders(root, same, other)])


if __name__ == '__main__':
    main()
