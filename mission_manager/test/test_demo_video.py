"""The run of the demo video on the real robot (25/12/2026): the same steps have to give the
same sentences (only: the robot now goes back to the dock by itself), and
scripts/chay_robot.sh has to switch on what was used there."""

import os
import pathlib
import subprocess

import pytest

from mission_manager import core as c
from mission_manager.core import Actor, MissionCore

# at the root of the repo: next to the package here, one level higher in the team repo
SCRIPT = next((d / 'scripts' / 'chay_robot.sh' for d in pathlib.Path(__file__).resolve().parents
               if (d / 'scripts' / 'chay_robot.sh').is_file()), None)
CLOUD = Actor('web khách', c.SYSTEM, 'CLOUD')
HMI = Actor('nút trên robot', c.SYSTEM, 'HMI')
GESTURE = Actor('cử chỉ tay', c.SYSTEM, 'GESTURE')


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_same_sentences_as_in_the_video():
    clock = Clock()
    mm = MissionCore({'A': True, 'C': True, 'D': True, 'S': True}, clock=clock, session='t',
                     dock_station='S', voice_policy='voice', verify_recipient=True,
                     inspect_item=True, camera_on_demand=True, complete_on_verify=True,
                     dock_after_delivery=True)

    def said():
        out, mm.speech[:] = list(mm.speech), []
        return out

    def person(distance, approaching=False):
        mm.on_persons({'healthy': True, 'persons': [] if distance is None else [
            {'distance_m': distance, 'bearing_deg': 0.0, 'approaching': approaching}]})

    def arrive():
        mm.on_nav_status({'request_id': mm.nav['request_id'], 'state': 'SUCCEEDED'})

    def check(found):
        assert mm.handle({'intent': 'INSPECT_ITEM'}, HMI)['decision'] == c.ACCEPTED
        assert said() == ['Mời đưa hàng trước camera.']
        mm.on_item_check({'request_id': mm.inspection['request_id'], 'ok': not found,
                          'found': [{'name': n} for n in found]})
        return said()

    mm.handle({'intent': 'CREATE_DELIVERY', 'source_station': 'D', 'destination_station': 'C',
               'recipient': 'Đức'}, CLOUD)
    order = mm.orders[mm.active]
    assert said() == ['Đã nhận đơn từ trạm D tới trạm C cho Đức. Robot đi tới trạm D.']

    person(1.19, approaching=True)
    assert order.state == c.BLOCKED and said() == ['Xin nhường đường cho robot.']
    for _ in range(4):
        clock.t += 1
        person(None)
    assert order.state == c.TO_PICKUP and said() == ['Cảm ơn bạn.']

    arrive()
    assert said() == ['Đã tới trạm D. Mời bấm nút 3 rồi đưa hàng trước camera để kiểm tra.']
    for thing in ('pin', 'bật lửa'):
        assert check([thing]) == [
            f'Phát hiện vật không được phép giao: {thing}. Robot từ chối nhận hàng.']
    assert check([]) == ['Hàng hợp lệ. Mời bỏ hàng lên khay rồi bấm nút 4 rồi giơ ngón cái.']
    mm.handle({'intent': 'CAMERA_ON'}, HMI)
    assert said() == ['Mời giơ ngón cái trước camera để xác nhận.']
    assert mm.handle({'intent': 'CONFIRM_LOADED'}, GESTURE)['decision'] == c.ACCEPTED
    said()

    arrive()
    assert said() == ['Đã tới trạm C. Mời Đức đưa mã QR của đơn trước camera robot, '
                      'hoặc đọc mã PIN.']
    mm.handle_voice({'request_id': 'v1', 'intent': 'VERIFY_PIN', 'pin': order.pin,
                     'text': f'Mã {order.pin}'})
    assert order.state == c.COMPLETED
    # in the video it stayed at C; Hiệp wants it to go back to the dock (25/12/2026)
    assert said() == ['Xác thực thành công. Mời lấy hàng, robot sẽ về sạc sau 10 giây.']
    mm.tick()
    assert mm.power['task'] is None
    clock.t += 11
    mm.tick()
    assert mm.power['task'] == 'TO_DOCK'


@pytest.mark.skipif(SCRIPT is None, reason='scripts/ is not next to the package')
def test_script_switches_on_what_the_video_shows(tmp_path):
    (tmp_path / 'map.yaml').write_text('')
    env = dict(os.environ, DRY='1', HOME=str(tmp_path), MAP=str(tmp_path / 'map.yaml'),
               DEST=str(tmp_path / 'map.yaml'))
    out = subprocess.run(['bash', str(SCRIPT), 'inspect:=false'], env=env,
                         capture_output=True, text=True, check=True).stdout.split()
    for arg in ('inspect:=true', 'verify:=true', 'gesture:=true',
                'robot_audio:=robot', 'voice_policy:=voice'):
        assert arg in out, arg
    # what the user adds comes last, so it wins
    assert out[-1] == 'inspect:=false'
