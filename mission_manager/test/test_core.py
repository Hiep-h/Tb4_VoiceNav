import pytest

from mission_manager import core as c
from mission_manager.core import Actor, MissionCore

ADMIN = Actor('admin', c.ADMIN)
AN = Actor('an', c.OPERATOR)
BINH = Actor('binh', c.OPERATOR)
XEM = Actor('xem', c.VIEWER)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def mm(clock):
    return MissionCore({'A': True, 'B': True, 'C': True, 'D': False}, clock=clock,
                       session='t', loading_timeout_s=60, unloading_timeout_s=60)


def create(mm, src='A', dst='B', actor=AN, rid=None):
    req = {'intent': 'CREATE_DELIVERY', 'source_station': src, 'destination_station': dst}
    if rid:
        req['request_id'] = rid
    return mm.handle(req, actor)


def nav_last(mm):
    return mm.pop_outbox()[-1]


def nav_done(mm, state='SUCCEEDED', reason=None):
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': state, 'reason': reason})


def active(mm):
    return mm.orders[mm.active]


def test_full_delivery_goes_pickup_load_dropoff_unload(mm):
    r = create(mm)
    assert r['decision'] == c.ACCEPTED and r['delivery_id'] == 'order-t-001'
    cmd = nav_last(mm)
    assert cmd['action'] == 'NAVIGATE_TO' and cmd['station_id'] == 'A'
    assert active(mm).state == c.TO_PICKUP
    nav_done(mm)
    assert active(mm).state == c.WAIT_LOADING
    r = mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    assert r['decision'] == c.ACCEPTED
    assert nav_last(mm)['station_id'] == 'B'
    assert active(mm).state == c.TO_DROPOFF and active(mm).loaded
    nav_done(mm)
    assert active(mm).state == c.WAIT_UNLOADING
    r = mm.handle({'intent': 'CONFIRM_UNLOADED'}, BINH)
    assert r['decision'] == c.ACCEPTED
    order = mm.orders['order-t-001']
    assert order.state == c.COMPLETED and mm.active is None
    assert [h[1] for h in order.history][-1].startswith('Đã giao xong')


def test_status_has_contract_keys(mm):
    create(mm)
    status = mm.pop_changed()[-1]
    for key in ('delivery_id', 'source_station', 'destination_station', 'state',
                'navigation_state', 'last_event'):
        assert key in status
    assert status['state'] == c.TO_PICKUP and status['navigation_state'] == 'MOVING'


def test_second_order_waits_in_queue_then_starts(mm):
    create(mm)
    r = create(mm, 'B', 'C')
    assert r['decision'] == c.ACCEPTED and 'xếp hàng thứ 1' in r['reason']
    assert mm.orders[r['delivery_id']].state == c.PENDING
    mm.handle({'intent': 'CANCEL'}, AN)          # cancels the active one
    assert mm.active == r['delivery_id'] and active(mm).state == c.TO_PICKUP
    out = mm.pop_outbox()
    # no CANCEL right before the new goal: Nav2 preempts (a cancel in flight drops both)
    assert [o['action'] for o in out[-2:]] != ['CANCEL', 'NAVIGATE_TO']
    assert out[-1]['station_id'] == 'B' and all(o['action'] != 'CANCEL' for o in out)


@pytest.mark.parametrize('src,dst,word', [
    ('A', 'E', 'không tồn tại'), ('A', 'D', 'chưa được đánh dấu'),
    ('A', 'A', 'trùng'), (None, 'B', 'Thiếu trạm lấy'), ('A', '', 'Thiếu trạm giao')])
def test_bad_stations_are_invalid(mm, src, dst, word):
    r = create(mm, src, dst)
    assert r['decision'] == c.INVALID and word in r['reason']
    assert not mm.orders


def test_station_ids_are_case_insensitive(mm):
    assert create(mm, 'a', ' b ')['decision'] == c.ACCEPTED


def test_queue_full_is_rejected(clock):
    mm = MissionCore(['A', 'B'], clock=clock, max_queue=1)
    create(mm)
    create(mm)
    r = create(mm)
    assert r['decision'] == c.REJECTED and 'bận' in r['reason']


def test_same_request_id_twice_is_answered_once(mm):
    r1 = create(mm, rid='req-001')
    r2 = create(mm, rid='req-001')
    assert r2['duplicate'] and r2['delivery_id'] == r1['delivery_id']
    assert len(mm.orders) == 1


def test_viewer_cannot_change_anything(mm):
    r = create(mm, actor=XEM)
    assert r['decision'] == c.REJECTED and 'quyền' in r['reason']
    create(mm)
    for intent in ('PAUSE', 'CANCEL', 'CONFIRM_LOADED'):
        assert mm.handle({'intent': intent}, XEM)['decision'] == c.REJECTED
    assert mm.handle({'intent': 'GET_STATUS'}, XEM)['decision'] == c.ACCEPTED


def test_operator_cannot_cancel_or_redirect_someone_elses_order(mm):
    did = create(mm, actor=AN)['delivery_id']
    r = mm.handle({'intent': 'CANCEL', 'delivery_id': did}, BINH)
    assert r['decision'] == c.REJECTED and 'an' in r['reason']
    r = mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'C'}, BINH)
    assert r['decision'] == c.REJECTED
    assert mm.handle({'intent': 'CANCEL', 'delivery_id': did}, ADMIN)['decision'] == c.ACCEPTED


def test_but_anyone_operating_may_pause_and_confirm_loading(mm):
    create(mm, actor=AN)
    nav_done(mm)
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, BINH)['decision'] == c.ACCEPTED
    assert mm.handle({'intent': 'PAUSE'}, BINH)['decision'] == c.ACCEPTED


def test_unknown_intent_and_unknown_order(mm):
    assert mm.handle({'intent': 'FLY'}, AN)['decision'] == c.INVALID
    r = mm.handle({'intent': 'GET_STATUS', 'delivery_id': 'order-x'}, AN)
    assert r['decision'] == c.INVALID
    assert mm.handle({'intent': 'PAUSE'}, AN)['decision'] == c.REJECTED  # nothing running
    assert mm.handle({'intent': 'GET_STATUS'}, AN)['reason'] == 'Robot đang rảnh'


