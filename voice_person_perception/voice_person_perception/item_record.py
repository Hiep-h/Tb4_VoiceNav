"""One recording of the things to recognise, to try and tune the detectors on afterwards
without asking the person again (no ROS here):

    python3 -m voice_person_perception.item_record "tay không" "bật lửa" "kéo" "pin"

For each name a voice asks to hold it up, then whole webcam pictures are saved in
~/.tb4_mission/item_record/<time>/<k>_<name>/. They stay on this computer. Q: stop.
"""

import argparse
import os
import time


def main(argv=None):
    import cv2
    from voice_person_perception.item_teach import Voice, ascii_text, guide_box
    ap = argparse.ArgumentParser(description='Quay một lượt các vật để thử nhận diện')
    ap.add_argument('names', nargs='+')
    ap.add_argument('--camera', type=int, default=0)
    ap.add_argument('--get-ready', type=float, default=6.0, help='giây để đổi vật')
    ap.add_argument('--seconds', type=float, default=8.0, help='giây chụp mỗi vật')
    ap.add_argument('--dir', default='~/.tb4_mission/item_record')
    args = ap.parse_args(argv)
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise SystemExit(f'Không mở được camera {args.camera}')
    root = os.path.join(os.path.expanduser(args.dir), time.strftime('%y%m%d-%H%M%S'))
    voice = Voice()
    try:
        for k, name in enumerate(args.names):
            folder = os.path.join(root, f'{k}_{name}')
            os.makedirs(folder)
            voice(f'Giơ {name} vào giữa khung')
            start, shot, turned = time.monotonic(), 0, False
            while (t := time.monotonic() - start - args.get_ready) < args.seconds:
                ok, frame = cap.read()
                if not ok:
                    raise SystemExit('Mất ảnh từ webcam')
                if t >= shot * 0.5:
                    cv2.imwrite(os.path.join(folder, f'{shot:02d}.jpg'), frame)
                    shot += 1
                if t > args.seconds / 2 and not turned:
                    turned = True
                    voice('Xoay một chút')
                x, y, side = guide_box(frame.shape)
                cv2.rectangle(frame, (x, y), (x + side - 1, y + side - 1),
                              (60, 200, 60) if t >= 0 else (0, 200, 255), 4)
                frame = frame[:, ::-1].copy()
                text = f'{ascii_text(name)}: ' + (f'dang chup {shot}' if t >= 0
                                                  else f'chup sau {-t:.0f} s')
                cv2.putText(frame, text, (12, 36), cv2.FONT_HERSHEY_SIMPLEX, 1.0,
                            (0, 200, 255), 2)
                cv2.imshow('item_record', frame)
                if cv2.waitKey(15) & 0xFF in (ord('q'), 27):
                    raise SystemExit('Dừng theo phím Q')
            print(f'{name}: {shot} ảnh', flush=True)
        voice('Xong rồi, cảm ơn bạn')
        time.sleep(3)
    finally:
        cap.release()
        cv2.destroyAllWindows()
        print(root)


if __name__ == '__main__':
    main()
