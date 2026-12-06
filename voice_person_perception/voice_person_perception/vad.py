"""Utterance segmenters (energy, WebRTC) and audio helpers (no ROS)."""

from __future__ import annotations

from collections import deque

import numpy as np


def rms(frame):
    return float(np.sqrt(np.mean(frame.astype(np.float64) ** 2))) if len(frame) else 0.0


def resample_to(audio, src_rate, dst_rate):
    """Resample int16 mono audio. Uses scipy when available, else linear."""
    if src_rate == dst_rate or len(audio) == 0:
        return audio
    try:
        from math import gcd

        from scipy.signal import resample_poly
        g = gcd(src_rate, dst_rate)
        out = resample_poly(audio.astype(np.float64), dst_rate // g, src_rate // g)
    except ImportError:
        n_out = int(len(audio) * dst_rate / src_rate)
        out = np.interp(np.linspace(0, len(audio) - 1, n_out),
                        np.arange(len(audio)), audio.astype(np.float64))
    return np.clip(np.rint(out), -32768, 32767).astype(np.int16)


# Settings shared by asr_node and eval_voice, so recordings are cut the same way offline
# as on the robot (asr_node declares its ROS parameters from these).
ASR_VAD_DEFAULTS = dict(min_rms=250.0, end_silence_ms=700, max_utterance_s=10.0,
                        release_ratio=0.6, tail_ms=600)


class EnergyVad:
    """Collects speech between silences into complete utterances.

    The speech threshold follows the noise floor, so it adapts to fan noise or a quiet
    room without hand tuning. The noise floor is a low percentile (noise_percentile)
    of the frame levels of the last noise_window_s seconds, speech or not: people
    pause between words, so the low levels are the background. Walking into a louder
    corridor raises it within ~noise_window_s instead of reading the new noise as one
    endless sentence (the old "update only during silence" floor could never rise).
    """

    def __init__(self, sample_rate=16000, frame_ms=30, min_rms=250.0,
                 noise_ratio=3.0, start_ms=90, end_silence_ms=700,
                 min_utterance_ms=300, max_utterance_s=6.0, preroll_ms=300,
                 calibration_ms=450, release_ratio=1.0, tail_ms=150,
                 noise_window_s=4.0, noise_percentile=15.0, background_ratio=1.5):
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_len = int(sample_rate * frame_ms / 1000)
        self.noise_percentile = noise_percentile
        # a frame up to background_ratio x the floor counts as background (for the
        # denoiser's noise sample); speech starts at noise_ratio x the floor
        self.background_ratio = background_ratio
        self._levels = deque(maxlen=max(1, int(noise_window_s * 1000 // frame_ms)))
        self.min_rms = min_rms
        self.noise_ratio = noise_ratio
        # Inside an utterance, a frame still counts as speech above
        # threshold * release_ratio, so soft syllables do not end the sentence.
        self.release_ratio = release_ratio
        # Audio kept after the last loud frame. Soft endings ("sạc", "khách")
        # can sit below the threshold and must not be trimmed as silence.
        self.tail_frames = max(0, tail_ms // frame_ms)
        self.start_frames = max(1, start_ms // frame_ms)
        self.end_frames = max(1, end_silence_ms // frame_ms)
        self.min_frames = max(1, min_utterance_ms // frame_ms)
        self.max_frames = int(max_utterance_s * 1000 // frame_ms)
        self.calibration_frames = max(1, calibration_ms // frame_ms)
        self._preroll = deque(maxlen=max(1, preroll_ms // frame_ms))
        self._tail = np.zeros(0, dtype=np.int16)
        self.reset()

    def reset(self):
        self._noise_floor = None
        self._levels.clear()
        self._calibrating = self.calibration_frames
        self.last_level = 0.0
        self._voiced = 0
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._frames = []
        self._preroll.clear()
        self._tail = np.zeros(0, dtype=np.int16)

    def clear(self):
        """Drop any half-collected utterance but keep the measured noise floor."""
        self._voiced = 0
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._frames = []
        self._preroll.clear()
        self._tail = np.zeros(0, dtype=np.int16)

    def _track(self, level):
        """Add a frame level to the shared history and update the noise floor."""
        self._levels.append(level)
        self._noise_floor = float(np.percentile(self._levels, self.noise_percentile))

    def observe_noise(self, chunk):
        """Update the noise floor from audio while not listening (push-to-talk idle).
        Same history as feed(), so the threshold is continuous when the button is
        pressed. People talking nearby do not raise it: they sit above the percentile."""
        data = chunk.astype(np.int16)
        for i in range(len(data) // self.frame_len):
            level = rms(data[i * self.frame_len:(i + 1) * self.frame_len])
            self.last_level = level
            if self._calibrating > 0:
                self._calibrating -= 1
            self._track(level)

    @property
    def background_limit(self):
        """Frames at or below this level are background, not speech."""
        floor = self._noise_floor if self._noise_floor is not None else 0.0
        return max(self.min_rms, floor * self.background_ratio)

    def background_part(self, chunk):
        """The frames of `chunk` that are background noise (int16), for the denoiser's
        noise sample. A voice nearby (louder) is left out, so it is not learnt as
        "noise" and then subtracted from the user's own sentence."""
        data = np.asarray(chunk, dtype=np.int16)
        limit = self.background_limit
        keep = [data[i * self.frame_len:(i + 1) * self.frame_len]
                for i in range(len(data) // self.frame_len)
                if rms(data[i * self.frame_len:(i + 1) * self.frame_len]) <= limit]
        return np.concatenate(keep) if keep else np.zeros(0, dtype=np.int16)

    @property
    def in_speech(self):
        return self._in_speech

    @property
    def calibrating(self):
        return self._calibrating > 0

    @property
    def threshold(self):
        floor = self._noise_floor if self._noise_floor is not None else 0.0
        return max(self.min_rms, floor * self.noise_ratio)

    def feed(self, chunk):
        """Add int16 samples; return a list of finished utterances."""
        data = np.concatenate([self._tail, chunk.astype(np.int16)])
        n_frames = len(data) // self.frame_len
        self._tail = data[n_frames * self.frame_len:]
        utterances = []
        for i in range(n_frames):
            frame = data[i * self.frame_len:(i + 1) * self.frame_len]
            done = self._step(frame)
            if done is not None:
                utterances.append(done)
        return utterances

    def _step(self, frame):
        level = rms(frame)
        self.last_level = level
        if self._calibrating > 0:
            # Assume nobody is speaking right after start-up.
            self._calibrating -= 1
            self._track(level)
            return None
        is_speech = self._is_speech(frame, level, self.threshold)
        self._track(level)                 # every frame, speech or not (see class doc)
        if not self._in_speech:
            self._preroll.append(frame)
            self._speech_run = self._speech_run + 1 if is_speech else 0
            if self._speech_run >= self.start_frames:
                self._in_speech = True
                self._frames = list(self._preroll)
                self._voiced = self._speech_run
                self._silence_run = 0
            return None

        is_speech = self._is_speech(frame, level, self.threshold * self.release_ratio)
        self._frames.append(frame)
        self._voiced += 1 if is_speech else 0
        self._silence_run = 0 if is_speech else self._silence_run + 1
        if self._silence_run >= self.end_frames or len(self._frames) >= self.max_frames:
            return self._finish()
        return None

    def _is_speech(self, frame, level, threshold):
        """Is this frame speech? EnergyVad: louder than the threshold."""
        return level > threshold

    def flush(self):
        """End the current utterance now (e.g. button pressed); its audio or None."""
        if not self._in_speech:
            self.clear()
            return None
        audio = self._finish()
        self._tail = np.zeros(0, dtype=np.int16)
        return audio

    def _finish(self):
        keep = len(self._frames) - max(0, self._silence_run - self.tail_frames)
        audio = (np.concatenate(self._frames[:keep])
                 if self._voiced >= self.min_frames else None)
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._frames = []
        self._preroll.clear()
        return audio


class WebRtcVad(EnergyVad):
    """EnergyVad that also asks the WebRTC voice detector (webrtcvad).

    A frame is speech only if it sounds like a voice (WebRTC) AND is louder
    than energy_ratio x the energy threshold. Fans, clicks, music and quiet
    voices far from the microphone are rejected better than by loudness alone.
    aggressiveness 0-3: higher rejects more non-speech (and more soft speech).
    """

    def __init__(self, sample_rate=16000, aggressiveness=2, energy_ratio=0.5, **kwargs):
        try:
            import webrtcvad
        except ImportError as exc:
            raise RuntimeError('Cài webrtcvad: pip install webrtcvad-wheels') from exc
        if sample_rate not in (8000, 16000, 32000, 48000):
            raise ValueError('webrtcvad cần 8, 16, 32 hoặc 48 kHz')
        kwargs.setdefault('frame_ms', 30)
        if kwargs['frame_ms'] not in (10, 20, 30):
            raise ValueError('webrtcvad cần khung 10, 20 hoặc 30 ms')
        self._webrtc = webrtcvad.Vad(int(aggressiveness))
        self.energy_ratio = energy_ratio
        super().__init__(sample_rate, **kwargs)

    def _is_speech(self, frame, level, threshold):
        if level <= threshold * self.energy_ratio:
            return False
        return self._webrtc.is_speech(frame.astype(np.int16).tobytes(), self.sample_rate)


def make_vad(kind='energy', sample_rate=16000, aggressiveness=2, **kwargs):
    """kind: 'energy' or 'webrtc'."""
    if kind == 'webrtc':
        return WebRtcVad(sample_rate, aggressiveness=aggressiveness, **kwargs)
    if kind != 'energy':
        raise ValueError(f'vad phải là energy hoặc webrtc, không phải {kind}')
    return EnergyVad(sample_rate, **kwargs)


def normalize_peak(audio, target=0.7, max_gain=8.0):
    """Scale a quiet utterance up so its peak is `target` of full scale.

    Laptop microphones often record speech at a few percent of full scale;
    recognisers do better on a normal level. Loud audio is left unchanged.
    """
    if len(audio) == 0:
        return audio
    peak = float(np.max(np.abs(audio.astype(np.int32))))
    if peak <= 0:
        return audio
    gain = min(max_gain, target * 32767.0 / peak)
    if gain <= 1.0:
        return audio
    return np.clip(np.rint(audio.astype(np.float64) * gain), -32768, 32767).astype(np.int16)