def test_pause_while_moving_cancels_goal_and_resume_sends_it_again(mm):
    create(mm)
    mm.pop_outbox()
    assert mm.handle({'intent': 'PAUSE'}, AN)['decision'] == c.ACCEPTED
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL'
    assert active(mm).state == c.PAUSED and active(mm).resume_state == c.TO_PICKUP
    # the goal reports CANCELED: not ours any more, must not fail the order
    mm.on_nav_status({'request_id': 'old', 'state': 'CANCELED'})
    assert active(mm).state == c.PAUSED
    assert mm.handle({'intent': 'PAUSE'}, AN)['reason'] == 'Robot đã đang tạm dừng'
    assert mm.handle({'intent': 'RESUME'}, AN)['decision'] == c.ACCEPTED
    assert nav_last(mm)['station_id'] == 'A' and active(mm).state == c.TO_PICKUP


def test_resume_when_not_paused_is_rejected(mm):
    create(mm)
    assert mm.handle({'intent': 'RESUME'}, AN)['decision'] == c.REJECTED


def test_pause_while_waiting_restarts_the_wait_timer_on_resume(mm, clock):
    create(mm)
    nav_done(mm)
    clock.t += 50
    mm.handle({'intent': 'PAUSE'}, AN)
    clock.t += 500
    mm.tick()
    assert active(mm).state == c.PAUSED          # no timeout while paused
    mm.handle({'intent': 'RESUME'}, AN)
    assert active(mm).state == c.WAIT_LOADING
    clock.t += 30
    mm.tick()
    assert active(mm).state == c.WAIT_LOADING


def test_loading_timeout_fails_the_order_and_starts_the_next(mm, clock):
    create(mm)
    nxt = create(mm, 'B', 'C')['delivery_id']
    nav_done(mm)
    clock.t += 61
    mm.tick()
    first = mm.orders['order-t-001']
    assert first.state == c.FAILED and 'nạp hàng' in first.last_event
    assert mm.active == nxt


def test_unloading_timeout_says_goods_are_still_on_robot(mm, clock):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    clock.t += 61
    mm.tick()
    assert 'hàng vẫn còn trên robot' in mm.orders['order-t-001'].last_event


def test_navigation_failure_fails_order_with_readable_reason(mm):
    create(mm)
    nav_done(mm, 'FAILED', 'NAV2_UNAVAILABLE')
    order = mm.orders['order-t-001']
    assert order.state == c.FAILED and 'Nav2 chưa chạy' in order.last_event


def test_navigation_client_refusing_the_goal_fails_order(mm):
    create(mm)
    rid = mm.nav['request_id']
    mm.on_nav_response({'request_id': rid, 'accepted': False, 'reason': 'NO_POSE'})
    assert mm.orders['order-t-001'].state == c.FAILED


def test_no_answer_from_navigation_client_fails_after_timeout(mm, clock):
    create(mm)
    clock.t += 3
    mm.tick()
    assert active(mm).state == c.TO_PICKUP
    clock.t += 3
    mm.tick()
    assert mm.orders['order-t-001'].state == c.FAILED


def test_status_messages_keep_navigation_alive(mm, clock):
    create(mm)
    rid = mm.nav['request_id']
    clock.t += 3
    mm.on_nav_status({'request_id': rid, 'state': 'MOVING', 'distance_remaining_m': 2.0})
    clock.t += 10
    mm.tick()
    assert active(mm).state == c.TO_PICKUP
    assert '2.0 m' in mm.handle({'intent': 'GET_STATUS'}, XEM)['reason']


def test_change_destination_while_driving_sends_new_goal(mm):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    mm.pop_outbox()
    old = mm.nav['request_id']
    r = mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'C',
                   'input_channel': 'WEB'}, AN)
    assert r['decision'] == c.ACCEPTED
    assert nav_last(mm)['station_id'] == 'C'
    # the old goal is reported preempted: ignored
    mm.on_nav_status({'request_id': old, 'state': 'CANCELED', 'reason': 'PREEMPTED'})
    assert active(mm).state == c.TO_DROPOFF and active(mm).destination == 'C'


def test_change_destination_after_arriving_drives_again(mm):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'C'}, AN)
    assert active(mm).state == c.TO_DROPOFF and nav_last(mm)['station_id'] == 'C'


def test_change_destination_before_pickup_only_updates(mm):
    create(mm)
    mm.pop_outbox()
    mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'C'}, AN)
    assert active(mm).destination == 'C' and mm.pop_outbox() == []
    r = mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'A'}, AN)
    assert r['decision'] == c.INVALID


def test_change_destination_while_paused_at_dropoff_resumes_to_new_one(mm):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'PAUSE'}, AN)
    mm.handle({'intent': 'CHANGE_DESTINATION', 'destination_station': 'C'}, AN)
    mm.handle({'intent': 'RESUME'}, AN)
    assert active(mm).state == c.TO_DROPOFF and nav_last(mm)['station_id'] == 'C'


def test_cancel_pending_order_keeps_robot_going(mm):
    create(mm)
    did = create(mm, 'B', 'C')['delivery_id']
    mm.pop_outbox()
    assert mm.handle({'intent': 'CANCEL', 'delivery_id': did}, AN)['decision'] == c.ACCEPTED
    assert mm.orders[did].state == c.CANCELLED and mm.queue == []
    assert mm.pop_outbox() == [] and active(mm).state == c.TO_PICKUP
    assert mm.handle({'intent': 'CANCEL', 'delivery_id': did}, AN)['decision'] == c.REJECTED


def test_cancel_with_goods_on_board_warns(mm):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    r = mm.handle({'intent': 'CANCEL'}, AN)
    assert 'hàng vẫn còn' in r['reason']


def test_confirm_at_wrong_time_is_rejected(mm):
    create(mm)
    assert mm.handle({'intent': 'CONFIRM_UNLOADED'}, AN)['decision'] == c.REJECTED
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, AN)['decision'] == c.REJECTED


def persons(*items, healthy=True):
    return {'healthy': healthy, 'persons': [
        {'distance_m': d, 'bearing_deg': b, 'approaching': False} for d, b in items]}


def test_person_close_in_front_blocks_then_robot_continues(mm, clock):
    create(mm)
    mm.pop_outbox()
    mm.on_persons(persons((0.45, 5.0)))
    assert active(mm).state == c.BLOCKED
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL'
    mm.on_persons(persons())
    clock.t += 1
    mm.on_persons(persons())
    assert active(mm).state == c.BLOCKED       # must stay clear for 2 s
    clock.t += 1.5
    mm.on_persons(persons())
    assert active(mm).state == c.TO_PICKUP and nav_last(mm)['station_id'] == 'A'


