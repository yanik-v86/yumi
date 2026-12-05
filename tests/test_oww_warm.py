#!/usr/bin/env python3
"""The trained ear stays warm between wakes: one process, not one per reply.

A cold oww_ear.py costs ~0.8–1 s (its own python + ONNX model), and the wake
used to start it and kill it every time — she was deaf for about a second after
each answer. The process now lives in a module cache, is reset with 'R' at the
start of a wake and is let go only after OWW_WARM_TTL of idleness.

Run: python3 tests/test_oww_warm.py
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
spec = importlib.util.spec_from_file_location('stt_daemon', _root / 'yumi' / 'stt_daemon.py')
stt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stt)


class FakeStdin:
    """the daemon's side of the ear's stdin: a reset ('R') is answered by one
    score line on the stdout pipe, as the real helper does"""

    def __init__(self, proc):
        self.proc = proc
        self.data = bytearray()
        self.closed = False

    def write(self, data):
        self.data += data
        if b'R' in data and self.proc.alive and not self.proc.stdout_closed:
            try:
                os.write(self.proc.stdout_w, b'0.0000\n')
            except OSError:
                pass
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True
        if not self.proc.stdout_closed:
            self.proc.stdout_closed = True
            try:
                os.close(self.proc.stdout_w)
            except OSError:
                pass


class FakeProc:
    """a process with a real stdout pipe: select/os.read in oww_ear_start work
    on it, and stdin answers the reset line"""

    def __init__(self):
        self.stdout_r, self.stdout_w = os.pipe()
        self.stdout = os.fdopen(self.stdout_r, 'rb', 0)
        self.stderr = None
        self.stdin = FakeStdin(self)
        self.alive = True
        self.stdout_closed = False
        self.terminated = False
        self.killed = False
        self.waited = False

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.terminated = True
        self.alive = False

    def kill(self):
        self.killed = True
        self.alive = False

    def wait(self, timeout=None):
        self.waited = True
        return 0


tmp = tempfile.TemporaryDirectory()
_root_tmp = Path(tmp.name)
py = _root_tmp / 'oww-python'
model = _root_tmp / 'yumi.onnx'
model2 = _root_tmp / 'yumi-2.onnx'
py.write_text('')                       # oww_ear_start only checks they exist
model.write_text('')
model2.write_text('')

_old = {k: os.environ.get(k) for k in ('YUMI_OWW_PY', 'YUMI_OWW_MODEL')}
os.environ['YUMI_OWW_PY'] = str(py)
os.environ['YUMI_OWW_MODEL'] = str(model)

spawns = []


def spawn(*_args, **_kwargs):
    """the fake spawn: records every process the cache starts"""
    proc = FakeProc()
    spawns.append(proc)
    return proc


clock = [1000.0]


def now():
    return clock[0]


# ---- (а) two starts in a row: one process, the same warm ear ----
first = stt.oww_ear_start(spawn=spawn, clock=now)
second = stt.oww_ear_start(spawn=spawn, clock=now)
assert first is not None and second is not None
assert len(spawns) == 1, f'a warm ear was started twice: {len(spawns)} processes'
assert first['proc'] is second['proc'] is spawns[0]
assert first['warm'] and second['warm']
assert second['fed'] == 0 and second['read'] == 0    # a fresh per-wake view
assert second['proc'].stdin.data.startswith(b'R') or b'R' in second['proc'].stdin.data

# ---- (б) release starts the idle clock and does not kill the process ----
stt.oww_ear_release(second, clock=now)
assert not spawns[0].terminated and not spawns[0].killed, 'release killed the warm ear'
assert spawns[0].poll() is None

# ---- (в) a dead process is replaced ----
spawns[0].alive = False
third = stt.oww_ear_start(spawn=spawn, clock=now)
assert len(spawns) == 2, 'a dead warm ear was not replaced'
assert third['proc'] is spawns[1]
assert spawns[0].terminated, 'the dead process was not let go'

# ---- (г) a changed model path starts a new process and kills the old one ----
os.environ['YUMI_OWW_MODEL'] = str(model2)
fourth = stt.oww_ear_start(spawn=spawn, clock=now)
assert len(spawns) == 3, 'a changed model path reused the old process'
assert fourth['proc'] is spawns[2]
assert spawns[1].terminated, 'the process of the old model path was not killed'

# ---- (д) 301 s of idleness: the warm ear is stopped, the next wake starts one ----
stt.oww_ear_release(fourth, clock=now)
clock[0] += stt.OWW_WARM_TTL + 1.0
fifth = stt.oww_ear_start(spawn=spawn, clock=now)
assert len(spawns) == 4, 'an idle warm ear was not replaced'
assert fifth['proc'] is spawns[3]
assert spawns[2].terminated, 'the idle process was not stopped'

# ---- the idle timer can also let it go on its own ----
stt.oww_ear_release(fifth, clock=now)
clock[0] += stt.OWW_WARM_TTL + 1.0
assert stt.oww_ear_expire(clock=now) is True
assert spawns[3].terminated, 'oww_ear_expire did not stop the idle process'
assert stt.oww_ear_expire(clock=now) is False        # nothing left to stop

# ---- (е) the vosk path (no venv/model) never spawns ----
os.environ['YUMI_OWW_MODEL'] = str(_root_tmp / 'missing.onnx')
before = len(spawns)
assert stt.oww_ear_start(spawn=spawn, clock=now) is None
assert len(spawns) == before, 'the vosk path spawned the trained ear'

# ---- the wake's finally releases the ear instead of killing it ----
src = Path(stt.__file__).read_text()
wake = src.split('    def wake(self, lang', 1)[1].split('    def stop(self', 1)[0]
assert "ear_oww['proc'].terminate()" not in wake, \
    'the wake still kills the warm ear in its finally'
assert 'oww_ear_release(ear_oww)' in wake, \
    'the wake does not release the warm ear'
assert stt.OWW_WARM_TTL >= 300.0
assert 'atexit.register(oww_ear_shutdown)' in src

# ---- the daemon's own exit stops the warm process ----
if stt._oww_warm['proc'] is not None:
    stt.oww_ear_shutdown()
assert stt._oww_warm['proc'] is None

for key, value in _old.items():
    if value is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = value
tmp.cleanup()

print('test_oww_warm: ok')
