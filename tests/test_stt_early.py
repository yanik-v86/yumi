#!/usr/bin/env python3
"""The early read and the split locks: the last syllable answers sooner.

The phrase used to be read only after the VAD tail ran out, so «last syllable ->
text» was the tail plus a whole decode. Now the decoder starts during the tail
and a new voice invalidates it; the microphone lock and the models' lock are two
different locks, so the spare wake ear reads beside the wake instead of waiting
for the whole recording.

Run: python3 tests/test_stt_early.py
"""
import importlib.util
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))

spec = importlib.util.spec_from_file_location('stt_daemon', _root / 'yumi' / 'stt_daemon.py')
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)


def delayed_decode(delay=0.2, text='включи музыку'):
    """a fake phrase ear: answers after `delay` s with one reading"""
    def decode(said):
        time.sleep(delay)
        return text, 'whisper', [('whisper', text)]
    return decode


def fake_whisper_module():
    """Ears.whisper imports faster_whisper before it looks at its cache: the
    test venv has no such module, so a stub stands in for the import only"""
    import types
    mod = types.ModuleType('faster_whisper')
    mod.WhisperModel = lambda *args, **kwargs: object()
    sys.modules['faster_whisper'] = mod
    return mod


def test_one_read_per_generation():
    """the silence keeps offering the same tape: exactly one decoder per gen"""
    calls = []

    def decode(said):
        calls.append(time.monotonic())
        return 'включи музыку', 'whisper', [('whisper', 'включи музыку')]

    early = stt.EarlyRead(decode)
    tape = bytes(32000)

    def offer_ten():
        for _ in range(10):                # 10 chunks of steady silence
            early.offer(tape, False, 600, 300, True)
            while early.running:           # let the decoder finish between chunks
                time.sleep(0.001)

    offer_ten()
    assert len(calls) == 1, calls          # one read for the first generation
    offer_ten()
    assert len(calls) == 1, calls          # the ready answer is not thrown away

    early.invalidate()                     # the phrase went on
    offer_ten()
    assert len(calls) == 2, calls          # a new generation gets one new read
    assert early.take() == 'включи музыку'


def test_early_read_state_machine():
    early = stt.EarlyRead(delayed_decode(0.25))
    tape = bytes(32000)                    # 1 s of s16 mono

    # a breath of speech is not a phrase; a voiced chunk means the phrase is
    # still going; no tape and a disabled dial start nothing
    assert not early.offer(tape, False, stt.PHRASE_MIN - 100, 300, True)
    assert not early.offer(tape, True, 900, stt.EARLY_PAUSE_MS, True)
    assert not early.offer(b'', False, 900, stt.EARLY_PAUSE_MS, True)
    assert not early.offer(tape, False, 900, stt.EARLY_PAUSE_MS - 1, True)
    assert not early.offer(tape, False, 900, stt.EARLY_PAUSE_MS, False)
    assert not early.started

    # the voice stopped for the early pause: the read starts, one at a time
    assert early.offer(tape, False, 900, stt.EARLY_PAUSE_MS, True)
    assert early.thread is not None and early.running
    assert not early.offer(tape, False, 900, stt.EARLY_PAUSE_MS, True)

    # take() joins the running read instead of starting a second decoder
    text = early.take()
    assert text == 'включи музыку', text
    assert early.ear == 'whisper'
    assert early.variants == [('whisper', 'включи музыку')]


def test_a_new_voice_invalidates_the_reading():
    early = stt.EarlyRead(delayed_decode(0.3))
    tape = bytes(32000)
    assert early.offer(tape, False, 900, stt.EARLY_PAUSE_MS, True)
    early.invalidate()                     # the phrase went on
    assert early.take() is None            # the stale answer is thrown away
    assert early.thread is not None and not early.thread.is_alive()

    # once the stale thread is gone the same phrase may be offered again
    assert early.offer(tape, False, 900, stt.EARLY_PAUSE_MS, True)
    assert early.take() == 'включи музыку'


def test_an_empty_early_answer_is_a_miss():
    early = stt.EarlyRead(delayed_decode(0.05, text=''))
    assert early.offer(bytes(32000), False, 900, stt.EARLY_PAUSE_MS, True)
    assert early.take() is None


