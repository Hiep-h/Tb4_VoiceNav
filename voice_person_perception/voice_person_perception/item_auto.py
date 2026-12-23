"""Teach banned items without touching the keyboard (item_teach --auto; no window here).

The laptop looks down on a plain sheet of paper (lid tilted forward, paper on the keyboard).
The person only lays the object on it and takes the hand away; the rest goes by itself:

    nen    the empty paper is remembered (refused while there is print, a hand or a face)
    mau    an object lies alone on the paper: the sharpest picture is measured (light,
           sharpness, size, ORB points, not the same view as before) and kept, or the
           reason and the numbers are reported and the next picture is awaited
    cat    enough samples: take the object away
    thu    lay the object down again: it must be found as the robot would (2 of 5
           pictures), and must not be found on the empty paper
    xong   saved. `result` says how well it went

What is learned is only a shape that stands alone: anything that reaches the edge of the
frame is a hand, a sleeve or a person, and no picture is taken while it is there. (Holding
the object up to the camera taught the shirt and the face behind it.)
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from voice_person_perception import item_check as ic

BOX = 0.84                  # side of the frame / side of the 250x250 square
STILL_S = 0.6               # held still this long before a picture is taken
STILL_DIFF = 4.0            # mean difference of two pictures below this = still
PRESENT = 0.012             # an object covers at least this much of the frame
PLAIN = 60                  # an empty sheet has fewer ORB points than this
CHANGED = 32                # a pixel differs from the paper by more than this
RETRY_S = 6.0               # nobody touched the object after a refusal: look again
LIGHT = (45, 215)           # mean grey of the object
MIN_SHARP = 12.0            # sharpness(): a clear print has 50-250, a blurred one below 10
SAME_ANGLE, SAME_SCALE = 8.0, 0.12      # less change than this = the same view again
TEST_FRAMES, TEST_GAP_S = 5, 0.3        # like item_check_node: 5 pictures in 1.5 s
NOTHING_S = 8.0             # no object noticed this long: say what may be wrong
MAX_EXTRA = 3               # more samples asked for when the test fails


def _cv2():
    import cv2
    return cv2


def box_of(side=ic.ROBOT_FRAME):
    """(x, y, w, h) of the box in the square."""
    w = int(side * BOX)
    a = (side - w) // 2
    return a, a, w, w


def sharpness(grey):
    """Laplacian after a small blur: without it the noise of a webcam counts as detail."""
    cv2 = _cv2()
    return cv2.Laplacian(cv2.GaussianBlur(grey, (5, 5), 0), cv2.CV_64F)


def find(square, background):
    """What is on the paper: ('empty' | 'hand' | 'object', share of the frame, mask).
    'hand': something reaches the edge of the frame."""
    cv2 = _cv2()
    x, y, w, h = box_of(square.shape[0])
    a = cv2.GaussianBlur(square[y:y + h, x:x + w], (5, 5), 0).astype(np.float32)
    b = cv2.GaussianBlur(background[y:y + h, x:x + w], (5, 5), 0).astype(np.float32)
    # the camera changes its exposure when something dark comes in: the paper, most of the
    # picture, tells by how much
    gain = np.median((a + 1) / (b + 1), axis=(0, 1))
    diff = (np.abs(a - b * gain).max(axis=2) > CHANGED).astype(np.uint8) * 255
    diff = cv2.morphologyEx(diff, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    diff = cv2.morphologyEx(diff, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    contours, _ = cv2.findContours(diff, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    big = [c for c in contours if cv2.contourArea(c) >= PRESENT * w * h]
    mask = np.zeros(square.shape[:2], np.uint8)
    if not big:
        return 'empty', 0.0, mask
    cv2.drawContours(mask, [c + np.array([x, y]) for c in big], -1, 255, -1)
    share = float((mask > 0).sum()) / (w * h)
    for c in big:
        bx, by, bw, bh = cv2.boundingRect(c)
        if bx <= 2 or by <= 2 or bx + bw >= w - 2 or by + bh >= h - 2:
            return 'hand', share, mask
    return 'object', share, cv2.dilate(mask, np.ones((5, 5), np.uint8))


def print_on(lib, square):
    """ORB points inside the frame: an empty sheet has almost none."""
    x, y, w, h = box_of(square.shape[0])
    mask = np.zeros(square.shape[:2], np.uint8)
    mask[y:y + h, x:x + w] = 255
    return len(lib.orb.features(square, mask)[1])


def turned(orb, old, new):
    """(angle in degrees, scale change, inliers) from sample `old` to `new`."""
    cv2 = _cv2()
    (op, od), (np_, nd) = old, new
    pairs = orb.matcher.knnMatch(od, nd, k=2) if len(od) > 7 and len(nd) > 7 else []
    good = [m for m, *rest in pairs if rest and m.distance < 0.75 * rest[0].distance]
    if len(good) < 8:
        return 180.0, 1.0, 0
    m, ok = cv2.estimateAffinePartial2D(np.float32([op[g.queryIdx] for g in good]),
                                        np.float32([np_[g.trainIdx] for g in good]),
                                        ransacReprojThreshold=5.0)
    if m is None:
        return 180.0, 1.0, 0
    return (abs(math.degrees(math.atan2(m[1, 0], m[0, 0]))),
            abs(math.hypot(m[0, 0], m[1, 0]) - 1.0), int(ok.sum()))


def measure(lib, square, background, samples):
    """Everything about one picture: {'ok', 'why', 'do', numbers…, 'features'}."""
    cv2 = _cv2()
    _, share, mask = find(square, background)
    grey = cv2.cvtColor(square, cv2.COLOR_BGR2GRAY)
    inside = grey[mask > 0]
    light = float(inside.mean()) if inside.size else 0.0
    sharp = float(sharpness(grey)[mask > 0].var()) if inside.size else 0.0
    pts, desc = lib.orb.features(square, mask)
    out = {'size_pct': round(100 * share), 'light': round(light), 'sharp': round(sharp),
           'points': len(desc), 'turned_deg': None, 'ok': False,
           'features': {'pts': pts, 'desc': desc, 'mask': mask, 'ok': True,
                        'how': 'tự động', 'text': f'{len(desc)} điểm đặc trưng'}}
    if light < LIGHT[0]:
        return dict(out, why='Ảnh tối quá', do='bật thêm đèn')
    if light > LIGHT[1]:
        return dict(out, why='Ảnh chói quá', do='nghiêng vật tránh ánh đèn phản chiếu')
    if sharp < MIN_SHARP:
        return dict(out, why='Ảnh mờ hoặc vật trơn',
                    do='lật mặt có chữ lên trên, để cam cách vật khoảng 20 đến 30 xăng ti mét')
    if len(desc) < ic.MIN_KEYPOINTS:
        if share < 0.06:
            return dict(out, why='Vật nhỏ trong khung', do='đưa vật lại gần cam hơn')
        return dict(out, why='Ít điểm nhận dạng',
                    do='lật mặt có chữ, hình hoặc hoa văn lên trên')
    for old in samples:
        angle, scale, n = turned(lib.orb, old, (pts, desc))
        if n >= 25:
            out['turned_deg'] = round(min(angle, out['turned_deg'] or 180.0))
            if angle < SAME_ANGLE and scale < SAME_SCALE:
                return dict(out, why='Giống ảnh đã lưu',
                            do='xoay vật sang hướng khác hoặc lật mặt')
    return dict(out, ok=True, why='Đạt', do='xoay vật sang hướng khác')


def numbers(m):
    text = (f"điểm {m['points']} (cần {ic.MIN_KEYPOINTS}), nét {m['sharp']} "
            f"(cần {MIN_SHARP:.0f}), sáng {m['light']} ({LIGHT[0]}-{LIGHT[1]}), "
            f"đầy khung {m['size_pct']}%")
    return text + (f", xoay {m['turned_deg']} độ" if m['turned_deg'] is not None else '')


class AutoTeacher:
    """Give every 250x250 picture to step(); read `say` (what the person does now)."""

    def __init__(self, library, name, want=5, log=print):
        self.lib, self.name, self.want, self.log = library, name, want, log
        self.phase = 'nen'
        self.say = 'Để tờ giấy trắng trống trong khung, bỏ tay ra'
        self.background = self.last = None
        self.window = deque()            # still pictures: (time, sharpness, square)
        self.since = self.wait_until = 0.0
        self.touched = True              # moved since the last picture was measured
        self.saved, self.refused, self.extra = 0, [], 0
        self.frames, self.next_at = [], 0.0
        self.known = [s for s in library.all_items().get(name, [])]
        self.mine = []                   # samples of this round
        self.empty_hits = 0              # inliers on the empty paper (must stay low)
        self.result = None               # when phase is 'xong'

    def step(self, square, now):
        """-> True while there is something left to do."""
        moved = 255.0
        if self.last is not None:
            x, y, w, h = box_of(square.shape[0])
            moved = float(np.abs(square[y:y + h, x:x + w].astype(np.int16) -
                                 self.last[y:y + h, x:x + w]).mean())
        self.last = square.copy()
        still = moved < STILL_DIFF
        getattr(self, '_' + self.phase)(square, now, still)
        return self.phase != 'xong'

    def _tell(self, text, now):
        if self.say != text:
            self.log(text)
        self.say = text

    def _go(self, phase, say, now):
        self.phase, self.say, self.since = phase, say, now
        self.window.clear()
        self.frames, self.next_at = [], now

    def _held(self, square, now, still, seconds=STILL_S):
        """Still for `seconds`: the sharpest of those pictures, else None."""
        if not still:
            self.window.clear()
            return None
        cv2 = _cv2()
        x, y, w, h = box_of(square.shape[0])
        sharp = sharpness(cv2.cvtColor(square[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)).var()
        self.window.append((now, sharp, square.copy()))
        if now - self.window[0][0] < seconds:
            return None
        best = max(self.window, key=lambda f: f[1])[2]
        self.window.clear()
        return best

    def _paper(self, square, now, still):
        """The empty paper, still and plain -> True (kept as the background)."""
        if square.mean() < LIGHT[0]:
            self._tell(f'Tối quá, sáng cần từ {LIGHT[0]}. Bật thêm đèn', now)
            return False
        if self._held(square, now, still, 1.0) is None:
            return False
        n = print_on(self.lib, square)
        if n > PLAIN:
            self._tell('Khung chưa trống. Gập màn hình xuống cho cam chỉ thấy tờ giấy trắng, '
                       'bỏ vật và tay ra', now)
            return False
        self.background = square.copy()
        return True

    def _nen(self, square, now, still):
        if self.since == 0.0:
            self.since = now
        if now - self.since > 2.0 and self._paper(square, now, still):
            self.log('Đã chụp nền')
            self._go('mau', f'Đặt {self.name} lên giấy rồi bỏ tay ra', now)

    def _alone(self, square, now, still):
        """The object lies alone and still: the sharpest picture, else None."""
        kind = find(square, self.background)[0]
        if kind == 'object':
            self.since = now
            return self._held(square, now, still)
        self.window.clear()
        self.touched = True
        if now - self.since > NOTHING_S:
            self._tell('Chưa thấy vật trên giấy, đặt vào giữa khung' if kind == 'empty' else
                       'Bỏ tay ra và đặt vật nằm gọn trong khung', now)
        return None

    def _mau(self, square, now, still):
        if not still:
            self.touched = True
        best = self._alone(square, now, still)
        if best is None or not (self.touched or now > self.wait_until):
            return
        m = measure(self.lib, best, self.background, self.known + self.mine)
        self.touched, self.wait_until = False, now + RETRY_S
        if not m['ok']:
            self.refused.append({k: v for k, v in m.items() if k != 'features'})
            self.say = f"{m['why']}. Hãy {m['do']}"
            self.log(f"CHƯA ĐƯỢC: {m['why']}. Thông số: {numbers(m)}. Thử lại: {m['do']}")
            return
        ok, text = self.lib.add_sample(self.name, best, features=m['features'])
        if not ok:
            self.log(text)
            self.result = {'name': self.name, 'ok': False, 'why': text}
            self._go('xong', text, now)
            return
        f = m['features']
        self.mine.append((f['pts'], f['desc']))
        self.saved += 1
        total = self.want + self.extra
        self.log(f'ĐƯỢC, mẫu {self.saved}/{total}. Thông số: {numbers(m)}')
        if self.saved >= total:
            self._go('cat', 'Đủ mẫu. Bỏ vật ra khỏi giấy', now)
        else:
            self.say = f'Được {self.saved} trên {total}. Xoay vật sang hướng khác, bỏ tay ra'

    def _matches(self, square):
        query = self.lib.orb.features(square)
        return max(self.lib.orb.inliers(s, query) for s in self.known + self.mine)

    def _cat(self, square, now, still):
        if find(square, self.background)[0] == 'empty' or now - self.since > 4.0:
            if self._paper(square, now, still):      # the sheet may have moved a little
                self.empty_hits = self._matches(square)
                self._go('thu', f'Đặt {self.name} lại để thử, bỏ tay ra', now)

    def _thu(self, square, now, still):
        if not self.frames and self._alone(square, now, still) is None:
            return
        if now < self.next_at:
            return
        self.next_at = now + TEST_GAP_S
        self.frames.append(self._matches(square))      # as item_check_node: 5 pictures
        if len(self.frames) < TEST_FRAMES:
            return
        hits = self.frames
        found = sum(n >= ic.MIN_INLIERS for n in hits)
        self.log(f'Thử nhận diện: thấy ở {found}/{TEST_FRAMES} ảnh, điểm khớp {hits} '
                 f'(cần {ic.MIN_INLIERS}, ít nhất 2 ảnh); giấy trống khớp {self.empty_hits}')
        if found < 2 and self.extra < MAX_EXTRA:
            self.extra += 1
            self._go('mau', 'Chưa nhận ra. Để yên cho máy lưu thêm góc này', now)
            self.touched = True
        elif self.empty_hits >= ic.MIN_INLIERS:
            self._finish(False, 'Nhận nhầm khi giấy trống, cần dạy lại', hits, now)
        else:
            self._finish(found >= 2, 'Nhận ra tốt' if found >= 2 else
                         'Vẫn khó nhận ra, vật trơn hoặc nhỏ quá với cách nhận diện này',
                         hits, now)

    def _finish(self, ok, why, hits, now):
        self.result = {'name': self.name, 'ok': ok, 'why': why, 'samples': self.saved,
                       'refused': self.refused, 'test_inliers': hits,
                       'empty_inliers': self.empty_hits}
        self.log(f"{'XONG' if ok else 'CHƯA ỔN'} \"{self.name}\": {why}. "
                 f'{self.saved} mẫu, {len(self.refused)} ảnh bị loại')
        self._go('xong', why, now)
