"""qr_node.decode on pictures like the robot's 250x250 preview (no ROS needed)."""

import cv2
import numpy as np
import pytest

from voice_person_perception import contract  # noqa: E402


def qr_picture(text, size=250, qr_px=110, angle=8.0):
    enc = cv2.QRCodeEncoder.create()
    code = enc.encode(text)                                 # 1 px per module
    code = cv2.resize(code, (qr_px, qr_px), interpolation=cv2.INTER_NEAREST)
    img = np.full((size, size, 3), 120, np.uint8)            # grey background
    off = (size - qr_px) // 2
    img[off:off + qr_px, off:off + qr_px] = code[:, :, None]
    rot = cv2.getRotationMatrix2D((size / 2, size / 2), angle, 1.0)
    img = cv2.warpAffine(img, rot, (size, size), borderValue=(120, 120, 120))
    return cv2.GaussianBlur(img, (3, 3), 0)


def decode(frame):
    import importlib.util
    import pathlib
    import sys
    import types
    # qr_node imports rclpy at the top: load only its decode() without ROS
    for name in ('rclpy', 'rclpy.node', 'rclpy.qos', 'sensor_msgs', 'sensor_msgs.msg',
                 'std_msgs', 'std_msgs.msg'):
        mod = sys.modules.setdefault(name, types.ModuleType(name))
        for attr in ('Node', 'DurabilityPolicy', 'QoSProfile', 'ReliabilityPolicy',
                     'qos_profile_sensor_data', 'Image', 'String'):
            if not hasattr(mod, attr):
                setattr(mod, attr, object)
    path = pathlib.Path(__file__).parent.parent / 'voice_person_perception' / 'qr_node.py'
    spec = importlib.util.spec_from_file_location('qr_node_t', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.decode(cv2.QRCodeDetector(), frame)


@pytest.mark.skipif(not hasattr(cv2, 'QRCodeEncoder'), reason='OpenCV without QRCodeEncoder')
def test_reads_the_order_code_on_the_small_preview():
    text = 'TB4:order-261211-2233-001:4829'
    assert decode(qr_picture(text)) == text


@pytest.mark.skipif(not hasattr(cv2, 'QRCodeEncoder'), reason='OpenCV without QRCodeEncoder')
def test_nothing_in_front_of_the_camera():
    assert decode(np.full((250, 250, 3), 90, np.uint8)) == ''


def test_qr_message():
    assert contract.make_qr(1.23456, 'TB4:x:1') == {'v': contract.SCHEMA_VERSION,
                                                    'stamp': 1.235, 'text': 'TB4:x:1'}
