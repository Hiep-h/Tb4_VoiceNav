import json
from types import SimpleNamespace

import numpy as np
import pytest

from voice_person_perception import contract
from voice_person_perception.person_math import (
    PersonSmoother,
    bearing_deg,
    depth_median_m,
    fx_from_hfov,
    scale_bbox,
)
from voice_person_perception.ros_image import image_to_numpy


def test_bearing_sign_left_positive():
    fx = fx_from_hfov(640, 69.0)
    assert bearing_deg(320, 320, fx) == pytest.approx(0.0)
    assert bearing_deg(100, 320, fx) > 0      # person on the left of the image
    assert bearing_deg(540, 320, fx) < 0
    assert bearing_deg(640, 320, fx) == pytest.approx(-34.5, abs=0.1)


def test_depth_median_ignores_invalid_pixels():
    depth = np.zeros((100, 100), dtype=np.uint16)
    depth[40:60, 40:60] = 2000
    depth[50, 50] = 0
    assert depth_median_m(depth, (30, 30, 70, 70)) == pytest.approx(2.0)


def test_depth_median_none_when_no_valid_depth():
    assert depth_median_m(np.zeros((50, 50), dtype=np.uint16), (10, 10, 40, 40)) is None


def test_depth_median_float_meters():
    depth = np.full((50, 50), 1.5, dtype=np.float32)
    assert depth_median_m(depth, (10, 10, 40, 40), scale=1.0) == pytest.approx(1.5)


def test_scale_bbox_between_resolutions():
    assert scale_bbox((10, 20, 30, 40), (100, 200), (50, 100)) == (5.0, 10.0, 15.0, 20.0)


def test_smoother_detects_approach_and_not_standing():
    s = PersonSmoother()
    approaching = False
    for i in range(10):
        _, _, approaching = s.update(1, i * 0.1, 3.0 - i * 0.1, 0.0)
    assert approaching
    s2 = PersonSmoother()
    for i in range(10):
        _, _, standing = s2.update(1, i * 0.1, 2.0, 0.0)
    assert not standing


def test_smoother_handles_missing_depth_and_prunes():
    s = PersonSmoother()
    d, _, _ = s.update(7, 0.0, None, 5.0)
    assert d is None
    s.prune(10.0)
    assert 7 not in s._tracks


def make_image(encoding, arr, step_pad=0):
    channels = 1 if arr.ndim == 2 else arr.shape[2]
    raw = arr.tobytes()
    step = arr.shape[1] * channels * arr.itemsize
    if step_pad:
        rows = [raw[i * step:(i + 1) * step] + b'\x00' * step_pad for i in range(arr.shape[0])]
        raw = b''.join(rows)
        step += step_pad
    return SimpleNamespace(encoding=encoding, height=arr.shape[0], width=arr.shape[1],
                           step=step, data=raw)


def test_image_decode_rgb_to_bgr_and_depth_with_padding():
    rgb = np.zeros((4, 6, 3), dtype=np.uint8)
    rgb[..., 0] = 200
    out = image_to_numpy(make_image('rgb8', rgb))
    assert out[0, 0].tolist() == [0, 0, 200]
    depth = np.arange(24, dtype=np.uint16).reshape(4, 6)
    assert np.array_equal(image_to_numpy(make_image('16UC1', depth, step_pad=4)), depth)


def test_contract_roundtrip_is_valid_json_with_vietnamese():
    cmd = contract.make_voice_intent('voice-1-0003', 12.34567, 'từ trạm A đến bếp',
                                     'CREATE_DELIVERY', 'A', 'B', 0.91234, False,
                                     [{'station': 'B', 'score': 1.0}])
    back = json.loads(contract.dumps(cmd))
    assert back['text'] == 'từ trạm A đến bếp' and back['confidence'] == 0.912
    # the six fields of the team contract, in order
    assert list(back)[:6] == ['request_id', 'intent', 'source_station', 'destination_station',
                              'confidence', 'input_channel']
    assert back['input_channel'] == 'VOICE'
    msg = contract.make_person_message(1.0, [contract.make_person(2, None, 3.14159, 0.876, True)],
                                       True, 0.0312)
    back = json.loads(contract.dumps(msg))
    assert back['persons'][0]['distance_m'] is None and back['persons'][0]['bearing_deg'] == 3.1


