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
    assert out[-2]['action'] == 'CANCEL' and out[-1]['station_id'] == 'B'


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
    mm.on_persons(persons((0.6, 5.0)))
    assert active(mm).state == c.BLOCKED
    assert mm.pop_outbox()[-1]['action'] == 'CANCEL'
    mm.on_persons(persons())
    clock.t += 1
    mm.on_persons(persons())
    assert active(mm).state == c.BLOCKED       # must stay clear for 2 s
    clock.t += 1.5
    mm.on_persons(persons())
    assert active(mm).state == c.TO_PICKUP and nav_last(mm)['station_id'] == 'A'


def test_person_far_or_to_the_side_does_not_block(mm):
    create(mm)
    mm.on_persons(persons((2.0, 0.0), (0.5, 80.0), (None, 0.0)))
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
    mm.on_persons(persons((0.5, 0.0)))
    clock.t += 5
    mm.tick()
    mm.tick()
    assert active(mm).state == c.TO_PICKUP


def test_pause_while_blocked_then_resume_stays_blocked_if_person_still_there(mm):
    create(mm)
    mm.on_persons(persons((0.5, 0.0)))
    mm.handle({'intent': 'PAUSE'}, AN)
    assert active(mm).state == c.PAUSED and active(mm).resume_state == c.TO_PICKUP
    mm.on_persons(persons((0.5, 0.0)))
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