def stay_blocked(mm, clock, seconds, person=(0.45, 0.0)):
    for _ in range(int(seconds * 2)):
        clock.t += 0.5
        mm.on_persons(persons(person))
        mm.tick()


def test_person_who_stays_is_driven_round(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    mm.pop_outbox()
    stay_blocked(mm, clock, 9)
    assert active(mm).state == c.BLOCKED and not mm.pop_outbox()
    stay_blocked(mm, clock, 1.5)
    assert active(mm).state == c.TO_PICKUP and nav_last(mm)['station_id'] == 'A'
    stay_blocked(mm, clock, 3, (0.4, 30.0))      # right beside them: still driving
    assert active(mm).state == c.TO_PICKUP
    mm.on_persons(persons((0.25, 0.0)))           # too close: stop
    assert active(mm).state == c.BLOCKED
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL'
    stay_blocked(mm, clock, 20, (0.25, 0.0))      # no room to turn: only waits
    assert active(mm).state == c.BLOCKED


def test_detour_starts_for_someone_too_close_for_the_camera_to_measure(mm, clock):
    """Head and feet out of the picture: the camera reads its smallest distance, 0.3 m."""
    create(mm)
    mm.on_persons(persons((0.3, 0.0)))
    stay_blocked(mm, clock, 11, (0.3, 0.0))
    assert active(mm).state == c.TO_PICKUP and mm.nav['request_id']


def test_order_starting_with_someone_in_front_waits_from_now(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))            # a block long ago
    mm.handle({'intent': 'CANCEL'}, ADMIN)
    clock.t += 771
    mm.on_persons(persons((0.45, 0.0)))            # the staff stand at the robot
    create(mm)
    assert active(mm).state == c.BLOCKED
    mm.pop_outbox()
    stay_blocked(mm, clock, 9)
    assert active(mm).state == c.BLOCKED and not mm.pop_outbox()
    assert not any('Bị chắn đường' in text for _, text in mm.events)
    stay_blocked(mm, clock, 1.5)
    assert active(mm).state == c.TO_PICKUP        # then round them as usual


