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
