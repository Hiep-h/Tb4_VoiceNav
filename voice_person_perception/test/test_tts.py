import os

import pytest

from voice_person_perception import tts_node as t


def test_clean_text():
    assert t.clean_text('  Xin   chào ') == 'Xin chào'
    assert t.clean_text('{"text": "Đã tới trạm A"}') == 'Đã tới trạm A'
    assert t.clean_text('') == ''


def test_cache_path_is_stable_and_per_language(tmp_path):
    a = t.cache_path(str(tmp_path), 'Xin chào')
    assert a == t.cache_path(str(tmp_path), 'Xin chào') and a.endswith('.mp3')
    assert a != t.cache_path(str(tmp_path), 'Xin chào', lang='en')


def test_pick_player_prefers_mpg123_and_handles_wav():
    have = {'mpg123', 'aplay'}
    which = lambda name: name if name in have else None  # noqa: E731
    assert t.pick_player('/x.mp3', which)[:1] == ['mpg123']
    assert t.pick_player('/x.wav', which) == ['aplay', '-q', '/x.wav']
    assert t.pick_player('/x.mp3', lambda n: None) is None


def test_speaker_uses_cache_and_falls_back_to_espeak(tmp_path, monkeypatch):
    calls = []

    def bad_gtts(text, path, lang):
        raise OSError('no internet')

    def fake_espeak(text, path, lang):
        calls.append(text)
        open(path, 'wb').write(b'RIFF')

    monkeypatch.setattr(t, 'synth_gtts', bad_gtts)
    monkeypatch.setattr(t, 'synth_espeak', fake_espeak)
    sp = t.Speaker('auto', cache_dir=str(tmp_path), log=lambda m: None)
    p1 = sp.audio_file('Đã tới trạm A')
    p2 = sp.audio_file('Đã tới trạm A')
    assert p1 == p2 and p1.endswith('.wav') and calls == ['Đã tới trạm A']
    assert os.path.getsize(p1) > 0


def test_gtts_only_raises_when_it_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(t, 'synth_gtts', lambda *a: (_ for _ in ()).throw(OSError('x')))
    with pytest.raises(OSError):
        t.Speaker('gtts', cache_dir=str(tmp_path)).audio_file('a')
    with pytest.raises(ValueError):
        t.Speaker('festival', cache_dir=str(tmp_path))


def test_gtts_is_skipped_for_a_while_then_replaces_the_espeak_stand_in(tmp_path, monkeypatch):
    tries = []
    online = [False]

    def gtts(text, path, lang):
        tries.append(text)
        if not online[0]:
            raise OSError('no internet')
        open(path, 'wb').write(b'ID3')

    monkeypatch.setattr(t, 'synth_gtts', gtts)
    monkeypatch.setattr(t, 'synth_espeak', lambda text, path, lang: open(path, 'wb').write(b'R'))
    sp = t.Speaker('auto', cache_dir=str(tmp_path), log=lambda m: None)
    now = [0.0]
    sp.clock = lambda: now[0]
    assert sp.audio_file('a').endswith('.wav') and sp.audio_file('b').endswith('.wav')
    assert tries == ['a']                        # offline: not waiting on gTTS every time
    online[0], now[0] = True, sp.GTTS_RETRY_S + 1
    assert sp.audio_file('a').endswith('.mp3')   # back online: the real voice again


def test_espeak_engine_never_plays_the_cached_gtts_voice(tmp_path, monkeypatch):
    monkeypatch.setattr(t, 'synth_espeak', lambda text, path, lang: open(path, 'wb').write(b'R'))
    sp = t.Speaker('espeak', cache_dir=str(tmp_path), log=lambda m: None)
    open(t.cache_path(str(tmp_path), 'a', sp.lang, 'mp3'), 'wb').write(b'ID3')
    assert sp.audio_file('a').endswith('.wav')
