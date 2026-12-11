"""Who is in front of the robot camera: face detection (YuNet) + face recognition (SFace),
both in OpenCV (cv2.FaceDetectorYN / cv2.FaceRecognizerSF, OpenCV >= 4.8), CPU only.

Face data: one folder per person, named as people will say it after "cho" in an order:

    ~/.tb4_mission/faces/
        Hùng/   1.jpg 2.jpg 3.jpg ...   (3-10 photos: front, a little left/right, good light)
        Lan/    ...

`face_enroll` turns the photos into faces.npz (one 128-number feature per photo) in the
same folder; face_node compares each face it sees with them (cosine similarity).
"""

import os
import urllib.request

import numpy as np

MODEL_DIR = '~/.tb4_mission/models'
FACES_DIR = '~/.tb4_mission/faces'
DB_FILE = 'faces.npz'
YUNET = ('face_detection_yunet_2023mar.onnx',
         'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/'
         'face_detection_yunet_2023mar.onnx')
SFACE = ('face_recognition_sface_2021dec.onnx',
         'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/'
         'face_recognition_sface_2021dec.onnx')
# OpenCV's threshold for SFace with cosine similarity (same person above it)
COSINE_MATCH = 0.363
IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.bmp', '.webp')


def ensure_models(model_dir=MODEL_DIR, log=print):
    """Paths of the two ONNX models, downloaded the first time (~38 MB)."""
    model_dir = os.path.expanduser(model_dir)
    os.makedirs(model_dir, exist_ok=True)
    paths = []
    for name, url in (YUNET, SFACE):
        path = os.path.join(model_dir, name)
        if not os.path.isfile(path) or os.path.getsize(path) < 10000:
            log(f'Tải {name} (lần đầu) từ {url}')
            tmp = path + '.part'
            urllib.request.urlretrieve(url, tmp)
            if os.path.getsize(tmp) < 10000:
                os.remove(tmp)
                raise RuntimeError(f'Tải {name} lỗi (file quá nhỏ): tải tay từ {url} '
                                   f'vào {model_dir}')
            os.replace(tmp, path)
        paths.append(path)
    return tuple(paths)


def normalized(feature):
    v = np.asarray(feature, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


class FaceEngine:
    """YuNet finds faces, SFace turns an aligned face into a 128-number feature."""

    def __init__(self, yunet_path, sface_path, score_threshold=0.8):
        import cv2
        self._cv2 = cv2
        self._detector = cv2.FaceDetectorYN.create(yunet_path, '', (320, 320),
                                                   score_threshold, 0.3, 50)
        self._recognizer = cv2.FaceRecognizerSF.create(sface_path, '')

    def faces(self, bgr):
        """Faces as YuNet rows (x, y, w, h, 5 landmarks, score), biggest first."""
        h, w = bgr.shape[:2]
        self._detector.setInputSize((w, h))
        _, found = self._detector.detect(bgr)
        if found is None:
            return []
        return sorted(found, key=lambda f: f[2] * f[3], reverse=True)

    def feature(self, bgr, face):
        aligned = self._recognizer.alignCrop(bgr, face)
        return normalized(self._recognizer.feature(aligned))


class FaceDB:
    """Features of the registered people; match() says whose face it is, if anyone's."""

    def __init__(self, names=(), feats=None, labels=None):
        self.names = list(names)
        self.feats = np.zeros((0, 128), np.float32) if feats is None else \
            np.asarray(feats, np.float32)
        self.labels = np.zeros(0, np.int32) if labels is None else np.asarray(labels, np.int32)

    def __len__(self):
        return len(self.labels)

    def add(self, name, feature):
        if name not in self.names:
            self.names.append(name)
        self.feats = np.vstack([self.feats, normalized(feature)[None, :]])
        self.labels = np.append(self.labels, self.names.index(name)).astype(np.int32)

    def match(self, feature, threshold=COSINE_MATCH, margin=0.05):
        """(name or None, best cosine). The best person must pass the threshold and beat
        the next person by margin (two look-alikes registered: rather nobody)."""
        if not len(self):
            return None, 0.0
        sims = self.feats @ normalized(feature)
        best = {}
        for label, sim in zip(self.labels, sims):
            best[int(label)] = max(best.get(int(label), -1.0), float(sim))
        ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
        label, score = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else -1.0
        if score >= threshold and score - second >= margin:
            return self.names[label], score
        return None, score

    def save(self, path):
        np.savez(path, names=np.array(self.names, dtype=object), feats=self.feats,
                 labels=self.labels)

    @classmethod
    def load(cls, path):
        data = np.load(path, allow_pickle=True)
        return cls([str(n) for n in data['names']], data['feats'], data['labels'])


def photos(faces_dir=FACES_DIR):
    """{name: [image paths]} from one folder per person."""
    faces_dir = os.path.expanduser(faces_dir)
    out = {}
    if not os.path.isdir(faces_dir):
        return out
    for name in sorted(os.listdir(faces_dir)):
        folder = os.path.join(faces_dir, name)
        if not os.path.isdir(folder) or name.startswith('.'):
            continue
        files = sorted(os.path.join(folder, f) for f in os.listdir(folder)
                       if f.lower().endswith(IMAGE_EXT))
        out[name] = files
    return out


def enroll(engine, faces_dir=FACES_DIR, read=None, min_face_px=60):
    """Build the FaceDB from the photo folders. -> (db, report {name: (used, problems)}).
    A photo is used when it has exactly one face, or one clearly biggest face."""
    if read is None:
        import cv2
        read = cv2.imread
    db, report = FaceDB(), {}
    for name, files in photos(faces_dir).items():
        used, problems = 0, []
        for path in files:
            image = read(path)
            if image is None:
                problems.append(f'{os.path.basename(path)}: không đọc được')
                continue
            found = engine.faces(image)
            if not found:
                problems.append(f'{os.path.basename(path)}: không thấy mặt')
                continue
            face = found[0]
            if len(found) > 1 and found[1][2] * found[1][3] > 0.5 * face[2] * face[3]:
                problems.append(f'{os.path.basename(path)}: nhiều mặt, bỏ qua')
                continue
            if face[2] < min_face_px:
                problems.append(f'{os.path.basename(path)}: mặt nhỏ ({int(face[2])} px), '
                                'vẫn dùng nhưng nên chụp gần hơn')
            db.add(name, engine.feature(image, face))
            used += 1
        report[name] = (used, problems)
    return db, report


def db_path(faces_dir=FACES_DIR):
    return os.path.join(os.path.expanduser(faces_dir), DB_FILE)
