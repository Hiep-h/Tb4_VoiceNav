"""Teach banned items without touching the keyboard (item_teach --auto; no window here).

The person only holds the object in the small box in the middle of the square; everything
else goes by itself, one step after the other:

    nen    the box is empty: the background is remembered
    mau    an object comes into the box and is held still: the sharpest picture is measured
           (light, sharpness, size, ORB points, not the same view as before) and kept, or
           the reason and the numbers are reported and the next picture is awaited
    cat    enough samples: take the object away
    sach   nothing / an empty hand in the box: the new samples must not "see" anything
    thu    show the object again: it must be found as the robot would (2 of 5 pictures)
    xong   saved. `result` says how well it went

The box matters: only what is inside it, differs from the background and is not skin is
learned, so the hand and the face do not become part of the object.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from voice_person_perception import item_check as ic

BOX = 0.56                  # side of the box / side of the 250x250 square
STILL_S = 0.6               # held still this long before a picture is taken
STILL_DIFF = 7.0            # mean grey difference of two pictures below this = still
PRESENT = 0.30              # this much of the box differs from the background: object there
GONE = 0.12                 # less than this: taken away
RETRY_S = 1.5               # after a refused picture: time to move the object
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


def skin(square):
    """Pixels with the colour of skin (YCrCb), small specks removed."""
    cv2 = _cv2()
    ycc = cv2.cvtColor(square, cv2.COLOR_BGR2YCrCb)
    mask = cv2.inRange(ycc, (40, 138, 80), (255, 175, 125))
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))


def sharpness(grey):
    """Laplacian after a small blur: without it the noise of a webcam counts as detail."""
    cv2 = _cv2()
    return cv2.Laplacian(cv2.GaussianBlur(grey, (5, 5), 0), cv2.CV_64F)


def changed(square, background):
    cv2 = _cv2()
    a = cv2.GaussianBlur(square, (5, 5), 0)
    b = cv2.GaussianBlur(background, (5, 5), 0)
    return (cv2.absdiff(a, b).max(axis=2) > 28).astype(np.uint8) * 255


def in_box(square, background):
    """-> (share of the box that differs from the background, mask of the object)."""
    cv2 = _cv2()
    x, y, w, h = box_of(square.shape[0])
    diff = changed(square, background)[y:y + h, x:x + w]
    share = float((diff > 0).mean())
    diff = cv2.morphologyEx(diff, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    contours, _ = cv2.findContours(diff, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    mask = np.zeros(square.shape[:2], np.uint8)
    if contours:
        hull = cv2.convexHull(max(contours, key=cv2.contourArea))
        cv2.fillConvexPoly(mask, hull + np.array([x, y]), 255)
    return share, mask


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
    share, mask = in_box(square, background)
    bare = cv2.bitwise_and(mask, cv2.bitwise_not(skin(square)))
    # an object of the colour of skin (wood, cardboard) would lose everything: keep it then
    hand = 1.0 - (bare > 0).sum() / max(1, (mask > 0).sum())
    if hand < 0.6:
        mask = bare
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
        return dict(out, why='Ảnh tối quá', do='bật thêm đèn hoặc quay mặt vật về phía sáng')
    if light > LIGHT[1]:
        return dict(out, why='Ảnh chói quá', do='nghiêng vật tránh ánh đèn phản chiếu')
    if sharp < MIN_SHARP:
        return dict(out, why='Ảnh mờ hoặc vật trơn',
                    do='giữ yên, lùi ra khoảng 30 cm cho cam lấy nét, quay mặt có chữ về cam')
    if len(desc) < ic.MIN_KEYPOINTS:
        if share < 0.55:
            return dict(out, why='Vật nhỏ trong khung', do='đưa gần cam hơn cho đầy ô vuông')
        return dict(out, why='Ít điểm nhận dạng',
                    do='quay mặt có chữ, hình hoặc hoa văn về phía cam')
    for old in samples:
        angle, scale, n = turned(lib.orb, old, (pts, desc))
        if n >= 25:
            out['turned_deg'] = round(min(angle, out['turned_deg'] or 180.0))
            if angle < SAME_ANGLE and scale < SAME_SCALE:
                return dict(out, why='Giống ảnh đã lưu',
                            do='xoay vật khoảng 15 độ hoặc nghiêng sang góc khác')
    return dict(out, ok=True, why='Đạt', do='xoay vật sang góc khác')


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
        self.say = 'Bỏ vật ra khỏi khung, ngồi yên'
        self.background = self.last = None
        self.window = deque()            # still pictures: (time, sharpness, square)
        self.since = self.wait_until = 0.0
        self.saved, self.refused, self.extra = 0, [], 0
        self.frames, self.next_at = [], 0.0
        self.known = [s for s in library.all_items().get(name, [])]
        self.mine = []                   # samples of this round
        self._new = name not in library.items       # nothing taught here before
        self.last_measure = None
        self.false_hits = 0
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

    def _nen(self, square, now, still):
        if self.since == 0.0:
            self.since = now
        if now - self.since < 2.0:       # time to take the object away
            return
        if square.mean() < LIGHT[0]:
            self._tell(f"Phòng tối quá (sáng cần từ {LIGHT[0]}): bật thêm đèn", now)
            return
        if self._held(square, now, still, 1.0) is not None:
            self.background = square.copy()
            self._go('mau', 'Đưa vật vào ô vuông, giữ yên', now)
            self.log('Đã chụp nền')

    def _mau(self, square, now, still):
        if now < self.wait_until:
            return
        if in_box(square, self.background)[0] < PRESENT:
            self.window.clear()
            if now - self.since > NOTHING_S:
                self._tell('Chưa thấy vật trong ô vuông: đưa gần cam hơn cho đầy ô. Vật cùng '
                           'màu với phía sau thì đổi nền khác', now)
            return
        self.since = now
        best = self._held(square, now, still)
        if best is None:
            return
        m = measure(self.lib, best, self.background, self.known + self.mine)
        self.last_measure = m
        self.wait_until = now + RETRY_S
        if not m['ok']:
            self.refused.append({k: v for k, v in m.items() if k != 'features'})
            self.say = f"{m['why']}: {m['do']}"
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
        self.log(f'ĐƯỢC, mẫu {self.saved}/{self.want + self.extra}. Thông số: {numbers(m)}')
        if self.saved >= self.want + self.extra:
            self._go('cat', 'Đủ mẫu. Bỏ vật ra khỏi khung', now)
        else:
            self.say = 'Đã lưu. Xoay vật sang góc khác, giữ yên'

    def _cat(self, square, now, still):
        if in_box(square, self.background)[0] < GONE or now - self.since > 6.0:
            self._go('sach', 'Giơ tay không vào khung', now)

    def _shots(self, square, now):
        """5 pictures like item_check_node takes them; -> inliers of this item in each."""
        if now < self.next_at:
            return None
        self.next_at = now + TEST_GAP_S
        query = self.lib.orb.features(square)
        self.frames.append(max(self.lib.orb.inliers(s, query) for s in self.mine))
        return self.frames if len(self.frames) >= TEST_FRAMES else None

    def _sach(self, square, now, still):
        if now - self.since < 1.5:
            return
        hits = self._shots(square, now)
        if hits is None:
            return
        self.false_hits = sum(n >= ic.MIN_INLIERS for n in hits)
        self.log(f'Khung không có vật: khớp {max(hits)} điểm (phải dưới {ic.MIN_INLIERS})')
        self._go('thu', 'Đưa vật vào lại để thử', now)

    def _thu(self, square, now, still):
        if now - self.since > 25.0:
            self._finish(False, 'Không thấy đưa vật vào để thử', [], now)
            return
        if not self.frames and (not still or
                                in_box(square, self.background)[0] < PRESENT):
            return
        hits = self._shots(square, now)
        if hits is None:
            return
        found = sum(n >= ic.MIN_INLIERS for n in hits)
        self.log(f'Thử nhận diện: thấy ở {found}/{TEST_FRAMES} ảnh, điểm khớp {hits} '
                 f'(cần {ic.MIN_INLIERS}, ít nhất 2 ảnh)')
        if found < 2 and self.extra < MAX_EXTRA:
            self.extra += 1
            self._go('mau', 'Chưa nhận ra. Giữ đúng góc này để lưu thêm', now)
            return
        if self.false_hits >= 2:
            gone = self._new and self.lib.delete(self.name)[0]     # never into the pack
            self._finish(False, 'Nhận nhầm khi không có vật' + (', đã xoá mẫu' if gone else '') +
                         '. Dạy lại với nền phía sau trống, áo trơn', hits, now)
        else:
            self._finish(found >= 2, 'Nhận ra tốt' if found >= 2 else
                         'Vẫn khó nhận ra: vật trơn hoặc nhỏ quá so với cách nhận diện này',
                         hits, now)

    def _finish(self, ok, why, hits, now):
        self.result = {'name': self.name, 'ok': ok, 'why': why, 'samples': self.saved,
                       'refused': self.refused, 'test_inliers': hits,
                       'false_hits': self.false_hits}
        self.log(f"{'XONG' if ok else 'CHƯA ỔN'} \"{self.name}\": {why}. "
                 f'{self.saved} mẫu, {len(self.refused)} ảnh bị loại')
        self._go('xong', why, now)
