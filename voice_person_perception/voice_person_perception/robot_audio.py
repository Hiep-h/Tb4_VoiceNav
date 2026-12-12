"""Microphone and speaker on the robot, all the speech work on the laptop (round 25).

Runs on the robot's Raspberry Pi. One file, needs only rclpy + ALSA tools that Ubuntu has
(arecord / aplay; mpg123 for the Google voice). Copy it over, no workspace build on the Pi:

    scripts/robot_audio.sh copy ubuntu@<IP robot>     # on the laptop, once
    bash ~/tb4_audio/robot_audio.sh                   # on the Pi (ssh)

Mic (Pi -> laptop): arecord 16 kHz S16_LE mono, 100 ms packets (3200 bytes, ~32 KB/s)
    on /audio/mic (<ns>/audio/mic), std_msgs/UInt8MultiArray, BEST_EFFORT. Nothing is sent
    while /asr_mute is true or while the robot speaks (no echo, less Wi-Fi).
Speaker (laptop -> Pi): /audio/speaker, std_msgs/UInt8MultiArray, RELIABLE: a whole
    sentence as a WAV (aplay) or MP3 (mpg123) file. Played one after the other, never on
    top of each other; /asr_mute true while playing, false 0.3 s after the last one.

Parameters: mic_device / speaker_device ('auto' = first USB card in arecord -l / aplay -l,
else 'default'; or e.g. plughw:CARD=Device,DEV=0), robot_ns ('' = $ROBOT_NAMESPACE,
'none' = no namespace), mic (true), speaker (true), chunk_ms (100), max_backlog (3).

The laptop side: perception.launch.py / demo.launch.py robot_audio:=true
(asr_node audio_source:=topic, tts_node output:=topic).
"""

from __future__ import annotations

import array
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

RATE = 16000
MIC_TOPIC = 'audio/mic'
SPEAKER_TOPIC = 'audio/speaker'
MUTE_TOPIC = '/asr_mute'
ECHO_TAIL_S = 0.3


# ----- no ROS: testable -----

def topic_name(ns, topic):
    """'robot2', 'audio/mic' -> '/robot2/audio/mic'; '' -> '/audio/mic'."""
    ns = (ns or '').strip('/')
    return f'/{ns}/{topic}' if ns else f'/{topic}'


def resolve_ns(value, env=os.environ):
    """Same rule as robot_ns.resolve (this file must run alone on the Pi)."""
    value = (value or '').strip()
    if value.lower() in ('', 'auto'):
        value = env.get('ROBOT_NAMESPACE', '')
    if value.lower() == 'none':
        return ''
    return value.strip('/')


def usb_device(listing):
    """`arecord -l` / `aplay -l` output -> 'plughw:<card>,<device>' of the first USB card,
    else 'default'."""
    for line in listing.splitlines():
        m = re.match(r'card (\d+): .*?, device (\d+):', line)
        if m and 'usb' in line.lower():
            return f'plughw:{m.group(1)},{m.group(2)}'
    return 'default'


