#!/usr/bin/env python3
"""The sherpa speaker extractor is built once and shared safely between threads."""
import math
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
from yumi import speaker_sherpa  # noqa: E402


def tone(seconds=1.5, freq=220.0, amp=9000):
    """Fake s16le@16k voice: a steady tone with a little variation."""
    n = int(seconds * 16000)
    return struct.pack('<%dh' % n, *(
        int(amp * (0.8 + 0.2 * math.sin(i / 800.0)) * math.sin(2 * math.pi * freq * i / 16000))
        for i in range(n)))


class FakeStream:
    def __init__(self):
        self.rate = None
        self.waveform = None

    def accept_waveform(self, rate, waveform):
        self.rate = rate
        self.waveform = waveform


class FakeExtractor:
    def __init__(self):
        self.calls = 0
        self.streams = []

    def create_stream(self):
        stream = FakeStream()
        self.streams.append(stream)
        return stream

    def is_ready(self, stream):
        return True

    def compute(self, stream):
        time.sleep(0.003)       # give concurrent callers a chance to overlap
        self.calls += 1
        return [0.01] * 192


class FakeNative:
    """Just enough of sherpa_onnx to observe extractor creation."""

    def __init__(self):
        self.extractors = []
        self.lock = threading.Lock()

    def SpeakerEmbeddingExtractorConfig(self, model, num_threads=1):
        return {'model': model, 'num_threads': num_threads}

    def SpeakerEmbeddingExtractor(self, cfg):
        extractor = FakeExtractor()
        with self.lock:
            self.extractors.append(extractor)
        return extractor


@pytest.fixture
def fake(tmp_path, monkeypatch):
    model = tmp_path / 'model.onnx'
    model.write_bytes(b'fake model')
    native = FakeNative()
    monkeypatch.setattr(speaker_sherpa, 'model_path', lambda: model)
    monkeypatch.setattr(speaker_sherpa, '_load_native', lambda: native)
    monkeypatch.setattr(speaker_sherpa, '_extractors', {})
    monkeypatch.setattr(speaker_sherpa, '_checked', False)
    monkeypatch.setattr(speaker_sherpa, '_ready', False)
    monkeypatch.setattr(speaker_sherpa, '_error', None)
    speaker_sherpa.set_backend(None)
    return native


def test_extractor_is_created_once(fake):
    pcm = tone()
    first = speaker_sherpa.embedding(pcm)
    second = speaker_sherpa.embedding(pcm)
    assert len(first) == 192 and len(second) == 192
    assert len(fake.extractors) == 1
    assert fake.extractors[0].calls == 2

    stream = fake.extractors[0].streams[-1]
    assert stream.rate == 16000
    try:
        import numpy as np
    except ImportError:          # pragma: no cover - numpy is a runtime dep here
        assert isinstance(stream.waveform, list)
    else:
        assert isinstance(stream.waveform, np.ndarray)
        assert stream.waveform.dtype == np.float32
        assert -1.0 <= float(stream.waveform[0]) <= 1.0


def test_gate_returns_none_without_extractor(fake):
    assert speaker_sherpa.embedding(None) is None
    assert speaker_sherpa.embedding(b'\x00' * 100) is None       # too short
    assert speaker_sherpa.embedding(b'\x00' * 40000) is None     # silence
    assert speaker_sherpa.quality(b'\x00' * 40000) is False
    assert fake.extractors == []


def test_concurrent_calls_share_one_extractor(fake):
    pcm = tone(2.0)
    results = []
    errors = []
    barrier = threading.Barrier(4)

    def worker():
        try:
            barrier.wait(timeout=5)
            for _ in range(3):
                results.append(speaker_sherpa.embedding(pcm))
        except Exception as exc:    # pragma: no cover - a failure is the assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert len(results) == 12
    assert all(vec is not None and len(vec) == 192 for vec in results)
    assert len(fake.extractors) == 1
    assert fake.extractors[0].calls == 12
