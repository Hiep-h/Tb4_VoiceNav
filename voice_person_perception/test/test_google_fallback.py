import numpy as np
import pytest

from voice_person_perception.asr_backends import (
    GOOGLE_DEFAULT_CONF,
    FallbackBackend,
    GoogleBackend,
    make_backend,
    pick_alternative,
)

HINTS = ['bếp', 'nhà bếp', 'phòng khách', 'trạm sạc']
AUDIO = np.zeros(1600, dtype=np.int16)


def test_pick_top_guess_when_none_names_a_destination():
    alts = [{'transcript': 'xin chào', 'confidence': 0.91}, {'transcript': 'xin chao'}]
    assert pick_alternative(alts, HINTS) == ('xin chào', 0.91)


def test_pick_guess_that_names_a_destination():
    alts = [{'transcript': 'mang đến phòng khác', 'confidence': 0.7},
            {'transcript': 'mang đến phòng khách'}]
    text, conf = pick_alternative(alts, HINTS)
    assert text == 'mang đến phòng khách'
    assert conf == pytest.approx(0.7)


def test_hint_must_be_whole_words():
    # "bếp" must not match inside another word after accent removal.
    alts = [{'transcript': 'bepxyz', 'confidence': 0.9}, {'transcript': 'ra bếp'}]
    assert pick_alternative(alts, HINTS)[0] == 'ra bếp'


def test_pick_handles_empty_and_missing_confidence():
    assert pick_alternative([], HINTS) is None
    assert pick_alternative([{'transcript': '  '}], HINTS) is None
    assert pick_alternative([{'transcript': 'đi ra bếp'}], HINTS) == (
        'đi ra bếp', GOOGLE_DEFAULT_CONF)


def test_google_backend_uses_vi_vn_and_parses_result():
    calls = []

    def recognize(raw, rate, lang):
        calls.append((len(raw), rate, lang))
        return {'alternative': [{'transcript': 'về trạm sạc', 'confidence': 0.95}],
                'final': True}

    backend = GoogleBackend('vi', 16000, HINTS, recognize=recognize)
    assert backend.transcribe(AUDIO) == ('về trạm sạc', 0.95)
    assert calls == [(3200, 16000, 'vi-VN')]


def test_google_backend_nothing_understood_returns_none():
    backend = GoogleBackend('vi', recognize=lambda *a: [])
    assert backend.transcribe(AUDIO) is None


class _Engine:
    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result, error, 0

    def transcribe(self, audio):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def test_fallback_not_used_when_primary_works():
    primary, backup = _Engine(('đi ra bếp', 0.9)), _Engine(('x', 0.5))
    fb = FallbackBackend(primary, backup, 'google', 'whisper')
    assert fb.transcribe(AUDIO) == ('đi ra bếp', 0.9)
    assert (fb.last_engine, backup.calls) == ('google', 0)


def test_fallback_not_used_when_primary_hears_nothing():
    backup = _Engine(('x', 0.5))
    fb = FallbackBackend(_Engine(None), backup, 'google', 'whisper')
    assert fb.transcribe(AUDIO) is None
    assert backup.calls == 0


def test_fallback_used_when_primary_raises():
    errors = []
    fb = FallbackBackend(_Engine(error=OSError('no network')), _Engine(('đi ra bếp', 0.6)),
                         'google', 'whisper', on_fallback=errors.append)
    assert fb.transcribe(AUDIO) == ('đi ra bếp', 0.6)
    assert fb.last_engine == 'whisper'
    assert len(errors) == 1


def test_make_backend_rejects_unknown_and_none_means_no_fallback(monkeypatch):
    with pytest.raises(RuntimeError):
        make_backend('siri')
    import voice_person_perception.asr_backends as ab
    monkeypatch.setattr(ab, 'GoogleBackend', lambda *a, **k: _Engine(('a', 1.0)))
    monkeypatch.setattr(ab, 'WhisperBackend', lambda *a, **k: _Engine(('b', 1.0)))
    assert isinstance(make_backend('google', fallback='none'), _Engine)
    assert isinstance(make_backend('google', fallback='whisper'), FallbackBackend)


