#!/usr/bin/env python3
"""Частичные слова не попадают в её баблу. Run: python3 tests/test_hearing_echo.py

- `hearing_partial` обновляет только `Brain.hearing`, без пузыря, рта и голоса;
- `final` фиксирует состояние, но пузырь по-прежнему не трогает;
- уже показанный ответ не затирается словами пользователя;
- `hearing_clear` очищает текст для панели и помечает состояние финальным.
"""
import sys
from pathlib import Path

import gi
gi.require_version('GdkPixbuf', '2.0')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from yumi import config  # noqa: E402
from yumi.brain import Brain  # noqa: E402
from yumi.phrases import Speech  # noqa: E402
from yumi.sprites import Meta  # noqa: E402


def brain(settings=None):
    s = {'voice_vol': 50, 'voice_kind': 'tts', 'speech_lang': 'ru'}
    s.update(settings or {})
    return Brain(Meta(config.SPRITES, None), s, {'intro_done': True},
                 Speech(s), lambda *_a: (10, 10))


# частичные слова — только состояние для панели, не бабла и не голос
b = brain()
assert b.hearing_partial('включи свет') is True
assert b.hearing['text'] == 'включи свет', b.hearing
assert b.hearing['final'] is False, b.hearing
assert b.bubble is None, 'the user phrase must never reach her bubble'
assert not b.out and b.talk_until == 0.0, 'no pop or mouth for the user phrase'
assert not any(r[0] == 'voice' for r in b.requests), b.requests

# final фиксирует текст, но пузырь всё равно не создаёт
assert b.hearing_partial('включи свет в', final=True) is True
assert b.hearing['final'] is True, b.hearing
assert b.hearing['text'] == 'включи свет в', b.hearing
assert b.bubble is None, 'a final partial must not create her bubble'

# готовый ответ не затирается словами пользователя
b = brain()
assert b.say_text('ответ', voice=False)
assert b.bubble is not None, b.bubble
bid, text = b.bubble['id'], b.bubble['text']
assert b.hearing_partial('чужие слова') is True
assert b.bubble is not None and b.bubble['id'] == bid, 'the answer bubble was replaced'
assert b.bubble['text'] == text == 'ответ', b.bubble

# clear убирает текст из панели и помечает состояние финальным
b = brain()
b.hearing_partial('чужие слова')
b.hearing_clear()
assert b.hearing['text'] == '', b.hearing
assert b.hearing['final'] is True, b.hearing

print('ok')