def pick_device(value, kind, run=subprocess.run):
    """value 'auto' -> the USB card from arecord -l (kind 'mic') / aplay -l ('speaker')."""
    if value and value != 'auto':
        return value
    exe = 'arecord' if kind == 'mic' else 'aplay'
    try:
        out = run([exe, '-l'], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 'default'
    return usb_device(out or '')


def audio_kind(data):
    """Bytes of a sound file -> 'wav' | 'mp3' | None."""
    data = bytes(data[:4])
    if data.startswith(b'RIFF'):
        return 'wav'
    if data.startswith(b'ID3') or (len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return 'mp3'
    return None


def play_command(path, kind, device, which=shutil.which):
    if kind == 'wav':
        return ['aplay', '-q', '-D', device, path] if which('aplay') else None
    if kind == 'mp3':
        if which('mpg123'):
            return ['mpg123', '-q'] + ([] if device == 'default' else
                                       ['-o', 'alsa', '-a', device]) + [path]
        return None
    return None


def pcm16_from_bytes(data):
    """S16_LE mono bytes -> numpy int16 array (an odd last byte is dropped)."""
    import numpy as np
    data = bytes(data)
    return np.frombuffer(data[:len(data) // 2 * 2], dtype='<i2').astype(np.int16)


class Player:
    """Plays sound files one after the other, mutes the mic around them (no ROS)."""

    def __init__(self, device='default', on_mute=None, max_backlog=3, log=print,
                 run=subprocess.run, which=shutil.which, tail_s=ECHO_TAIL_S):
        self.device = device
        self.on_mute = on_mute or (lambda muted: None)
        self.max_backlog = max_backlog
        self.log = log
        self.run = run
        self.which = which
        self.tail_s = tail_s
        self.q = queue.Queue()
        self.playing = False
        self._stop = threading.Event()
        self._thread = None

    def add(self, data):
        kind = audio_kind(data)
        if kind is None:
            self.log('Bỏ một gói /audio/speaker: không phải WAV / MP3')
            return False
        while self.q.qsize() >= self.max_backlog:     # old news: drop
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put((kind, bytes(data)))
        return True

    def start(self):
        self._thread = threading.Thread(target=self.loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def loop(self):
        while not self._stop.is_set():
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            self.play_one(*item)

    def play_one(self, kind, data):
        fd, path = tempfile.mkstemp(suffix='.' + kind, prefix='tb4_say_')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            cmd = play_command(path, kind, self.device, self.which)
            if cmd is None:
                self.log('Chưa cài ' + ('aplay (alsa-utils)' if kind == 'wav' else
                                        'mpg123 (sudo apt install mpg123)'))
                return
            if not self.playing:
                self.playing = True
                self.on_mute(True)
            # ~16 KB/s for gTTS mp3, 32 KB/s for 16 kHz wav: a stuck player must not keep
            # the microphone muted forever
            limit = 10.0 + len(data) / 4000.0
            self.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     timeout=limit)
        except subprocess.TimeoutExpired:
            self.log('Loa phát quá lâu, bỏ câu này')
        except OSError as exc:
            self.log(f'Không phát được: {exc}')
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
            if self.playing and self.q.empty():
                time.sleep(self.tail_s)             # room echo
                if self.q.empty():
                    self.playing = False
                    self.on_mute(False)


class MicReader:
    """arecord -> fixed-size packets -> send(bytes), unless muted() (no ROS)."""

    def __init__(self, device, send, muted, chunk_ms=100, log=print, popen=subprocess.Popen):
        self.device = device
        self.send = send
        self.muted = muted
        self.chunk = int(RATE * chunk_ms / 1000) * 2
        self.log = log
        self.popen = popen
        self.proc = None
        self.sent = 0
        self._stop = threading.Event()

    def command(self):
        return ['arecord', '-q', '-D', self.device, '-f', 'S16_LE', '-r', str(RATE),
                '-c', '1', '-t', 'raw']

    def read_once(self):
        """One arecord run until it stops; -> True if it gave any audio."""
        self.proc = self.popen(self.command(), stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        got = False
        try:
            while not self._stop.is_set():
                data = self.proc.stdout.read(self.chunk)
                if not data:
                    break
                got = True
                if not self.muted():
                    self.send(data)
                    self.sent += 1
        finally:
            self.close()
        return got

    def loop(self):
        while not self._stop.is_set():
            try:
                got = self.read_once()
            except OSError as exc:
                self.log(f'Không chạy được arecord: {exc}')
                got = False
            if self._stop.is_set():
                break
            self.log('Mic dừng ' + ('' if got else '(không có tiếng: kiểm tra mic_device, '
                                    'arecord -l) ') + '— thử lại sau 2 s')
            self._stop.wait(2.0)

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        self.close()

    def close(self):
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()


# ----- ROS node -----

def main(args=None):
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    from std_msgs.msg import Bool, UInt8MultiArray

    class RobotAudio(Node):
        def __init__(self):
            super().__init__('robot_audio')
            for name, value in (('mic_device', 'auto'), ('speaker_device', 'auto'),
                                ('robot_ns', ''), ('mic', True), ('speaker', True),
                                ('chunk_ms', 100), ('max_backlog', 3)):
                self.declare_parameter(name, value)
            get = lambda n: self.get_parameter(n).value  # noqa: E731
            ns = resolve_ns(get('robot_ns'))
            log = self.get_logger()
            self._ext_mute = False
            self.mute_pub = self.create_publisher(Bool, MUTE_TOPIC, 10)
            self.create_subscription(Bool, MUTE_TOPIC, self._on_mute, 10)
            self.player = None
            if get('speaker'):
                dev = pick_device(get('speaker_device'), 'speaker')
                self.player = Player(dev, on_mute=self._publish_mute,
                                     max_backlog=int(get('max_backlog')), log=log.warn)
                reliable = QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE)
                self.create_subscription(UInt8MultiArray, topic_name(ns, SPEAKER_TOPIC),
                                         self._on_speaker, reliable)
                self.player.start()
                log.info(f'Loa: {dev}, nghe {topic_name(ns, SPEAKER_TOPIC)}')
            self.mic = None
            if get('mic'):
                dev = pick_device(get('mic_device'), 'mic')
                self.mic_pub = self.create_publisher(
                    UInt8MultiArray, topic_name(ns, MIC_TOPIC), qos_profile_sensor_data)
                self.mic = MicReader(dev, self._send, self._muted,
                                     int(get('chunk_ms')), log=log.warn)
                self.mic.start()
                log.info(f'Mic: {dev} 16 kHz mono -> {topic_name(ns, MIC_TOPIC)}')

        def _publish_mute(self, muted):
            self.mute_pub.publish(Bool(data=bool(muted)))

        def _on_mute(self, msg):
            self._ext_mute = bool(msg.data)

        def _muted(self):
            return self._ext_mute or (self.player is not None and self.player.playing)

        def _send(self, data):
            msg = UInt8MultiArray()
            msg.data = array.array('B', data)     # the fast path of rclpy's uint8[] setter
            self.mic_pub.publish(msg)

        def _on_speaker(self, msg):
            self.get_logger().info(f'Nhận câu nói {len(msg.data) // 1024} KB')
            self.player.add(bytes(msg.data))

        def destroy_node(self):
            if self.mic is not None:
                self.mic.stop()
            if self.player is not None:
                self.player.stop()
            super().destroy_node()

    rclpy.init(args=args)
    node = RobotAudio()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
