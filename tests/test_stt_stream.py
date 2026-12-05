#!/usr/bin/env python3
"""The live hearing: engine choice, the true Nemotron stream, GigaAM's
pseudo-stream and the generation-gated Ears.hearing state.

Run: python3 -m pytest tests/test_stt_stream.py -q
 (or python3 tests/test_stt_stream.py)
"""
import json
import sys
import time
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))

from yumi import stt_stream                       # noqa: E402
from yumi.stt_daemon import Ears                  # noqa: E402


def test_resolve_engine():
    # an explicit panel choice wins, whatever the phrase engine is
    assert stt_stream.resolve_engine('nemotron', 'whisper') == 'nemotron'
    assert stt_stream.resolve_engine('gigaam', 'vosk') == 'gigaam'
    assert stt_stream.resolve_engine('vosk', 'nemotron') == 'vosk'
    assert stt_stream.resolve_engine('VOSK', 'gigaam') == 'vosk'
    # 'auto' (and anything broken) falls back to the phrase engine when it
    # streams natively, else to the small vosk draft
    assert stt_stream.resolve_engine('auto', 'nemotron') == 'nemotron'
    assert stt_stream.resolve_engine('auto', 'gigaam') == 'gigaam'
    assert stt_stream.resolve_engine('auto', 'whisper') == 'vosk'
    assert stt_stream.resolve_engine('auto', 'vosk') == 'vosk'
    assert stt_stream.resolve_engine('', 'gigaam') == 'gigaam'
    assert stt_stream.resolve_engine(None, None) == 'vosk'
    assert stt_stream.resolve_engine('nonsense', 'gigaam') == 'gigaam'


class FakeStream:
    """the bits of a sherpa OnlineStream the wrapper touches"""

    def __init__(self, rec):
        self.rec = rec
        self.decoded = 0
        self.finished = False
        self.option = None

    def set_option(self, *args, **kwargs):
        self.option = (args, kwargs)

    def accept_waveform(self, rate, audio):
        assert rate == stt_stream.RATE
        self.rec.samples += len(audio)

    def input_finished(self):
        self.finished = True


class FakeRecognizer:
    """a recognizer that reads its partial as the sample count: enough to see
    the text grow with every accepted chunk"""

    def __init__(self):
        self.samples = 0
        self.stream = None

    def create_stream(self):
        self.stream = FakeStream(self)
        return self.stream

    def is_ready(self, stream):
        return stream.rec.samples > stream.decoded

    def decode_stream(self, stream):
        stream.decoded = stream.rec.samples

    def get_result(self, stream):
        return (str(stream.rec.samples),)

    def get_result_as_json_string(self, stream):
        return json.dumps({'text': str(stream.rec.samples)})


def test_nemo_stream_grows_and_finishes():
    rec = FakeRecognizer()
    live = stt_stream.NemoStream(rec, 'ru')
    assert rec.stream.option == (('language', 'ru'), {})
    assert live.partial() == ''

    live.feed(b'\x01\x00' * 1000)               # 1000 samples
    assert live.partial() == '1000'
    live.feed(b'\x02\x00' * 500)                # 1500 samples
    assert live.partial() == '1500'

    # whitespace is normalised even when the recognizer is untidy
    rec.get_result = lambda stream: (f' {rec.samples}  ',)
    live.feed(b'\x00\x00' * 10)
    assert live.partial() == '1510'

    assert rec.stream.finished is False         # only the phrase end finishes it
    final = live.finish()
    assert final == '1510'
    assert rec.stream.finished is True
    live.close()
    live.close()                                # idempotent


def test_giga_stream_pseudo_reads_the_growing_tape():
    live = stt_stream.GigaStream(lambda pcm: str(len(pcm)), interval_ms=50)
    for _ in range(4):
        live.feed(b'\x00\x00' * 1000)           # 8000 bytes in total
    time.sleep(0.2)
    assert live.partial() == '8000'
    assert live.finish() == '8000'
    live.close()
    live.close()                                # idempotent


def test_giga_stream_survives_a_failing_decoder():
    calls = []

    def broken(pcm):
        calls.append(len(pcm))
        raise RuntimeError('onnx is unhappy')

    live = stt_stream.GigaStream(broken, interval_ms=20)
    live.feed(b'\x00\x00' * 100)
    time.sleep(0.2)
    # three consecutive failures disable the worker; the text stays empty
    assert live.partial() == ''
    assert 1 <= len(calls) <= 3
    assert live.finish() == ''
    live.close()


def test_hearing_generation_gating():
    ears = Ears()
    assert ears.hearing_snapshot()['final'] is True

    gen1 = ears.hearing_begin('nemotron')
    assert ears.hearing_set(gen1, '  привет   мир ', source='nemotron')
    snap = ears.hearing_snapshot()
    assert snap['gen'] == gen1
    assert snap['text'] == 'привет мир'
    assert snap['engine'] == 'nemotron'
    assert snap['source'] == 'nemotron'
    assert snap['final'] is False
    assert snap['at'] > 0.0

    # a new phrase bumps the generation: the old publisher is now stale
    gen2 = ears.hearing_begin('gigaam')
    assert gen2 == gen1 + 1
    assert ears.hearing_set(gen1, 'старое') is False
    assert ears.hearing_snapshot()['text'] == ''
    assert ears.hearing_final(gen2, 'конец фразы', 'gigaam')
    snap = ears.hearing_snapshot()
    assert snap['text'] == 'конец фразы'
    assert snap['final'] is True
    assert snap['engine'] == 'gigaam'
    assert snap['source'] == 'gigaam'

    # clearing with a stale generation is ignored; the bare clear resets
    ears.hearing_clear(gen1)
    assert ears.hearing_snapshot()['text'] == 'конец фразы'
    ears.hearing_clear()
    snap = ears.hearing_snapshot()
    assert snap['text'] == ''
    assert snap['final'] is True
    assert snap['gen'] == gen2


def test_hearing_snapshot_is_a_copy():
    ears = Ears()
    gen = ears.hearing_begin('vosk')
    snap = ears.hearing_snapshot()
    snap['text'] = 'not hers'
    assert ears.hearing_snapshot()['text'] == ''
    ears.hearing_set(gen, 'её')
    assert ears.hearing_snapshot()['text'] == 'её'


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print('ok', name)
