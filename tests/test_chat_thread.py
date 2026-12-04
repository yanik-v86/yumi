#!/usr/bin/env python3
"""One transcript for the voice and the panel: journal, context and diary.

Run: python3 tests/test_chat_thread.py
"""
import copy
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import config  # noqa: E402
from yumi.ui import senses, webpanel  # noqa: E402
from yumi.ui.bridge import WebBridge  # noqa: E402


class Conversation:
    active = False


class Brain:
    conversation = Conversation()

    def reply_stream_begin(self):
        return None

    def reply_stream_chunk(self, _chunk):
        return None

    def reply_stream_end(self):
        return None

    def reply_stream_fail(self):
        return None

    def replied(self, _reply):
        return None


class App(webpanel.PanelMixin):
    """Only the pieces the transcript helpers touch; no GTK and no HTTP server."""

    def __init__(self, settings, tmp):
        self.settings = settings
        self.brain = Brain()
        self.web_chat_lock = threading.Lock()
        self.web_chat = []
        self.web_chat_rev = 0
        self.web_chat_ops = []
        self.web_chat_path = Path(tmp) / 'web-chat.json'
        self.web = None


class VoiceApp(webpanel.PanelMixin, senses.SensesMixin):
    """The voice worker's path through chat_ask, with the GTK bridge stubbed."""

    def __init__(self, settings, tmp):
        self.settings = settings
        self.brain = Brain()
        self.web_chat_lock = threading.Lock()
        self.web_chat = []
        self.web_chat_rev = 0
        self.web_chat_ops = []
        self.web_chat_path = Path(tmp) / 'web-chat.json'
        self.web = None
        self.ev = lambda fn: fn(self.brain)


class CommandBrain:
    """Only the pieces the typed-command bridge touches."""

    thinking = False
    listening = False

    def __init__(self):
        self.bubble_n = 0
        self.bubble = None
        self.ran = []

    def command_kind(self, text, alt=''):
        return 'button' if text == 'включи свет' else ''

    def wake_up(self, text):
        self.ran.append(text)
        self.bubble_n += 1
        self.bubble = {'id': self.bubble_n, 'text': text}           # heard_text echoes it
        self.bubble_n += 1
        self.bubble = {'id': self.bubble_n, 'text': 'Свет включён'}  # her answer


class CommandApp(App):
    """The same journal helpers, with a brain that claims one command."""

    def __init__(self, settings, tmp):
        super().__init__(settings, tmp)
        self.brain = CommandBrain()

    def _web_call(self, fn, timeout=30):
        return fn()


def make_settings(**extra):
    settings = copy.deepcopy(config.DEFAULT_SETTINGS)
    settings.update({'chat_one_thread': True, 'chat_memory': True,
                     'chat_history_n': 10, 'conversation_history_n': 20,
                     'conversation_gap_reset_min': 15, 'sassy': False})
    settings.update(extra)
    return settings


