import importlib.util
import os

import pytest

PATH = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'quay_web.py')
if not os.path.isfile(PATH):
    pytest.skip('no scripts/ next to this package', allow_module_level=True)
spec = importlib.util.spec_from_file_location('quay_web', PATH)
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)


def page(state=None, camera=True, queue=0, docked=False, person=None, blocked=False):
    return {'person': person, 'blocked': blocked, 'state': state, 'station': 'B', 'camera': camera, 'queue': queue, 'docked': docked}


def test_down_at_a_station_and_up_once_when_leaving():
    f = q.Follower()
    seen = [f.step(page(s), 0) for s in (None, 'TO_PICKUP', 'WAIT_LOADING', 'WAIT_LOADING',
                                      'TO_DROPOFF', 'TO_DROPOFF', 'WAIT_UNLOADING', None, None)]
    assert seen == [None, None, 'down', 'down', 'up', None, 'down', 'up', None]


def test_stays_where_it_is_while_the_page_knows_nothing():
    f = q.Follower()
    f.step(page('WAIT_LOADING'), 0)
    assert f.step(None, 1) is None and f.title


def test_no_scrolling_without_a_camera_picture():
    f = q.Follower()
    assert f.step(page('WAIT_LOADING', camera=False), 0) is None


def test_one_order_ends_only_after_docking():
    f = q.Follower(one_order=True)
    assert not f.finished(page(docked=True), 0)               # no order yet
    assert not f.finished(page('TO_PICKUP'), 10)
    assert not f.finished(page('TO_DOCK'), 20)                         # done, driving home
    assert not f.finished(page(docked=True), 30)
    assert f.finished(page(docked=True), 30 + q.END_S)
    assert not q.Follower().finished(page(docked=True), 99)   # without --mot-don: Ctrl+C


def test_every_frame_stays_until_the_next_one():
    text = q.frame_list([(10.0, '/x/a.jpg'), (10.5, '/x/b.jpg')], 12.0)
    assert text.splitlines()[1:] == ["file 'a.jpg'", 'duration 0.5000',
                                     "file 'b.jpg'", 'duration 1.5000', "file 'b.jpg'"]


def test_someone_near_while_driving():
    f = q.Follower()

    def at(now, person, state='TO_DROPOFF', **more):
        return f.step(page(state, person=person, **more), now)
    assert at(0, 2.0) is None
    assert at(1, 1.2) == 'down' and f.title == 'Có người cách 1,2 m'
    assert at(2, 1.8) == 'down'                       # not far enough yet
    assert at(3, None) == 'down'                      # lost for a moment
    assert at(4, 1.0) == 'down'
    assert at(5, 3.0) == 'down' and at(8, 3.0) == 'up'
    assert at(9, None, blocked=True) == 'down'        # the robot waits for them
    assert at(10, 0.9, state='WAIT_UNLOADING') == 'down' and f.title == 'Trạm B'
    assert at(11, 0.9, state='TO_DOCK') == 'down'     # still there on the way home


def test_people_beside_an_idle_robot_do_not_count_and_0_turns_it_off():
    assert q.Follower().step(page(None, person=0.5), 0) is None
    assert q.Follower(near_m=0).step(page('TO_PICKUP', person=0.5, blocked=True), 0) is None
