import math

import pytest

from voice_person_perception.oakd_persons import SpatialPersons, box_on_image, to_polar


def test_polar_left_is_positive_and_floor_distance():
    d, b = to_polar(0.0, 2.0)
    assert d == pytest.approx(2.0) and b == pytest.approx(0.0)
    d, b = to_polar(-1.0, 1.0)                 # x < 0: left of the camera
    assert b == pytest.approx(45.0) and d == pytest.approx(math.sqrt(2))
    assert to_polar(1.0, 1.0)[1] == pytest.approx(-45.0)
    assert to_polar(0.3, 0.0)[0] is None       # no depth for this box


def test_only_people_above_the_score():
    sp = SpatialPersons(min_score=0.5)
    out = sp.update(0.0, [('0', 0.9, 0.0, 0.0, 2.0), ('56', 0.9, 0.5, 0.0, 1.0),
                          ('0', 0.3, 0.2, 0.0, 1.0), ('person', 0.8, 1.0, 0.0, 3.0)])
    assert [i for _, i in out] == [0, 3]
    assert out[0][0]['distance_m'] == 2.0 and out[0][0]['source'] == 'oakd'


def test_mobilenet_labels():
    sp = SpatialPersons(labels=['15'])
    assert len(sp.update(0.0, [('15', 0.9, 0, 0, 2.0), ('0', 0.9, 0, 0, 2.0)])) == 1


def test_ids_follow_people_and_new_people_get_new_ids():
    sp = SpatialPersons()
    a, b = (p for p, _ in sp.update(0.0, [('0', 0.9, -1.0, 0, 2.0), ('0', 0.8, 1.0, 0, 3.0)]))
    nxt = {p['bearing_deg'] > 0: p['id']
           for p, _ in sp.update(0.2, [('0', 0.9, 1.1, 0, 2.9), ('0', 0.9, -0.9, 0, 2.0)])}
    assert nxt[True] == a['id'] and nxt[False] == b['id']
    (c, _), = sp.update(0.4, [('0', 0.9, 0.0, 0, 6.0)])       # far from both: new
    assert c['id'] not in (a['id'], b['id'])


def test_ids_expire():
    sp = SpatialPersons(ttl_s=1.0)
    (a, _), = sp.update(0.0, [('0', 0.9, 0, 0, 2.0)])
    (b, _), = sp.update(2.0, [('0', 0.9, 0, 0, 2.0)])
    assert b['id'] != a['id']


def test_walking_towards_the_robot():
    sp = SpatialPersons(approach_speed=0.2)
    out = None
    for k in range(8):
        out = sp.update(k * 0.1, [('0', 0.9, 0.0, 0, 3.0 - 0.1 * k)])
    assert out[0][0]['approaching'] is True


def test_box_scaled_from_nn_input_to_preview():
    assert box_on_image(208, 208, 104, 208, 416, 250, 250) == \
        pytest.approx((93.75, 62.5, 156.25, 187.5))
    assert box_on_image(208, 208, 0, 0, 416, 250, 250) is None
