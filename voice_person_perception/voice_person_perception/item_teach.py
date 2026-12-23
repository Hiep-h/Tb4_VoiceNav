"""Teach banned items on a laptop webcam, no robot, no ROS (round 27):

    ros2 run voice_person_perception item_teach                       # webcam 0
    ros2 run voice_person_perception item_teach --auto "Bật lửa" "Pin"  # no keys, no mouse
    python3 -m voice_person_perception.item_teach --camera 2 --name "Bật lửa"
    ros2 run voice_person_perception item_teach --export              # only write the pack
    ros2 run voice_person_perception item_teach --remove "Bật lửa"    # drop it, write the pack

The robot checks goods on the OAK-D 250x250 preview (the centre square of its camera). This
tool cuts the webcam picture the same way (centre square -> 250x250), so samples look like
what the robot will see. The square is drawn on the webcam picture: hold the object inside
it, 25-40 cm away.

--auto: tilt the lid down so that the camera sees only a white sheet on the keyboard, lay
the object on it and do what the voice says; pictures are taken, measured, kept or refused
by themselves (item_auto.py), then the pack is written.

Keys (in the window):
    Space    take a picture -> drag the mouse around the object (only that part is kept),
             Enter / Space -> preview with the ORB points found on the object, their
             number and Đạt / Quá ít điểm; then Y or Enter = keep it, N or Esc = again.
             (C or an empty box while dragging: cancel)
    B        background: the square empty; then Space with --no-box tells the object
             apart from it without dragging
    R        new name (typed in the terminal)
    T        test on / off: what the robot would find in the square right now
    E        export everything (repo pack + taught here) to ONE file, banned_items.npz
    Q        quit

Samples go to ~/.tb4_mission/banned_items/<name>/ (as from the web). E writes
voice_person_perception/config/banned_items.npz of this source tree (or --export PATH):
`git add` it and every clone knows the same items.
"""

from __future__ import annotations

import argparse
import json
import os
import textwrap
import threading
import time
import unicodedata

import numpy as np

from voice_person_perception import item_check as ic

WINDOW = 'item_teach'
SHOW = 2                       # the 250x250 square is shown twice as big


def ascii_text(text):
    """OpenCV draws ASCII only: 'Bật lửa' -> 'Bat lua'."""
    text = str(text).replace('đ', 'd').replace('Đ', 'D')
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()


def repo_pack_path(start=__file__):
    """config/banned_items.npz of the source tree this file is in, else of the usual
    workspace, else ./banned_items.npz."""
    here = os.path.dirname(os.path.dirname(os.path.realpath(start)))
    candidates = [os.path.join(here, 'config'),
                  os.path.expanduser('~/ros2_ws/src/tb4_voicenav/voice_person_perception/config')]
    for folder in candidates:
        if os.path.isdir(folder) and os.path.isfile(os.path.join(folder, 'destinations.yaml')) \
                and 'install' not in folder.split(os.sep):
            return os.path.join(folder, ic.PACK_NAME)
    return os.path.abspath(ic.PACK_NAME)


def guide_box(shape):
    """(x0, y0, side) of the centre square on a webcam picture (what crop_robot_frame keeps)."""
    h, w = shape[:2]
    side = min(h, w)
    return (w - side) // 2, (h - side) // 2, side


