"""Make a spoken sentence louder / quieter before it is played (no ROS).

The web sends a level in percent on /audio/volume. The sound file itself is changed on the
computer that runs tts_node, so the same file works on the laptop's speaker and on the
robot's, whatever player is used, and robot_audio.py on the Pi needs no update.

100 = as recorded; every 10 is 3 dB (clearly heard). Above 100 loud parts may distort.
0 = off: tts_node says nothing at all (the web warns that nobody hears "make way").
"""

from __future__ import annotations

import io
import wave

VOLUME_MIN, VOLUME_MAX, VOLUME_DEFAULT = 0, 130, 100
DB_PER_10 = 3.0
MP3_GAIN_DB = 1.5            # one unit of an MP3 granule's global_gain

_KBPS_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_KBPS_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def volume_db(volume):
    volume = min(VOLUME_MAX, max(VOLUME_MIN, int(volume)))
    return (volume - 100) / 10.0 * DB_PER_10


def apply_volume(data, volume):
    """Bytes of a WAV / MP3 file -> the same kind of file at `volume` percent.
    Anything it cannot read comes back unchanged: better the usual loudness than no voice."""
    db = volume_db(volume)
    if db == 0:
        return data
    try:
        return wav_gain(data, db) if data.startswith(b'RIFF') else mp3_gain(data, db)
    except (ValueError, EOFError, wave.Error):
        return data


def wav_gain(data, db):
    import numpy as np
    with wave.open(io.BytesIO(data)) as w:
        params, pcm = w.getparams(), w.readframes(w.getnframes())
    if params.sampwidth != 2:
        raise ValueError('chỉ đổi được WAV 16 bit')
    x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype='<i2') * 10.0 ** (db / 20.0)
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setparams(params)
        w.writeframes(np.clip(np.round(x), -32768, 32767).astype('<i2').tobytes())
    return out.getvalue()


def _frame(data, i):
    """(size, MPEG-1?, channels, has CRC) of the layer III frame at i, or None."""
    if i + 4 > len(data) or data[i] != 0xFF or data[i + 1] & 0xE0 != 0xE0:
        return None
    version, layer = data[i + 1] >> 3 & 3, data[i + 1] >> 1 & 3
    rate, pad, kbps = data[i + 2] >> 2 & 3, data[i + 2] >> 1 & 1, data[i + 2] >> 4
    if version == 1 or layer != 1 or rate == 3 or kbps in (0, 15):
        return None
    v1 = version == 3
    size = ((144000 if v1 else 72000) * (_KBPS_V1 if v1 else _KBPS_V2)[kbps]
            // _RATES[version][rate] + pad)
    return size, v1, 1 if data[i + 3] >> 6 == 3 else 2, not data[i + 1] & 1


def _crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x8005 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def mp3_gain(data, db):
    """Change global_gain in every frame (what mp3gain does): no decoder needed, no loss,
    same size on the Wi-Fi."""
    step = round(db / MP3_GAIN_DB)
    out = bytearray(data)
    i = 0
    if data[:3] == b'ID3' and len(data) >= 10:
        i = 10 + (data[6] << 21 | data[7] << 14 | data[8] << 7 | data[9])
    frames = 0
    while i < len(data):
        frame = _frame(data, i)
        if frame is None:
            i += 1
            continue
        size, v1, ch, crc = frame
        side = i + (6 if crc else 4)
        side_len = (17 if ch == 1 else 32) if v1 else (9 if ch == 1 else 17)
        if i + size > len(data) or side + side_len > i + size:
            break
        bits = int.from_bytes(data[side:side + side_len], 'big')
        total = side_len * 8
        if v1:
            first, block, count = (18 if ch == 1 else 20), 59, 2 * ch
        else:
            first, block, count = (9 if ch == 1 else 10), 63, ch
        for k in range(count):
            at = first + k * block           # part2_3_length 12, big_values 9, global_gain 8
            if not bits >> (total - at - 12) & 0xFFF:
                continue                     # no sound in it (silence, Xing header)
            shift = total - at - 29
            gain = bits >> shift & 0xFF
            bits += (min(255, max(0, gain + step)) - gain) << shift
        out[side:side + side_len] = bits.to_bytes(side_len, 'big')
        if crc:
            out[i + 4:i + 6] = _crc16(out[i + 2:i + 4] + out[side:side + side_len]
                                      ).to_bytes(2, 'big')
        frames += 1
        i += size
    if not frames:
        raise ValueError('không phải MP3')
    return bytes(out)
