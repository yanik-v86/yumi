#!/usr/bin/env python3
"""Commands from the browser Talk field answer in the shared transcript.

Run: python3 tests/test_chat_commands.py

- a synchronous skill is journaled, not voiced or bubbled by default;
- «chat_commands_voice» brings the usual bubble and voice back;
- a slow skill keeps its context until the answer arrives, then journals it;
- the exchange survives a reload; the voice/GTK path stays out of the journal;
- a stale context can never mute the next spoken reply;
- «Дерзкая 18+» tags both panel lines, and the sassy filter hides them together.
"""
import copy
import sys
import tempfile
import threading
import time
from pathlib import Path

import gi
gi.require_version('GdkPixbuf', '2.0')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import config  # noqa: E402
from yumi.brain import Brain  # noqa: E402
from yumi.phrases import Speech  # noqa: E402
from yumi.sprites import Meta  # noqa: E402
from yumi.ui import senses, webpanel  # noqa: E402
from yumi.ui.bridge import WebBridge  # noqa: E402


def wait_for(pred, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


def make_settings(**overrides):
    s = copy.deepcopy(config.DEFAULT_SETTINGS)
    s.update({'ui_lang': 'ru', 'speech_lang': 'ru', 'chat_commands_voice': False,
              'sassy': False, 'user_intents': False, 'music_skill': False,
              'notes_voice': False})
    s.update(overrides)
    return s


def make_brain(settings, tmp):
    b = Brain(Meta(config.SPRITES, None), settings, {'intro_done': True},
              Speech(settings), lambda *_a: (10, 10))
    b.actions_path = Path(tmp) / 'no-actions.json'   # never read the real file
    b.actions_mtime = 0.0
    b.custom = []
    return b


class App(webpanel.PanelMixin, senses.SensesMixin):
    """The transcript helpers plus the skill workers; no GTK, no HTTP server."""

    def __init__(self, settings, tmp):
        self.settings = settings
        self.brain = make_brain(settings, tmp)
        self.web_chat_lock = threading.Lock()
        self.web_chat = []
        self.web_chat_rev = 0
        self.web_chat_ops = []
        self.web_chat_path = Path(tmp) / 'web-chat.json'
        self.web = None

    def _web_call(self, fn, timeout=30):
        return fn()

    def ev(self, fn=None):
        if fn:
            fn(self.brain)


def voice_requests(brain):
    return [r for r in brain.requests if r[0] == 'voice']


def main():
    tmp = Path(tempfile.mkdtemp(prefix='yumi-chat-commands-'))

    # ---- 1. a synchronous Talk-field command is journaled, quietly ----------
    app = App(make_settings(), tmp / 'sync')
    bridge = WebBridge(app)
    res = bridge.chat_command('который час')
    assert res['kind'] == 'time' and res['queued'] is True, res
    with app.web_chat_lock:
        rows = [dict(m) for m in app.web_chat]
    assert [m['role'] for m in rows] == ['user', 'assistant'], rows
    user_id = rows[0]['id']
    assert rows[1]['source'] == 'panel', rows[1]
    assert rows[1]['reply_to'] == user_id, rows[1]
    assert res['reply'] == rows[1]['text'] and res['reply'], res
    assert not voice_requests(app.brain), app.brain.requests
    assert app.brain.bubble is None, app.brain.bubble
    assert app.brain._chat_command is None, app.brain._chat_command

    # ---- 2. the switch brings the bubble and the voice back -----------------
    app = App(make_settings(chat_commands_voice=True), tmp / 'voiced')
    bridge = WebBridge(app)
    res = bridge.chat_command('который час')
    assert res['kind'] == 'time' and res['reply'], res
    with app.web_chat_lock:
        rows = [dict(m) for m in app.web_chat]
    assert [m['role'] for m in rows] == ['user', 'assistant'], rows
    assert rows[1]['text'] == res['reply'], rows[1]
    assert voice_requests(app.brain), app.brain.requests
    assert app.brain.bubble and app.brain.bubble['text'] == res['reply'], \
        app.brain.bubble
    assert app.brain._chat_command is None, app.brain._chat_command

    # ---- 3. a slow joke keeps the context and journals its answer ----------
    joke = 'Шутка про двух программистов.'
    originals = {
        'chat_joke': senses.chat.joke,
        'joke_streak': senses.memory.joke_streak,
        'remember': senses.memory.remember,
        'recall': senses.memory.recall,
        'chat_prompt': senses.chat.system_prompt,
        'chat_stream': senses.chat.ask_stream,
        'recalled_note': senses.chat.recalled_note,
        'idle_add': senses.GLib.idle_add,
    }
    try:
        senses.chat.joke = lambda s, lang='en': joke
        senses.memory.joke_streak = lambda tag: 0
        senses.memory.remember = lambda *a, **k: None
        senses.memory.recall = lambda *a, **k: []
        senses.chat.system_prompt = lambda *a, **k: 'system'
        senses.chat.ask_stream = lambda s, full: iter(['Ответ'])
        senses.chat.recalled_note = lambda *a, **k: ''
        senses.GLib.idle_add = lambda fn: fn()

        app = App(make_settings(), tmp / 'async')
        bridge = WebBridge(app)
        res = bridge.chat_command('расскажи анекдот')
        assert res['kind'] == 'joke' and res['queued'] is True, res
        ctx = app.brain._chat_command
        assert isinstance(ctx, dict) and ctx.get('async') is True and not ctx.get('done'), ctx
        with app.web_chat_lock:
            rows = [dict(m) for m in app.web_chat]
        assert [m['role'] for m in rows] == ['user'], rows
        user_id = rows[0]['id']
        payload = [r[1] for r in app.brain.requests if r[0] == 'joke_ask'][-1]
        assert 'chat' not in payload and 'reply_to' not in payload, payload

        app.joke_ask(payload)
        assert wait_for(lambda: len(app.web_chat) == 2 and ctx.get('done')), \
            (app.web_chat, ctx)
        assert app.brain._chat_command is None, app.brain._chat_command
        with app.web_chat_lock:
            rows = [dict(m) for m in app.web_chat]
        assert [m['role'] for m in rows] == ['user', 'assistant'], rows
        assert rows[1]['text'] == joke, rows[1]
        assert rows[1]['source'] == 'panel', rows[1]
        assert rows[1]['reply_to'] == user_id, rows[1]
        assert not voice_requests(app.brain), app.brain.requests
        assert app.brain.bubble is None, app.brain.bubble

        # ---- 4. both lines survive a reload --------------------------------
        again = App(make_settings(), tmp / 'async')
        loaded = again.load_web_chat()
        assert [m['text'] for m in loaded] == ['расскажи анекдот', joke], loaded

        # ---- 5. the voice/GTK path stays out of the journal and speaks ------
        plain = App(make_settings(), tmp / 'plain')
        plain.joke_ask({'lang': 'ru', 'text': 'анекдот'})
        assert wait_for(lambda: bool(plain.brain.bubble)), plain.brain.bubble
        assert plain.web_chat == [], plain.web_chat
        assert plain.brain.bubble['text'] == joke, plain.brain.bubble
        assert voice_requests(plain.brain), plain.brain.requests

        # ---- 6. a pending async command survives a voice phrase ---------------
        stale = App(make_settings(), tmp / 'stale')
        stale_bridge = WebBridge(stale)
        stale_bridge.chat_command('расскажи анекдот')
        ctx = stale.brain._chat_command
        assert isinstance(ctx, dict) and ctx.get('async') is True, ctx
        payload = [r[1] for r in stale.brain.requests if r[0] == 'joke_ask'][-1]
        user_id = stale.web_chat[0]['id']
        stale.brain.heard_text('который час')
        assert stale.brain._chat_command is ctx, stale.brain._chat_command
        assert stale.brain.bubble, stale.brain.bubble
        assert voice_requests(stale.brain), stale.brain.requests
        with stale.web_chat_lock:
            stale_rows = [dict(m) for m in stale.web_chat]
        assert [m['role'] for m in stale_rows] == ['user'], stale_rows
        # the voice answer did not swallow the slow command's reply
        stale.joke_ask(payload)
        assert wait_for(lambda: len(stale.web_chat) == 2 and ctx.get('done')), \
            (stale.web_chat, ctx)
        assert stale.brain._chat_command is None, stale.brain._chat_command
        with stale.web_chat_lock:
            stale_rows = [dict(m) for m in stale.web_chat]
        assert [m['role'] for m in stale_rows] == ['user', 'assistant'], stale_rows
        assert stale_rows[1]['text'] == joke, stale_rows[1]
        assert stale_rows[1]['reply_to'] == user_id, stale_rows[1]

        # ---- 7. an unrelated line during a slow command is not captured ------
        side = App(make_settings(), tmp / 'side')
        WebBridge(side).chat_command('расскажи анекдот')
        side_ctx = side.brain._chat_command
        side_payload = [r[1] for r in side.brain.requests if r[0] == 'joke_ask'][-1]
        side.brain.say_text('Таймер')
        assert side.brain.bubble and side.brain.bubble['text'] == 'Таймер', \
            side.brain.bubble
        assert voice_requests(side.brain), side.brain.requests
        with side.web_chat_lock:
            side_rows = [dict(m) for m in side.web_chat]
        assert [m['role'] for m in side_rows] == ['user'], side_rows
        side.joke_ask(side_payload)
        assert wait_for(lambda: len(side.web_chat) == 2 and side_ctx.get('done')), \
            (side.web_chat, side_ctx)
        assert side.brain._chat_command is None, side.brain._chat_command
        with side.web_chat_lock:
            side_rows = [dict(m) for m in side.web_chat]
        assert [m['role'] for m in side_rows] == ['user', 'assistant'], side_rows
        assert side_rows[1]['text'] == joke, side_rows[1]

        # ---- 8. a voice «стоп» drops a pending command, its own line speaks --
        stopped = App(make_settings(), tmp / 'stop')
        WebBridge(stopped).chat_command('расскажи анекдот')
        stopped.brain.stop_all()
        assert stopped.brain._chat_command is None, stopped.brain._chat_command
        assert stopped.brain.bubble, stopped.brain.bubble
        assert voice_requests(stopped.brain), stopped.brain.requests
        with stopped.web_chat_lock:
            stopped_rows = [dict(m) for m in stopped.web_chat]
        assert [m['role'] for m in stopped_rows] == ['user'], stopped_rows

        # ---- 9. a phrase that falls through to the mind is not captured twice -
        mind = App(make_settings(), tmp / 'mind')
        # command_kind() says «permission» while a confirmation is pending, but
        # this phrase is not a yes/no: heard_text() clears it and queues chat_ask
        mind.brain.pending_permission = {'kind': 'button', 'target': 'noop',
                                         'text': ''}
        res = WebBridge(mind).chat_command('расскажи про луну')
        assert res['kind'] == 'permission', res
        chat_ask = next(r for r in mind.brain.requests if r[0] == 'chat_ask')
        assert mind.brain._chat_command is None, mind.brain._chat_command
        with mind.web_chat_lock:
            mind_rows = [dict(m) for m in mind.web_chat]
        assert mind_rows == [], mind_rows
        assert any(o.get('op') == 'remove' for o in res['ops']), res
        # chat_ask journals its own user line; the mind answer must be the only
        # other one, not a duplicate of the bridge's temporary line
        mind.chat_ask(chat_ask[1], chat_ask[2])
        assert wait_for(lambda: len(mind.web_chat) == 2), mind.web_chat
        with mind.web_chat_lock:
            mind_rows = [dict(m) for m in mind.web_chat]
        assert [m['role'] for m in mind_rows] == ['user', 'assistant'], mind_rows
        assert mind_rows[0]['text'] == 'расскажи про луну', mind_rows[0]
        assert mind_rows[1]['text'] == 'Ответ', mind_rows[1]

        # ---- 10. a same-kind capture answer cannot join a finished context ----
        race = App(make_settings(), tmp / 'race')
        race_op = race._chat_note_user('панель', 'panel')
        race_id = (race_op.get('message') or {})['id']
        race_ctx = {
            'reply_to': race_id, 'voice': False, 'tag': None, 'ops': [],
            'texts': [], 'async': True, 'done': False,
            'reply_kinds': {'run_capture'}, 'fresh': False,
            'at': time.monotonic(),
            'sink': lambda text: race._chat_note_assistant(
                text, 'panel', reply_to=race_id),
        }
        race.brain._chat_command = race_ctx
        race.brain.chat_reply(
            'run_capture',
            lambda: race.brain.user_intent_answer(
                'панельный', options={'voice': True, 'bubble': True}))
        assert race.brain._chat_command is None, race.brain._chat_command
        assert race.brain.thinking is False, race.brain.thinking
        with race.web_chat_lock:
            race_rows = [dict(m) for m in race.web_chat]
        assert [m['role'] for m in race_rows] == ['user', 'assistant'], race_rows
        assert race_rows[1]['text'] == 'панельный', race_rows[1]
        # a later spoken capture with the same marker is normal speech, not panel
        race.brain.chat_reply(
            'run_capture',
            lambda: race.brain.user_intent_answer(
                'голосовой', options={'voice': True, 'bubble': True}))
        with race.web_chat_lock:
            race_rows = [dict(m) for m in race.web_chat]
        assert [m['role'] for m in race_rows] == ['user', 'assistant'], race_rows
        assert race_rows[1]['text'] == 'панельный', race_rows[1]
        assert race.brain.bubble and race.brain.bubble['text'] == 'голосовой', \
            race.brain.bubble
        assert voice_requests(race.brain), race.brain.requests
        # an empty capture answer must not leave the context blocking later turns
        empty_ctx = {
            'reply_to': race_id, 'voice': False, 'tag': None, 'ops': [],
            'texts': [], 'async': True, 'done': False,
            'reply_kinds': {'run_capture'}, 'fresh': False,
            'at': time.monotonic(),
            'sink': lambda text: race._chat_note_assistant(
                text, 'panel', reply_to=race_id),
        }
        race.brain._chat_command = empty_ctx
        race.brain.chat_reply(
            'run_capture',
            lambda: race.brain.user_intent_answer(
                '', options={'voice': True, 'bubble': True}))
        assert race.brain._chat_command is None, race.brain._chat_command
        with race.web_chat_lock:
            race_rows = [dict(m) for m in race.web_chat]
        assert [m['role'] for m in race_rows] == ['user', 'assistant'], race_rows
        assert race_rows[1]['text'] == 'панельный', race_rows[1]
        # a spoken capture serializes the voice while it runs
        race.brain.requests.clear()
        race.brain._voice_run({'id': 'race_capture', 'command': 'echo hi',
                               'capture': True, 'speak': 'Готово'}, {})
        assert race.brain.thinking is True, race.brain.thinking
        assert any(r[0] == 'run_capture' for r in race.brain.requests), \
            race.brain.requests
        race.brain.thinking = False

        # ---- 11. a silent rule stays silent even with chat voice on ---------
        silent = App(make_settings(chat_commands_voice=True), tmp / 'silent')
        silent_op = silent._chat_note_user('молча', 'panel')
        silent_id = (silent_op.get('message') or {})['id']
        silent.brain._chat_command = {
            'reply_to': silent_id, 'voice': True, 'tag': None, 'ops': [],
            'texts': [], 'async': False, 'done': False, 'fresh': False,
            'at': time.monotonic(),
            'sink': lambda text: silent._chat_note_assistant(
                text, 'panel', reply_to=silent_id),
        }
        assert silent.brain.user_intent_answer(
            'out', options={'voice': False, 'bubble': False}) is True
        with silent.web_chat_lock:
            silent_rows = [dict(m) for m in silent.web_chat]
        assert [m['role'] for m in silent_rows] == ['user', 'assistant'], silent_rows
        assert silent_rows[1]['text'] == 'out', silent_rows[1]
        assert not voice_requests(silent.brain), silent.brain.requests
        assert silent.brain.bubble is None, silent.brain.bubble

        # ---- 12. «Дерзкая 18+» tags both panel lines and hides them together -
        sassy_app = App(make_settings(sassy=True), tmp / 'sassy')
        sassy_bridge = WebBridge(sassy_app)
        res = sassy_bridge.chat_command('который час')
        assert res['kind'] == 'time', res
        with sassy_app.web_chat_lock:
            sassy_rows = [dict(m) for m in sassy_app.web_chat]
        assert [m['role'] for m in sassy_rows] == ['user', 'assistant'], sassy_rows
        assert all(m.get('tag') == 'sassy' for m in sassy_rows), sassy_rows
        off = [m['content'] for m in sassy_app._chat_thread(sassy=False)]
        on = [m['content'] for m in sassy_app._chat_thread(sassy=True)]
        assert off == [], off
        assert on == ['который час', res['reply']], on
    finally:
        senses.chat.joke = originals['chat_joke']
        senses.memory.joke_streak = originals['joke_streak']
        senses.memory.remember = originals['remember']
        senses.memory.recall = originals['recall']
        senses.chat.system_prompt = originals['chat_prompt']
        senses.chat.ask_stream = originals['chat_stream']
        senses.chat.recalled_note = originals['recalled_note']
        senses.GLib.idle_add = originals['idle_add']

    print('chat commands: ok')


main()
