"""Robot speaks: sentences on /tts/say -> Vietnamese speech on the speaker.

    ros2 run voice_person_perception tts_node                      # Google voice, cached
    ros2 run voice_person_perception tts_node --ros-args -p engine:=espeak   # offline
    ros2 topic pub --once /tts/say std_msgs/String "{data: 'Xin chào'}"

mission_manager publishes what the robot should say (order taken, arrived, please load,
make way...). Run this node on the computer that has the speaker: the laptop, or the
robot's Raspberry Pi with a USB/Bluetooth speaker so the voice comes from the robot.

While speaking it mutes the microphone (/asr_mute), so the robot does not hear itself.

output: speaker (this computer's speaker) | topic (round 25: send the sound file to the
robot on /audio/speaker; robot_audio.py on the Pi plays it on the USB speaker and mutes
the microphone itself) | both | auto (round 25B: the robot's speaker when /audio/status
says one is plugged in, else this one). The web changes it while running (/audio/use);
/tts/say_robot always goes to the robot ("Thử loa robot"). /audio/volume (percent, from the
web) makes the next sentences louder or quieter on either speaker, see loudness.py.

engine: gtts (Google, natural voice, needs internet the first time each sentence is said;
then it is cached in cache_dir) | espeak (espeak-ng, offline, robotic) | auto (gtts, and
espeak when gtts fails). Players tried in order: mpg123, ffplay, paplay/aplay (wav).
"""

from __future__ import annotations

import hashlib
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time

from voice_person_perception.loudness import VOLUME_DEFAULT, apply_volume

