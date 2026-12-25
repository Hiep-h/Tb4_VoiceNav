"""Is something not allowed in front of the camera? (no ROS here)

Two layers, both on the laptop's CPU, run only when someone asks (button 3 at the pickup):

1. YOLO (COCO classes, the person detector's model): common things that should not ride on
   an open tray: cup, wine glass, knife (BANNED_COCO, configurable).
2. Things the team taught ("dạy vật cấm"): a few photos of the object; each photo keeps
   ORB keypoints of the object only (the background photo taken just before is
   subtracted). A new picture shows the object when enough keypoints match with a
   consistent geometry (RANSAC homography inliers). Works for objects with print/texture
   (labels, logos, lighters, battery packs); plain single-colour objects are not found
   this way (say so when teaching: few keypoints).

A thing counts as found when it is seen in at least `min_frames` of `recent` pictures in
a row (one bad frame does not refuse a parcel). Bottle, cup and glass need more (LOOSE_COCO).

Round 27: taught items come from two places, used together:
- the pack in the repo, voice_person_perception/config/banned_items.npz (one small file of
  ORB points only, made with item_teach.py on a laptop webcam or exported from the web,
  pushed to GitHub so every clone knows the same items: source 'pack');
- what was taught on this computer, ~/.tb4_mission/banned_items/<name>/ (source 'local').
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time

import numpy as np

ITEMS_DIR = '~/.tb4_mission/banned_items'
# COCO label -> what the robot says
# (no bottle: YOLO calls lighters and batteries one; the robot of the 25/12/2026 demo video
# did not have it either)
BANNED_COCO = {'cup': 'cốc', 'wine glass': 'ly thủy tinh', 'knife': 'dao'}
# our own detector knows these too, but they may be delivered (Hiệp, 25/12/2026)
OWN_ALLOWED = ('kéo',)
MIN_SCORE = 0.5
# YOLO also calls lighters, batteries and scissors a bottle or a cup: these labels need a
# better score, more pictures, and must not lie on a thing our own detector
# reported or knows as allowed
LOOSE_COCO = ('bottle', 'cup', 'wine glass')
LOOSE_SCORE = 0.65
LOOSE_FRAMES = 3
ZOOM_SCORE = 0.7             # our own detector on enlarged parts: more false alarms
MIN_CHANGE = 0.02            # share of the picture that moves when goods are held up
BLUR_RATIO = 0.25            # less than this share of the sharpest picture: blurred
CHECKS_DIR = '~/.tb4_mission/item_checks'
MIN_INLIERS = 15
MIN_KEYPOINTS = 40
ROBOT_FRAME = 250            # the OAK-D preview the robot checks with (250x250, centre crop)
PACK_NAME = 'banned_items.npz'
PACK_VERSION = 1
OWN_MODEL = 'banned_yolo.pt'     # our own small detector (item_train.py), next to the pack


def _cv2():
    import cv2
    return cv2


def object_mask(frame, background, min_area=0.01):
    """Where the object is: pixels that differ from the background photo (largest blob,
    filled box). None when nothing differs enough."""
    cv2 = _cv2()
    if background is None or background.shape != frame.shape:
        return None
    a = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    b = cv2.GaussianBlur(cv2.cvtColor(background, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    diff = cv2.absdiff(a, b)
    _, mask = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    biggest = max(contours, key=cv2.contourArea)
    if cv2.contourArea(biggest) < min_area * mask.size:
        return None
    x, y, w, h = cv2.boundingRect(biggest)
    out = np.zeros(mask.shape, np.uint8)
    out[y:y + h, x:x + w] = 255
    return out


def crop_robot_frame(frame, size=ROBOT_FRAME):
    """Any camera picture -> what the robot sees: the centre square, scaled to size x size
    (the OAK-D preview keeps the aspect ratio by cropping the middle)."""
    cv2 = _cv2()
    h, w = frame.shape[:2]
    side = min(h, w)
    y0, x0 = (h - side) // 2, (w - side) // 2
    square = frame[y0:y0 + side, x0:x0 + side]
    interp = cv2.INTER_AREA if side > size else cv2.INTER_CUBIC
    return cv2.resize(square, (size, size), interpolation=interp)


def save_pack(path, items):
    """{name: [(pts, desc)]} -> one compressed .npz (no pictures): meta JSON + arrays."""
    meta = {'version': PACK_VERSION, 'frame': ROBOT_FRAME, 'saved': time.time(),
            'items': []}
    arrays = {}
    k = 0
    for name in sorted(items):
        entry = {'name': name, 'samples': []}
        for pts, desc in items[name]:
            arrays[f'p{k}'] = np.asarray(pts, np.float32)
            arrays[f'd{k}'] = np.asarray(desc, np.uint8)
            entry['samples'].append(k)
            k += 1
        meta['items'].append(entry)
    arrays['meta'] = np.frombuffer(json.dumps(meta, ensure_ascii=False).encode(), np.uint8)
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.npz'
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)
    return {'items': len(meta['items']), 'samples': k, 'bytes': os.path.getsize(path)}


def load_pack(path):
    """-> {name: [(pts, desc)]}; {} when there is no file. A broken file raises ValueError."""
    path = os.path.expanduser(path or '')
    if not path or not os.path.isfile(path):
        return {}
    try:
        with np.load(path, allow_pickle=False) as d:
            meta = json.loads(bytes(d['meta']).decode())
            return {e['name']: [(d[f'p{k}'], d[f'd{k}']) for k in e['samples']]
                    for e in meta.get('items', [])}
    except (KeyError, OSError, ValueError, zipfile_error()) as exc:
        raise ValueError(f'Gói vật cấm {path} hỏng: {exc}') from exc


def zipfile_error():
    import zipfile
    return zipfile.BadZipFile


def default_pack(name=PACK_NAME):
    """config/<name> of the installed package, else of this source tree."""
    try:
        from ament_index_python.packages import get_package_share_directory
        path = os.path.join(get_package_share_directory('voice_person_perception'),
                            'config', name)
        if os.path.isfile(path):
            return path
    except Exception:  # noqa: BLE001 - no ROS / not installed: the repo copy
        pass
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'config', name)


def center_mask(frame, keep=0.6):
    h, w = frame.shape[:2]
    out = np.zeros((h, w), np.uint8)
    dy, dx = int(h * (1 - keep) / 2), int(w * (1 - keep) / 2)
    out[dy:h - dy, dx:w - dx] = 255
    return out


class Orb:
    def __init__(self, nfeatures=800):
        cv2 = _cv2()
        self.orb = cv2.ORB_create(nfeatures=nfeatures, fastThreshold=10)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

    def features(self, frame, mask=None, upscale_below=400):
        """(points Nx2 float32, descriptors Nx32 uint8) in the frame's own pixels."""
        cv2 = _cv2()
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        f = 1.0
        if max(grey.shape) < upscale_below:              # the 250x250 preview: enlarge
            f = upscale_below / max(grey.shape)
            grey = cv2.resize(grey, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
            if mask is not None:
                mask = cv2.resize(mask, (grey.shape[1], grey.shape[0]),
                                  interpolation=cv2.INTER_NEAREST)
        kps, desc = self.orb.detectAndCompute(grey, mask)
        if desc is None or not kps:
            return np.zeros((0, 2), np.float32), np.zeros((0, 32), np.uint8)
        pts = np.array([k.pt for k in kps], np.float32) / f
        return pts, desc

    def inliers(self, sample, query, ratio=0.75):
        """Matches of a taught sample (pts, desc) in a query (pts, desc) that agree on one
        homography."""
        cv2 = _cv2()
        (sp, sd), (qp, qd) = sample, query
        if len(sd) < 8 or len(qd) < 8:
            return 0
        pairs = self.matcher.knnMatch(sd, qd, k=2)
        good = [m for m, *rest in pairs if rest and m.distance < ratio * rest[0].distance]
        if len(good) < 8:
            return 0
        src = np.float32([sp[m.queryIdx] for m in good]).reshape(-1, 1, 2)
        dst = np.float32([qp[m.trainIdx] for m in good]).reshape(-1, 1, 2)
        _, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
        return int(mask.sum()) if mask is not None else 0


class Library:
    """Taught banned items: <dir>/<name>/sample_*.npz (+ .jpg to look at), plus the
    repo pack (read only here; made again with export_pack)."""

    def __init__(self, directory=ITEMS_DIR, pack=None):
        self.dir = os.path.expanduser(directory)
        self.pack_path = os.path.expanduser(pack) if pack else None
        self.orb = Orb()
        self.items = {}                  # name -> [(pts, desc)] taught here (local)
        self.pack = {}                   # name -> [(pts, desc)] from the repo pack
        self.pack_error = None
        self.reload()

    def all_items(self):
        """pack + local, same name: samples of both."""
        out = {n: list(s) for n, s in self.pack.items()}
        for n, s in self.items.items():
            out.setdefault(n, []).extend(s)
        return out

    def export_pack(self, path):
        """Everything known (pack + local) -> one file for the repo."""
        return save_pack(path, self.all_items())

    def reload(self):
        self.pack, self.pack_error = {}, None
        if self.pack_path:
            try:
                self.pack = load_pack(self.pack_path)
            except ValueError as exc:
                self.pack_error = str(exc)
        self.items = {}
        if not os.path.isdir(self.dir):
            return
        for name in sorted(os.listdir(self.dir)):
            folder = os.path.join(self.dir, name)
            if not os.path.isdir(folder):
                continue
            samples = []
            for f in sorted(os.listdir(folder)):
                if f.endswith('.npz'):
                    d = np.load(os.path.join(folder, f))
                    samples.append((d['pts'], d['desc']))
            if samples:
                self.items[name] = samples

    def listing(self):
        out = []
        for n in sorted(set(self.items) | set(self.pack)):
            src = '+'.join(x for x, d in (('pack', self.pack), ('local', self.items)) if n in d)
            out.append({'name': n, 'samples': len(self.items.get(n, [])) +
                        len(self.pack.get(n, [])), 'source': src})
        return out

    def _folder(self, name):
        """-> (clean name, folder inside self.dir) or (None, None) (R24.5: no '..', '/')."""
        name = ' '.join(str(name or '').split())[:40]
        if not name or name in ('.', '..') or '/' in name or '\\' in name or '\0' in name:
            return None, None
        root = os.path.realpath(self.dir)
        folder = os.path.realpath(os.path.join(root, name))
        if os.path.dirname(folder) != root:
            return None, None
        return name, folder

    def preview(self, frame, background=None, box=None):
        """Features a sample of this picture would keep, without saving:
        {'pts', 'desc', 'mask', 'how', 'ok', 'text'} (item_teach shows them first).
        box (x, y, w, h): only inside it (drawn around the object by hand, round 27)."""
        mask, how = None, 'so với ảnh nền'
        if box is not None:
            x, y, w, h = (int(v) for v in box)
            mask = np.zeros(frame.shape[:2], np.uint8)
            mask[max(0, y):y + h, max(0, x):x + w] = 255
            how = 'trong khung đã khoanh'
        else:
            mask = object_mask(frame, background)
        if mask is None:
            mask, how = center_mask(frame), 'giữa ảnh (chưa có ảnh nền hoặc không thấy khác)'
        pts, desc = self.orb.features(frame, mask)
        ok = len(desc) >= MIN_KEYPOINTS
        text = (f'{len(desc)} điểm đặc trưng ({how})' if ok else
                f'Chỉ có {len(desc)} điểm đặc trưng: vật trơn quá hoặc xa quá, '
                'đưa gần hơn / mặt có chữ, hình về phía camera')
        return {'pts': pts, 'desc': desc, 'mask': mask, 'how': how, 'ok': ok, 'text': text}

    def add_sample(self, name, frame, background=None, features=None):
        """-> (ok, message). The object = what differs from `background` (taken without
        it), else the middle of the picture. `features`: a preview() already looked at."""
        cv2 = _cv2()
        name, folder = self._folder(name)
        if name is None:
            return False, 'Tên vật không hợp lệ'
        f = features or self.preview(frame, background)
        if not f['ok']:
            return False, f['text']
        pts, desc, mask, how = f['pts'], f['desc'], f['mask'], f['how']
        os.makedirs(folder, exist_ok=True)
        stem = os.path.join(folder, f'sample_{int(time.time() * 1000)}')
        np.savez(stem + '.npz', pts=pts, desc=desc)
        cut = frame.copy()
        cut[mask == 0] = 0                 # only the object in the saved picture
        cv2.imwrite(stem + '.jpg', cut)
        self.items.setdefault(name, []).append((pts, desc))
        return True, f'Đã lưu mẫu {len(self.items[name])} của "{name}" ({len(desc)} điểm, {how})'

    def delete(self, name):
        name, folder = self._folder(name)
        if name is None:
            return False, 'Tên vật không hợp lệ'
        if name not in self.items and not os.path.isdir(folder):
            if name in self.pack:
                return False, (f'"{name}" nằm trong gói của repo ({PACK_NAME}): xoá bằng '
                               f'`item_teach --remove "{name}"` ở máy có repo rồi git add')
            return False, f'Không có vật "{name}"'
        shutil.rmtree(folder, ignore_errors=True)
        self.items.pop(name, None)
        return True, f'Đã xoá "{name}"'

    def forget(self, name):
        """R27.2: drop a name everywhere (pack in memory + local folder), before export."""
        clean = ' '.join(str(name or '').split())[:40]
        was = clean in self.pack or clean in self.items
        self.pack.pop(clean, None)
        if clean in self.items:
            self.delete(clean)
        return was

    def match(self, frame, min_inliers=MIN_INLIERS):
        """[(name, inliers)] of taught items seen in this frame (best sample each)."""
        known = self.all_items()
        if not known:
            return []
        query = self.orb.features(frame)
        out = []
        for name, samples in known.items():
            best = max(self.orb.inliers(s, query) for s in samples)
            if best >= min_inliers:
                out.append((name, best))
        return out


def coco_found(detections, banned=None, min_score=MIN_SCORE):
    """detections: [(label, score)] of one frame -> {label: score} of banned labels."""
    banned = BANNED_COCO if banned is None else banned
    out = {}
    for label, score in detections:
        if label in banned and score >= min_score:
            out[label] = max(out.get(label, 0.0), float(score))
    return out


def overlap(a, b):
    """Shared area of two boxes (x0, y0, x1, y1) as a share of the smaller one."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / small if w > 0 and h > 0 and small > 0 else 0.0


def _mistaken(label, per_frame, own_names):
    """Is this bottle / cup really a thing our own detector reported (same place)?"""
    boxes = [f['coco_boxes'][label] for f in per_frame if label in f.get('coco_boxes', {})]
    own = [b for f in per_frame for n, b in f.get('own_boxes', {}).items() if n in own_names]
    own += [b for f in per_frame for b in f.get('allowed_boxes', {}).values()]
    return any(overlap(a, b) >= 0.5 for a in boxes for b in own)


def decide(per_frame, min_frames=2, banned=None):
    """per_frame: [{'coco': {label: score}, 'taught': [(name, inliers)], 'own':
    {name: score}}] of one check (own: our own detector); 'coco_boxes' {label: box} and
    'own_boxes' {name: box} when known, 'allowed_boxes' {name: box}: things our own
    detector knows and that may go (OWN_ALLOWED). LOOSE_COCO labels are judged more strictly.
    -> (ok, found) where found = [{'name', 'source', 'score', 'frames'}] seen in at least
    min_frames frames (fewer frames taken: all of them)."""
    banned = BANNED_COCO if banned is None else banned
    need = min(min_frames, max(1, len(per_frame)))
    seen = {}
    for f in per_frame:
        for label, score in f.get('coco', {}).items():
            if label in LOOSE_COCO and score < LOOSE_SCORE:
                continue
            key = ('coco', label)
            n, best = seen.get(key, (0, 0.0))
            seen[key] = (n + 1, max(best, score))
        for name, score in f.get('own', {}).items():
            n, best = seen.get(('own', name), (0, 0.0))
            seen['own', name] = (n + 1, max(best, score))
        for name, inl in f.get('taught', []):
            key = ('taught', name)
            n, best = seen.get(key, (0, 0.0))
            seen[key] = (n + 1, max(best, float(inl)))
    own_names = {k for (source, k), (n, _) in seen.items() if source == 'own' and n >= need}
    found, names = [], set()
    for (source, key), (n, best) in sorted(seen.items()):
        name = banned.get(key, key) if source == 'coco' else key
        if source == 'coco' and key in LOOSE_COCO and (
                n < min(max(min_frames, LOOSE_FRAMES), max(1, len(per_frame))) or
                _mistaken(key, per_frame, own_names)):
            continue
        if n >= need and name.lower() not in names:       # two layers, one thing: said once
            names.add(name.lower())
            found.append({'name': name,
                          'label': key, 'source': source, 'score': round(best, 2),
                          'frames': n})
    return not found, found


class Watch:
    """The pictures of one check, one by one. The same rule as decide() on the last `recent`
    pictures, so that looking longer does not make single false alarms add up."""

    def __init__(self, recent=5, min_frames=2, banned=None):
        self.recent, self.min_frames, self.banned = recent, min_frames, banned
        self.frames = []
        self._sure, self._loose = [], []

    def add(self, frame):
        """-> True when it is clear that something is not allowed (stop looking)."""
        self.frames.append(frame)
        last = self.frames[-self.recent:]
        if len(last) < self.min_frames:
            return False
        _, found = decide(last, self.min_frames, self.banned)
        if any(f['source'] != 'coco' or f['label'] not in LOOSE_COCO for f in found):
            self._sure = found
            return True
        self._loose = self._loose or found      # only "a bottle": wait for a better name
        return False

    def found(self):
        return self._sure or self._loose


def changed(reference, frame, min_area=MIN_CHANGE):
    """Did something come in front of the camera, or move there, since `reference`?"""
    return object_mask(frame, reference, min_area) is not None


def sharpness(frame):
    """Of the middle of the picture; only to compare pictures of one check."""
    cv2 = _cv2()
    h, w = frame.shape[:2]
    grey = cv2.cvtColor(frame[h // 5:h - h // 5, w // 5:w - w // 5], cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(grey, cv2.CV_64F).var())


def look_until(start, now, window, spoke_at=None, speaking=False, max_extra=4.0):
    """When to stop looking: `window` seconds after `start`, or after the robot finished
    its sentence ("Mời đưa hàng..."), at most max_extra later."""
    end = start + window
    if speaking:
        end = max(end, now + window)
    elif spoke_at is not None:
        end = max(end, spoke_at + window)
    return min(end, start + window + max_extra)


def save_check(directory, frames, info, keep=100, most=8):
    """The pictures of one check (evenly spread, at most `most`) + ket_qua.json in
    <directory>/<yymmdd-hhmmss>_<result>/; only the newest `keep` checks stay."""
    cv2 = _cv2()
    root = os.path.expanduser(directory)
    folder = os.path.join(root, f"{time.strftime('%y%m%d-%H%M%S')}_{info['result']}")
    os.makedirs(folder, exist_ok=True)
    picks = sorted({round(i) for i in np.linspace(0, len(frames) - 1, min(most, len(frames)))})
    for k in picks:
        cv2.imwrite(os.path.join(folder, f'{k + 1:02d}.jpg'), frames[k])
    with open(os.path.join(folder, 'ket_qua.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    checks = sorted(n for n in os.listdir(root) if re.match(r'\d{6}-\d{6}_', n))
    for name in checks[:-keep] if keep > 0 else []:
        shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    return folder


def result_message(request_id, action, ok, found, frames, text='', seen=True):
    """seen False: nothing was held in front of the camera (ok is False too)."""
    return json.dumps({'request_id': request_id, 'action': action, 'ok': ok,
                       'found': found, 'frames': frames, 'text': text, 'seen': seen},
                      ensure_ascii=False)
