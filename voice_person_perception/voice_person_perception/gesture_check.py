"""Try the hand gestures on a laptop webcam (no ROS, no robot):

    ros2 run voice_person_perception gesture_check            # webcam 0
    ros2 run voice_person_perception gesture_check --camera 2 --min-size 0.15

Shows the picture with what MediaPipe sees (gesture, score, hand size) and prints
"==> THUMB_UP" when a gesture is held long enough, exactly as gesture_node decides.
Use it to check gloves, light and distance before trusting it on the robot. q: quit.
"""

import argparse
import time

from voice_person_perception.gesture import DEFAULT_MODEL, GestureHold, Recognizer


def main(argv=None):
    ap = argparse.ArgumentParser(description='Thử cử chỉ tay 👍 / ✋ bằng webcam')
    ap.add_argument('--camera', type=int, default=0)
    ap.add_argument('--model', default=DEFAULT_MODEL)
    ap.add_argument('--hold', type=float, default=1.0)
    ap.add_argument('--min-score', type=float, default=0.6)
    ap.add_argument('--min-size', type=float, default=0.25)
    ap.add_argument('--no-window', action='store_true', help='chỉ in ra terminal')
    args = ap.parse_args(argv)

    import cv2
    recognize = Recognizer(args.model)
    hold = GestureHold(hold_s=args.hold, min_score=args.min_score, min_size=args.min_size)
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise SystemExit(f'Không mở được camera {args.camera}')
    print('Giơ 👍 hoặc ✋ gần camera, giữ khoảng 1 giây. q (hoặc Ctrl+C) để thoát.')
    try:
        _loop(cap, recognize, hold, args, cv2)
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()


def _loop(cap, recognize, hold, args, cv2):
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        gesture, score, size = recognize(frame)
        fired = hold.feed(time.monotonic(), gesture, score, size)
        line = f'{gesture or "-"} {score:.2f} tay={size:.2f}'
        if size and size < args.min_size:
            line += ' (xa quá)'
        if fired:
            print(f'==> {fired}')
        if args.no_window:
            print(line)
            continue
        cv2.putText(frame, line, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    (0, 200, 0) if gesture else (0, 0, 255), 2)
        if fired:
            cv2.putText(frame, f'==> {fired}', (10, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.2,
                        (255, 0, 0), 3)
        cv2.imshow('gesture_check', frame)
        if cv2.waitKey(1) & 0xFF in (ord('q'), 27):
            break


if __name__ == '__main__':
    main()
