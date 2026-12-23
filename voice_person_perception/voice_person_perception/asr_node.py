"""Microphone -> utterance segmentation -> speech-to-text -> /speech_text.

audio_source: mic (the laptop microphone, sounddevice) | topic (round 25: the robot's USB
microphone, 16 kHz S16_LE packets on /audio/mic from robot_audio.py on the Pi) | auto
(round 25B: the robot's when /audio/status says one is plugged in, else the laptop's).
The web changes it while running: /audio/use (auto | robot | laptop).
"""

import json
import os
import queue
import threading
import time

import rclpy
import yaml
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String, UInt8MultiArray

from voice_person_perception import contract, robot_ns
from voice_person_perception.robot_audio import (MIC_TOPIC, STATUS_TOPIC, USE_TOPIC,
                                                 pcm16_from_bytes, robot_side,
                                                 use_from_param)
from voice_person_perception import vocab
from voice_person_perception.asr_backends import FallbackBackend, make_backend
from voice_person_perception.intent_resolver_node import _default_destinations_file
from voice_person_perception.denoise import NoiseProfile, spectral_denoise
from voice_person_perception.vad import (ASR_VAD_DEFAULTS, make_vad, normalize_peak,
                                         resample_to)

TARGET_RATE = 16000


def drain_queue(q):
    """Throw away what is waiting in a queue.Queue; -> how many items."""
    n = 0
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return n
        n += 1


