from robot_bringup import robot_check as rc


def test_env_checks_flag_missing_ros_and_localhost_only():
    checks = {c.name: c for c in rc.env_checks({'ROS_LOCALHOST_ONLY': '1'})}
    assert not checks['ROS 2'].ok and not checks['ROS_LOCALHOST_ONLY'].ok
    good = {c.name: c for c in rc.env_checks({'ROS_DISTRO': 'humble', 'ROS_DOMAIN_ID': '7'})}
    assert all(c.ok for c in good.values()) and good['ROS_DOMAIN_ID'].detail == '7'


def test_summarize_counts_only_required_failures():
    text, code = rc.summarize([rc.Check('/scan', True, 'có'),
                               rc.Check('/dock_status', False, 'x', required=False)])
    assert code == 0 and text.endswith('ĐẠT') and '! /dock_status' in text
    text, code = rc.summarize([rc.Check('/map', False, 'không', 'chạy SLAM')])
    assert code == 1 and '→ chạy SLAM' in text and 'CHƯA ĐẠT: 1' in text


def test_main_without_ros_fails_cleanly(monkeypatch, capsys):
    monkeypatch.delenv('ROS_DISTRO', raising=False)
    assert rc.main(['--json']) == 1
    assert '"ok": false' in capsys.readouterr().out


def test_station_checks(tmp_path):
    f = tmp_path / 'dest.yaml'
    f.write_text('destinations:\n'
                 '- {id: A, pose: {x: 1.0, y: 2.0, yaw: 0}}\n'
                 '- {id: B}\n'
                 '- {id: S}\n', encoding='utf-8')
    checks = rc.station_checks(str(f))
    assert [(c.name, c.ok, c.required) for c in checks] == [
        ('Trạm A', True, True), ('Trạm B', False, True), ('Trạm S', False, False)]
    assert checks[0].detail == 'x=1.00 y=2.00'
    _, code = rc.summarize(checks)
    assert code == 1                                   # B has no pose
    assert not rc.station_checks(str(tmp_path / 'none.yaml'))[0].ok
    (tmp_path / 'empty.yaml').write_text('destinations: []\n', encoding='utf-8')
    assert 'không có trạm' in rc.station_checks(str(tmp_path / 'empty.yaml'))[0].detail


def test_battery_low_is_a_warning_only_for_demo():
    low = rc.battery_check(25.0, 'demo')
    assert not low.ok and not low.required
    assert rc.summarize([low])[1] == 0                 # warns, does not fail
    assert rc.battery_check(25.0, 'base').ok
    assert rc.battery_check(80.0, 'demo').ok
    assert rc.battery_check(None, 'demo').ok


def test_wheels_check_flags_locked_wheels():
    class Msg:
        wheels_enabled = False
    c = rc.wheels_check(Msg())
    assert not c.ok and 'KHÓA' in c.detail and 'EStop' in c.hint
    Msg.wheels_enabled = True
    assert rc.wheels_check(Msg()).ok
    assert rc.wheels_check(None).ok and not rc.wheels_check(None).required