def test_size_distance_full_body_and_close_up():
    from voice_person_perception.person_math import size_distance_m
    fx, shape = 500.0, (480, 640, 3)
    # whole body 340 px tall -> 500 * 1.7 / 340 = 2.5 m
    d, src = size_distance_m((300, 60, 380, 400), shape, fx)
    assert src == 'height' and abs(d - 2.5) < 1e-6
    # sitting at the laptop: feet cut off, shoulders 250 px wide -> 500 * 0.5 / 250 = 1.0 m
    d, src = size_distance_m((200, 80, 450, 480), shape, fx)
    assert src == 'width' and abs(d - 1.0) < 1e-6
    # head and feet cut off, box fills the frame: right in front of the lens
    assert size_distance_m((200, 0, 450, 480), shape, fx)[1] == 'close'
    # head cut off, small box high in the frame: no estimate
    assert size_distance_m((200, 0, 450, 200), shape, fx) == (None, None)
    # implausible (tiny box -> 40 m) rejected
    assert size_distance_m((300, 100, 302, 121), shape, fx) == (None, None)


def test_debug_drawing_and_labels():
    import numpy as np
    from voice_person_perception.person_draw import draw_persons, person_label
    p = {'id': 3, 'distance_m': 1.2, 'bearing_deg': 15.0, 'approaching': True,
         'source': 'width'}
    assert person_label(p) == '#3 1.2m~ L15 <-'
    assert person_label({'id': None, 'distance_m': None, 'bearing_deg': -1.0}) == '#? ?m C'
    frame = np.zeros((240, 320, 3), np.uint8)
    out = draw_persons(frame, [(10, 20, 100, 200)], [p])
    assert out.shape == frame.shape and out.any() and not frame.any()


def test_numpy_image_round_trip():
    import numpy as np
    pytest = __import__('pytest')
    msg_mod = pytest.importorskip('sensor_msgs.msg')  # needs ROS
    from voice_person_perception.ros_image import image_to_numpy, numpy_to_image
    arr = np.random.default_rng(0).integers(0, 255, (4, 5, 3), dtype=np.uint8)
    assert isinstance(numpy_to_image(arr), msg_mod.Image)
    assert np.array_equal(image_to_numpy(numpy_to_image(arr)), arr)


def test_person_message_is_json_with_numpy_inputs():
    import json

    import numpy as np
    from voice_person_perception import contract
    p = contract.make_person(np.int64(2), np.float64(1.234), np.float32(-12.34),
                             np.float32(0.876), np.bool_(True), 'width')
    text = contract.dumps(contract.make_person_message(1.0, [p], True, 0.1))
    assert json.loads(text)['persons'][0] == {'id': 2, 'distance_m': 1.23, 'bearing_deg': -12.3,
                                              'confidence': 0.88, 'approaching': True,
                                              'source': 'width'}


def test_size_distance_ground_when_head_cut_off():
    from voice_person_perception.person_math import size_distance_m
    shape, fx = (480, 640), 500.0
    # low camera, person close: head above the frame, feet at row 400
    d, src = size_distance_m((200, 0, 450, 400), shape, fx, camera_height_m=0.24)
    assert src == 'ground' and abs(d - 500 * 0.24 / 160) < 1e-6
    # off by default: falls back to None as before
    assert size_distance_m((200, 0, 450, 400), shape, fx) == (None, None)


def test_person_filling_the_frame_is_close_not_unknown():
    from voice_person_perception.person_math import size_distance_m
    d, src = size_distance_m((100, 0, 500, 480), (480, 640), 500.0)   # head and feet cut
    assert src == 'close' and d <= 0.5