class AsrNode(Node):

    def __init__(self):
        super().__init__('asr_node')
        # backend: google | whisper | vosk. fallback: used only when backend fails
        # (Google without network or quota); '' = no fallback.
        self.declare_parameter('backend', 'google')
        self.declare_parameter('fallback', 'whisper')
        self.declare_parameter('model_path', '')
        self.declare_parameter('whisper_model', 'small')
        self.declare_parameter('language', 'vi')
        self.declare_parameter('device_index', -1)
        self.declare_parameter('audio_source', 'mic')     # mic | topic (robot microphone)
        self.declare_parameter('robot_ns', '')
        self.declare_parameter('min_rms', ASR_VAD_DEFAULTS['min_rms'])
        self.declare_parameter('end_silence_ms', ASR_VAD_DEFAULTS['end_silence_ms'])
        self.declare_parameter('max_utterance_s', ASR_VAD_DEFAULTS['max_utterance_s'])
        # Inside a sentence, sound above threshold * release_ratio still counts as speech.
        self.declare_parameter('release_ratio', ASR_VAD_DEFAULTS['release_ratio'])
        # Audio kept after the last clearly voiced frame (soft final syllables).
        self.declare_parameter('tail_ms', ASR_VAD_DEFAULTS['tail_ms'])
        # Raise quiet sentences to a normal level before recognition.
        self.declare_parameter('normalize_audio', True)
        # Noise handling (off by default; compare with eval_voice before turning on):
        # vad: energy (loudness) or webrtc (WebRTC voice detector + loudness)
        self.declare_parameter('vad', 'energy')
        self.declare_parameter('vad_aggressiveness', 2)
        # vad:=silero (pip install onnxruntime silero-vad): voice probability threshold,
        # model file ('' = the one in the silero-vad package)
        self.declare_parameter('silero_threshold', 0.5)
        self.declare_parameter('silero_model', '')
        # denoise: subtract the background-noise spectrum before recognition
        self.declare_parameter('denoise', False)
        self.declare_parameter('denoise_strength', 1.5)
        # Debug: save every sentence sent to the recogniser as WAV + a log line.
        self.declare_parameter('save_audio_dir', 'none')
        # Bias recognition towards the command vocabulary (see vocab.py).
        self.declare_parameter('destinations_file', '')
        self.declare_parameter('vosk_grammar', False)
        self.declare_parameter('whisper_prompt', False)
        # push_to_talk: listen only after /asr_listen True (button in voice_gui), one
        # sentence at a time; give up after ptt_timeout_s without speech.
        self.declare_parameter('push_to_talk', False)
        # always-on mode: False = start with the microphone off, until the operator turns it
        # on (web button, /asr_listen true)
        self.declare_parameter('mic_on', True)
        # always-on mode: closed while the robot drives, open when it stands (/asr_gate)
        self.declare_parameter('mic_at_station', False)
        self.declare_parameter('ptt_timeout_s', 8.0)
        # With push_to_talk the user may pause longer (the button press says a
        # sentence is coming); pressing again sends the sentence at once.
        self.declare_parameter('ptt_end_silence_ms', 1500)

        get = lambda name: self.get_parameter(name).value  # noqa: E731
        path = (get('destinations_file') if get('destinations_file') not in ('', 'auto')
                else _default_destinations_file())
        with open(path, encoding='utf-8') as f:
            data = yaml.safe_load(f)
        grammar = prompt = None
        if get('vosk_grammar'):
            grammar = vocab.vosk_grammar(data)
            self.get_logger().info(f'Vosk grammar: {len(grammar)} câu mẫu từ {path}')
        if get('whisper_prompt'):
            prompt = vocab.whisper_prompt(data)
            self.get_logger().info(f'Whisper prompt: "{prompt}"')
        backend, fallback = get('backend'), get('fallback')
        log = self.get_logger()

        def on_backup_ready(error):
            if error:
                hint = ''
                if 'model.bin' in str(error) or 'Unable to open' in str(error):
                    # a download cut halfway leaves a broken model in the cache
                    hint = (' File mô hình hỏng (tải dở): xóa thư mục ~/.cache/huggingface/hub/'
                            'models--Systran--faster-whisper-* rồi chạy lại để tải lại.')
                log.error(f'Không nạp được {fallback} dự phòng: {error}. Chỉ dùng {backend}.'
                          + hint)
            else:
                log.info(f'{fallback} dự phòng đã sẵn sàng')

        # The fallback (Whisper downloads ~500 MB the first time) loads in the
        # background, so the main engine is usable at once.
        self._backend = make_backend(
            backend, '' if get('model_path') == 'none' else get('model_path'),
            get('whisper_model'),
            get('language'), TARGET_RATE, grammar=grammar, prompt=prompt,
            hints=vocab.destination_phrases(data), fallback=fallback, lazy_fallback=True,
            on_fallback=lambda exc: log.warn(f'{backend} lỗi ({exc}), thử {fallback}'),
            on_backup_ready=on_backup_ready)
        if isinstance(self._backend, FallbackBackend):
            log.info(f'Đang tải/nạp {fallback} dự phòng ở nền (lần đầu có thể vài phút); '
                     f'{backend} dùng được ngay')
        end_silence = int(get('ptt_end_silence_ms') if get('push_to_talk')
                          else get('end_silence_ms'))
        vad_kwargs = dict(min_rms=float(get('min_rms')), end_silence_ms=end_silence,
                          max_utterance_s=float(get('max_utterance_s')),
                          release_ratio=float(get('release_ratio')), tail_ms=int(get('tail_ms')))
        try:
            self._vad = make_vad(get('vad'), TARGET_RATE,
                                 aggressiveness=int(get('vad_aggressiveness')),
                                 silero_threshold=float(get('silero_threshold')),
                                 silero_model=str(get('silero_model')), **vad_kwargs)
        except (RuntimeError, ValueError) as exc:
            if get('vad') == 'silero':          # round 26: default, may not be installed
                log.warn(f'vad=silero chưa dùng được ({exc}) → dùng energy. Cài: '
                         'pip install onnxruntime silero-vad')
            else:
                log.error(f'Không dùng được vad={get("vad")}: {exc}. Dùng vad=energy.')
            self._vad = make_vad('energy', TARGET_RATE, **vad_kwargs)
        self._denoise = bool(get('denoise'))
        self._denoise_strength = float(get('denoise_strength'))
        self._noise = NoiseProfile(TARGET_RATE, seconds=2.0)
        kind = type(self._vad).__name__.replace('Vad', '').lower()   # what really runs
        log.info(f"Tách câu: {kind}, khử ồn: {'bật' if self._denoise else 'tắt'}")

        self._audio_q = queue.Queue(maxsize=300)
        self._out_q = queue.Queue()
        self._muted = False  # /asr_mute: the robot is speaking
        self._ptt = bool(get('push_to_talk'))
        self._off = not self._ptt and not bool(get('mic_on'))  # turned off by the operator
        self._follow = not self._ptt and bool(get('mic_at_station'))
        self._driving = False  # /asr_gate false: closed until the robot stands
        self._ptt_timeout = float(get('ptt_timeout_s'))
        self._armed_at = None  # push-to-talk: monotonic time the button was pressed
        self._recognizing = False
        self._finish_now = False  # push-to-talk: second press ends the sentence
        self._normalize = bool(get('normalize_audio'))
        self._save_dir = get('save_audio_dir')
        if self._save_dir in ('', 'none'):
            self._save_dir = None
        else:
            self._save_dir = os.path.expanduser(self._save_dir)
            os.makedirs(self._save_dir, exist_ok=True)
            log.info(f'Lưu từng câu vào {self._save_dir} (nghe lại để kiểm tra mic)')
        self._names = (backend, fallback)
        self._capture_rate = TARGET_RATE
        self._stop = threading.Event()
        self._dropped = False

        self._pub = self.create_publisher(String, contract.SPEECH_TEXT_TOPIC, 10)
        self.create_subscription(Bool, contract.ASR_MUTE_TOPIC, self._on_mute, 10)
        self.create_subscription(Bool, contract.ASR_LISTEN_TOPIC, self._on_listen, 10)
        self.create_subscription(Bool, contract.ASR_GATE_TOPIC, self._on_gate, QoSProfile(
            depth=1, reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self._status_pub = self.create_publisher(String, contract.ASR_STATUS_TOPIC, 10)
        self.create_timer(0.05, self._flush)
        self.create_timer(0.1, self._publish_status)

        # round 25B: robot or laptop microphone, switched while running
        self._use = use_from_param(get('audio_source'))
        self._robot_status = None
        self._robot_mic = None              # decided in _route
        self._reset_vad = False
        self._stream = None
        self._stream_failed = False
        self._device_index = int(get('device_index'))
        self._last_packet = None
        ns = robot_ns.resolve(get('robot_ns'))
        topic = robot_ns.name(ns, '/' + MIC_TOPIC)
        self.create_subscription(UInt8MultiArray, topic, self._on_packet,
                                 qos_profile_sensor_data)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, robot_ns.name(ns, '/' + STATUS_TOPIC),
                                 self._on_robot_status, latched)
        self.create_subscription(String, USE_TOPIC, self._on_use, latched)
        self.create_timer(5.0, self._check_packets)
        self.create_timer(0.5, self._route)
        self._route()
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()
        self.get_logger().info(
            f"asr_node sẵn sàng: backend={get('backend')}, "
            f"dự phòng={get('fallback') or 'không'}, "
            + f'nguồn âm thanh {self._use}. '
            + ('Bấm nút trong voice_gui (hoặc /asr_listen true) để nói.' if self._ptt
               else 'Micro đang tắt: bấm "Bật mic" trên web (hoặc /asr_listen true).'
               if self._off else 'Đang nghe...'))

    def _open_stream(self, device_index):
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError('Cài sounddevice: pip install sounddevice') from exc
        device = None if device_index < 0 else device_index
        try:
            self._stream = sd.InputStream(
                samplerate=TARGET_RATE, channels=1, dtype='int16', device=device,
                blocksize=1600, callback=self._on_audio)
        except sd.PortAudioError:
            rate = int(sd.query_devices(device, 'input')['default_samplerate'])
            self.get_logger().warn(f'Mic không hỗ trợ 16 kHz, dùng {rate} Hz và resample')
            self._capture_rate = rate
            self._stream = sd.InputStream(
                samplerate=rate, channels=1, dtype='int16', device=device,
                blocksize=int(rate / 10), callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, indata, frames, time_info, status):
        if self._closed() or self._robot_mic:
            # drop at capture time: audio queued while the robot speaks would otherwise be
            # recognised after unmuting (the robot hearing itself)
            return
        try:
            self._audio_q.put_nowait((indata[:, 0].copy(), self._capture_rate))
        except queue.Full:
            if not self._dropped:
                self._dropped = True
                self.get_logger().warn('Hàng đợi âm thanh đầy, đang bỏ bớt dữ liệu')

    def _on_robot_status(self, msg):
        try:
            status = json.loads(msg.data)
        except ValueError:
            return
        if isinstance(status, dict):
            status['received'] = time.monotonic()
            self._robot_status = status

    def _on_use(self, msg):
        use = use_from_param(msg.data)
        if use != self._use:
            self.get_logger().info(f'Đổi nguồn micro: {use} (từ web)')
            self._use = use
            self._route()

    def _route(self):
        """Robot or laptop microphone now; opens the laptop one the first time it is needed."""
        robot = robot_side(self._use, self._robot_status, time.monotonic(), 'mic')
        if robot != self._robot_mic:
            self._robot_mic = robot
            self._reset_vad = True          # half a sentence from the other mic: drop it
            self.get_logger().info('Nghe bằng ' + ('micro trên robot (/audio/mic)' if robot
                                                   else 'micro laptop'))
        if not robot and self._stream is None and not self._stream_failed:
            try:
                self._open_stream(self._device_index)
            except Exception as exc:  # noqa: BLE001 - no laptop mic: the robot's still works
                self._stream_failed = True
                self.get_logger().error(f'Không mở được micro laptop: {exc}')

    def _on_packet(self, msg):
        """/audio/mic: 100 ms of 16 kHz S16_LE from the robot, same path as the mic."""
        self._last_packet = time.monotonic()
        if self._closed() or not self._robot_mic:
            return
        try:
            self._audio_q.put_nowait((pcm16_from_bytes(msg.data), TARGET_RATE))
        except queue.Full:
            if not self._dropped:
                self._dropped = True
                self.get_logger().warn('Hàng đợi âm thanh đầy, đang bỏ bớt dữ liệu')

    def _check_packets(self):
        if self._closed() or not self._robot_mic:
            return
        if self._last_packet is None or time.monotonic() - self._last_packet > 5.0:
            self.get_logger().warn('Chưa nhận âm thanh từ micro robot: trên Pi đã chạy '
                                   'robot_audio.sh chưa? cùng ROS_DOMAIN_ID / namespace?',
                                   throttle_duration_sec=30.0)

    def _on_mute(self, msg):
        self._muted = bool(msg.data)

    def _on_gate(self, msg):
        if self._follow:
            self._driving = not msg.data

    def _closed(self):
        return self._muted or self._off or self._driving

    def _on_listen(self, msg):
        if msg.data:
            self._armed_at = time.monotonic()
            self._off = False
            self._driving = False  # the operator wants it now: open until the next trip
        elif self._ptt and self._armed_at is not None and self._vad.in_speech:
            self._finish_now = True  # second press while talking: send what was said
        else:
            self._armed_at = None
            # its own flag: the end of a robot sentence (/asr_mute false) must not turn
            # the microphone back on
            self._off = not self._ptt

    def _listening(self):
        if self._closed():
            return False
        if not self._ptt:
            return True
        if self._armed_at is None:
            return False
        if (time.monotonic() - self._armed_at > self._ptt_timeout
                and not self._vad.in_speech):
            self._armed_at = None  # nobody spoke
            return False
        return True

    def state(self):
        if self._recognizing:
            return contract.ASR_RECOGNIZING
        if self._closed():
            return contract.ASR_MUTED
        if not self._listening():
            return contract.ASR_IDLE
        if self._vad.calibrating:
            return contract.ASR_CALIBRATING
        if self._vad.in_speech:
            return contract.ASR_SPEECH
        return contract.ASR_LISTENING

    def _publish_status(self):
        fallback = self._names[1] if self._names[1] not in ('', 'none', self._names[0]) else ''
        ready = getattr(self._backend, 'backup_ready', None) if fallback else None
        failed = bool(getattr(self._backend, 'backup_failed', False)) if fallback else False
        msg = String()
        msg.data = contract.dumps(contract.make_asr_status(
            self.get_clock().now().nanoseconds * 1e-9, self.state(),
            self._vad.last_level, self._vad.threshold, self._names[0], fallback,
            ready, self._ptt, failed, self._off, self._driving))
        self._status_pub.publish(msg)

    def _work(self):
        while not self._stop.is_set():
            if self._reset_vad:
                self._reset_vad = False
                self._vad.clear()
                drain_queue(self._audio_q)     # R25.3: nothing of the other mic left
            if self._finish_now:
                self._finish_now = False
                utterance = self._vad.flush()
                self._armed_at = None
                if utterance is not None:
                    self._recognize(utterance)
            try:
                chunk, rate = self._audio_q.get(timeout=0.1)
            except queue.Empty:
                continue
            # R25.3: each chunk at its own rate (laptop mic 44.1/48 kHz, robot 16 kHz)
            chunk = resample_to(chunk, rate, TARGET_RATE)
            if not self._listening():
                self._vad.clear()
                if not self._closed():
                    # Push-to-talk idle: keep the noise floor fresh; only the quiet frames
                    # go to the denoiser (a person talking nearby is not "noise").
                    self._vad.observe_noise(chunk)
                    self._noise.add(self._vad.background_part(chunk))
                continue
            quiet = not self._vad.in_speech
            utterances = self._vad.feed(chunk)
            if quiet and not self._vad.in_speech and not utterances:
                # background between sentences (always-on): not the first loud frames
                # of a sentence that has not reached start_frames yet
                self._noise.add(self._vad.background_part(chunk))
            for utterance in utterances:
                if self._ptt:
                    self._armed_at = None  # one sentence per button press
                self._recognize(utterance)

    def _recognize(self, utterance):
        started = time.monotonic()
        audio_s = len(utterance) / TARGET_RATE
        if self._denoise and self._noise.seconds() >= 0.25:
            utterance = spectral_denoise(utterance, self._noise.get(),
                                         strength=self._denoise_strength)
        if self._normalize:
            utterance = normalize_peak(utterance)
        self._recognizing = True
        try:
            result = self._backend.transcribe(utterance)
        except Exception as exc:  # keep listening after a bad utterance
            self.get_logger().error(f'Lỗi nhận dạng: {exc}')
            self._save(utterance, f'LỖI: {exc}')
            return
        finally:
            self._recognizing = False
        if result:
            text, conf = result
            engine = getattr(self._backend, 'last_engine', None) or self._names[0]
            self._out_q.put((text, conf, time.monotonic() - started, engine, audio_s))
            self._save(utterance, text)
        else:
            self.get_logger().info(f'Không nghe ra chữ nào ({audio_s:.1f} s âm thanh)')
            self._save(utterance, '(không ra chữ)')

    def _save(self, audio, text):
        if not self._save_dir:
            return
        try:
            import wave
            name = time.strftime('%H%M%S') + f'_{int(time.time() * 1000) % 1000:03d}.wav'
            with wave.open(os.path.join(self._save_dir, name), 'wb') as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(TARGET_RATE)
                w.writeframes(audio.astype('int16').tobytes())
            with open(os.path.join(self._save_dir, 'log.tsv'), 'a', encoding='utf-8') as f:
                f.write(f'{name}\t{len(audio) / TARGET_RATE:.1f}s\t{text}\n')
        except OSError as exc:
            self.get_logger().warn(f'Không lưu được âm thanh: {exc}')

    def _flush(self):
        while True:
            try:
                text, conf, latency, engine, audio_s = self._out_q.get_nowait()
            except queue.Empty:
                return
            stamp = self.get_clock().now().nanoseconds * 1e-9
            via = f', {engine}' if engine else ''
            self.get_logger().info(
                f'Nghe được: "{text}" (conf {conf:.2f}, {latency:.2f}s{via})')
            msg = String()
            msg.data = contract.dumps(contract.make_speech_text(
                stamp, text, conf, latency, engine=engine, audio_s=audio_s))
            self._pub.publish(msg)

    def destroy_node(self):
        self._stop.set()
        stream = getattr(self, '_stream', None)
        if stream is not None:
            stream.stop()
            stream.close()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = AsrNode()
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
