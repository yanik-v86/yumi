#!/usr/bin/env python3
"""A phrase heard after her name is not lost when the previous answer lands late.

The wake daemon may return just as the mind finishes the earlier phrase.  The
GTK wake loop now holds the recognised words for a moment instead of dropping
them in silence. Run: python3 tests/test_wake_busy.py
"""
import sys
import threading
import time
from pathlib import Path

import gi
gi.require_version('GdkPixbuf', '2.0')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi.ui.senses import SensesMixin  # noqa: E402


class FakeBrain:
    thinking = False
    listening = False


class FakeSenses(SensesMixin):
    def __init__(self):
        self.wake_on = True
        self.wake_gen = 7
        self.WAKE_BUSY_WAIT_S = 2.0


# free mind: the phrase goes on at once
assert FakeSenses()._wake_wait_free(FakeBrain(), 7)

# the answer to the previous phrase lands while we hold the new one
b = FakeBrain()
b.thinking = True
t = threading.Timer(0.25, setattr, (b, 'thinking', False))
t.daemon = True
t.start()
t0 = time.monotonic()
assert FakeSenses()._wake_wait_free(b, 7), 'a just-finished answer must release the phrase'
assert time.monotonic() - t0 >= 0.2, 'the busy phrase was not held at all'
t.join()

# a panel test that pauses the ears while we wait must not revive a stale phrase
b = FakeBrain()
b.thinking = True
s = FakeSenses()
t = threading.Timer(0.2, setattr, (s, 'wake_gen', 8))
t.daemon = True
t.start()
assert not s._wake_wait_free(b, 7), 'a stale wake generation must drop the phrase'
t.join()

src = (Path(__file__).resolve().parent.parent / 'yumi' / 'ui' / 'senses.py').read_text(
    encoding='utf-8')
assert 'self._wake_wait_free(b, gen)' in src, 'the wake loop lost the busy hold'
assert 'self._wake_send(t, a, f, s, gen)' in src, 'the wake loop lost the late check'
assert 'wake phrase held' in src, 'the hold must leave a line in mind.log'
print('ok: wake phrases outlive a late answer')
