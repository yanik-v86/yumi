#!/usr/bin/env python3
"""«Юми, включи музыку» must answer in a couple of seconds.

A dead Jellyfin and a dead server used to cost two 1.5 s TCP knocks on every
wish, before a note or the «Включаю вашу музыку» line could be heard. The knocks
are short now and their answer is remembered for a few seconds. Run:
python3 tests/test_music_fast.py
"""
import inspect
import sys
import time
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
from yumi import library  # noqa: E402

assert inspect.signature(library.Jellyfin.available).parameters['timeout'].default <= 0.5
assert inspect.signature(library.ServerMpd.available).parameters['timeout'].default <= 0.5
assert 0 < library._PICK_TTL <= 30

settings = {'music_source': 'auto', 'music_jellyfin': 'http://127.0.0.1:9',
            'music_server': 'pw@127.0.0.1:9'}
calls = []
orig_jf, orig_srv = library.Jellyfin.available, library.ServerMpd.available
orig_cache = dict(library._pick_cache)


def fake_jf(self, timeout=None):
    calls.append('jellyfin')
    return False


def fake_srv(self, timeout=None):
    calls.append('server')
    return False


try:
    library.Jellyfin.available, library.ServerMpd.available = fake_jf, fake_srv
    library._pick_cache.update(key='', t=0.0, value=None)

    t = time.monotonic()
    first = library.pick(settings)
    spent_first = time.monotonic() - t
    t = time.monotonic()
    second = library.pick(settings)
    spent_second = time.monotonic() - t
    assert first[0] == second[0] == 'local'
    assert calls == ['jellyfin', 'server'], 'the doors were knocked twice'
    assert spent_second < 0.01, f'the cached answer took {spent_second:.3f}s'
    assert spent_first < 0.01, 'the knock itself is mocked here'

    # a changed address is a new situation: the doors are tried again
    changed = dict(settings, music_jellyfin='http://127.0.0.1:10')
    library.pick(changed)
    assert calls == ['jellyfin', 'server', 'jellyfin', 'server'], \
        'a changed setting kept the old answer'
finally:
    library.Jellyfin.available, library.ServerMpd.available = orig_jf, orig_srv
    library._pick_cache.clear()
    library._pick_cache.update(orig_cache)

print('ok: a music wish does not pay for dead-library probes twice')
