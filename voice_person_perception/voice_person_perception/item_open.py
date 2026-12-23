"""Banned things found by their name, nothing to teach (no ROS here).

YOLOE looks for things described in words. The words were turned into numbers once
(config/banned_words.npz, 20 KB), so the laptop needs only the small model
yoloe-11s-seg.pt (28 MB, fetched by ultralytics the first time) and no internet later:
about 0.2-0.4 s per picture on a CPU. For things without print, such as a plain plastic
lighter, where the ORB samples of item_check.py find nothing.

    python3 -m voice_person_perception.item_open --images a.jpg b.jpg
    python3 -m voice_person_perception.item_open --camera 0 --seconds 5
    python3 -m voice_person_perception.item_open --write-words    # after changing WORDS;
                                                                  # fetches 600 MB once
"""

from __future__ import annotations

import argparse
import os
import time

import numpy as np

MODEL = 'yoloe-11s-seg.pt'
# what the model looks for -> what the robot says; None: not banned, only there so that
# such a thing is not taken for its nearest banned neighbour
WORDS = {'cigarette lighter': 'bật lửa', 'plastic lighter': 'bật lửa',
         'battery': 'pin', 'AA battery': 'pin', 'battery pack': 'pin',
         'scissors': 'kéo', 'knife': 'dao',
         'pen': None, 'marker': None, 'lipstick': None, 'USB stick': None,
         'mobile phone': None, 'computer mouse': None, 'key': None, 'bottle': None,
         'cup': None, 'box': None, 'book': None, 'hand': None, 'person': None}
MIN_SCORE = 0.35


def words_path():
    from voice_person_perception import item_check as ic
    return os.path.join(os.path.dirname(ic.default_pack()), 'banned_words.npz')


class OpenDetector:
    def __init__(self, model=MODEL, words=None):
        import torch
        from ultralytics import YOLOE
        with np.load(words or words_path(), allow_pickle=False) as d:
            self.names, numbers = [str(n) for n in d['names']], d['numbers']
        self.model = YOLOE(model)
        self.model.set_classes(self.names, torch.from_numpy(numbers))

    def everything(self, frame, conf=0.05):
        """[(word, score)] of all that is seen, best first."""
        r = self.model.predict(frame, verbose=False, conf=conf, imgsz=640)[0]
        return sorted(((self.names[int(c)], float(s)) for c, s in
                       zip(r.boxes.cls.tolist(), r.boxes.conf.tolist())), key=lambda x: -x[1])


def banned(seen, min_score=MIN_SCORE):
    """[(word, score)] -> {Vietnamese name: best score} of the banned ones."""
    out = {}
    for word, score in seen:
        name = WORDS.get(word)
        if name and score >= min_score:
            out[name] = max(score, out.get(name, 0.0))
    return out


def write_words(path, model=MODEL):
    from ultralytics import YOLOE
    names = list(WORDS)
    numbers = YOLOE(model).get_text_pe(names).detach().cpu().numpy()
    np.savez_compressed(path, names=np.array(names), numbers=numbers.astype(np.float32))


def main(argv=None):
    import cv2
    from voice_person_perception import item_check as ic
    ap = argparse.ArgumentParser(description='Nhận vật cấm theo tên, không cần dạy')
    ap.add_argument('--images', nargs='*', default=[])
    ap.add_argument('--camera', type=int, default=None)
    ap.add_argument('--seconds', type=float, default=5.0)
    ap.add_argument('--save', default='', help='thư mục lưu ảnh đã chụp để xem lại')
    ap.add_argument('--model', default=MODEL)
    ap.add_argument('--write-words', action='store_true')
    args = ap.parse_args(argv)
    if args.write_words:
        write_words(words_path(), args.model)
        return
    detector = OpenDetector(args.model)
    frames = [(p, cv2.imread(p)) for p in args.images]
    if args.camera is not None:
        cap = cv2.VideoCapture(args.camera)
        for _ in range(15):                    # exposure settles
            cap.read()
        end, k = time.monotonic() + args.seconds, 0
        while time.monotonic() < end:
            ok, frame = cap.read()
            if ok:
                frames.append((f'cam_{k:02d}', frame))
                k += 1
            time.sleep(0.45)
        cap.release()
    for name, frame in frames:
        if frame is None:
            print(f'{name}: không đọc được')
            continue
        if args.save:
            os.makedirs(args.save, exist_ok=True)
            cv2.imwrite(os.path.join(args.save, os.path.basename(name) + '.jpg'), frame)
        for kind, img in (('cả ảnh', frame), ('250x250', ic.crop_robot_frame(frame))):
            t = time.monotonic()
            seen = detector.everything(img)
            text = ', '.join(f'{w} {s:.2f}' for w, s in seen[:6]) or '(không thấy gì)'
            print(f'{os.path.basename(name)} [{kind}] cấm: {banned(seen) or "-"} | {text} '
                  f'| {time.monotonic() - t:.2f} s', flush=True)


if __name__ == '__main__':
    main()