def main():
    tmp = Path(tempfile.mkdtemp(prefix='yumi-chat-thread-'))
    seen_histories = []
    remembered = []
    remembered_lock = threading.Lock()
    remembered_done = threading.Event()

    def fake_ask(settings, messages):
        seen_histories.append([dict(m) for m in messages])
        yield 'ok'

    def fake_remember(role, text, settings, tag=None):
        with remembered_lock:
            remembered.append((role, text, tag))
            if len(remembered) >= 2 and len(remembered) % 2 == 0:
                remembered_done.set()

    originals = {
        'system_prompt': webpanel.chat.system_prompt,
        'recalled_note': webpanel.chat.recalled_note,
        'ask_stream': webpanel.chat.ask_stream,
        'recall': webpanel.memory.recall,
        'remember': webpanel.memory.remember,
    }
    try:
        webpanel.chat.system_prompt = lambda lang, sassy, settings: 'sys'
        webpanel.chat.recalled_note = lambda turns, lang, settings: ''
        webpanel.chat.ask_stream = fake_ask
        webpanel.memory.recall = lambda query, settings, skip_recent=0: []
        webpanel.memory.remember = fake_remember

        # ---- the panel writes and remembers exactly once -------------------
        app = App(make_settings(), tmp)
        res = app._web_chat('  привет   юми ')
        assert res['reply'] == 'ok'
        assert remembered_done.wait(2), remembered
        assert remembered == [('user', 'привет юми', None), ('assistant', 'ok', None)]
        assert [m['source'] for m in app.web_chat] == ['panel', 'panel']
        assert app.web_chat[0]['text'] == 'привет юми'
        assert app.web_chat[1]['reply_to'] == app.web_chat[0]['id']
        assert app.web_chat_path.exists()
        # the prompt carries the previous exchange, not a duplicate of the question
        prompt = seen_histories[0]
        assert prompt[0] == {'role': 'system', 'content': 'sys'}
        assert prompt[-1] == {'role': 'user', 'content': 'привет юми'}
        assert len(prompt) == 2               # first turn: system + the question

        # ---- a spoken line sits in the same journal and signs the context --
        voice = app._chat_note_user('как дела', 'voice', speaker_label='Аня')
        assert voice and voice['message']['source'] == 'voice'
        res = app._web_chat('а что нового?')
        assert res['reply'] == 'ok'
        turns = app._chat_thread(sassy=False)
        assert {'role': 'user', 'content': 'Аня: как дела'} in turns, turns
        assert {'role': 'user', 'content': 'а что нового?'} in turns, turns
        assert turns.index({'role': 'user', 'content': 'Аня: как дела'}) < \
            turns.index({'role': 'user', 'content': 'а что нового?'}), turns

        # ---- failed questions stay visible but out of the mind -------------
        failed = app._chat_note_user('вопрос без ответа', 'voice')
        app._chat_mark_failed((failed.get('message') or {}).get('id'))
        assert any(m.get('text') == 'вопрос без ответа' for m in app.web_chat)
        assert all(m.get('content') != 'вопрос без ответа' for m in app._chat_thread())

        # ---- the brat's turns are hidden while sassy mode is off -----------
        app._chat_note_user('секрет', 'voice', tag='sassy')
        assert all(m.get('content') != 'секрет' for m in app._chat_thread(sassy=False))
        assert any(m.get('content') == 'секрет' for m in app._chat_thread(sassy=True))

        # ---- an old file without source is still a panel history -----------
        legacy = Path(tmp) / 'legacy.json'
        legacy.write_text(json.dumps([
            {'id': 'm1', 'role': 'user', 'text': 'старое', 'ts': 1.0},
            {'id': 'm2', 'role': 'assistant', 'text': 'ответ', 'ts': 2.0},
        ]))
        old = App(make_settings(), tmp)
        old.web_chat_path = legacy
        loaded = old.load_web_chat()
        assert [m['source'] for m in loaded] == ['panel', 'panel']

        # ---- the old two-thread switch still builds the old prompt ---------
        two = App(make_settings(chat_one_thread=False), tmp)
        two.web_chat = [
            {'id': 'm1', 'role': 'user', 'text': 'старое', 'ts': time.time(),
             'source': 'panel'},
            {'id': 'm2', 'role': 'assistant', 'text': 'ответ', 'ts': time.time(),
             'source': 'panel'},
        ]
        seen_histories.clear()
        two._web_chat('новое')
        prompt = seen_histories[0]
        assert {'role': 'user', 'content': 'старое'} in prompt
        assert prompt[-1] == {'role': 'user', 'content': 'новое'}

        # ---- a spoken question goes through the same journal --------------
        voice = VoiceApp(make_settings(), Path(tmp) / 'voice')
        seen_histories.clear()
        voice.chat_ask(
            [{'role': 'user', 'content': 'Аня: как дела'}],
            {'text': 'как дела', 'source': 'voice',
             'speaker': 'spk_01', 'speaker_label': 'Аня'})
        deadline = time.time() + 3
        while time.time() < deadline:
            with voice.web_chat_lock:
                if any(m.get('role') == 'assistant' for m in voice.web_chat):
                    break
            time.sleep(0.02)
        with voice.web_chat_lock:
            rows = [dict(m) for m in voice.web_chat]
        assert [m['source'] for m in rows] == ['voice', 'voice'], rows
        assert rows[0]['text'] == 'как дела'
        assert rows[0]['speaker_label'] == 'Аня'
        assert rows[1]['text'] == 'ok'
        # the prompt is built from the shared journal and keeps the voice label
        assert {'role': 'user', 'content': 'Аня: как дела'} in \
            seen_histories[0] or {'role': 'user', 'content': 'как дела'} in seen_histories[0]

        # ---- the Talk field runs a typed command through the same door -----
        command_app = CommandApp(make_settings(), Path(tmp) / 'command')
        bridge = WebBridge(command_app)
        res = bridge.chat_command('включи свет')
        assert res['kind'] == 'button' and res['queued'] is True, res
        assert res['reply'] == 'Свет включён', res
        assert command_app.brain.ran == ['включи свет'], command_app.brain.ran
        assert [m['role'] for m in command_app.web_chat] == ['user', 'assistant'], command_app.web_chat
        assert [m['source'] for m in command_app.web_chat] == ['panel', 'panel']
        assert command_app.web_chat[1]['text'] == 'Свет включён'
        res = bridge.chat_command('как дела')
        assert res['kind'] == '' and not res['queued'], res
        assert len(command_app.web_chat) == 2, 'a plain question must stay untouched'
    finally:
        webpanel.chat.system_prompt = originals['system_prompt']
        webpanel.chat.recalled_note = originals['recalled_note']
        webpanel.chat.ask_stream = originals['ask_stream']
        webpanel.memory.recall = originals['recall']
        webpanel.memory.remember = originals['remember']

    print('chat thread: ok')


main()
