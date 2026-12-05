#!/usr/bin/env python3
"""The GTK «Параметры → Её мозги» menu keeps every switch, hints stay short.
Run: python3 tests/test_mind_menu.py"""
import copy
import sys
import time
from pathlib import Path

import gi
gi.require_version('GdkPixbuf', '2.0')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import config  # noqa: E402
from yumi.brain import Brain  # noqa: E402
from yumi.phrases import Speech  # noqa: E402
from yumi.sprites import Meta  # noqa: E402


def brain(lang='ru'):
    settings = copy.deepcopy(config.DEFAULT_SETTINGS)
    settings['ui_lang'] = lang
    return Brain(Meta(config.SPRITES, None), settings, {'intro_done': True},
                 Speech(settings), lambda *_a: (10, 10))


for lang in ('ru', 'en'):
    b = brain(lang)
    b.open_menu('set_chat')
    rows = b.menu['rows']
    keys = [arg for action, arg, _label in rows if action == 'set']

    # the mind's switches were once dropped here by the provider-registry change
    for key in ('chat_provider', 'chat_model', 'chat_fallback_provider',
                'chat_fallback_model', 'sassy', 'chat_think', 'chat_stream',
                'chat_history_n', 'chat_memory', 'chat_one_thread',
                'chat_commands_voice', 'conversation_mode',
                'conversation_timeout_s', 'conversation_gap_reset_min',
                'conversation_history_n', 'nlu', 'intents', 'intents_log_level',
                'chat_quick'):
        assert key in keys, (lang, key, keys)

    # two short hints instead of three long ones, and «back» still closes the menu
    hints = [label for action, _arg, label in rows if action == 'hint']
    assert len(hints) == 2, (lang, hints)
    assert all(len(label) <= 60 for label in hints), (lang, hints)
    assert rows[-1] == ('menu', 'settings', config.tr(b.settings, 'back'))

    # the longer menu still draws, and hints are not clickable rows
    b.buttons.clear()
    ops = b.menu_ops()
    assert any(op[0] == 'panel' for op in ops)
    assert len(b.buttons) == len(rows) - len(hints)

    # the same rows do things: 18+ switches, refreshing the model list asks again
    b.requests.clear()
    b.do('set', 'sassy')
    assert b.settings['sassy'] is True
    assert ('save_settings',) in b.requests
    b.chat_models = ['some/model']
    b.open_menu('set_chat')
    assert ('chat_refresh', None, config.tr(b.settings, 'chat_refresh')) in b.menu['rows']
    b.requests.clear()
    b.do('chat_refresh', None)
    assert ('chat_models',) in b.requests

    # «статус» is a built-in skill in both languages and reaches the same
    # command_kind() the browser panel's Talk field asks; a longer phrase about
    # an order stays with the mind
    assert b.command_kind('статус') == 'status'
    assert b.command_kind('system status') == 'status'
    assert b.command_kind('статус заказа') != 'status'
    # the provider line and how long Yumi herself has been online, without a
    # network probe: this fake provider is switched off on purpose
    b.settings['chat_provider'] = 'fake'
    b.settings['chat_model'] = 'fake-model'
    b.settings['llm_providers'] = [{
        'id': 'fake', 'name': 'Fake', 'kind': 'ollama',
        'url': 'http://127.0.0.1:1', 'default_model': 'fake-model',
        'enabled': False, 'models': []}]
    b.started = time.time() - 90
    line, spoken = b.status_report(lang)
    assert line.startswith('Статус' if lang == 'ru' else 'Status'), line
    assert ' • ' in line and spoken, (line, spoken)
    assert ('Мозги: Fake выключен, модель fake-model' if lang == 'ru'
            else 'Mind: Fake is off, model fake-model') in line, line
    assert ('Юми онлайн 1 мин' if lang == 'ru' else 'Yumi online 1m') in line, line

print('ok')