PLAYERS_MP3 = (['mpg123', '-q'], ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet'])
PLAYERS_WAV = (['paplay'], ['aplay', '-q'],
               ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet'])


def clean_text(text):
    """Strip JSON wrapper/extra spaces; empty -> ''."""
    text = (text or '').strip()
    if text.startswith('{'):
        try:
            import json
            text = str(json.loads(text).get('text', ''))
        except (ValueError, AttributeError):
            pass
    return ' '.join(text.split())


def cache_path(cache_dir, text, lang='vi', ext='mp3'):
    key = hashlib.sha1(f'{lang}|{text}'.encode('utf-8')).hexdigest()[:20]
    return os.path.join(cache_dir, f'{key}.{ext}')


def pick_player(path, which=shutil.which):
    """Command to play `path`, or None if no player is installed."""
    players = PLAYERS_MP3 if path.endswith('.mp3') else PLAYERS_WAV
    for cmd in players:
        if which(cmd[0]):
            return cmd + [path]
    return None


def synth_gtts(text, path, lang='vi'):
    from gtts import gTTS
    tmp = path + '.part'
    gTTS(text, lang=lang).save(tmp)
    os.replace(tmp, path)


def synth_espeak(text, path, lang='vi', speed=150):
    exe = shutil.which('espeak-ng') or shutil.which('espeak')
    if exe is None:
        raise RuntimeError('Chưa cài espeak-ng (sudo apt install espeak-ng)')
    tmp = path + '.part.wav'                 # atomic: a killed espeak leaves no bad cache
    subprocess.run([exe, '-v', lang, '-s', str(speed), '-w', tmp, text], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    os.replace(tmp, path)


class Speaker:
    """Turns text into a cached audio file and plays it (no ROS)."""

    def __init__(self, engine='auto', lang='vi', cache_dir='~/.cache/tb4_tts', log=print):
        if engine not in ('auto', 'gtts', 'espeak'):
            raise ValueError('engine phải là auto, gtts hoặc espeak')
        self.engine = engine
        self.lang = lang
        self.cache_dir = os.path.expanduser(cache_dir)
        os.makedirs(self.cache_dir, exist_ok=True)
        self.log = log
        self.clock = time.monotonic
        self.volume = VOLUME_DEFAULT
        self._gtts_off_until = 0.0     # after a network error, skip gTTS for a while

    GTTS_RETRY_S = 60.0

    def audio_file(self, text):
        """Path of the audio for `text`, making it if needed."""
        mp3 = cache_path(self.cache_dir, text, self.lang, 'mp3')
        wav = cache_path(self.cache_dir, text, self.lang, 'wav')
        ok = lambda p: os.path.isfile(p) and os.path.getsize(p) > 0  # noqa: E731
        if self.engine == 'espeak':                 # asked for espeak: never the gTTS voice
            if not ok(wav):
                synth_espeak(text, wav, self.lang)
            return wav
        if ok(mp3):
            return mp3
        if self.engine in ('auto', 'gtts') and self.clock() >= self._gtts_off_until:
            try:
                synth_gtts(text, mp3, self.lang)   # also replaces an espeak stand-in
                return mp3
            except Exception as exc:  # no internet, gtts not installed...
                if self.engine == 'gtts':
                    raise
                self._gtts_off_until = self.clock() + self.GTTS_RETRY_S
                self.log(f'gTTS lỗi ({exc}), dùng espeak {self.GTTS_RETRY_S:.0f} s')
        if self.engine == 'gtts':
            raise RuntimeError('gTTS đang lỗi mạng')
        if not ok(wav):
            synth_espeak(text, wav, self.lang)
        return wav

    def sound(self, path):
        """The sound file at the chosen volume (WAV or MP3, as cached)."""
        with open(path, 'rb') as f:
            return apply_volume(f.read(), self.volume)

    def play(self, path, text=''):
        if self.volume == VOLUME_DEFAULT:
            return self._play(path, text)
        with tempfile.TemporaryDirectory(prefix='tb4_say_') as tmp:   # the cache stays as is
            louder = os.path.join(tmp, os.path.basename(path))
            with open(louder, 'wb') as f:
                f.write(self.sound(path))
            self._play(louder, text)

    def _play(self, path, text):
        cmd = pick_player(path)
        if cmd is None:
            raise RuntimeError('Không có trình phát âm thanh (sudo apt install mpg123)')
        # a stuck player must not keep the microphone muted forever
        limit = 10.0 + 0.3 * len(text)
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=limit)

    def say(self, text):
        self.play(self.audio_file(text), text)


OUTPUTS = ('speaker', 'topic', 'both', 'auto')


def output_use(value):
    """output parameter / web choice -> auto | robot | laptop | both."""
    value = str(value or '').strip().lower()
    if value == 'both':
        return 'both'
    from voice_person_perception.robot_audio import use_from_param
    return use_from_param(value)


def speakers_for(use, status, now, force_robot=False):
    """Where a sentence is played: {'robot'}, {'laptop'} or both."""
    if force_robot:
        return {'robot'}
    if use == 'both':
        return {'robot', 'laptop'}
    from voice_person_perception.robot_audio import robot_side
    return {'robot'} if robot_side(use, status, now, 'speaker') else {'laptop'}


def main(args=None):
    import rclpy
    from rclpy.node import Node
    import array

    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.qos import DurabilityPolicy
    from std_msgs.msg import Bool, Int32, String, UInt8MultiArray

    from voice_person_perception import robot_ns
    from voice_person_perception.robot_audio import (SAY_ROBOT_TOPIC, SPEAKER_TOPIC,
                                                     STATUS_TOPIC, USE_TOPIC,
                                                     VOLUME_TOPIC)

    class TtsNode(Node):
        def __init__(self):
            super().__init__('tts_node')
            self.declare_parameter('engine', 'auto')
            self.declare_parameter('lang', 'vi')
            self.declare_parameter('cache_dir', '~/.cache/tb4_tts')
            self.declare_parameter('mute_asr', True)
            self.declare_parameter('max_backlog', 3)
            self.declare_parameter('output', 'speaker')
            self.declare_parameter('robot_ns', '')
            get = lambda n: self.get_parameter(n).value  # noqa: E731
            self.use = output_use(get('output'))
            self.robot_status = None
            ns = robot_ns.resolve(get('robot_ns'))
            topic = robot_ns.name(ns, '/' + SPEAKER_TOPIC)
            self.audio_pub = self.create_publisher(
                UInt8MultiArray, topic,
                QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE))
            latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                 durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(String, robot_ns.name(ns, '/' + STATUS_TOPIC),
                                     self._on_status, latched)
            self.create_subscription(String, USE_TOPIC, self._on_use, latched)
            self.speaker = Speaker(get('engine'), get('lang'), get('cache_dir'),
                                   log=self.get_logger().warn)
            self.create_subscription(Int32, VOLUME_TOPIC, self._on_volume, latched)
            self.mute = bool(get('mute_asr'))
            self.max_backlog = int(get('max_backlog'))
            self.mute_pub = self.create_publisher(Bool, '/asr_mute', 10)
            self.q = queue.Queue()
            self.create_subscription(String, '/tts/say', self._on_say, 10)
            self.create_subscription(String, SAY_ROBOT_TOPIC,
                                     lambda m: self._on_say(m, robot=True), 10)
            threading.Thread(target=self._worker, daemon=True).start()
            self.get_logger().info(f"Đọc /tts/say bằng {get('engine')}, loa: {self.use} "
                                   f'(robot: {topic}); cache {self.speaker.cache_dir}')

        def _on_status(self, msg):
            import json
            try:
                status = json.loads(msg.data)
            except ValueError:
                return
            if isinstance(status, dict):
                status['received'] = time.monotonic()
                self.robot_status = status

        def _on_use(self, msg):
            use = output_use(msg.data)
            if use != self.use:
                self.get_logger().info(f'Đổi loa: {use} (từ web)')
                self.use = use

        def _on_volume(self, msg):
            if msg.data != self.speaker.volume:
                self.get_logger().info(f'Âm lượng: {msg.data}% (từ web)')
                self.speaker.volume = msg.data

        def _on_say(self, msg, robot=False):
            text = clean_text(msg.data)
            if not text:
                return
            while self.q.qsize() >= self.max_backlog:   # old news: drop
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    break
            self.q.put((text, robot))

        def _worker(self):
            while True:
                text, force = self.q.get()
                local = False
                try:
                    if self.speaker.volume <= 0:
                        self.get_logger().info(f'Loa đang tắt (âm lượng 0), không nói: {text}')
                        continue
                    # make the audio first (gTTS may wait on the network): the robot must
                    # keep hearing "dừng lại" meanwhile; mute only while it really speaks
                    path = self.speaker.audio_file(text)
                    where = speakers_for(self.use, self.robot_status, time.monotonic(), force)
                    if 'robot' in where:
                        # the robot plays it and mutes its own microphone (robot_audio.py)
                        self.audio_pub.publish(UInt8MultiArray(
                            data=array.array('B', self.speaker.sound(path))))
                        self.get_logger().info(f'Nói (loa robot): {text}')
                    if 'laptop' in where:
                        local = True
                        if self.mute:
                            self.mute_pub.publish(Bool(data=True))
                        self.get_logger().info(f'Nói: {text}')
                        self.speaker.play(path, text)
                except Exception as exc:
                    self.get_logger().error(f'Không nói được "{text}": {exc}')
                finally:
                    if self.mute and local and self.q.empty():
                        time.sleep(0.3)     # room echo
                        self.mute_pub.publish(Bool(data=False))

    rclpy.init(args=args)
    node = TtsNode()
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
