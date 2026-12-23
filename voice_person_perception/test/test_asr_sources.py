"""R25.3: robot (16 kHz) and laptop (44.1 / 48 kHz) chunks keep their own sample rate."""

import importlib
import queue
import sys
import types

import numpy as np


def load_asr(monkeypatch):
    names = {'rclpy': ['init', 'ok', 'shutdown', 'spin'], 'rclpy.node': ['Node'],
             'rclpy.qos': ['DurabilityPolicy', 'QoSProfile', 'ReliabilityPolicy',
                           'qos_profile_sensor_data'],
             'std_msgs': [], 'std_msgs.msg': ['Bool', 'String', 'UInt8MultiArray']}
    for name, attrs in names.items():
        if name in sys.modules and all(hasattr(sys.modules[name], a) for a in attrs):
            continue
        mod = types.ModuleType(name)
        for a in attrs:
            setattr(mod, a, object)
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, 'voice_person_perception.asr_node', raising=False)
    return importlib.import_module('voice_person_perception.asr_node')


class Msg:
    def __init__(self, data):
        self.data = data


def node(asr, robot_mic, laptop_rate):
    n = asr.AsrNode.__new__(asr.AsrNode)
    n._audio_q = queue.Queue(maxsize=300)
    n._muted = n._off = n._ptt = n._driving = False
    n._follow = True
    n._armed_at = None
    n._recognizing = False
    n._robot_mic = robot_mic
    n._capture_rate = laptop_rate
    n._dropped = False
    n._last_packet = None
    return n


def test_each_chunk_carries_its_rate(monkeypatch):
    asr = load_asr(monkeypatch)
    n = node(asr, robot_mic=True, laptop_rate=48000)            # laptop mic opened earlier
    pcm = (np.arange(1600) % 100).astype('<i2').tobytes()
    n._on_packet(Msg(pcm))
    chunk, rate = n._audio_q.get_nowait()
    assert rate == asr.TARGET_RATE and len(chunk) == 1600       # robot: not squeezed 3x
    assert len(asr.resample_to(chunk, rate, asr.TARGET_RATE)) == 1600
    n._robot_mic = False
    n._on_audio(np.zeros((4800, 1), np.int16), 4800, None, None)
    chunk, rate = n._audio_q.get_nowait()
    assert rate == 48000
    assert len(asr.resample_to(chunk, rate, asr.TARGET_RATE)) == 1600


def test_switching_drops_the_other_mics_leftovers(monkeypatch):
    asr = load_asr(monkeypatch)
    q = queue.Queue()
    for i in range(5):
        q.put((np.zeros(10, np.int16), 48000))
    assert asr.drain_queue(q) == 5 and q.empty()


def test_mic_turned_off_stays_off_after_the_robot_speaks(monkeypatch):
    asr = load_asr(monkeypatch)
    n = node(asr, robot_mic=True, laptop_rate=16000)
    pcm = np.zeros(1600, '<i2').tobytes()
    n._on_listen(Msg(False))                    # "Tắt mic" on the web
    for speaking in (True, False):              # tts_node around one sentence
        n._on_mute(Msg(speaking))
    n._on_packet(Msg(pcm))
    assert n.state() == asr.contract.ASR_MUTED
    assert not n._listening() and n._audio_q.empty()
    n._on_listen(Msg(True))
    n._on_packet(Msg(pcm))
    assert n._listening() and n._audio_q.qsize() == 1
    n._on_mute(Msg(True))                       # turned on: still deaf while the robot speaks
    n._on_listen(Msg(True))
    assert not n._listening()


def test_push_to_talk_cancel_does_not_turn_the_mic_off(monkeypatch):
    asr = load_asr(monkeypatch)
    n = node(asr, robot_mic=True, laptop_rate=16000)
    n._ptt = True
    n._on_listen(Msg(False))
    assert n.state() == asr.contract.ASR_IDLE


def test_mic_closed_while_driving_and_open_at_the_station(monkeypatch):
    asr = load_asr(monkeypatch)
    n = node(asr, robot_mic=True, laptop_rate=16000)
    n._on_gate(Msg(False))
    assert n.state() == asr.contract.ASR_MUTED and not n._listening()
    n._on_mute(Msg(True))
    n._on_mute(Msg(False))                      # "tôi đang đến trạm B" said on the way
    assert not n._listening()
    n._on_gate(Msg(True))
    assert n._listening()
    n._on_gate(Msg(False))
    n._on_listen(Msg(True))                     # "Bật mic" on the web while it drives
    assert n._listening()
    n._on_gate(Msg(True))
    n._on_gate(Msg(False))
    assert not n._listening()                   # the next trip closes it again
    n._on_listen(Msg(False))
    n._on_gate(Msg(True))
    assert not n._listening()                   # "Tắt mic" holds at the station too


def test_gate_is_ignored_without_mic_at_station(monkeypatch):
    asr = load_asr(monkeypatch)
    n = node(asr, robot_mic=True, laptop_rate=16000)
    n._follow = False
    n._on_gate(Msg(False))
    assert n._listening()
