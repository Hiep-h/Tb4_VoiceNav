"""Register the recipients' faces.

    # photos taken with a phone: ~/.tb4_mission/faces/<Tên>/*.jpg, then
    ros2 run voice_person_perception face_enroll
    # or take them with the robot camera (stand 0.5 m in front, bend down to the lens)
    ros2 run voice_person_perception face_enroll --capture "Hùng" --shots 6
    ros2 run voice_person_perception face_enroll --check     # who is who, from the photos

Writes <faces_dir>/faces.npz; face_node reloads it by itself. The folder name is the name
to say in an order ("giao tới trạm B cho anh Hùng") and the one the robot says back.
"""

import argparse
import os
import sys
import time

from voice_person_perception import face_id


def build(faces_dir, model_dir):
    engine = face_id.FaceEngine(*face_id.ensure_models(model_dir))
    db, report = face_id.enroll(engine, faces_dir)
    if not report:
        print(f'Chưa có thư mục người nào trong {faces_dir} (mỗi người một thư mục ảnh)')
        return 1
    for name, (used, problems) in report.items():
        print(f'{name}: dùng {used} ảnh' + (' — CHƯA DÙNG ĐƯỢC ẢNH NÀO' if not used else ''))
        for p in problems:
            print('   ', p)
        if 0 < used < 3:
            print('    nên có 3 ảnh trở lên (thẳng, hơi trái, hơi phải)')
    db.save(face_id.db_path(faces_dir))
    print(f'Đã ghi {face_id.db_path(faces_dir)}: {len(db.names)} người, {len(db)} ảnh')
    return 0 if len(db) else 1


def check(faces_dir):
    """Each photo against everyone else's: a person mistaken for another needs better
    photos (or the threshold is too low)."""
    import numpy as np
    db = face_id.FaceDB.load(face_id.db_path(faces_dir))
    wrong = 0
    for i, label in enumerate(db.labels):
        rest = face_id.FaceDB(db.names, np.delete(db.feats, i, 0), np.delete(db.labels, i))
        name, score = rest.match(db.feats[i])
        truth = db.names[label]
        mark = 'ok' if name == truth else ('KHÔNG NHẬN RA' if name is None else f'NHẦM: {name}')
        wrong += mark != 'ok'
        print(f'{truth} ảnh {i}: {mark} ({score:.2f})')
    print(f'{len(db) - wrong}/{len(db)} ảnh nhận đúng (người chỉ có 1 ảnh luôn "không nhận ra")')
    return 0


def capture(name, faces_dir, model_dir, topic, shots, robot_ns_value):
    import cv2
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image

    from voice_person_perception import robot_ns
    from voice_person_perception.ros_image import image_to_numpy

    engine = face_id.FaceEngine(*face_id.ensure_models(model_dir))
    folder = os.path.join(os.path.expanduser(faces_dir), name)
    os.makedirs(folder, exist_ok=True)
    rclpy.init()
    node = rclpy.create_node('face_enroll')
    topic = robot_ns.name(robot_ns.resolve(robot_ns_value), topic)
    frames = []
    node.create_subscription(Image, topic, frames.append, qos_profile_sensor_data)
    print(f'Đứng trước camera ({topic}), cúi xuống ngang ống kính, cách ~0,5 m. '
          f'Chụp {shots} ảnh, mỗi ảnh xoay mặt một chút.')
    saved, last = 0, 0.0
    try:
        while saved < shots and rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.2)
            if not frames or time.monotonic() - last < 1.0:
                continue
            image = image_to_numpy(frames.pop())
            frames.clear()
            found = engine.faces(image)
            if len(found) != 1:
                print('  ' + ('không thấy mặt' if not found else 'nhiều hơn một mặt'))
                last = time.monotonic()
                continue
            path = os.path.join(folder, f'robot_{int(time.time())}_{saved}.png')
            cv2.imwrite(path, image)
            saved += 1
            last = time.monotonic()
            print(f'  {saved}/{shots}: {os.path.basename(path)} (mặt {int(found[0][2])} px)')
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return saved


def main(argv=None):
    ap = argparse.ArgumentParser(description='Đăng ký khuôn mặt người nhận hàng')
    ap.add_argument('--dir', default=face_id.FACES_DIR, help='thư mục ảnh, mỗi người một thư mục')
    ap.add_argument('--models', default=face_id.MODEL_DIR)
    ap.add_argument('--capture', metavar='TÊN', help='chụp ảnh người này bằng camera robot')
    ap.add_argument('--shots', type=int, default=6)
    ap.add_argument('--topic', default='/oakd/rgb/preview/image_raw')
    ap.add_argument('--robot-ns', default='', help='namespace robot (mặc định $ROBOT_NAMESPACE)')
    ap.add_argument('--check', action='store_true', help='thử nhận từng ảnh đã đăng ký')
    args = ap.parse_args(argv)
    if args.check:
        return check(args.dir)
    if args.capture:
        if capture(args.capture.strip(), args.dir, args.models, args.topic, args.shots,
                   args.robot_ns) == 0:
            print('Chưa chụp được ảnh nào')
            return 1
    return build(args.dir, args.models)


if __name__ == '__main__':
    sys.exit(main())
