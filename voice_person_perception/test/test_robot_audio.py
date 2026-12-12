"""Round 25: microphone / speaker on the robot, speech work on the laptop."""

import io
import subprocess
import threading
import time

import numpy as np

from voice_person_perception import robot_audio as ra
from voice_person_perception import tts_node as t
from voice_person_perception.vad import ASR_VAD_DEFAULTS, make_vad


def ra_vad_defaults():
    return dict(ASR_VAD_DEFAULTS)


ARECORD_L = """**** List of CAPTURE Hardware Devices ****
card 0: Headphones [bcm2835 Headphones], device 0: bcm2835 Headphones [bcm2835 Headphones]
card 2: Device [USB PnP Sound Device], device 0: USB Audio [USB Audio]
"""


def test_topic_names_and_namespace():
    assert ra.topic_name('', ra.MIC_TOPIC) == '/audio/mic'
    assert ra.topic_name('/robot2', ra.SPEAKER_TOPIC) == '/robot2/audio/speaker'
    assert ra.resolve_ns('', {'ROBOT_NAMESPACE': 'robot2'}) == 'robot2'
    assert ra.resolve_ns('none', {'ROBOT_NAMESPACE': 'robot2'}) == ''
    assert ra.resolve_ns('/r1', {}) == 'r1'


