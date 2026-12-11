"""Is something not allowed in front of the camera? (no ROS here)

Two layers, both on the laptop's CPU, run only when someone asks (button 3 at the pickup):

1. YOLO (COCO classes, the person detector's model): common things that should not ride on
   an open tray: cup, wine glass, bottle, scissors, knife (BANNED_COCO, configurable).
2. Things the team taught ("dạy vật cấm"): a few photos of the object; each photo keeps
   ORB keypoints of the object only (the background photo taken just before is
   subtracted). A new picture shows the object when enough keypoints match with a
   consistent geometry (RANSAC homography inliers). Works for objects with print/texture
   (labels, logos, lighters, battery packs); plain single-colour objects are not found
   this way (say so when teaching: few keypoints).

A thing counts as found when it is seen in at least `min_frames` of the frames of one
check (one bad frame does not refuse a parcel).
"""

from __future__ import annotations

import json
import os
import shutil
import time

import numpy as np

ITEMS_DIR = '~/.tb4_mission/banned_items'
# COCO label -> what the robot says
BANNED_COCO = {'cup': 'cốc', 'wine glass': 'ly thủy tinh', 'bottle': 'chai',
               'scissors': 'kéo', 'knife': 'dao'}
MIN_SCORE = 0.5
MIN_INLIERS = 15
MIN_KEYPOINTS = 40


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
    """Taught banned items: <dir>/<name>/sample_*.npz (+ .jpg to look at)."""

    def __init__(self, directory=ITEMS_DIR):
        self.dir = os.path.expanduser(directory)
        self.orb = Orb()
        self.items = {}                  # name -> [(pts, desc)]
        self.reload()

    def reload(self):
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
        return [{'name': n, 'samples': len(s)} for n, s in sorted(self.items.items())]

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

    def add_sample(self, name, frame, background=None):
        """-> (ok, message). The object = what differs from `background` (taken without
        it), else the middle of the picture."""
        cv2 = _cv2()
        name, folder = self._folder(name)
        if name is None:
            return False, 'Tên vật không hợp lệ'
        mask = object_mask(frame, background)
        how = 'so với ảnh nền'
        if mask is None:
            mask, how = center_mask(frame), 'giữa ảnh (chưa có ảnh nền hoặc không thấy khác)'
        pts, desc = self.orb.features(frame, mask)
        if len(desc) < MIN_KEYPOINTS:
            return False, (f'Chỉ có {len(desc)} điểm đặc trưng: vật trơn quá hoặc xa quá, '
                           'đưa gần hơn / mặt có chữ, hình về phía camera')
        os.makedirs(folder, exist_ok=True)
        stem = os.path.join(folder, f'sample_{int(time.time() * 1000)}')
        np.savez(stem + '.npz', pts=pts, desc=desc)
        cut = frame.copy()
        cut[mask == 0] //= 3
        cv2.imwrite(stem + '.jpg', cut)
        self.items.setdefault(name, []).append((pts, desc))
        return True, f'Đã lưu mẫu {len(self.items[name])} của "{name}" ({len(desc)} điểm, {how})'

    def delete(self, name):
        name, folder = self._folder(name)
        if name is None:
            return False, 'Tên vật không hợp lệ'
        if name not in self.items and not os.path.isdir(folder):
            return False, f'Không có vật "{name}"'
        shutil.rmtree(folder, ignore_errors=True)
        self.items.pop(name, None)
        return True, f'Đã xoá "{name}"'

    def match(self, frame, min_inliers=MIN_INLIERS):
        """[(name, inliers)] of taught items seen in this frame (best sample each)."""
        if not self.items:
            return []
        query = self.orb.features(frame)
        out = []
        for name, samples in self.items.items():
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


def decide(per_frame, min_frames=2, banned=None):
    """per_frame: [{'coco': {label: score}, 'taught': [(name, inliers)]}] of one check.
    -> (ok, found) where found = [{'name', 'source', 'score', 'frames'}] seen in at least
    min_frames frames (fewer frames taken: all of them)."""
    banned = BANNED_COCO if banned is None else banned
    need = min(min_frames, max(1, len(per_frame)))
    seen = {}
    for f in per_frame:
        for label, score in f.get('coco', {}).items():
            key = ('coco', label)
            n, best = seen.get(key, (0, 0.0))
            seen[key] = (n + 1, max(best, score))
        for name, inl in f.get('taught', []):
            key = ('taught', name)
            n, best = seen.get(key, (0, 0.0))
            seen[key] = (n + 1, max(best, float(inl)))
    found = []
    for (source, key), (n, best) in sorted(seen.items()):
        if n >= need:
            found.append({'name': banned.get(key, key) if source == 'coco' else key,
                          'label': key, 'source': source, 'score': round(best, 2),
                          'frames': n})
    return not found, found


def result_message(request_id, action, ok, found, frames, text=''):
    return json.dumps({'request_id': request_id, 'action': action, 'ok': ok,
                       'found': found, 'frames': frames, 'text': text}, ensure_ascii=False)
