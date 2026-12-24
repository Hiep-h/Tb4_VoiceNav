import io
import wave

import numpy as np
import pytest

from voice_person_perception import loudness as ld
from voice_person_perception import tts_node as t


def wav(samples):
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(np.array(samples, dtype='<i2').tobytes())
    return out.getvalue()


def samples(data):
    with wave.open(io.BytesIO(data)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').tolist()


def mp3_frame(gain, sound=100):
    """One MPEG-2 layer III mono frame, 24 kHz 64 kbps: what gTTS sends (192 bytes)."""
    bits = (sound << 20 | gain) << (72 - 9 - 29)
    return b'\xff\xf3\x84\xc0' + bits.to_bytes(9, 'big') + b'\x55' * 179


def gain_of(frame):
    return int.from_bytes(frame[4:13], 'big') >> (72 - 9 - 29) & 0xFF


def test_wav_louder_quieter_and_never_wraps_around():
    data = wav([1000, -1000, 30000, -30000])
    assert ld.apply_volume(data, 100) is data
    assert samples(ld.apply_volume(data, 80)) == [501, -501, 15036, -15036]       # -6 dB
    assert samples(ld.apply_volume(data, 120)) == [1995, -1995, 32767, -32768]    # +6 dB


def test_mp3_changes_only_the_gain_of_every_frame():
    tag = b'ID3\x04\x00\x00\x00\x00\x00\x02\xff\xf3'
    data = tag + mp3_frame(170) + mp3_frame(1) + mp3_frame(0, sound=0)
    out = ld.apply_volume(data, 80)                  # -6 dB = 4 units of 1.5 dB
    assert len(out) == len(data) and out[:12] == tag
    frames = [out[12 + 192 * k:12 + 192 * (k + 1)] for k in range(3)]
    assert [gain_of(f) for f in frames] == [166, 0, 0]
    assert all(f[13:] == b'\x55' * 179 for f in frames)
    assert ld.apply_volume(ld.apply_volume(tag + mp3_frame(170), 70), 130) == tag + mp3_frame(170)


@pytest.mark.parametrize('data', [b'', b'ID3', b'RIFFxxxx', b'not a sound', b'\xff\xf3\x84\xc0'])
def test_unreadable_sound_is_left_alone(data):
    assert ld.apply_volume(data, 60) == data


def test_volume_is_limited_so_the_robot_can_always_be_heard():
    assert ld.volume_db(0) == ld.volume_db(ld.VOLUME_MIN) == -18
    assert ld.volume_db(500) == ld.volume_db(ld.VOLUME_MAX) == 9


def test_speaker_plays_the_changed_sound_and_keeps_the_cache(tmp_path, monkeypatch):
    cached = tmp_path / 'a.wav'
    cached.write_bytes(wav([1000]))
    played = []
    monkeypatch.setattr(t, 'pick_player', lambda path: [path])
    monkeypatch.setattr(t.subprocess, 'run',
                        lambda cmd, **kw: played.append(samples(open(cmd[0], 'rb').read())))
    sp = t.Speaker('espeak', cache_dir=str(tmp_path))
    sp.play(str(cached))
    sp.volume = 80
    sp.play(str(cached))
    assert played == [[1000], [501]] and samples(cached.read_bytes()) == [1000]