def test_usb_card_is_picked():
    assert ra.usb_device(ARECORD_L) == 'plughw:2,0'
    assert ra.usb_device('card 0: Headphones [bcm2835], device 0: x [y]') is None
    assert ra.pick_device('plughw:1,0', 'mic') == 'plughw:1,0'

    def run(cmd, **kw):
        assert cmd == ['aplay', '-l']
        return subprocess.CompletedProcess(cmd, 0, stdout=ARECORD_L)
    assert ra.pick_device('auto', 'speaker', run=run) == 'plughw:2,0'

    def broken(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    assert ra.pick_device('auto', 'mic', run=broken) is None
    assert ra.pick_device('default', 'mic', run=broken) == 'default'


def test_audio_kind_and_player_command():
    assert ra.audio_kind(b'RIFF....WAVE') == 'wav'
    assert ra.audio_kind(b'ID3\x04') == 'mp3'
    assert ra.audio_kind(b'\xff\xf3\x84') == 'mp3'
    assert ra.audio_kind(b'hello') is None
    have = lambda name: '/usr/bin/' + name  # noqa: E731
    assert ra.play_command('/t.wav', 'wav', 'plughw:2,0', have) == \
        ['aplay', '-q', '-D', 'plughw:2,0', '/t.wav']
    assert ra.play_command('/t.mp3', 'mp3', 'plughw:2,0', have) == \
        ['mpg123', '-q', '-o', 'alsa', '-a', 'plughw:2,0', '/t.mp3']
    assert ra.play_command('/t.mp3', 'mp3', 'default', have) == ['mpg123', '-q', '/t.mp3']
    assert ra.play_command('/t.mp3', 'mp3', 'default', lambda n: None) is None


def test_pcm_packets_round_trip():
    tone = (8000 * np.sin(np.arange(1600) / 5)).astype(np.int16)
    data = tone.astype('<i2').tobytes()
    assert len(data) == 3200                                 # 100 ms at 16 kHz
    assert np.array_equal(ra.pcm16_from_bytes(data), tone)
    assert len(ra.pcm16_from_bytes(data + b'\x01')) == 1600   # odd byte dropped


def test_robot_packets_go_through_the_vad():
    """asr_node audio_source:=topic feeds these arrays into the same VAD as the mic."""
    vad = make_vad('energy', 16000, **dict(ra_vad_defaults(), end_silence_ms=300))
    rng = np.random.default_rng(0)
    quiet = lambda: (rng.normal(0, 20, 1600)).astype('<i2').tobytes()  # noqa: E731
    loud = lambda: (6000 * np.sin(np.arange(1600) / 3)).astype('<i2').tobytes()  # noqa: E731
    packets = [quiet() for _ in range(15)] + [loud() for _ in range(8)] + \
        [quiet() for _ in range(8)]
    got = [u for p in packets for u in vad.feed(ra.pcm16_from_bytes(p))]
    assert len(got) == 1 and 0.6 <= len(got[0]) / 16000 <= 1.4


class FakeProc:
    def __init__(self, data):
        self.stdout = io.BytesIO(data)

    def poll(self):
        return 0


def test_mic_reader_sends_fixed_packets_and_stays_quiet_when_muted():
    sent = []
    muted = {'on': False}
    raw = bytes(range(256)) * 50                             # 12800 bytes = 4 packets
    calls = []

    def popen(cmd, **kw):
        calls.append(cmd)
        return FakeProc(raw)
    mic = ra.MicReader('plughw:2,0', sent.append, lambda: muted['on'], popen=popen)
    assert mic.read_once()
    assert calls[0][:4] == ['arecord', '-q', '-D', 'plughw:2,0']
    assert '16000' in calls[0] and 'S16_LE' in calls[0]
    assert [len(p) for p in sent] == [3200] * 4
    muted['on'] = True
    sent.clear()
    mic.read_once()
    assert sent == []


def test_player_plays_one_after_another_and_mutes_around():
    events = []
    lock = threading.Lock()
    active = {'n': 0, 'max': 0}

    def run(cmd, **kw):
        with lock:
            active['n'] += 1
            active['max'] = max(active['max'], active['n'])
        events.append(('play', cmd[0]))
        time.sleep(0.05)
        with lock:
            active['n'] -= 1
    player = ra.Player('plughw:2,0', on_mute=lambda m: events.append(('mute', m)),
                       run=run, which=lambda n: n, tail_s=0.05, log=lambda m: None)
    assert player.add(b'RIFF' + b'\0' * 100)
    assert player.add(b'ID3\x04' + b'\0' * 100)
    assert not player.add(b'nope')
    player.start()
    deadline = time.time() + 3
    while time.time() < deadline and ('mute', False) not in events:
        time.sleep(0.02)
    player.stop()
    assert active['max'] == 1                                # never on top of each other
    assert events == [('mute', True), ('play', 'aplay'), ('play', 'mpg123'),
                      ('mute', False)]                       # one mute around both


def test_player_drops_old_sentences():
    player = ra.Player(max_backlog=2, log=lambda m: None)
    for i in range(5):
        player.add(b'RIFF' + bytes([i]))
    assert player.q.qsize() == 2
    assert player.q.get()[1][4] == 3


def test_tts_topic_sends_the_cached_file(tmp_path):
    sp = t.Speaker('auto', cache_dir=str(tmp_path), log=lambda m: None)
    path = t.cache_path(str(tmp_path), 'Xin chào')
    open(path, 'wb').write(b'ID3\x04fake mp3')
    data = t.audio_bytes(sp.audio_file('Xin chào'))
    assert ra.audio_kind(data) == 'mp3' and data.endswith(b'fake mp3')
    assert 'auto' in t.OUTPUTS


def test_unplugged_mic_waits_quietly_and_picks_up_a_new_card():
    """R25.1: the device is looked up again before each arecord run."""
    logs, cmds = [], []
    cards = iter([None, None, 'plughw:3,0'])
    mic = None

    def popen(cmd, **kw):
        cmds.append(cmd)
        mic._stop.set()
        return FakeProc(b'\0' * 3200)
    mic = ra.MicReader(lambda: next(cards), lambda d: None, lambda: False,
                       log=logs.append, popen=popen)
    mic._stop.wait = lambda s: None                         # no real 2 s sleeps
    mic.loop()
    assert cmds and cmds[0][3] == 'plughw:3,0'
    assert sum('Chưa cắm micro' in m for m in logs) == 1    # said once, not every 2 s


def test_player_without_a_speaker_drops_quietly_and_never_mutes():
    events, logs = [], []
    device = {'now': None}
    player = ra.Player(lambda: device['now'], on_mute=lambda m: events.append(m),
                       run=lambda cmd, **kw: events.append(cmd[0]), which=lambda n: n,
                       tail_s=0, log=logs.append)
    player.play_one('wav', b'RIFF')
    player.play_one('wav', b'RIFF')
    assert events == [] and len(logs) == 1
    device['now'] = 'plughw:4,0'                            # plugged in: played at once
    player.play_one('wav', b'RIFF')
    assert events == [True, 'aplay', False]


def test_status_and_which_side_is_used():
    msg = __import__('json').loads(ra.status_message('plughw:2,0', None, 5.0))
    assert msg['connected'] and msg['speaker'] is None
    now = 100.0
    fresh = dict(msg, received=99.0)
    old = dict(msg, received=90.0)
    assert ra.robot_side('auto', fresh, now, 'mic')
    assert not ra.robot_side('auto', fresh, now, 'speaker')    # no USB speaker
    assert not ra.robot_side('auto', old, now, 'mic')          # Pi stopped sending
    assert not ra.robot_side('auto', None, now, 'mic')
    assert ra.robot_side('robot', None, now, 'mic')
    assert not ra.robot_side('laptop', fresh, now, 'mic')
    assert [ra.use_from_param(v) for v in ('mic', 'topic', 'auto', 'true', 'false')] == \
        ['laptop', 'robot', 'auto', 'robot', 'laptop']


def test_tts_speakers_follow_the_web_choice():
    st = {'speaker': 'plughw:2,0', 'received': 99.0}
    assert t.speakers_for('auto', st, 100.0) == {'robot'}
    assert t.speakers_for('auto', None, 100.0) == {'laptop'}
    assert t.speakers_for('laptop', st, 100.0) == {'laptop'}
    assert t.speakers_for('both', None, 100.0) == {'robot', 'laptop'}
    assert t.speakers_for('laptop', None, 100.0, force_robot=True) == {'robot'}
    assert t.output_use('speaker') == 'laptop' and t.output_use('topic') == 'robot'