class Teacher:
    """What the keys do (no window here: tested without a camera)."""

    def __init__(self, library, name='', export_path=None, log=print, select_box=None):
        self.lib = library
        self.name = name
        self.export_path = export_path or repo_pack_path()
        self.log = log
        self.background = None
        self.pending = None            # (frame 250x250, preview) waiting for Y / N
        self.testing = False
        # select_box(square) -> (x, y, w, h) on the 250x250 picture, or None (cancelled);
        # None here: no dragging (background / middle of the picture)
        self.select_box = select_box
        self.message = 'Space: chup, keo chuot quanh vat, Enter'

    def key(self, k, square, ask_name=input):
        """One key press with the current 250x250 picture; -> False to quit."""
        if k < 0:
            return True
        ch = chr(k & 0xFF).lower() if (k & 0xFF) < 128 else ''
        if self.pending is not None:                       # preview: keep or not
            if ch == 'y' or k in (13, 10):
                self.save()
            elif ch == 'n' or k == 27:
                self.pending = None
                self.message = 'Bo mau. Space: chup lai'
            return True
        if ch == 'q' or k == 27:
            return False
        if ch == 'b':
            self.background = square.copy()
            self.message = 'Da chup nen. Dua vat vao khung roi bam Space'
        elif ch == ' ' or k in (13, 10):
            self.capture(square)
        elif ch == 'r':
            self.rename(ask_name)
        elif ch == 't':
            self.testing = not self.testing
            self.message = 'Thu nhan dien: BAT' if self.testing else 'Thu nhan dien: TAT'
        elif ch == 'e':
            self.export()
        return True

    def capture(self, square):
        if not self.name:
            self.message = 'Chua co ten vat: bam R de dat ten'
            return
        box = None
        if self.select_box is not None:
            box = self.select_box(square.copy())
            if box is None or box[2] < 8 or box[3] < 8:
                self.message = 'Chua khoanh vat. Space: chup lai'
                return
        self.pending = (square.copy(), self.lib.preview(square, self.background, box))
        f = self.pending[1]
        verdict = 'DAT' if f['ok'] else 'QUA IT DIEM'
        self.message = f"{len(f['desc'])} diem - {verdict}. Y/Enter: luu, N/Esc: chup lai"
        self.log(f"Mẫu thử: {f['text']}")

    def save(self):
        square, f = self.pending
        self.pending = None
        ok, text = self.lib.add_sample(self.name, square, self.background, features=f)
        self.log(text)
        n = next((it['samples'] for it in self.lib.listing() if it['name'] == self.name), 0)
        self.message = (f'Da luu mau {n} cua "{ascii_text(self.name)}". Xoay vat, Space'
                        if ok else 'Khong luu: qua it diem. Dua gan hon / mat co chu')

    def rename(self, ask_name):
        try:
            name = ' '.join(str(ask_name('Tên vật cấm (vd. Bật lửa): ')).split())[:40]
        except EOFError:
            name = ''
        if name:
            self.name = name
            self.message = f'Dang day: {ascii_text(name)}. Space: chup mau'

    def export(self):
        try:
            info = self.lib.export_pack(self.export_path)
        except OSError as exc:
            self.message = 'Khong xuat duoc goi (xem terminal)'
            self.log(f'Không xuất được gói: {exc}')
            return None
        self.log(f"Đã xuất {info['items']} vật, {info['samples']} mẫu, "
                 f"{info['bytes'] // 1024} KB -> {self.export_path}\n"
                 f'  git add {self.export_path}')
        self.message = f"Da xuat {info['items']} vat ({info['bytes'] // 1024} KB)"
        return info


