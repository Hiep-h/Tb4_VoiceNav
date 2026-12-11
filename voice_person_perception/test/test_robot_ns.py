import pathlib

from voice_person_perception import robot_ns as ns

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_resolve_takes_parameter_then_environment(monkeypatch):
    monkeypatch.setenv('ROBOT_NAMESPACE', '/robot2')
    assert ns.resolve('') == 'robot2' and ns.resolve('auto') == 'robot2'
    assert ns.resolve('/robot3/') == 'robot3'
    assert ns.resolve('none') == ''               # explicit: no namespace
    monkeypatch.delenv('ROBOT_NAMESPACE')
    assert ns.resolve('') == ''


def test_name_puts_robot_topics_under_the_namespace():
    assert ns.name('robot2', '/scan') == '/robot2/scan'
    assert ns.name('robot2', '/bt_navigator/get_state') == '/robot2/bt_navigator/get_state'
    assert ns.name('robot2', '/robot2/scan') == '/robot2/scan'   # already in it
    assert ns.name('', '/scan') == '/scan'
    assert ns.name('robot2', 'scan') == 'scan'                   # relative: left alone


def test_every_package_has_the_same_copy():
    """mission_manager, navigation_client and robot_bringup each carry robot_ns.py (they
    are installed separately); they must not drift apart."""
    me = (ROOT / 'voice_person_perception' / 'voice_person_perception' / 'robot_ns.py')
    for pkg in ('mission_manager', 'navigation_client', 'robot_bringup'):
        other = ROOT / pkg / pkg / 'robot_ns.py'
        if other.exists():                        # the team repo may hold only some packages
            assert other.read_text() == me.read_text(), pkg
