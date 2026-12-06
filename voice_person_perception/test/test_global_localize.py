from voice_person_perception.global_localize import GlobalLocalizer, std_from_covariance


def test_converges_while_spinning():
    g = GlobalLocalizer(settle_s=2.0)
    assert g.start(0.0) == ['reinit']
    assert g.on_reinit_done(0.2, True) == ['spin']
    g.on_pose(1.0, 3.0, 1.5)                  # guesses all over the map
    assert g.tick(1.0) == []
    for t in (5.0, 5.5, 6.0, 6.5, 7.0):       # collapsed onto one place, still reporting
        g.on_pose(t, 0.12, 0.1)
    assert g.tick(6.0) == []                  # must stay good for settle_s
    assert g.tick(7.2) == ['cancel_spin', 'done_ok'] and g.result == 'ok'


def test_second_turn_then_unsure_in_similar_corridors():
    g = GlobalLocalizer(spins=2)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_pose(3.0, 2.0, 0.6)                  # two corridors still possible
    assert g.on_spin_done(14.0, True) == []
    assert g.tick(14.1) == ['spin']           # one more turn
    g.on_pose(20.0, 1.8, 0.5)
    g.on_spin_done(28.0, True)
    assert g.tick(28.1) == ['done_unsure'] and g.result == 'unsure'


def test_obstacle_stops_the_turn():
    g = GlobalLocalizer()
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    assert g.on_spin_done(2.0, False) == ['done_blocked']


def test_good_right_at_the_end_of_the_last_turn_waits_to_settle():
    g = GlobalLocalizer(spins=1, settle_s=2.0)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_pose(12.0, 0.1, 0.1)
    g.on_spin_done(12.5, True)
    assert g.tick(12.6) == ['nomotion']       # settling (asks AMCL to update), not "unsure"
    for t in (13.0, 13.5, 14.0):
        g.on_pose(t, 0.1, 0.1)
    assert g.tick(14.1) == ['done_ok']


def test_timeout_and_cancel():
    g = GlobalLocalizer(timeout_s=10.0)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    assert g.tick(11.0) == ['cancel_spin', 'done_unsure']
    g2 = GlobalLocalizer()
    g2.start(0.0)
    g2.on_reinit_done(0.1, True)
    assert g2.cancel() == ['cancel_spin'] and not g2.active


def test_std_from_covariance():
    cov = [0.0] * 36
    cov[0], cov[7], cov[35] = 0.04, 0.09, 0.01
    assert std_from_covariance(cov) == (0.3, 0.1)


def test_old_tight_pose_before_reinit_is_not_found():
    """R6.2: a stale /amcl_pose (wrong but tight) arriving before AMCL spread its guesses."""
    g = GlobalLocalizer()
    g.start(0.0)
    g.on_pose(0.1, 0.05, 0.05)                # old pose, reinit not answered yet
    assert g.tick(3.0) == []
    g.on_reinit_done(3.1, True)
    assert g.tick(6.0) == [] and g.result is None


def test_one_good_sample_then_silence_is_not_found():
    g = GlobalLocalizer()
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_pose(1.0, 0.1, 0.1)
    assert g.tick(4.0) == []                  # no fresh samples: not proven


def test_reinit_failure_or_no_answer():
    g = GlobalLocalizer(reinit_timeout_s=5.0)
    g.start(0.0)
    assert g.on_reinit_done(0.5, False) == ['done_failed']
    g2 = GlobalLocalizer(reinit_timeout_s=5.0)
    g2.start(0.0)
    assert g2.tick(6.0) == ['done_failed']


def _converge(g, t0, n=4):
    for i in range(n):
        g.on_pose(t0 + i, 0.1, 0.1)


def test_tight_covariance_but_scan_off_the_walls_is_mismatch():
    g = GlobalLocalizer(spins=1, settle_s=2.0)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    for i in range(5):
        g.on_pose(1.0 + i, 0.1, 0.1)
        g.on_match(1.0 + i, 0.2)                 # AMCL sure, laser does not fit
        assert 'done_ok' not in g.tick(1.0 + i)
    g.on_spin_done(5.5, True)
    g.on_match(5.5, 0.2)
    assert g.tick(5.5) == ['done_mismatch']


def test_good_match_lets_it_finish_and_no_scan_keeps_old_behaviour():
    for match in (0.8, None):
        g = GlobalLocalizer(spins=1, settle_s=2.0)
        g.start(0.0)
        g.on_reinit_done(0.1, True)
        out = []
        for i in range(4):
            g.on_pose(1.0 + i, 0.1, 0.1)
            g.on_match(1.0 + i, match)
            out += g.tick(1.0 + i)
        assert out == ['cancel_spin', 'done_ok'], match


def test_match_goes_stale_then_unknown():
    g = GlobalLocalizer()
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_match(0.5, 0.1)
    assert g.match_ok(0.6) is None               # no /amcl_pose since the reinit yet
    g.on_pose(0.9, 1.0, 1.0)
    g.on_match(1.0, 0.1)
    assert g.match_ok(2.0) is False
    assert g.match_ok(5.0) is None


def test_nomotion_only_while_settling_after_the_last_turn():
    g = GlobalLocalizer(spins=1, settle_s=2.0, nomotion_s=1.0)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_pose(1.0, 0.1, 0.1)
    assert g.tick(1.0) == []                     # turning: no nomotion
    g.on_spin_done(1.2, True)
    assert g.tick(1.3) == ['nomotion']           # still, good, settling
    assert g.tick(1.8) == []                     # at most every nomotion_s
    g.on_pose(2.2, 0.1, 0.1)
    assert g.tick(2.4) == ['nomotion']
    g.on_pose(3.1, 0.1, 0.1)
    assert g.tick(3.2) == ['done_ok']


def test_blocked_while_converged_does_not_turn_again():
    g = GlobalLocalizer(spins=2, settle_s=2.0)
    g.start(0.0)
    g.on_reinit_done(0.1, True)
    g.on_pose(1.0, 0.1, 0.1)
    assert g.on_spin_done(1.2, False) == []      # sure already: settle instead
    assert g.tick(1.3) == ['nomotion']           # no second /spin into the obstacle
    g.on_match(1.4, 0.2)                         # but the scan does not fit
    assert g.tick(2.5) == ['done_mismatch']
