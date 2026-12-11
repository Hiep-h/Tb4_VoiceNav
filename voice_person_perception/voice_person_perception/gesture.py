"""Hand gestures in front of the OAK-D: 👍 = OK (goods loaded / received), ✋ = wait.

The recogniser is MediaPipe's Gesture Recognizer (ready-made classes, among them
Thumb_Up and Open_Palm); this file holds what decides that a gesture was *meant*:

- only 👍 and ✋ count, with score >= min_score;
- the hand must be big in the picture (min_size: hand height / picture height), i.e. held
  close to the camera. The camera sits low (~0.24 m): the person bends down and shows the
  hand in front of the lens; someone walking past further away never triggers it;
- the same gesture must be held for hold_s (short drop-outs up to max_gap_s are fine);
- after a gesture, cooldown_s with nothing, so one long 👍 is one OK.

GestureHold has no ROS and no MediaPipe (tested on its own). Recognizer wraps MediaPipe.
"""

import os
import urllib.request

THUMB_UP, OPEN_PALM = 'THUMB_UP', 'OPEN_PALM'
MP_NAMES = {'Thumb_Up': THUMB_UP, 'Open_Palm': OPEN_PALM}

MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/gesture_recognizer/'
             'gesture_recognizer/float16/latest/gesture_recognizer.task')
DEFAULT_MODEL = '~/.cache/tb4_gesture/gesture_recognizer.task'


class GestureHold:
    def __init__(self, hold_s=1.0, min_score=0.6, min_size=0.25, max_gap_s=0.4,
                 cooldown_s=3.0):
        self.hold_s, self.min_score, self.min_size = hold_s, min_score, min_size
        self.max_gap_s, self.cooldown_s = max_gap_s, cooldown_s
        self._cand = None
        self._since = self._last_ok = 0.0
        self._cool_until = -1e9

    @property
    def candidate(self):
        """(gesture, seconds held so far) being watched, or None (for a live view)."""
        return None if self._cand is None else (self._cand, self._last_ok - self._since)

    def feed(self, t, gesture, score, size):
        """One recognised frame: gesture (THUMB_UP / OPEN_PALM / None), its score and the
        hand size. Returns the gesture once it has been held long enough, else None."""
        if t < self._cool_until:
            self._cand = None
            return None
        ok = gesture in (THUMB_UP, OPEN_PALM) and score >= self.min_score and \
            size >= self.min_size
        if ok:
            if gesture != self._cand:
                self._cand, self._since = gesture, t
            self._last_ok = t
            if t - self._since >= self.hold_s:
                self._cand = None
                self._cool_until = t + self.cooldown_s
                return gesture
        elif self._cand is not None and t - self._last_ok > self.max_gap_s:
            self._cand = None
        return None


def best_hand(result):
    """MediaPipe result -> (gesture or None, score, hand size) of the biggest hand."""
    best = (None, 0.0, 0.0)
    for cats, marks in zip(result.gestures or [], result.hand_landmarks or []):
        if not cats or not marks:
            continue
        ys = [p.y for p in marks]
        xs = [p.x for p in marks]
        size = max(max(ys) - min(ys), max(xs) - min(xs))
        if size > best[2]:
            top = cats[0]
            best = (MP_NAMES.get(top.category_name), float(top.score), float(size))
    return best


def ensure_model(path=DEFAULT_MODEL, url=MODEL_URL, log=print):
    """The .task file (~8 MB), downloaded once if missing."""
    path = os.path.expanduser(path)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    log(f'Tải mô hình cử chỉ tay về {path} ...')
    tmp = path + '.part'
    urllib.request.urlretrieve(url, tmp)
    os.replace(tmp, path)
    return path


class Recognizer:
    """MediaPipe Gesture Recognizer on BGR numpy frames."""

    def __init__(self, model_path=DEFAULT_MODEL, num_hands=2, log=print):
        try:
            import mediapipe as mp
            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision
        except ImportError as exc:
            raise RuntimeError('Chưa cài mediapipe: xem mục "Cử chỉ tay" trong '
                               'HUONG_DAN_CHAY.md') from exc
        self._mp = mp
        options = vision.GestureRecognizerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=ensure_model(model_path,
                                                                             log=log)),
            running_mode=vision.RunningMode.IMAGE, num_hands=num_hands)
        self._rec = vision.GestureRecognizer.create_from_options(options)

    def __call__(self, bgr):
        """(gesture or None, score, hand size) for one BGR frame."""
        import numpy as np
        rgb = np.ascontiguousarray(bgr[:, :, ::-1])
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        return best_hand(self._rec.recognize(image))
