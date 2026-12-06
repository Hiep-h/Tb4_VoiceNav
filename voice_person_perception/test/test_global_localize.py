from voice_person_perception.global_localize import GlobalLocalizer, std_from_covariance


def test_converges_while_spinning():
    g = GlobalLocalizer(settle_s=2.0)
    assert g.start(0.0) == ['reinit', 'spin']
    g.on_pose(1.0, 3.0, 1.5)                  # guesses all over the map
    assert g.tick(1.0) == []
    g.on_pose(5.0, 0.12, 0.1)                 # collapsed onto one place
    assert g.tick(6.0) == []                  # must stay good for settle_s
    g.on_pose(7.0, 0.10, 0.08)
    assert g.tick(7.5) == ['cancel_spin', 'done_ok'] and g.result == 'ok'


def test_second_turn_then_unsure_in_similar_corridors():
    g = GlobalLocalizer(spins=2)
    g.start(0.0)
    g.on_pose(3.0, 2.0, 0.6)                  # two corridors still possible
    assert g.on_spin_done(14.0, True) == []
    assert g.tick(14.1) == ['spin']           # one more turn
    g.on_pose(20.0, 1.8, 0.5)
    g.on_spin_done(28.0, True)
    assert g.tick(28.1) == ['done_unsure'] and g.result == 'unsure'


def test_obstacle_stops_the_turn():
    g = GlobalLocalizer()
    g.start(0.0)
    assert g.on_spin_done(2.0, False) == ['done_blocked']


def test_good_right_at_the_end_of_the_last_turn_waits_to_settle():
    g = GlobalLocalizer(spins=1, settle_s=2.0)
    g.start(0.0)
    g.on_pose(12.0, 0.1, 0.1)
    g.on_spin_done(12.5, True)
    assert g.tick(12.6) == []                 # settling, not "unsure"
    assert g.tick(14.1) == ['done_ok']


def test_timeout_and_cancel():
    g = GlobalLocalizer(timeout_s=10.0)
    g.start(0.0)
    assert g.tick(11.0) == ['cancel_spin', 'done_unsure']
    g2 = GlobalLocalizer()
    g2.start(0.0)
    assert g2.cancel() == ['cancel_spin'] and not g2.active


def test_std_from_covariance():
    cov = [0.0] * 36
    cov[0], cov[7], cov[35] = 0.04, 0.09, 0.01
    assert std_from_covariance(cov) == (0.3, 0.1)