def drag_box(cv2, square):
    """Drag a box around the object on the enlarged square; -> (x, y, w, h) on 250x250."""
    big = cv2.resize(square, (250 * SHOW, 250 * SHOW), interpolation=cv2.INTER_CUBIC)
    hint = 'Keo chuot quanh VAT (khong lay mat, tay), Enter/Space: xong, C: huy'
    cv2.rectangle(big, (0, 0), (big.shape[1], 30), (32, 32, 32), -1)
    cv2.putText(big, hint, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 200, 255), 1)
    x, y, w, h = cv2.selectROI(WINDOW, big, showCrosshair=False, fromCenter=False)
    if w <= 0 or h <= 0:
        return None
    return (x // SHOW, y // SHOW, w // SHOW, h // SHOW)


def draw(cv2, frame, square, teacher, found, coco):
    """Webcam with the guide square | the 250x250 square x2 with points / results."""
    x0, y0, side = guide_box(frame.shape)
    left = frame.copy()
    cv2.rectangle(left, (x0, y0), (x0 + side - 1, y0 + side - 1), (0, 200, 255), 3)
    big = 250 * SHOW
    left = cv2.resize(left, (int(left.shape[1] * big / left.shape[0]), big))
    if teacher.pending is not None:
        shown, f = teacher.pending
        view = cv2.resize(shown, (big, big), interpolation=cv2.INTER_NEAREST)
        dark = f['mask'] == 0
        outside = cv2.resize(dark.astype(np.uint8), (big, big),
                             interpolation=cv2.INTER_NEAREST) > 0
        view[outside] = 0                       # only the object, the rest black
        colour = (60, 200, 60) if f['ok'] else (40, 40, 230)
        for x, y in f['pts']:
            cv2.circle(view, (int(x * SHOW), int(y * SHOW)), 2, colour, -1)
        title = f"{len(f['desc'])} diem: {'DAT' if f['ok'] else 'QUA IT DIEM'}"
        cv2.putText(view, title, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, colour, 2)
    else:
        view = cv2.resize(square, (big, big))
        if teacher.testing:
            lines = [f'{ascii_text(n)}: {k} khop' for n, k in found]
            lines += [f'YOLO {lab}: {s:.2f}' for lab, s in coco.items()]
            colour = (40, 40, 230) if lines else (60, 200, 60)
            for i, text in enumerate(lines or ['Khong thay vat cam']):
                cv2.putText(view, text, (10, 30 + 30 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                            colour, 2)
    canvas = np.hstack([left, view])
    bar = np.full((70, canvas.shape[1], 3), 32, np.uint8)
    name = ascii_text(teacher.name) or '(chua dat ten: R)'
    nb = 'co nen' if teacher.background is not None else 'chua chup nen (B)'
    cv2.putText(bar, f'Vat: {name} | {nb} | T: thu {"BAT" if teacher.testing else "TAT"}',
                (10, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1)
    cv2.putText(bar, teacher.message, (10, 56), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (0, 200, 255), 1)
    return np.vstack([canvas, bar])


def draw_auto(cv2, square, auto):
    """The square x2, turned like a mirror, with the box and what to do now."""
    from voice_person_perception import item_auto as ia
    big = 250 * SHOW
    view = cv2.resize(square, (big, big), interpolation=cv2.INTER_CUBIC)[:, ::-1].copy()
    x, y, w, h = (v * SHOW for v in ia.box_of())
    if auto.background is not None:            # what would be learned
        from_paper = ia.find(square, auto.background)
        edge, _ = cv2.findContours(
            cv2.resize(from_paper[2][:, ::-1].copy(), (big, big)), cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(view, edge, -1, (60, 200, 60) if from_paper[0] == 'object'
                         else (40, 40, 230), 2)
    colour = {'mau': (0, 200, 255), 'thu': (255, 160, 60)}.get(auto.phase, (170, 170, 170))
    cv2.rectangle(view, (x, y), (x + w, y + h), colour, 3)
    bar = np.full((140, big, 3), 32, np.uint8)
    head = f'{ascii_text(auto.name)}: {auto.saved}/{auto.want + auto.extra} mau'
    cv2.putText(bar, head, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (230, 230, 230), 1)
    lines = textwrap.wrap(ascii_text(auto.say), 42)
    for row, line in enumerate(lines[:4]):
        cv2.putText(bar, line, (10, 56 + 25 * row), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (0, 200, 255), 1)
    return np.vstack([view, bar])


class Voice:
    """Says the newest sentence in the background: the screen is tilted away."""

    def __init__(self, log=print):
        from voice_person_perception.tts_node import Speaker
        self._speaker, self._log = Speaker(log=log), log
        self._new, self._text = threading.Event(), ''
        threading.Thread(target=self._run, daemon=True).start()

    def __call__(self, text):
        self._text = text
        self._new.set()

    def _run(self):
        while True:
            self._new.wait()
            self._new.clear()
            try:
                self._speaker.say(self._text)
            except Exception as exc:  # noqa: BLE001 - the text is on the screen too
                self._log(f'Không đọc được bằng loa: {exc}')


def run_auto(cv2, cap, lib, names, want, export_path, report_path, show=True,
             clock=time.monotonic, voice=None):
    """Teach `names` one after the other, export the pack. -> the report (also a file, so
    that someone else can read how it went)."""
    from voice_person_perception import item_auto as ia
    report = {'items': [], 'log': [], 'exported': None}

    def log(text):
        report['log'].append(text)
        print(text, flush=True)

    def write():
        path = os.path.expanduser(report_path)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)

    stopped = False
    for name in names:
        log(f'== {name}')
        auto, said, going = ia.AutoTeacher(lib, name, want, log), None, True
        while going and not stopped:
            ok, frame = cap.read()
            if not ok:
                log('Mất ảnh từ webcam')
                stopped = True
                break
            square = ic.crop_robot_frame(frame)
            going = auto.step(square, clock())
            if auto.say != said:
                said = auto.say
                print(f'   >> {said}', flush=True)
                if voice:
                    voice(said)
                write()
            if show:
                cv2.imshow(WINDOW, draw_auto(cv2, square, auto))
                if cv2.waitKey(15) & 0xFF in (ord('q'), 27):
                    log('Dừng theo phím Q')
                    stopped = True
        if auto.result:
            report['items'].append(auto.result)
        write()
        if stopped:
            break
    if any(r['ok'] for r in report['items']):
        info = Teacher(lib, export_path=export_path, log=log).export()
        report['exported'] = export_path if info else None
        write()
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description='Dạy vật cấm bằng webcam laptop (khung 250x250)')
    ap.add_argument('--camera', type=int, default=0)
    ap.add_argument('--name', default='', help='tên vật đang dạy (đổi bằng phím R)')
    ap.add_argument('--dir', default=ic.ITEMS_DIR, help='nơi lưu mẫu dạy ở máy này')
    ap.add_argument('--pack', default=None,
                    help='gói repo để nạp cùng (mặc định config/banned_items.npz)')
    ap.add_argument('--export', nargs='?', const='', default=None, metavar='PATH',
                    help='chỉ xuất gói rồi thoát (không PATH: config/banned_items.npz)')
    ap.add_argument('--yolo', default='', help='thêm lớp YOLO COCO khi thử, vd. yolov8n.pt')
    ap.add_argument('--no-box', action='store_true',
                    help='không khoanh bằng chuột: tách vật bằng ảnh nền (B) / giữa ảnh')
    ap.add_argument('--remove', action='append', default=[], metavar='TÊN',
                    help='bỏ vật khỏi gói (và khỏi máy này) rồi xuất lại gói; lặp được')
    ap.add_argument('--auto', nargs='*', default=None, metavar='TÊN',
                    help='tự chụp, tự lọc ảnh và tự thử: chỉ cần đặt vật lên giấy trắng; '
                         'nhiều tên = dạy lần lượt')
    ap.add_argument('--samples', type=int, default=5, help='số mẫu mỗi vật khi --auto')
    ap.add_argument('--mute', action='store_true', help='--auto: không đọc bằng loa')
    ap.add_argument('--report', default='~/.tb4_mission/item_teach_report.json',
                    help='--auto: ghi thông số và kết quả ra file này')
    args = ap.parse_args(argv)

    out = repo_pack_path()
    pack = args.pack if args.pack is not None else out
    lib = ic.Library(args.dir, pack=pack if os.path.isfile(pack) else None)
    if lib.pack_error:
        print(lib.pack_error)
    if args.remove:                     # R27.2: the only way to take an item out of the pack
        for name in args.remove:
            print(('Đã bỏ: ' if lib.forget(name) else 'Không có: ') + name)
        args.export = args.export or ''
    if args.export is not None:
        teacher = Teacher(lib, export_path=args.export or out)
        raise SystemExit(0 if teacher.export() else 1)

    import cv2
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise SystemExit(f'Không mở được camera {args.camera}')
    if args.auto is not None:
        names = [' '.join(n.split())[:40] for n in args.auto] or [args.name or ' '.join(
            input('Tên vật cấm (vd. Bật lửa): ').split())[:40]]
        bad = [n for n in names if lib._folder(n)[0] is None]
        if bad:
            raise SystemExit(f'Tên vật không hợp lệ: {bad}')
        try:
            report = run_auto(cv2, cap, lib, names, max(1, args.samples), out, args.report,
                              voice=None if args.mute else Voice())
            time.sleep(0 if args.mute else 4)          # the last sentence
        finally:
            cap.release()
            cv2.destroyAllWindows()
        done = [r['name'] for r in report['items'] if r['ok']]
        raise SystemExit(0 if len(done) == len(names) else 1)
    teacher = Teacher(lib, args.name, export_path=out,
                      select_box=None if args.no_box else (lambda sq: drag_box(cv2, sq)))
    if not teacher.name:
        teacher.rename(input)
    yolo = None
    if args.yolo:
        try:
            from ultralytics import YOLO
            yolo = YOLO(args.yolo)
        except Exception as exc:  # noqa: BLE001 - the taught layer still works
            print(f'Không nạp được YOLO ({exc}): chỉ thử vật đã dạy')
    print(f"Đã biết: {', '.join(i['name'] for i in lib.listing()) or '(chưa có)'}")
    print(__doc__.split('Keys (in the window):')[1].split('Samples go')[0])
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print('Mất ảnh từ webcam')
                break
            square = ic.crop_robot_frame(frame)
            found, coco = [], {}
            if teacher.testing and teacher.pending is None:
                found = lib.match(square)
                if yolo is not None:
                    r = yolo.predict(square, verbose=False, conf=0.25)[0]
                    coco = ic.coco_found([(r.names[int(c)], float(s)) for c, s in
                                          zip(r.boxes.cls.tolist(), r.boxes.conf.tolist())])
            cv2.imshow(WINDOW, draw(cv2, frame, square, teacher, found, coco))
            if not teacher.key(cv2.waitKey(30), square):
                break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        cv2.destroyAllWindows()
    print(f'Nhớ bấm E (hoặc chạy --export) rồi git add {out} để đẩy lên GitHub.')


if __name__ == '__main__':
    main()