def test_sweep_reads_beside_a_held_microphone():
    """wake holds the microphone; the spare ear's engine call must not wait for
    it (two threads, a fake engine with a delay)"""
    ears = stt.Ears()
    assert ears.mic_lock is not ears.mlock
    fake_whisper_module()
    ears.wsp[('ru', 'small')] = object()   # the whisper cache answers at once

    old = stt.transcribe_model
    stt.transcribe_model = lambda model, pcm, lang, **kw: (
        time.sleep(0.2), 'включи музыку')[1]
    mic_held = threading.Event()
    result = [None, 0.0]

    def wake_like():
        with ears.mic_lock:                # the whole recording, as /wake holds it
            mic_held.set()
            time.sleep(0.7)

    def sweep_like():
        mic_held.wait(1.0)
        t0 = time.monotonic()
        result[0] = ears.read_tape_engine(bytes(32000), 'ru', engine='whisper')
        result[1] = time.monotonic() - t0

    holder = threading.Thread(target=wake_like)
    sweep = threading.Thread(target=sweep_like)
    try:
        holder.start()
        sweep.start()
        sweep.join(2.0)
        holder.join(2.0)
        assert not sweep.is_alive(), 'the spare ear deadlocked on the microphone'
        assert result[0][0] == 'включи музыку', result[0]
        # it finished while the microphone was still held: ~0.2 s, not ~0.7 s
        assert result[1] < 0.45, result[1]
    finally:
        stt.transcribe_model = old


def test_the_models_lock_keeps_decoders_one_at_a_time():
    ears = stt.Ears()
    active = [0]
    peak = [0]
    gate = threading.Lock()

    def fake(pcm, lang, size='small', beam=5, hotwords=None):
        with gate:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.2)
        with gate:
            active[0] -= 1
        return 'ок'

    ears.transcribe = fake
    threads = [threading.Thread(
        target=lambda: ears.read_tape_engine(bytes(32000), 'ru', engine='whisper'))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(2.0)
    assert peak[0] == 1, peak[0]     # no two decoders on the engines at once


def test_the_panel_dials_are_live():
    old_home = os.environ.get('HOME')
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / '.config' / 'yumi'
        cfg.mkdir(parents=True)
        (cfg / 'settings.json').write_text(
            '{"phrase_tail_ms": 600, "wake_after": 2.0, "stt_early_read": false}')
        os.environ['HOME'] = tmp
        try:
            stt.refresh_tune()             # no daemon restart: the next phrase reads this
            assert stt.TUNE['tail_ms'] == 600
            assert stt.TUNE['wake_after'] == 2.0
            assert stt.TUNE['early_read'] is False
            # the endpoint and the greeting use the live value, not the import-time one
            assert stt.after_name(900.0, 0.65, 3.0, 15.0) == 'end'
            assert stt.after_name(900.0, 0.55, 3.0, 15.0) is None
            assert stt.after_name(200.0, 2.1, 3.0, 15.0) == 'greet'
            assert stt.after_name(200.0, 1.9, 3.0, 15.0) is None

            # the safe range stays 300..3000 ms
            (cfg / 'settings.json').write_text('{"phrase_tail_ms": 5000}')
            stt.refresh_tune()
            assert stt.TUNE['tail_ms'] == 3000
            (cfg / 'settings.json').write_text('{"phrase_tail_ms": 100}')
            stt.refresh_tune()
            assert stt.TUNE['tail_ms'] == 300
        finally:
            if old_home is None:
                os.environ.pop('HOME', None)
            else:
                os.environ['HOME'] = old_home
            stt.refresh_tune()             # the real settings are back in TUNE


def test_listen_reads_small_chunks_and_exposes_the_dials():
    src = Path(stt.__file__).read_text()
    listen = src.split('    def listen(self, lang', 1)[1].split('    def wake(self, lang', 1)[0]
    assert 'os.read(proc.stdout.fileno(), 1600)' in listen
    assert 'TUNE.get(\'tail_ms\'' in listen
    assert 'TUNE.get(\'early_read\'' in listen
    assert 'EarlyRead(' in listen
    assert 'with self.mic_lock:' in listen
    # the answer does not wait for the dying recorder
    assert 'proc.wait(timeout=2)' not in listen
    assert '_reap' in listen
    # a stop/click does not join the early decoder on the response path
    assert 'None if self.abort else early.take()' in listen
    assert 'len(said) >= RATE and not self.abort' in listen
    ping = src.split("if u.path == '/ping':", 1)[1].split("if u.path == '/tap':", 1)[0]
    assert "'tail':" in ping and "'early':" in ping


if __name__ == '__main__':
    for test in (test_early_read_state_machine,
                 test_one_read_per_generation,
                 test_a_new_voice_invalidates_the_reading,
                 test_an_empty_early_answer_is_a_miss,
                 test_sweep_reads_beside_a_held_microphone,
                 test_the_models_lock_keeps_decoders_one_at_a_time,
                 test_the_panel_dials_are_live,
                 test_listen_reads_small_chunks_and_exposes_the_dials):
        test()
    print('stt early: ok')
