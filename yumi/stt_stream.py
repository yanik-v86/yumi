"""Live hearing: the words while the phrase is still being said.

The daemon has two kinds of partial readers here, both fed the same s16 mono
chunks the phrase ear collects:

* ``NemoStream`` drives sherpa-onnx's ``OnlineRecognizer`` as a true stream —
  one recognizer stream per phrase, every chunk accepted as it arrives, the
  decoder drained whenever it is ready. Only the phrase end calls
  ``input_finished``.
* ``GigaStream`` is the honest pseudo-stream for the exported GigaAM ONNX
  graphs: that graph is offline (no cache/state inputs), so a background worker
  re-reads a snapshot of the growing tape every interval and keeps the last
  reading. It is not chunked ASR and does not pretend to be.

Vosk and Whisper have no stream of their own here: the listen loop already asks
Vosk for its ``PartialResult`` and uses it as the instant draft for every
engine; Whisper only ever reads the finished tape.

The module is import-safe without numpy or sherpa_onnx: both are imported inside
the methods that need them.
"""
import json
import threading

RATE = 16000

_ENGINES = ('auto', 'nemotron', 'gigaam', 'vosk')


def resolve_engine(pref, phrase_engine):
    """which ear publishes the live text: the panel's explicit choice, else the
    phrase engine when it streams natively, else the small vosk ear (the draft
    every engine gets anyway)"""
    pref = str(pref or 'auto').strip().lower()
    if pref in _ENGINES and pref != 'auto':
        return pref
    engine = str(phrase_engine or '').strip().lower()
    return engine if engine in ('nemotron', 'gigaam') else 'vosk'


def _norm(text):
    """one line of words: the partial readers differ in their spacing"""
    return ' '.join(str(text or '').split())


class NemoStream:
    """one true incremental Nemotron stream for the phrase being said.

    The recognizer is shared and already warm; only the stream is per phrase.
    Every method may be called with the caller's model lock held and never takes
    a lock itself.
    """

    def __init__(self, rec, lang):
        self.rec = rec
        self.stream = rec.create_stream()
        self._text = ''
        try:
            self.stream.set_option('language', lang if lang in ('ru', 'en') else 'auto')
        except (TypeError, ValueError, RuntimeError):
            try:
                self.stream.set_option(language=lang)
            except Exception:           # noqa: BLE001 - the model reads on without it
                pass

    def _read(self):
        """the stream's current text: a plain result first, JSON as the fallback"""
        try:
            res = self.rec.get_result(self.stream)
        except Exception:               # noqa: BLE001 - a missing result is silence
            res = None
        if isinstance(res, (tuple, list)):
            return _norm(res[0] if res else '')
        if isinstance(res, str):
            return _norm(res)
        try:
            raw = self.rec.get_result_as_json_string(self.stream)
            return _norm(json.loads(raw).get('text', ''))
        except Exception:               # noqa: BLE001 - best effort partial
            return ''

    def _drain(self):
        """decode while the recognizer says it is ready, then keep its reading"""
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        self._text = self._read()

    def feed(self, pcm_bytes):
        """accept one chunk of s16 mono RATE and publish what it heard so far"""
        if not pcm_bytes:
            return
        import numpy as np
        audio = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        self.stream.accept_waveform(RATE, audio)
        self._drain()

    def partial(self):
        return _norm(self._text)

    def finish(self):
        """the phrase is over: close the stream and return its final reading"""
        try:
            self.stream.input_finished()
        except Exception:               # noqa: BLE001 - already finished is fine
            pass
        try:
            self._drain()
        except Exception:               # noqa: BLE001 - keep the last live reading
            self._text = self._read()
        return self.partial()

    def close(self):
        """nothing to release beyond the stream object; kept idempotent"""
        return None


class GigaStream:
    """pseudo-streaming GigaAM: re-read the growing tape in the background.

    ``decode(pcm_bytes) -> str`` is the caller's offline reader (it takes the
    model lock). The worker starts on the first chunk, decodes at most once per
    interval and never concurrently, and disables itself after three failures
    in a row instead of hammering the model.
    """

    def __init__(self, decode, interval_ms=300):
        self.decode = decode
        self.interval = max(0.02, float(interval_ms or 300) / 1000.0)
        self._buf = bytearray()
        self._seen = 0
        self._text = ''
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._fails = 0
        self._disabled = False

    def feed(self, pcm_bytes):
        """add sound to the tape; the worker's first call starts it"""
        if not pcm_bytes:
            return
        start = False
        with self._lock:
            self._buf += pcm_bytes
            if self._thread is None and not self._disabled:
                self._thread = threading.Thread(
                    target=self._work, name='yumi-giga-stream', daemon=True)
                start = True
        if start:
            self._thread.start()

    def _work(self):
        while not self._stop.wait(self.interval):
            with self._lock:
                grown = len(self._buf) > self._seen
                pcm = bytes(self._buf) if grown else b''
                self._seen = len(self._buf)
            if not pcm:
                continue
            try:
                text = self.decode(pcm)
            except Exception:           # noqa: BLE001 - a failed read is not the end
                self._fails += 1
                if self._fails >= 3:
                    self._disabled = True
                    return
                continue
            self._fails = 0
            text = _norm(text)
            if text:                    # an empty re-read of silence keeps the last words
                with self._lock:
                    self._text = text

    def partial(self):
        with self._lock:
            return _norm(self._text)

    def _halt(self):
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(1.0, self.interval * 4 + 0.5))

    def finish(self):
        """stop the worker and return the last reading it published"""
        self._halt()
        return self.partial()

    def close(self):
        self._halt()