def test_detour_stops_early_for_someone_walking_at_the_robot(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    stay_blocked(mm, clock, 11)
    assert active(mm).state == c.TO_PICKUP
    mm.on_persons({'healthy': True, 'persons': [
        {'distance_m': 1.0, 'bearing_deg': 0.0, 'approaching': True}]})
    assert active(mm).state == c.BLOCKED


def test_usual_stop_distance_is_back_after_the_detour(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    stay_blocked(mm, clock, 11)
    for _ in range(12):
        clock.t += 0.5
        mm.on_persons(persons())
    mm.on_persons(persons((0.45, 0.0)))
    assert active(mm).state == c.BLOCKED


def test_no_way_round_waits_again_and_keeps_the_order(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    tries = 0
    for _ in range(400):
        stay_blocked(mm, clock, 0.5)
        if active(mm).state == c.TO_PICKUP:
            tries += 1
            nav_done(mm, 'FAILED', 'ABORTED')
            assert active(mm).state == c.BLOCKED
    assert tries == c.DETOUR_TRIES
    assert any('cần người hỗ trợ' in text for _, text in active(mm).history)
    for _ in range(6):
        clock.t += 0.5
        mm.on_persons(persons())
    assert active(mm).state == c.TO_PICKUP
    nav_done(mm, 'FAILED', 'ABORTED')             # not a detour: fails as before
    assert mm.active is None


def test_detour_can_be_turned_off(clock):
    mm = MissionCore(['A', 'B'], clock=clock, detour_after_s=0)
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    stay_blocked(mm, clock, 60)
    assert active(mm).state == c.BLOCKED


def test_person_far_or_to_the_side_does_not_block(mm):
    create(mm)
    mm.on_persons(persons((2.0, 0.0), (0.45, 80.0), (None, 0.0)))
    assert active(mm).state == c.TO_PICKUP


def test_person_does_not_block_while_waiting_for_goods(mm):
    create(mm)
    nav_done(mm)
    mm.on_persons(persons((0.4, 0.0)))
    assert active(mm).state == c.WAIT_LOADING
    # loading is confirmed while the person is still there: wait for them to leave
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    assert active(mm).state == c.BLOCKED and active(mm).resume_state == c.TO_DROPOFF


def test_detector_going_silent_unblocks(mm, clock):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    clock.t += 5
    mm.tick()
    mm.tick()
    assert active(mm).state == c.TO_PICKUP


def test_pause_while_blocked_then_resume_stays_blocked_if_person_still_there(mm):
    create(mm)
    mm.on_persons(persons((0.45, 0.0)))
    mm.handle({'intent': 'PAUSE'}, AN)
    assert active(mm).state == c.PAUSED and active(mm).resume_state == c.TO_PICKUP
    mm.on_persons(persons((0.45, 0.0)))
    mm.handle({'intent': 'RESUME'}, AN)
    assert active(mm).state == c.BLOCKED


def test_stop_on_person_can_be_turned_off(clock):
    mm = MissionCore(['A', 'B'], clock=clock, stop_on_person=False)
    create(mm)
    mm.on_persons(persons((0.3, 0.0)))
    assert active(mm).state == c.TO_PICKUP


def voice(intent, src=None, dst=None, rid='voice-1', text='mang từ A đến B', needs=False):
    return {'request_id': rid, 'intent': intent, 'source_station': src,
            'destination_station': dst, 'confidence': 0.9, 'input_channel': 'VOICE',
            'text': text, 'needs_confirm': needs}


def test_voice_order_waits_for_web_approval(mm):
    r = mm.handle_voice(voice('CREATE_DELIVERY', 'A', 'B'))
    assert r['decision'] == c.ACCEPTED and r['status'] == 'NEEDS_CONFIRMATION'
    assert not mm.orders and 'voice-1' in mm.voice_requests
    assert mm.decide_voice('voice-1', True, XEM)['decision'] == c.REJECTED   # viewer
    assert 'voice-1' in mm.voice_requests
    r = mm.decide_voice('voice-1', True, AN)
    assert r['decision'] == c.ACCEPTED
    order = mm.orders[r['delivery_id']]
    assert order.channel == 'VOICE' and order.created_by == 'an'
    assert mm.decide_voice('voice-1', True, AN)['decision'] == c.REJECTED     # gone


def test_voice_approval_can_fill_in_the_missing_source(mm):
    mm.handle_voice(voice('CREATE_DELIVERY', None, 'B', text='mang đến B'))
    r = mm.decide_voice('voice-1', True, AN, {'source_station': 'C'})
    assert r['decision'] == c.ACCEPTED and active(mm).source == 'C'


def test_voice_reject_and_expiry(mm, clock):
    mm.handle_voice(voice('CREATE_DELIVERY', 'A', 'B'))
    assert mm.decide_voice('voice-1', False, AN)['decision'] == c.REJECTED
    mm.handle_voice(voice('CANCEL', rid='voice-2'))
    clock.t += 121
    mm.tick()
    assert not mm.voice_requests


def test_voice_pause_and_status_act_at_once(mm):
    create(mm)
    assert mm.handle_voice(voice('PAUSE'))['decision'] == c.ACCEPTED
    assert active(mm).state == c.PAUSED
    r = mm.handle_voice(voice('GET_STATUS', rid='voice-2'))
    assert 'Tạm dừng' in r['reason']
    # voice cannot resume on its own
    r = mm.handle_voice(voice('RESUME', rid='voice-3'))
    assert r['status'] == 'NEEDS_CONFIRMATION' and active(mm).state == c.PAUSED


def test_voice_unknown_and_repeated(mm):
    assert mm.handle_voice(voice('UNKNOWN'))['decision'] == c.INVALID
    assert mm.handle_voice(voice('UNKNOWN'))['duplicate']


def test_trust_policy_runs_voice_orders_directly(clock):
    mm = MissionCore(['A', 'B'], clock=clock, voice_policy='trust')
    r = mm.handle_voice(voice('CREATE_DELIVERY', 'A', 'B'))
    assert r['decision'] == c.ACCEPTED and active(mm).created_by == 'Giọng nói'
    r = mm.handle_voice(voice('CANCEL', rid='voice-2'))
    assert r['decision'] == c.ACCEPTED
    r = mm.handle_voice(voice('CREATE_DELIVERY', 'A', 'B', rid='voice-3', needs=True))
    assert r['status'] == 'NEEDS_CONFIRMATION'       # unsure ones still ask


def test_bad_policy_is_refused():
    with pytest.raises(ValueError):
        MissionCore(['A'], voice_policy='maybe')


def test_finished_orders_are_pruned(clock):
    mm = MissionCore(['A', 'B'], clock=clock, keep_finished=2)
    for _ in range(4):
        create(mm)
        mm.handle({'intent': 'CANCEL'}, AN)
    assert len(mm.orders) == 2


def test_snapshot_lists_everything_for_the_web(mm):
    create(mm)
    create(mm, 'B', 'C')
    mm.handle_voice(voice('CREATE_DELIVERY', 'A', 'C'))
    snap = mm.snapshot()
    assert snap['active']['state'] == c.TO_PICKUP
    assert len(snap['queue']) == 1 and len(snap['voice_requests']) == 1
    assert snap['stations'] == {'A': True, 'B': True, 'C': True, 'D': False}
    assert snap['events']


def test_auto_confirm_goes_on_without_buttons(clock):
    mm = MissionCore(['A', 'B'], clock=clock, auto_confirm_s=5)
    create(mm)
    nav_done(mm)
    clock.t += 4
    mm.tick()
    assert active(mm).state == c.WAIT_LOADING
    clock.t += 1
    mm.tick()
    assert active(mm).state == c.TO_DROPOFF and 'tự động' in active(mm).last_event
    nav_done(mm)
    clock.t += 5
    mm.tick()
    order = list(mm.orders.values())[0]
    assert order.state == c.COMPLETED and mm.active is None


def test_auto_confirm_waits_while_paused(clock):
    mm = MissionCore(['A', 'B'], clock=clock, auto_confirm_s=5)
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'PAUSE'}, AN)
    clock.t += 10
    mm.tick()
    assert active(mm).state == c.PAUSED


# ----- emergency stop -----

def test_emergency_stop_latches_until_released(mm):
    create(mm)
    mm.pop_outbox()
    r = mm.handle({'intent': 'EMERGENCY_STOP'}, XEM)          # anyone may stop
    assert r['decision'] == c.ACCEPTED and mm.estop
    out = mm.pop_outbox()
    assert {'action': 'STOP_MOTION'} in out and any(o['action'] == 'CANCEL' for o in out)
    assert active(mm).state == c.PAUSED and active(mm).resume_state == c.TO_PICKUP
    assert mm.handle({'intent': 'RESUME'}, AN)['decision'] == c.REJECTED
    assert mm.handle({'intent': 'RELEASE_STOP'}, XEM)['decision'] == c.REJECTED  # viewer
    assert mm.handle({'intent': 'RELEASE_STOP'}, AN)['decision'] == c.ACCEPTED
    assert active(mm).state == c.PAUSED                       # still needs RESUME
    assert mm.handle({'intent': 'RESUME'}, AN)['decision'] == c.ACCEPTED
    assert active(mm).state == c.TO_PICKUP


def test_emergency_stop_holds_the_queue(mm):
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    r = create(mm)
    assert 'dừng khẩn' in r['reason'] and mm.active is None
    mm.handle({'intent': 'RELEASE_STOP'}, AN)
    assert active(mm).state == c.TO_PICKUP


def test_voice_can_trigger_emergency_stop_only_through_pause(mm):
    create(mm)
    assert mm.handle_voice(voice('PAUSE'))['decision'] == c.ACCEPTED


# ----- speech -----

def test_robot_says_what_happens(mm):
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_UNLOADED'}, AN)
    said = mm.pop_speech()
    assert said[0].startswith('Đã nhận đơn từ trạm A tới trạm B')
    assert 'Mời bỏ hàng lên robot' in said[1] and 'Mời nhận hàng' in said[3]
    assert said[-1].startswith('Giao hàng xong')
    assert mm.pop_speech() == []
    assert mm.snapshot()['spoken'][-1]['text'].startswith('Giao hàng xong')


def test_robot_answers_voice_status_and_errors_but_not_chatter(mm):
    mm.handle_voice(voice('GET_STATUS'))
    mm.handle_voice(voice('UNKNOWN', rid='voice-2', text='hôm nay trời đẹp'))
    assert mm.pop_speech() == ['Robot đang rảnh']


def test_auto_confirm_is_announced(clock):
    mm = MissionCore(['A', 'B'], clock=clock, auto_confirm_s=5)
    create(mm)
    nav_done(mm)
    assert 'sẽ đi sau 5 giây' in mm.pop_speech()[-1]


# ----- battery and dock -----

def dock_mm(clock, **kw):
    return MissionCore({'A': True, 'B': True, 'S': True}, clock=clock, session='t',
                       dock_station='S', **kw)


def test_order_while_docked_undocks_first(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(True)
    r = create(mm)
    assert 'rời dock' in r['reason'] and mm.active is None
    assert mm.pop_outbox() == [{'action': 'UNDOCK'}]
    mm.on_dock_result('UNDOCK', True)
    assert active(mm).state == c.TO_PICKUP and nav_last(mm)['station_id'] == 'A'


def test_failed_undock_waits_for_the_button(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(True)
    create(mm)
    mm.pop_outbox()
    mm.on_dock_result('UNDOCK', False)
    mm.tick()
    assert mm.pop_outbox() == [] and mm.active is None
    assert mm.handle({'intent': 'UNDOCK'}, AN)['decision'] == c.ACCEPTED
    assert mm.pop_outbox() == [{'action': 'UNDOCK'}]


def test_go_dock_drives_to_dock_station_then_docks(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False)
    assert mm.handle({'intent': 'GO_DOCK'}, AN)['decision'] == c.ACCEPTED
    assert nav_last(mm)['station_id'] == 'S' and mm.power['task'] == 'TO_DOCK'
    nav_done(mm)
    assert mm.pop_outbox() == [{'action': 'DOCK'}] and mm.power['task'] == 'DOCKING'
    mm.on_dock_result('DOCK', True)
    assert mm.power['docked'] and mm.power['task'] is None


def test_go_dock_without_dock_station_calls_dock_directly(mm):
    mm.handle({'intent': 'GO_DOCK'}, AN)
    assert mm.pop_outbox() == [{'action': 'DOCK'}]


def test_go_dock_refused_while_delivering(clock):
    mm = dock_mm(clock)
    create(mm)
    assert mm.handle({'intent': 'GO_DOCK'}, AN)['decision'] == c.REJECTED


def test_new_order_cancels_trip_to_dock(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.pop_outbox()
    create(mm)
    out = mm.pop_outbox()
    assert out == [out[-1]] and out[-1]['station_id'] == 'A'   # preempts the dock trip
    assert mm.power['task'] is None


def test_low_battery_goes_charging_and_holds_orders(clock):
    mm = dock_mm(clock, low_battery_pct=15, resume_battery_pct=30)
    mm.on_dock_status(False)
    mm.on_battery(12)
    mm.tick()
    assert mm.power['waiting_charge'] and mm.power['task'] == 'TO_DOCK'
    assert 'Pin yếu' in ' '.join(mm.pop_speech())
    nav_done(mm)
    mm.on_dock_result('DOCK', True)
    r = create(mm)
    assert 'pin yếu' in r['reason'] and mm.active is None
    mm.on_battery(20, charging=True)
    mm.tick()
    assert mm.active is None
    mm.pop_outbox()
    mm.on_battery(31, charging=True)
    mm.tick()
    assert mm.pop_outbox() == [{'action': 'UNDOCK'}]


def test_low_battery_during_order_finishes_it_first(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False)
    create(mm)
    mm.on_battery(10)
    mm.tick()
    assert active(mm).state == c.TO_PICKUP and mm.power['task'] is None


def test_dock_when_idle(clock):
    mm = dock_mm(clock, dock_when_idle_s=60)
    mm.on_dock_status(False)
    clock.t += 30
    mm.tick()
    assert mm.power['task'] is None
    clock.t += 31
    mm.tick()
    assert mm.power['task'] == 'TO_DOCK'


def test_dock_failure_backs_off(clock):
    mm = dock_mm(clock, dock_when_idle_s=1)
    mm.on_dock_status(False)
    clock.t += 2
    mm.tick()
    nav_done(mm, 'FAILED', 'NAV2_ABORTED')
    clock.t += 2
    mm.tick()
    assert mm.power['task'] is None              # waits 60 s before trying again
    clock.t += 60
    mm.tick()
    assert mm.power['task'] == 'TO_DOCK'


def to_dock(clock, left=4.0, **kw):
    mm = dock_mm(clock, **kw)
    mm.on_dock_status(False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'MOVING',
                      'distance_remaining_m': left})
    mm.on_persons(persons((0.45, 0.0)))
    assert mm.power['paused'] and mm.nav['request_id'] is None
    mm.pop_outbox()
    return mm


def test_person_who_stays_is_driven_round_on_the_way_to_the_dock(clock):
    mm = to_dock(clock)
    stay_blocked(mm, clock, 9)
    assert mm.power['paused'] and not mm.pop_outbox()
    stay_blocked(mm, clock, 1.5)
    assert not mm.power['paused'] and nav_last(mm)['station_id'] == 'S'
    stay_blocked(mm, clock, 3, (0.4, 30.0))      # right beside them: still driving
    assert not mm.power['paused'] and mm.nav['request_id']
    nav_done(mm)
    assert mm.pop_outbox() == [{'action': 'DOCK'}] and mm.power['task'] == 'DOCKING'


def test_detour_to_the_dock_stops_when_too_close(clock):
    mm = to_dock(clock)
    stay_blocked(mm, clock, 11)
    mm.pop_outbox()
    mm.on_persons(persons((0.25, 0.0)))
    assert mm.power['paused'] and mm.pop_outbox()[-1]['action'] == 'CANCEL'
    stay_blocked(mm, clock, 20, (0.25, 0.0))      # no room to turn: only waits
    assert mm.power['paused'] and not mm.pop_outbox()


def test_person_at_the_dock_is_waited_for(clock):
    mm = to_dock(clock, left=1.0)
    stay_blocked(mm, clock, 120)                  # longer than task_timeout_s
    assert mm.power['paused'] and not mm.pop_outbox()
    assert any('Về trạm sạc: Bị chắn đường' in text for _, text in mm.events)
    for _ in range(6):
        clock.t += 0.5
        mm.on_persons(persons())
    assert not mm.power['paused'] and nav_last(mm)['station_id'] == 'S'


def test_no_way_round_to_the_dock_waits_and_keeps_the_trip(clock):
    mm = to_dock(clock)
    tries = 0
    for _ in range(400):
        stay_blocked(mm, clock, 0.5)
        if not mm.power['paused']:
            tries += 1
            nav_done(mm, 'FAILED', 'ABORTED')
            assert mm.power['paused'] and mm.power['task'] == 'TO_DOCK'
    assert tries == c.DETOUR_TRIES


def test_trip_to_the_dock_with_someone_in_front_waits_first(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False)
    mm.on_persons(persons((0.45, 0.0)))
    mm.handle({'intent': 'GO_DOCK'}, AN)
    assert mm.power['paused'] and not mm.pop_outbox()
    stay_blocked(mm, clock, 9)
    assert not mm.pop_outbox()
    stay_blocked(mm, clock, 1.5)
    assert nav_last(mm)['station_id'] == 'S'


def test_new_order_while_waiting_on_the_way_to_the_dock(clock):
    mm = to_dock(clock)
    create(mm)
    assert active(mm).state == c.BLOCKED and not mm.power['paused']


# ----- safety fixes (review 05/12) -----

def test_undock_refused_during_emergency_stop(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(True)
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    mm.pop_outbox()
    assert mm.handle({'intent': 'UNDOCK'}, AN)['decision'] == c.REJECTED
    assert mm.pop_outbox() == []


def test_emergency_stop_cancels_dock_and_undock_actions(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(True)
    mm.handle({'intent': 'UNDOCK'}, AN)
    mm.pop_outbox()
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    out = mm.pop_outbox()
    assert {'action': 'CANCEL_DOCK'} in out and mm.power['task'] is None
    mm.on_dock_result('UNDOCK', False)                  # the cancelled action reports back
    assert not mm.power['undock_failed'] and mm.pop_speech() == ['Dừng khẩn cấp.']


def test_person_stops_robot_on_its_way_to_the_dock(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.pop_outbox()
    mm.on_persons(persons((0.45, 0.0)))
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL' and mm.power['paused']
    mm.on_persons(persons())
    clock.t += 2.5
    mm.on_persons(persons())
    assert nav_last(mm)['station_id'] == 'S' and not mm.power['paused']
    nav_done(mm)
    assert mm.pop_outbox() == [{'action': 'DOCK'}]


def test_undock_timeout_does_not_retry_forever(clock):
    mm = dock_mm(clock, task_timeout_s=10.0)
    mm.on_dock_status(True)
    create(mm)
    mm.pop_outbox()
    clock.t += 11
    mm.tick()
    assert mm.pop_outbox() == [{'action': 'CANCEL_DOCK'}] and mm.power['undock_failed']
    clock.t += 1
    mm.tick()
    assert mm.pop_outbox() == []                        # waits for the "Rời dock" button


def test_dock_station_without_pose_does_not_dock_in_the_middle_of_the_room(clock):
    mm = MissionCore({'A': True, 'B': True, 'S': False}, clock=clock, session='t',
                     dock_station='S')
    mm.on_dock_status(False)
    assert mm.handle({'intent': 'GO_DOCK'}, AN)['decision'] == c.REJECTED
    assert mm.pop_outbox() == [] and mm.power['task'] is None


def test_unhealthy_detector_does_not_clear_a_block(mm, clock):
    create(mm)
    mm.pop_outbox()
    mm.on_persons(persons((0.45, 0.0)))
    assert active(mm).state == c.BLOCKED
    for _ in range(5):                       # slow YOLO: "healthy: false, persons: []"
        clock.t += 1
        mm.on_persons(persons(healthy=False))
    assert active(mm).state == c.BLOCKED       # old code resumed here after 2 s


def test_person_stop_is_armed_again_on_the_next_dock_trip(clock):
    mm = dock_mm(clock, task_timeout_s=10.0)
    mm.on_dock_status(False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.pop_outbox()
    mm.on_persons(persons((0.45, 0.0)))        # paused for a person...
    clock.t += 11
    mm.tick()                                 # ...then the trip timed out
    assert not mm.power['paused']
    mm.pop_outbox()
    mm._dock_retry_at = 0
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.pop_outbox()
    mm.on_persons(persons((0.45, 0.0)))
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL'   # stops again for the person


def test_voice_go_dock(clock):
    mm = dock_mm(clock)
    mm.voice_policy = c.VOICE_TRUST
    mm.on_dock_status(False)
    r = mm.handle_voice({'request_id': 'v1', 'intent': 'GO_DOCK', 'text': 'về sạc'})
    assert r['decision'] == c.ACCEPTED and nav_last(mm)['station_id'] == 'S'


# ----- charging: warning, voice question, history -----

def test_on_dock_but_not_charging_is_reported_once(clock):
    mm = dock_mm(clock)
    mm.on_battery(60, charging=False)
    mm.on_dock_status(True)
    clock.t += 30
    mm.tick()
    assert not mm.power['no_charge']                     # give it a minute
    clock.t += 40
    mm.tick()
    assert mm.power['no_charge'] and 'KHÔNG sạc' in mm.snapshot()['power_text']
    assert mm.pop_speech()[-1].startswith('Robot đang trên dock nhưng không sạc')
    mm.tick()
    assert mm.pop_speech() == []                         # said once
    mm.on_battery(61, charging=True)
    mm.tick()
    assert not mm.power['no_charge']


def test_full_battery_on_the_dock_is_not_a_problem(clock):
    mm = dock_mm(clock)
    mm.on_battery(100, charging=False)
    mm.on_dock_status(True)
    clock.t += 120
    mm.tick()
    assert not mm.power['no_charge']


def test_voice_battery_question_is_answered_without_approval(clock):
    mm = dock_mm(clock)                                  # voice_policy confirm
    mm.on_battery(64.6, charging=True)
    mm.on_dock_status(True)
    r = mm.handle_voice({'request_id': 'v9', 'intent': 'GET_BATTERY', 'text': 'pin còn bao nhiêu'})
    assert r['decision'] == c.ACCEPTED and r['reason'] == 'Pin còn 65 phần trăm, đang sạc.'
    assert mm.pop_speech() == ['Pin còn 65 phần trăm, đang sạc.']


def test_charge_sessions_are_recorded(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(True)                              # battery not known yet
    mm.on_battery(20)
    clock.t += 1800
    mm.on_battery(80, charging=True)
    mm.on_dock_status(False)
    assert mm.pop_charges() == [{'start': 1000.0, 'start_pct': 20.0, 'end': 2800.0,
                                 'end_pct': 80.0}]
    assert mm.pop_charges() == []


def test_battery_beeps():
    assert [c.battery_beeps(p) for p in (None, 5, 30, 60, 99, 100)] == [1, 1, 2, 3, 4, 4]


def test_beep_tunes():
    assert set(c.BEEP_TUNES) >= {'arrive', 'warn', 'stop', 'low'}
    assert c.BEEP_TUNES['arrive'][0][0] < c.BEEP_TUNES['arrive'][1][0]   # rising "tinh-tinh"


def test_dock_result_before_dock_status_still_starts_and_ends_the_session(clock):
    """R6.3: /dock finishes before /dock_status says docked (and the same for undock)."""
    mm = dock_mm(clock)
    mm.on_battery(30)
    mm.on_dock_status(False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    mm.pop_outbox()
    nav_done(mm)
    mm.pop_outbox()
    mm.on_dock_result('DOCK', True)            # result first
    mm.on_dock_status(True)                    # status after: no double start
    assert mm.charge is not None and mm.power['docked_since'] is not None
    clock.t += 600
    mm.on_battery(60, charging=True)
    mm.handle({'intent': 'UNDOCK'}, AN)
    mm.pop_outbox()
    mm.on_dock_result('UNDOCK', True)          # result first again
    mm.on_dock_status(False)
    charges = mm.pop_charges()
    assert len(charges) == 1 and charges[0]['start_pct'] == 30.0 and charges[0]['end_pct'] == 60.0
    assert mm.charge is None


def test_refused_voice_go_dock_says_why(clock):
    """R6.8: trust policy, "về sạc" while delivering: the robot says the reason."""
    mm = dock_mm(clock)
    mm.voice_policy = c.VOICE_TRUST
    mm.on_dock_status(False)
    create(mm)
    mm.pop_speech()
    r = mm.handle_voice({'request_id': 'v2', 'intent': 'GO_DOCK', 'text': 'về sạc'})
    assert r['decision'] == c.REJECTED and mm.pop_speech()[-1] == r['reason']


# ----- H1 light ring, H2 approaching -----

def test_light_ring_follows_the_delivery(mm, clock):
    assert mm.light_state() is None                       # idle: Create 3's own lights
    create(mm)
    assert mm.light_state() == ('blue', False)
    mm.on_persons(persons((0.45, 0.0)))
    assert mm.light_state() == ('red', False)              # stopped for a person
    clock.t += 3
    mm.on_persons(persons())
    clock.t += 3
    mm.on_persons(persons())
    nav_done(mm)
    assert mm.light_state() == ('yellow', True)            # come and load
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    mm.handle({'intent': 'PAUSE'}, AN)
    assert mm.light_state() == ('yellow', False)
    mm.handle({'intent': 'RESUME'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_UNLOADED'}, AN)
    assert mm.light_state() == ('green', False)            # just delivered
    clock.t += 6
    assert mm.light_state() is None
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    assert mm.light_state() == ('red', True)


def test_light_ring_red_on_dock_without_charging_and_none_while_charging(mm, clock):
    mm.on_dock_status(True)
    mm.on_battery(60, charging=True)
    assert mm.light_state() is None                        # Create 3 shows the charge
    mm.power['no_charge'] = True
    assert mm.light_state() == ('red', False)


def test_person_walking_towards_the_robot_stops_it_earlier(mm):
    create(mm)
    mm.pop_outbox()
    walking = {'healthy': True, 'persons': [
        {'distance_m': 1.1, 'bearing_deg': 0.0, 'approaching': True}]}
    standing = {'healthy': True, 'persons': [
        {'distance_m': 1.1, 'bearing_deg': 0.0, 'approaching': False}]}
    mm.on_persons(standing)
    assert active(mm).state == c.TO_PICKUP                 # 1.1 m standing: fine
    mm.on_persons(walking)
    assert active(mm).state == c.BLOCKED                   # 1.1 m walking at it: stop
    m2 = c.MissionCore({'A': True}, session='x', stop_distance_m=0.8,
                       approach_stop_distance_m=0.5)
    assert m2.approach_stop_distance_m == 0.8              # never closer than the normal stop


# ----- find the robot on the map from the web -----

def test_can_localize_only_when_idle_off_the_dock(mm):
    assert mm.can_localize() == (True, '')
    mm.on_dock_status(True)
    ok, why = mm.can_localize()
    assert not ok and 'dock' in why
    mm.on_dock_status(False)
    create(mm)
    assert not mm.can_localize()[0]                        # delivering


def test_order_waits_while_the_robot_turns_to_find_itself(mm):
    mm.localizing = True
    assert mm.light_state() == ('blue', True)
    create(mm)
    assert mm.active is None and len(mm.queue) == 1       # queued, not started
    mm.localizing = False
    mm.tick()
    assert mm.active is not None


# ----- vòng 18: F2 về sạc -----

def test_auto_dock_station_uses_s_once_it_has_a_pose(clock):
    mm = MissionCore({'A': True, 'B': True, 'S': False}, clock=clock, session='t',
                     dock_station='auto')
    assert mm.dock_station is None                  # S not marked yet: Dock where it is
    mm.on_dock_status(False, True)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    assert mm.pop_outbox() == [{'action': 'DOCK'}]
    mm.on_dock_result('DOCK', True)
    mm.on_dock_status(False)
    mm.stations['S'] = True                         # S marked in the station window
    assert mm.dock_station == 'S' and mm.snapshot()['dock_station'] == 'S'
    mm.handle({'intent': 'GO_DOCK'}, AN)
    assert nav_last(mm)['station_id'] == 'S' and mm.power['task'] == 'TO_DOCK'


def test_no_dock_station_and_dock_not_visible_does_not_dock_blind(mm):
    """Dock from the middle of the room: Create 3 turns on the spot and gives up."""
    mm.on_dock_status(False, False)
    mm.pop_speech()
    r = mm.handle({'intent': 'GO_DOCK'}, AN)
    # R18.2: refused (web shows why), and only one sentence spoken
    assert r['decision'] == c.REJECTED and 'không có trạm sạc S' in r['reason']
    assert 'stations_file' in r['reason']
    assert mm.pop_speech() == ['Không về được trạm sạc.']
    assert mm.pop_outbox() == [] and mm.power['task'] is None
    assert 'không có trạm sạc S' in mm.events[-1][1]
    mm.on_dock_status(False, True)                  # in front of the dock: allowed
    mm._dock_retry_at = 0.0
    mm.handle({'intent': 'GO_DOCK'}, AN)
    assert mm.pop_outbox() == [{'action': 'DOCK'}]


def test_failed_dock_after_the_dock_station_says_what_to_check(clock):
    mm = dock_mm(clock)
    mm.on_dock_status(False, False)
    mm.handle({'intent': 'GO_DOCK'}, AN)
    nav_done(mm)
    assert mm.pop_outbox()[-1] == {'action': 'DOCK'}     # at S: Create 3 searches itself
    mm.on_dock_result('DOCK', False)
    text = mm.events[-1][1]
    assert 'Đã tới trạm S' in text and 'KHÔNG thấy' in text and 'đánh dấu lại' in text


def test_low_battery_dock_trip_refused_says_one_sentence(clock):
    """R18.2: the automatic trip (low battery) also refuses before "Robot về trạm sạc"."""
    mm = MissionCore({'A': True}, clock=clock, session='t')
    mm.on_dock_status(False, False)
    mm.pop_speech()
    mm._dock_trip('Pin yếu, robot về sạc', clock.t)
    assert mm.pop_speech() == ['Không về được trạm sạc.'] and mm.pop_outbox() == []


# ----- vòng 19 (S4): auto-confirm waits for the person at the tray -----

def test_auto_confirm_waits_while_someone_is_at_the_tray(clock):
    mm = MissionCore(['A', 'B'], clock=clock, auto_confirm_s=5)
    create(mm)
    nav_done(mm)
    mm.on_persons(persons((0.45, 0.0)))         # hands on the goods
    for _ in range(10):
        clock.t += 1
        mm.on_persons(persons((0.45, 0.0)))
        mm.tick()
    assert active(mm).state == c.WAIT_LOADING
    assert any('chờ người lùi ra' in t for _, t in active(mm).history)
    clock.t += 1
    mm.on_persons(persons())                    # stepped back
    for _ in range(3):                          # ~2 s to clear the block, then the hold
        clock.t += 1
        mm.on_persons(persons())
        mm.tick()
    assert active(mm).state == c.WAIT_LOADING   # not the instant they step back
    clock.t += 1
    mm.on_persons(persons())
    mm.tick()
    assert active(mm).state == c.TO_DROPOFF


def test_auto_hold_is_noted_at_both_stations(clock):
    """R19.5: noted once for loading and once for unloading."""
    mm = MissionCore(['A', 'B'], clock=clock, auto_confirm_s=5)
    create(mm)
    nav_done(mm)
    mm.on_persons(persons((0.45, 0.0)))
    mm.tick()
    for _ in range(3):                          # person steps back before the robot leaves
        clock.t += 1
        mm.on_persons(persons())
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    assert active(mm).state == c.WAIT_UNLOADING
    mm.on_persons(persons((0.45, 0.0)))
    mm.tick()
    held = [t for _, t in active(mm).history if 'chờ người lùi ra' in t]
    assert len(held) == 2


def test_dock_refusal_names_the_stations_file(clock):
    mm = MissionCore({'A': True, 'S': False}, clock=clock, session='t', dock_station='auto')
    mm.stations_file = '/home/u/maps/lab_tram.yaml'
    mm.on_dock_status(False, False)
    r = mm.handle({'intent': 'GO_DOCK'}, AN)
    assert 'chưa có vị trí' in r['reason'] and 'lab_tram.yaml' in r['reason']


# ----- review H4, H5, H6 -----

def test_done_while_paused_at_the_station_goes_on(mm):
    create(mm)
    nav_done(mm)
    assert active(mm).state == c.WAIT_LOADING
    mm.handle({'intent': 'PAUSE'}, AN)
    assert active(mm).state == c.PAUSED
    r = mm.handle({'intent': 'CONFIRM_LOADED'}, Actor('nút 3', c.SYSTEM, 'HMI'))
    assert r['decision'] == c.ACCEPTED and active(mm).state == c.TO_DROPOFF
    assert active(mm).resume_state is None


def test_paused_on_the_way_is_not_a_confirm(mm):
    create(mm)
    mm.handle({'intent': 'PAUSE'}, AN)
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, AN)['decision'] == c.REJECTED


def test_blocked_asks_again_tells_staff_and_thanks(mm, clock):
    mm.detour_after_s = 0                       # only the waiting here
    create(mm)
    mm.speech.clear()
    mm.on_persons(persons((0.45, 5.0)))
    assert mm.speech == ['Xin nhường đường cho robot.']
    clock.t += 9
    mm.on_persons(persons((0.45, 5.0)))
    mm.tick()
    assert mm.speech[-1] == 'Xin lỗi, cho robot đi qua nhé.'
    clock.t += 25
    mm.on_persons(persons((0.45, 5.0)))
    mm.tick()
    assert 'Đã báo nhân viên' in mm.speech[-1]
    assert any('cần người hỗ trợ' in t for _, t in active(mm).history)
    n = len(mm.speech)
    mm.tick()
    assert len(mm.speech) == n                       # each said once
    mm.on_persons(persons())
    clock.t += 2.5
    mm.on_persons(persons())
    assert active(mm).state == c.TO_PICKUP and mm.speech[-1] == 'Cảm ơn bạn.'


def test_done_never_moves_the_robot_during_an_emergency_stop(mm):     # R22.6
    create(mm)
    nav_done(mm)
    mm.handle({'intent': 'EMERGENCY_STOP'}, AN)
    o = active(mm)
    assert o.state == c.PAUSED and o.resume_state == c.WAIT_LOADING
    mm.pop_outbox()
    r = mm.handle({'intent': 'CONFIRM_LOADED'}, Actor('voice', c.SYSTEM, 'VOICE'))
    assert r['decision'] == c.REJECTED and 'dừng khẩn' in r['reason']
    assert o.state == c.PAUSED and o.resume_state == c.WAIT_LOADING
    assert not [x for x in mm.pop_outbox() if x.get('action') == 'NAVIGATE_TO_STATION']


def test_refused_done_keeps_the_pause(clock):                          # R22.7
    mm = MissionCore({'A': True, 'B': True}, clock=clock, session='t', verify_recipient=True)
    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'A',
               'destination_station': 'B', 'recipient': 'Hùng'}, AN)
    nav_done(mm)
    mm.handle({'intent': 'CONFIRM_LOADED'}, AN)
    nav_done(mm)
    o = active(mm)
    assert o.state == c.WAIT_UNLOADING and o.verify_required
    mm.handle({'intent': 'PAUSE'}, AN)
    r = mm.handle({'intent': 'CONFIRM_UNLOADED'}, Actor('nút 3', c.SYSTEM, 'HMI'))
    assert r['decision'] == c.REJECTED
    assert o.state == c.PAUSED and o.resume_state == c.WAIT_UNLOADING