def test_lazy_backup_loads_in_background_and_is_used_when_ready():
    import threading
    gate = threading.Event()
    ready = []

    def factory():
        gate.wait(2)
        return _Engine(('đi ra bếp', 0.6))

    fb = FallbackBackend(_Engine(error=OSError('no network')), factory, 'google', 'whisper',
                         on_backup_ready=ready.append)
    assert not fb.backup_ready
    from voice_person_perception.asr_backends import BackupNotReady
    with pytest.raises(BackupNotReady):
        fb.transcribe(AUDIO)  # primary failed, backup still loading
    gate.set()
    assert fb.wait_backup(2)
    assert ready == [None]
    assert fb.transcribe(AUDIO) == ('đi ra bếp', 0.6)


def test_lazy_backup_load_error_is_reported():
    from voice_person_perception.asr_backends import BackupNotReady

    def factory():
        raise RuntimeError('download failed')

    ready = []
    fb = FallbackBackend(_Engine(('ok', 0.9)), factory, 'google', 'whisper',
                         on_backup_ready=ready.append)
    fb.wait_backup(2)
    assert str(ready[0]) == 'download failed'
    assert fb.transcribe(AUDIO) == ('ok', 0.9)  # primary unaffected
    fb._primary = _Engine(error=OSError('x'))
    with pytest.raises(BackupNotReady, match='download failed'):
        fb.transcribe(AUDIO)


def test_make_backend_lazy_does_not_build_backup_inline(monkeypatch):
    import voice_person_perception.asr_backends as ab
    built = []
    monkeypatch.setattr(ab, 'GoogleBackend', lambda *a, **k: _Engine(('a', 1.0)))
    monkeypatch.setattr(ab, 'WhisperBackend',
                        lambda *a, **k: built.append(1) or _Engine(('b', 1.0)))
    fb = make_backend('google', fallback='whisper', lazy_fallback=True)
    assert fb.wait_backup(2) and built == [1]


def test_offline_google_is_skipped_for_a_while():
    primary = _Engine(error=OSError('no network'))
    fb = FallbackBackend(primary, _Engine(('đi ra bếp', 0.6)), 'google', 'whisper')
    now = [0.0]
    fb.clock = lambda: now[0]
    fb.transcribe(AUDIO)
    fb.transcribe(AUDIO)
    assert primary.calls == 1 and fb.last_engine == 'whisper'   # no 5 s wait each time
    primary.error, primary.result = None, ('về trạm A', 0.9)
    now[0] = fb.retry_s + 1
    assert fb.transcribe(AUDIO) == ('về trạm A', 0.9)            # network back: Google again


def test_vosk_reuses_its_recognizer(monkeypatch):
    import json
    import types
    import voice_person_perception.asr_backends as ab
    built = []

    class Rec:
        def __init__(self, *a):
            built.append(self)
            self.resets = 0

        def SetWords(self, on):
            pass

        def Reset(self):
            self.resets += 1

        def AcceptWaveform(self, data):
            pass

        def FinalResult(self):
            return json.dumps({'text': 'trạm a', 'result': [{'conf': 0.8}]})

    fake = types.SimpleNamespace(SetLogLevel=lambda n: None, Model=lambda p: object(),
                                 KaldiRecognizer=Rec)
    monkeypatch.setitem(__import__('sys').modules, 'vosk', fake)
    vb = ab.VoskBackend('m', 16000, ['trạm a'])
    vb.transcribe(AUDIO)
    vb.transcribe(AUDIO)
    assert len(built) == 1 and built[0].resets == 1


def test_a_confirmation_beats_a_guess_that_names_a_station():
    alts = [{'transcript': 'xác nhận', 'confidence': 0.9}, {'transcript': 'ra bếp'}]
    assert pick_alternative(alts, HINTS)[0] == 'xác nhận'


def test_a_confirmation_further_down_is_used_when_no_station_is_named():
    alts = [{'transcript': 'sát nhận đơn', 'confidence': 0.7}, {'transcript': 'xác nhận đơn'}]
    assert pick_alternative(alts, HINTS) == ('xác nhận đơn', 0.7)
