#!/usr/bin/env python3
"""A slow main model must not hold her answer hostage.

The fallback is picked from the providers already in the registry; it joins the
race after a short silence (or at once when the main request ends empty), and
the first real token wins. Run: python3 tests/test_llm_fallback.py
"""
import sys
import time
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
from yumi import chat, config, llm  # noqa: E402


def settings(**over):
    base = dict(config.DEFAULT_SETTINGS)
    base.update({
        'chat_provider': 'main', 'chat_model': 'fast-one',
        'llm_providers': [
            {'id': 'main', 'name': 'Main', 'kind': 'ollama', 'url': 'http://127.0.0.1:1',
             'default_model': 'fast-one', 'enabled': True, 'models': ['fast-one']},
            {'id': 'backup', 'name': 'Backup', 'kind': 'ollama', 'url': 'http://127.0.0.1:2',
             'default_model': 'other', 'enabled': True, 'models': ['other', 'third']},
            {'id': 'off', 'name': 'Off', 'kind': 'ollama', 'url': 'http://127.0.0.1:3',
             'default_model': 'sleeping', 'enabled': False, 'models': []},
        ],
    })
    base.update(over)
    return base


# ---- selection: only a real, enabled, different provider may be a fallback ----
s = settings(chat_fallback_provider='backup')
assert llm.fallback_target(s) == {'provider': 'backup', 'model': 'other', 'name': 'Backup'}
assert llm.fallback_target(settings(chat_fallback_provider='backup',
                                    chat_fallback_model='third'))['model'] == 'third'
assert llm.fallback_target(settings(chat_fallback_provider='off')) is None
assert llm.fallback_target(settings(chat_fallback_provider='nobody')) is None
assert llm.fallback_target(settings()) is None
assert llm.fallback_target(settings(chat_fallback_provider='main',
                                    chat_fallback_model='fast-one')) is None
assert llm.fallback_target(settings(chat_fallback_provider='main',
                                    chat_fallback_model='other'))['model'] == 'other'
assert llm.fallback_after(settings(chat_fallback_after='100')) == 10.0
assert llm.fallback_after(settings(chat_fallback_after='-2')) == 0.2
assert llm.fallback_after(settings(chat_fallback_after='nonsense')) == 1.2


# ---- streaming race: a silent main model loses to the fallback ----
orig_stream, orig_ask = llm.ask_stream, llm.ask
calls = []


def slow_main(s_, messages, *, provider=None, model=None, **opts):
    pid = provider or s_.get('chat_provider')
    calls.append(pid)
    if pid == 'main':
        time.sleep(1.0)
        yield 'MAIN'
    else:
        yield 'BACK'


try:
    llm.ask_stream = slow_main
    calls.clear()
    t = time.monotonic()
    out = list(llm.ask_stream_with_fallback(
        settings(chat_fallback_provider='backup', chat_fallback_after=0.2), []))
    spent = time.monotonic() - t
    assert out == ['BACK'], out
    assert spent < 0.8, f'the slow main model held the answer for {spent:.2f}s'
    assert 'backup' in calls, 'the fallback never joined'

    # a quick main model wins before the fallback is even started
    def quick_main(s_, messages, *, provider=None, model=None, **opts):
        pid = provider or s_.get('chat_provider')
        calls.append(pid)
        if pid == 'main':
            yield 'MAIN'
            time.sleep(0.5)
        else:
            yield 'BACK'

    llm.ask_stream = quick_main
    calls.clear()
    out = list(llm.ask_stream_with_fallback(
        settings(chat_fallback_provider='backup', chat_fallback_after=0.2), []))
    assert out == ['MAIN'], out
    assert 'backup' not in calls, 'a working main model started an unnecessary fallback'

    # the main model answering with nothing is a failure, not a reason to wait
    def empty_main(s_, messages, *, provider=None, model=None, **opts):
        pid = provider or s_.get('chat_provider')
        calls.append(pid)
        if pid != 'main':
            yield 'BACK'

    llm.ask_stream = empty_main
    calls.clear()
    out = list(llm.ask_stream_with_fallback(
        settings(chat_fallback_provider='backup', chat_fallback_after=2), []))
    assert out == ['BACK'], out

    # without a fallback it is exactly the old single request
    calls.clear()
    llm.ask_stream = slow_main
    out = list(llm.ask_stream_with_fallback(settings(), []))
    assert out == ['MAIN'] and calls == ['main'], (out, calls)

    # a model that went silent last time is skipped: the fallback goes first,
    # even when its delay is long
    llm.clear_health()
    llm.mark_health('main', False)
    assert llm.health('main') is False
    calls.clear()
    t = time.monotonic()
    out = list(llm.ask_stream_with_fallback(
        settings(chat_fallback_provider='backup', chat_fallback_after=9), []))
    assert out == ['BACK'], out
    assert 'main' not in calls, 'a known-silent main model was tried again'
    assert time.monotonic() - t < 0.8
    llm.clear_health()
    assert llm.health('main') is None

    # ---- one-shot answers use the same race ----
    def one_main(s_, messages, *, provider=None, model=None, **opts):
        pid = provider or s_.get('chat_provider')
        calls.append(pid)
        if pid == 'main':
            time.sleep(1.0)
            return 'MAIN'
        return 'BACK'

    llm.ask = one_main
    calls.clear()
    t = time.monotonic()
    out = llm.ask_with_fallback(
        settings(chat_fallback_provider='backup', chat_fallback_after=0.2), [])
    assert out == 'BACK', out
    assert time.monotonic() - t < 0.8
finally:
    llm.ask_stream, llm.ask = orig_stream, orig_ask


# ---- taught quick lines: no HTTP at all, in both the voice and the panel ----
seen = []
orig_llm_ask, orig_llm_stream = llm.ask, llm.ask_stream
try:
    llm.ask = lambda *a, **k: seen.append('ask') or 'MODEL'
    llm.ask_stream = lambda *a, **k: (seen.append('stream'), iter(['MODEL']))[1]
    ru = {'speech_lang': 'ru', 'chat_quick': True}
    talk = [{'role': 'system', 'content': 'you are Yumi'},
            {'role': 'user', 'content': ' привет! '}]
    assert chat.ask(ru, talk) == 'Привет~'
    assert list(chat.ask_stream(ru, talk)) == ['Привет~']
    assert chat.ask(ru, [{'role': 'system', 'content': 'x'},
                         {'role': 'user', 'content': 'Юми, привет!'}]) == 'Привет~'
    assert chat.ask(ru, [{'role': 'system', 'content': 'x'},
                         {'role': 'user', 'content': 'добрый вечер'}]) == 'Добрый вечер~'
    assert len(chat.quick_phrases('ru')) >= 20 and 'привет' in chat.quick_phrases('ru')
    assert not seen, 'a taught phrase still went to the model'
    assert chat.ask(dict(ru, chat_quick=False), talk) == 'MODEL'
    assert seen == ['ask']
    # a bare ask (no conversation around it) is not a quick reply
    seen.clear()
    assert chat.ask(ru, [{'role': 'user', 'content': 'привет'}]) == 'MODEL'
finally:
    llm.ask, llm.ask_stream = orig_llm_ask, orig_llm_stream

print('ok: fallback joins fast, first answer wins, taught lines need no model')
