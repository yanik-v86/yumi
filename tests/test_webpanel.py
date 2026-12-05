#!/usr/bin/env python3
"""The browser panel's HTTP face: catalog, lock, CSRF, settings and static files.
Run: python3 tests/test_webpanel.py"""
import copy
import http.cookiejar
import io
import json
import shutil
import socket
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import config, intents_bundle, intents_remote, quick_replies, user_intents  # noqa: E402
from yumi.clock import Clock  # noqa: E402
from yumi.ui.webpanel import PanelMixin  # noqa: E402
from yumi.webpanel import auth, catalog, server  # noqa: E402

assert __import__('yumi').__version__


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Bridge:
    """The smallest stand-in for yumi.ui.bridge.WebBridge."""

    def __init__(self, settings=None):
        self.settings = settings if settings is not None else copy.deepcopy(config.DEFAULT_SETTINGS)
        self.settings.setdefault('llm_providers', []).append(
            {'id': 'cloud', 'name': 'Cloud model', 'kind': 'openai',
             'url': 'https://example.test/v1', 'default_model': 'deepseek/deepseek-v4-flash',
             'enabled': True, 'models': []})
        self.applied = []
        self.saved = []
        self.voice_calls = []
        self.speaker_calls = []
        self.allowed = set()
        self.actions = [{'label': 'Term', 'label_ru': 'Терм', 'icon': 'terminal',
                         'command': 'foot', 'phrases': []}]
        self.note_items = []
        self.note_id = 0
        self.chat_items = []
        self.chat_journal = []
        self.chat_rev = 0
        self.ask_calls = []
        self.command_calls = []
        self.said_facts = []
        self.intents_log_reads = []
        self.intents_log_clears = 0
        self.chat_models_reads = 0
        self.chat_models_refreshes = []
        self.llm_checks = []

    def file_allowed(self, path):
        try:
            return Path(str(path)).expanduser().resolve() in self.allowed
        except (OSError, RuntimeError, ValueError):
            return False

    def _snap(self):
        return {
            'time': 1.0, 'version': 'test', 'uptime': 12,
            'settings': catalog.redact(self.settings),
            'settings_full': catalog.redact(self.settings),
            'state': {'mode': 'docked', 'monitor': None, 'shelf': [], 'colors': []},
            'runtime': {'mode': 'docked', 'out': True, 'sleeping': False,
                        'pinned': False, 'thinking': False, 'listening': False,
                        'busy': False, 'progress': False, 'bubble': 'привет',
                        'face': 'idle', 'monitor': None, 'monitors': 1,
                        'chat_models': ['one', 'two'], 'mics': [], 'unavailable': [],
                        'chat_models_info': {'provider': 'local',
                                             'models': ['one', 'two'], 'error': ''},
                        'palette': {}, 'ui_colors': {'accent': '#c9a7e0'},
                        'music': {'now_playing': None, 'volume': 50, 'resumable': False},
                        'wake_on': True, 'tap_ears': False, 'downloads': False,
                        'conversation': {'active': False, 'source': None, 'since': 0,
                                         'until': 0, 'remaining': 0, 'last_at': 0,
                                         'exchanges': 0, 'timeout': 10,
                                         'waiting_answer': False, 'reason': '', 'id': 0},
                        'conversation_active': False,
                        'speaker': {'enabled': bool(self.settings.get('speaker_verify')),
                                    'profiles': [{'id': 'v1', 'label': 'Голос 1'}],
                                    'participants': ['v1'],
                                    'current': {'id': 'v1', 'label': 'Голос 1',
                                                'status': 'known', 'score': 0.91},
                                    'last_event': 'recognized',
                                    'policy': self.settings.get('speaker_join_policy'),
                                    'model': {'ready': True, 'name': 'test', 'error': ''}},
                        'outfit': 'auto', 'shelf_count': 0, 'recent_count': 0,
                        'timer': {'seconds': 0, 'text': '', 'running': False,
                                  'pending': False, 'paused': False, 'done': False},
                        'clock': {'enabled': True, 'now_wall': 1000.0,
                                  'jobs_active': 2, 'jobs_persisted': 1,
                                  'next_due_at': 1010.0, 'last_fired_at': 999.0,
                                  'last_error': None},
                        'user_intents': {'enabled': True, 'revision': 0, 'count': 0,
                                         'path': '/tmp/user-intents',
                                         'log': {'level': 'off',
                                                 'path': '/tmp/user-intents.log',
                                                 'last_event_at': 0.0, 'errors': 0,
                                                 'lines': 0}}},
            'jobs': {'busy': False, 'current': None, 'queued': []},
            'panel': {'running': True},
            'features': {'ffmpeg': True},
        }

    def snapshot(self):
        return self._snap()

    def configs(self):
        return [{'name': 'settings', 'path': '/tmp/settings.json', 'exists': True,
                 'size': 2, 'mtime': 1.0, 'title': {'ru': 'Настройки'}, 'kind': 'settings'}]

    def config_get(self, name):
        return {'file': self.configs()[0], 'data': {}, 'text': '{}', 'writable': True}

    def config_save(self, name, value):
        self.saved.append((name, value))
        return {'saved': True, 'backup': '/tmp/backup.json'}

    def apply_settings(self, patch):
        self.applied.append(patch)
        self.settings.update(patch)
        return {'saved': patch, 'before': {}, 'restart': 'scale' in patch}

    def chat_models_status(self):
        self.chat_models_reads += 1
        return {'provider': self.settings.get('chat_provider'),
                'models': ['one', 'two'], 'error': ''}

    def chat_models_refresh(self, provider=None):
        self.chat_models_refreshes.append(provider)
        return {'provider': provider or self.settings.get('chat_provider'),
                'models': ['one', 'two'], 'error': ''}

    # ---- the shared provider registry
    def llm_providers(self):
        active = str(self.settings.get('chat_provider') or '')
        rows = []
        for rec in self.settings.get('llm_providers') or []:
            rows.append({**rec, 'active': rec['id'] == active, 'has_key': False,
                         'models_count': len(rec.get('models') or []), 'error': ''})
        return {'providers': rows, 'active_provider': active,
                'active_model': str(self.settings.get('chat_model') or '')}

    def llm_provider_save(self, record, key=None):
        from yumi import llm
        records = self.settings.get('llm_providers') or []
        clean = llm.validate_record(record, [r['id'] for r in records
                                             if r['id'] != record.get('id')])
        found = False
        for i, row in enumerate(records):
            if row['id'] == clean['id']:
                records[i] = clean
                found = True
        if not found:
            records.append(clean)
        self.settings['llm_providers'] = records
        return {'ok': True, 'provider': clean['id']}

    def llm_provider_delete(self, pid):
        self.settings['llm_providers'] = [r for r in self.settings['llm_providers']
                                          if r['id'] != pid]
        return {'ok': True, 'provider': pid}

    def llm_provider_select(self, pid):
        from yumi import llm
        llm.select(self.settings, pid)
        return {'ok': True, 'provider': pid, 'model': self.settings['chat_model']}

    def llm_provider_test(self, pid, timeout=4):
        return {'provider': pid, 'ok': True, 'models': ['one', 'two'], 'error': ''}

    def llm_provider_check(self, record, key=None, timeout=4):
        from yumi import llm
        clean = llm.validate_record(record)
        self.llm_checks.append((clean['id'], key))
        return {'provider': clean['id'], 'ok': True, 'models': ['one', 'two'], 'error': ''}

    def llm_models_refresh(self, pid, timeout=4):
        return {'provider': pid, 'models': ['one', 'two'], 'error': ''}

    def actions_get(self):
        return {'actions': self.actions, 'ring': [
            {'id': 'recent', 'label': 'Recent', 'icon': 'folder', 'custom': False,
             'off': False, 'fixed': False}],
            'ring_order': [], 'ring_off': [], 'icons': ['folder'],
            'icon_patterns': {'folder': ['#######'] * 7}}

    def actions_save(self, actions):
        self.actions = actions
        return {'saved': len(actions), 'backup': ''}

    # the same validating module the real PanelMixin calls, without GTK
    def user_intents_get(self):
        return user_intents.info()

    def user_intents_put(self, payload):
        if not isinstance(payload, dict) or 'revision' not in payload:
            raise ValueError('revision is required')
        current = user_intents.load()
        if int(payload['revision']) != current['revision']:
            raise user_intents.RevisionConflict('the file changed, reload first')
        saved = user_intents.save(payload)
        return {'version': saved['version'], 'revision': saved['revision'],
                'mtime': user_intents.info()['mtime'], 'intents': saved['intents']}

    def user_intents_import_zip(self, raw, name=''):
        saved = intents_bundle.import_bundle(raw, mode='replace')
        return {'version': saved['version'], 'revision': saved['revision'],
                'intents': saved['intents'], 'files': saved['files'],
                'signature': saved['signature'], 'warnings': saved['warnings'],
                'name': str(name or '')[:160]}

    def user_intents_export_zip(self):
        raw = intents_bundle.export_bundle()
        return {'data': raw, 'revision': user_intents.load()['revision']}

    def user_intents_remote_index(self):
        return {'url': 'https://example.org/intents/', 'bundles': [],
                'signature': {'status': 'unsigned'}, 'signature_required': False,
                'signature_available': intents_bundle.signature_available()}

    def user_intents_remote_install(self, bundle_id, mode='merge'):
        raise intents_remote.BadRepository('there is no such bundle in the repository')

    def user_intents_test(self, text):
        return user_intents.test_phrase(text)

    def user_intents_run(self, text):
        result = user_intents.test_phrase(text)
        return {**result, 'ran': bool(result['matched'])}

    def ask(self, text, speak=True):
        self.ask_calls.append((text, speak))
        return {'queued': True}

    def notes_list(self, limit=50):
        return list(reversed(self.note_items))[:limit]

    def notes_search(self, query, limit=50):
        q = str(query or '').lower()
        return [n for n in self.notes_list(limit) if q in n['text'].lower()]

    def notes_get(self, note_id):
        return next((n for n in self.note_items if n['id'] == int(note_id)), None)

    def notes_add(self, text, title=None, source='web'):
        self.note_id += 1
        note = {'id': self.note_id, 'title': title or str(text)[:80],
                'text': str(text), 'source': source, 'ts': 1.0, 'updated': 1.0}
        self.note_items.append(note)
        return note

    def notes_update(self, note_id, text, title=None):
        note = self.notes_get(note_id)
        if not note:
            return None
        note['text'] = str(text)
        if title:
            note['title'] = title
        return note

    def notes_delete(self, note_id):
        note = self.notes_get(note_id)
        if not note:
            raise ValueError('there is no such note')
        self.note_items.remove(note)
        return {'deleted': True, 'id': int(note_id)}

    def notes_clear(self):
        gone = len(self.note_items)
        self.note_items = []
        return {'deleted': gone}

    # quick replies use the real store: STATE_DIR is a temp folder in this test
    def quick_replies_list(self, q='', limit=500, lang=''):
        return quick_replies.list(q, limit, lang)

    def quick_replies_get(self, rid):
        return quick_replies.get(rid)

    def quick_replies_add(self, payload):
        return quick_replies.add(payload)

    def quick_replies_update(self, rid, payload):
        item = quick_replies.update(rid, payload)
        if not item:
            raise ValueError('there is no such quick reply')
        return item

    def quick_replies_delete(self, rid):
        if not quick_replies.delete(rid):
            raise ValueError('there is no such quick reply')
        return {'deleted': True, 'id': int(rid)}

    def quick_replies_reset(self):
        return {'count': quick_replies.reset()}

    def intents_log_get(self, limit=200, intent='', stage=''):
        self.intents_log_reads.append((limit, intent, stage))
        return {'items': [], 'info': {'level': 'off', 'lines': 0, 'errors': 0}}

    def intents_log_clear(self):
        self.intents_log_clears += 1
        return {'cleared': True, 'info': {'level': 'off', 'lines': 0, 'errors': 0}}

    def logs(self, name, lines):
        if name not in ('intents', 'yumi', 'judge', 'ears', 'web'):
            raise ValueError('unknown log')
        return {'name': name, 'path': '/tmp/yumi.log', 'text': 'line\n' * 3}

    def voice_engines(self):
        return {'activation': {'oww': {'available': False}, 'vosk': {'available': True}},
                'judge': {'whisper': {'available': True}, 'nemotron': {'available': False},
                          'gigaam': {'available': False}},
                'tts': {'available': False}}

    def voice_mics(self):
        self.voice_calls.append(('mics',))
        return {'mics': [{'name': 'plughw:1,0', 'label': 'Headset'}]}

    def voice_listen(self, seconds, engine=None):
        self.voice_calls.append(('listen', seconds, engine))
        return {'heard': 'фраза', 'engine': engine}

    def voice_test_wake(self, seconds, ear=None):
        self.voice_calls.append(('wake', seconds, ear))
        return {'woke': True, 'text': '', 'ear': ear, 'word': 'юми',
                'seconds': seconds, 'elapsed': 1.0}

    def voice_test(self, text=None, lang=None):
        self.voice_calls.append(('tts', text, lang))
        return {'text': text or 'sample', 'lang': lang, 'profile': {'pitch': 1.12}}

    def state_action(self, name, payload):
        return {'action': name}

    def facts_list(self, lang=None):
        return {'items': [{'id': 'test', 'text': 'A checked fact.',
                           'source': 'Test', 'url': 'https://example.org'}],
                'info': {'builtin': 24, 'custom': 0, 'total': 24, 'error': '', 'ok': True}}

    def facts_check(self, path=''):
        return {'path': path, 'builtin': 24, 'custom': 1, 'total': 25,
                'error': '', 'ok': True}

    def facts_say(self, fact_id=None):
        self.said_facts.append(fact_id)
        return {'ok': True, 'text': 'A checked fact.', 'fact': {'id': fact_id or 'test'}}

    # ---- the transfer: diagnostics, mic state, permissions, chat ops
    def doctor(self, sections=None, text=None):
        return {'started': 1.0, 'elapsed': 0.25,
                'sections': sections or ['engines'], 'checks': {},
                'summary': {'ok': True, 'failed': [], 'warnings': []}}

    def models_verify_cached(self):
        return {'checked': 1.0, 'models': {'oww': {'status': 'ok'}}}

    def models_verify(self):
        return {'checked': 2.0, 'models': {'oww': {'status': 'ok'}}}

    def models_record(self, names=None):
        return {'saved': names or ['oww'], 'models': {'oww': {'status': 'ok'}}}

    def voice_state(self):
        return {'state': 'watching', 'owner': 'wake', 'generation': 3,
                'since': 1.0, 'reason': '', 'wake_enabled': True, 'transitions': []}

    def voice_pause(self):
        return {'state': 'paused', 'generation': 4}

    def voice_resume(self):
        return {'state': 'watching', 'generation': 5}

    def voice_release(self):
        return {'state': 'missing', 'generation': 6}

    def speaker_status(self):
        self.speaker_snapshot = {
            'enabled': bool(self.settings.get('speaker_verify')),
            'profiles': [{'id': 'v1', 'label': 'Голос 1'}],
            'participants': ['v1'],
            'current': {'id': 'v1', 'label': 'Голос 1', 'status': 'known', 'score': 0.91},
            'last_event': 'recognized',
            'policy': self.settings.get('speaker_join_policy'),
            'model': {'ready': True, 'name': 'test', 'error': ''},
        }
        return self.speaker_snapshot

    def speaker_enroll(self):
        self.speaker_calls.append(('enroll',))
        return {'ok': True, 'id': 'v1', 'profiles': [{'id': 'v1', 'label': 'Голос 1'}]}

    def speaker_acquaintance(self):
        self.speaker_calls.append(('acquaintance',))
        return {'ok': True, 'started': True}

    def speaker_test(self):
        self.speaker_calls.append(('test',))
        return {'ok': True, 'speaker': {'id': 'v1', 'label': 'Голос 1',
                                        'status': 'known', 'score': 0.91}}

    def speaker_rename(self, pid, label):
        self.speaker_calls.append(('rename', pid, label))
        return {'ok': True, 'label': label, 'profiles': [{'id': pid, 'label': label}]}

    def speaker_delete(self, pid):
        self.speaker_calls.append(('delete', pid))
        return {'ok': True, 'deleted': pid, 'profiles': []}

    def speaker_clear_participants(self):
        self.speaker_calls.append(('clear',))
        return {'participants': [], 'current': None, 'last_event': ''}

    def permission_answer(self, decision, origin='panel'):
        return {'decided': True, 'decision': decision, 'origin': origin}

    def permissions_list(self):
        return {'allow': ['/tmp/ok'], 'deny': [], 'path': str(tmp / 'permissions.json')}

    def permissions_clear(self):
        return {'cleared': True}

    def chat_state(self):
        return {'messages': list(self.chat_items), 'rev': self.chat_rev}

    def chat_ops(self, since=0):
        return {'rev': self.chat_rev,
                'ops': [op for op in self.chat_journal if op['rev'] > since]}

    def chat(self, text):
        self.chat_rev += 2
        ops = [
            {'rev': self.chat_rev - 1, 'op': 'insert',
             'message': {'id': 'm1', 'role': 'user', 'text': text, 'ts': 1.0,
                         'source': 'panel'}},
            {'rev': self.chat_rev, 'op': 'insert',
             'message': {'id': 'm2', 'role': 'assistant', 'text': 'ok', 'ts': 2.0,
                         'source': 'panel'}},
        ]
        self.chat_journal.extend(ops)
        self.chat_items.extend(op['message'] for op in ops)
        return {'reply': 'ok', 'history': len(self.chat_items),
                'rev': self.chat_rev, 'ops': ops}

    def chat_command(self, text):
        self.command_calls.append(text)
        if text != 'включи свет':
            return {'kind': '', 'queued': False}
        self.chat_rev += 1
        op = {'rev': self.chat_rev, 'op': 'insert',
              'message': {'id': 'mm1', 'role': 'user', 'text': text, 'ts': 1.0,
                          'source': 'panel'}}
        self.chat_journal.append(op)
        self.chat_items.append(op['message'])
        return {'kind': 'button', 'queued': True, 'reply': '',
                'rev': self.chat_rev, 'ops': [op]}

    def chat_message_update(self, message_id, text):
        self.chat_rev += 1
        op = {'rev': self.chat_rev, 'op': 'update', 'id': str(message_id),
              'patch': {'text': str(text)}}
        self.chat_journal.append(op)
        return {'ok': True, 'rev': self.chat_rev, 'ops': [op]}

    def chat_message_remove(self, message_id):
        self.chat_rev += 1
        op = {'rev': self.chat_rev, 'op': 'remove', 'id': str(message_id)}
        self.chat_journal.append(op)
        return {'ok': True, 'rev': self.chat_rev, 'ops': [op]}

    def chat_clear(self):
        self.chat_rev += 1
        op = {'rev': self.chat_rev, 'op': 'clear'}
        self.chat_journal.append(op)
        self.chat_items = []
        return {'cleared': True, 'rev': self.chat_rev, 'ops': [op]}

    def __getattr__(self, name):
        def stub(*_a, **_k):
            return {} if not name.startswith('files_') else []
        return stub


tmp = Path(tempfile.mkdtemp(prefix='yumi-webpanel-'))
orig_state = config.STATE_DIR
orig_intents = user_intents.INTENTS_FILE
orig_intents_dir = user_intents.INTENTS_DIR
config.STATE_DIR = tmp
user_intents.INTENTS_DIR = tmp / 'user-intents'
user_intents.INTENTS_FILE = tmp / 'user_intents.json'
settings = copy.deepcopy(config.DEFAULT_SETTINGS)
settings['web_panel'] = True
settings['web_panel_host'] = '127.0.0.1'
settings['web_panel_port'] = free_port()
bridge = Bridge(settings)
panel = server.Panel(settings, bridge, config_dir=tmp)
assert panel.start(), panel.error
base = f'http://127.0.0.1:{panel.port}'

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(method, path, body=None, csrf=None, raw=False):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    if csrf:
        headers['X-Yumi-CSRF'] = csrf
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=10) as res:
            payload = res.read()
            return res.status, (payload if raw else json.loads(payload or b'null')), res.headers
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            parsed = json.loads(payload or b'null')
        except ValueError:
            parsed = payload
        return exc.code, parsed, exc.headers


try:
    # ---- catalog: every default is in the form map, every page exists
    schema = catalog.schema()
    keys = {entry['key'] for entry in schema['settings']}
    assert set(config.DEFAULT_SETTINGS) <= keys, set(config.DEFAULT_SETTINGS) - keys
    assert {'web_panel', 'web_panel_host', 'web_panel_port', 'web_panel_open',
            'web_panel_session_hours'} <= keys
    assert len(schema['pages']) == 18
    assert {page['id'] for page in schema['pages']} == {
        'dashboard', 'chat', 'notes', 'quick-replies', 'facts', 'files', 'music', 'voice',
        'doctor', 'buttons', 'user-intents', 'appearance', 'providers', 'settings', 'memory',
        'configs', 'security', 'logs'}
    entries = {entry['key']: entry for entry in schema['settings']}
    assert entries['chatter_facts']['type'] == 'select'
    assert entries['chatter_facts']['choices'] == ['off', 'mixed', 'only']
    assert entries['chatter_facts_file']['section'] == 'behavior'
    assert entries['user_intents']['section'] == 'mind'
    assert entries['user_intents']['title']['ru'] and entries['user_intents']['title']['en']
    assert entries['user_intents']['hint']['ru'] and entries['user_intents']['hint']['en']
    assert entries['intents_log_level']['section'] == 'mind'
    assert entries['intents_log_level']['choices'] == [
        'off', 'error', 'result', 'action', 'match', 'trace']
    assert entries['intents_log_include_text']['type'] == 'switch'
    assert (entries['intents_log_max_chars']['min'],
            entries['intents_log_max_chars']['max']) == (100, 8000)
    assert (entries['intents_log_max_lines']['min'],
            entries['intents_log_max_lines']['max']) == (100, 20000)
    assert catalog.validate_settings_patch({'intents_log_level': 'TRACE'}) == {
        'intents_log_level': 'trace'}
    assert catalog.validate_settings_patch({'intents_log_max_lines': '500'}) == {
        'intents_log_max_lines': 500}
    try:
        catalog.validate_settings_patch({'intents_log_level': 'verbose'})
        raise AssertionError('bad journal level accepted')
    except ValueError:
        pass
    assert catalog.validate_settings_patch({'chatter_facts': 'ONLY'}) == {'chatter_facts': 'only'}
    try:
        catalog.validate_settings_patch({'chatter_facts': 'sometimes'})
        raise AssertionError('bad chatter fact mode accepted')
    except ValueError:
        pass
    assert entries['wake_sensitivity']['type'] == 'select'
    assert entries['ui_lang']['type'] == 'select'
    assert entries['stt_echo']['type'] == 'switch'
    assert entries['stt_engine']['choices'] == ['whisper', 'nemotron', 'gigaam']
    assert entries['stt_engine']['hint']['ru'] and entries['stt_engine']['hint']['en']
    assert entries['stt_beam']['type'] == 'number'
    assert entries['stt_hotwords']['type'] == 'text'
    assert entries['stt_early_read']['section'] == 'ears'
    assert entries['stt_early_read']['page'] == 'voice'
    assert entries['stt_early_read']['type'] == 'switch'
    assert entries['stt_early_read']['choices'] == [True, False]
    assert entries['stt_early_read']['title']['ru'] and entries['stt_early_read']['title']['en']
    assert entries['stt_early_read']['hint']['ru'] and entries['stt_early_read']['hint']['en']
    assert entries['stt_stream']['type'] == 'switch'
    assert entries['stt_stream']['section'] == 'ears'
    assert entries['stt_stream_engine']['type'] == 'select'
    assert entries['stt_stream_engine']['choices'] == ['auto', 'nemotron', 'gigaam', 'vosk']
    assert (entries['stt_partial_interval_ms']['min'],
            entries['stt_partial_interval_ms']['max']) == (100, 1000)
    assert entries['stt_partial_interval_ms']['step'] == 50
    assert catalog.validate_settings_patch({'stt_stream': 'true'}) == {'stt_stream': True}
    assert entries['phrase_tail_ms']['section'] == 'ears'
    assert entries['phrase_tail_ms']['page'] == 'voice'
    assert (entries['phrase_tail_ms']['min'], entries['phrase_tail_ms']['max'],
            entries['phrase_tail_ms']['step']) == (300, 3000, 50)
    assert catalog.validate_settings_patch({'stt_early_read': 'false'}) == {
        'stt_early_read': False}
    assert catalog.validate_settings_patch({'stt_early_read': True}) == {
        'stt_early_read': True}
    assert catalog.validate_settings_patch({'phrase_tail_ms': '600'}) == {
        'phrase_tail_ms': 600}
    try:
        catalog.validate_settings_patch({'phrase_tail_ms': '200'})
        raise AssertionError('phrase tail below the daemon clamp accepted')
    except ValueError:
        pass
    assert (entries['stt_beam']['min'], entries['stt_beam']['max'],
            entries['stt_beam']['step']) == (1, 16, 1)
    assert catalog.validate_settings_patch({'stt_beam': '8'}) == {'stt_beam': 8}
    try:
        catalog.validate_settings_patch({'stt_beam': 32})
        raise AssertionError('bad beam accepted')
    except ValueError:
        pass
    assert entries['voice_vol']['type'] == 'range'
    assert entries['tts_pitch']['type'] == 'range'
    assert entries['nlu_confidence']['type'] == 'range', entries.get('nlu_confidence')
    assert (entries['nlu_confidence']['min'], entries['nlu_confidence']['max'],
            entries['nlu_confidence']['step']) == (0.5, 1.0, 0.05)
    assert entries['tts_ru_speaker']['type'] == 'select'
    assert entries['tts_en_speaker']['choices'][0] == 'en_0'
    assert entries['tts_ru_model']['type'] == 'select'
    assert entries['conversation_mode']['type'] == 'switch'
    assert entries['conversation_timeout_s']['type'] == 'select'
    assert entries['conversation_timeout_s']['choices'] == [5, 8, 10, 15, 20]
    assert entries['conversation_gap_reset_min']['type'] == 'select'
    assert entries['conversation_history_n']['choices'] == [4, 10, 16, 20, 30]
    # every dialogue knob, including the on/off switch, lives only in Settings
    conv_keys = ('conversation_mode', 'conversation_timeout_s',
                 'conversation_gap_reset_min', 'conversation_history_n')
    assert all(entries[key]['section'] == 'dialogue' for key in conv_keys)
    assert all(entries[key]['page'] == 'settings' for key in conv_keys)
    assert 'dialogue' in {section['id'] for section in schema['sections']}
    assert catalog.validate_settings_patch({'tts_pitch': '1.3'}) == {'tts_pitch': 1.3}
    assert catalog.validate_settings_patch({'nlu_confidence': '0.9'}) == {'nlu_confidence': 0.9}
    try:
        catalog.validate_settings_patch({'tts_pitch': 3})
        raise AssertionError('bad pitch accepted')
    except ValueError:
        pass
    try:
        catalog.validate_settings_patch({'nlu_confidence': 2})
        raise AssertionError('bad confidence accepted')
    except ValueError:
        pass
    assert catalog.redact({'music_jellyfin_password': 'secret'})['music_jellyfin_password'] == catalog.MASK
    assert entries['llm_providers']['hidden'] and entries['llm_providers']['section'] == 'mind'
    assert entries['chat_provider']['choices'] == ['local']
    assert entries['chat_provider']['choice_labels']['local'] == 'Local model'
    dynamic = catalog.schema({'chat_provider': 'local', 'llm_providers': [
        {'id': 'local', 'name': 'Local model', 'kind': 'ollama',
         'url': 'http://127.0.0.1:11434', 'default_model': 'm', 'enabled': True, 'models': []},
        {'id': 'cloud', 'name': 'Cloud model', 'kind': 'openai',
         'url': 'https://example.test/v1', 'default_model': 'm', 'enabled': True, 'models': []}]})
    dynamic_entries = {entry['key']: entry for entry in dynamic['settings']}
    assert dynamic_entries['chat_provider']['choices'] == ['local', 'cloud']
    assert dynamic_entries['chat_provider']['choice_labels']['cloud'] == 'Cloud model'
    # the answer model offers only what the active provider has in the registry
    model_settings = {'chat_provider': 'cloud', 'chat_model': 'stale', 'llm_providers': [
        {'id': 'cloud', 'name': 'Cloud model', 'kind': 'openai',
         'url': 'https://example.test/v1', 'default_model': 'one',
         'enabled': True, 'models': ['one', 'two']}]}
    model_entries = {e['key']: e for e in catalog.schema(model_settings)['settings']}
    assert model_entries['chat_model']['type'] == 'select'
    assert model_entries['chat_model']['choices'] == ['one', 'two']
    assert catalog.coerce('llm_providers', [
        {'id': 'other', 'name': 'Other', 'kind': 'ollama', 'url': 'http://127.0.0.1:1',
         'default_model': 'm', 'enabled': True, 'models': []},
        {'id': 'bad', 'name': 'Bad', 'kind': 'ftp', 'url': 'ftp://x', 'default_model': 'm'},
    ]) == [{'id': 'other', 'name': 'Other', 'kind': 'ollama', 'url': 'http://127.0.0.1:1',
            'default_model': 'm', 'enabled': True, 'models': []}]
    assert catalog.validate_settings_patch({'web_panel': True, 'web_panel_port': '9000'}) == {
        'web_panel': True, 'web_panel_port': 9000}
    try:
        catalog.validate_settings_patch({'nonsense': 1})
        raise AssertionError('unknown key accepted')
    except ValueError:
        pass
    try:
        catalog.validate_settings_patch({'web_panel_port': 5})
        raise AssertionError('bad port accepted')
    except ValueError:
        pass

    # ---- actions: a browser save keeps the declarative voice fields; bad ones
    # are dropped or coerced instead of spoiling the button
    cleaned = PanelMixin._clean_actions(None, [{
        'command': 'open', 'label': 'Open', 'phrases': ['открой'],
        'id': 'open_browser', 'priority': '7', 'requires_confirmation': True,
        'entities': {'volume': True, 'nonsense': True, 'time': False},
        'speak': 'Готово', 'url': 'https://example.org/?q={query}',
    }])
    assert cleaned[0]['id'] == 'open_browser' and cleaned[0]['priority'] == 7
    assert cleaned[0]['requires_confirmation'] is True
    assert cleaned[0]['entities'] == {'volume': True}, cleaned[0]['entities']
    assert cleaned[0]['phrases'] == ['открой'] and cleaned[0]['url'].endswith('{query}')

    # ---- auth: signed sessions, CSRF, token rotation keeps sessions, rate limit
    store = tmp / 'auth.json'
    a = auth.Auth(store, 1)
    assert len(a.token) >= 24 and oct(store.stat().st_mode & 0o777) == '0o600'
    session, csrf, exp = a.issue()
    assert a.verify(session) and not a.verify(session + 'x') and a.csrf_for(session) == csrf
    old_token = a.token
    restarted = auth.Auth(store, 1)
    assert restarted.verify(session), 'a restart must keep signed sessions'
    restarted.rotate()
    assert restarted.token != old_token and restarted.verify(session)
    for _ in range(10):
        restarted.fail('1.2.3.4')
    assert restarted.blocked('1.2.3.4') and not restarted.blocked('5.6.7.8')
    restarted.success('1.2.3.4')
    assert not restarted.blocked('1.2.3.4')

    # ---- HTTP: public surface, login, CSRF, settings, static
    code, data, _ = call('GET', '/api/session')
    assert code == 200 and data['authed'] is False and data['version']
    code, data, _ = call('GET', '/api/status')
    assert code == 401, (code, data)
    code, data, _ = call('POST', '/api/login', {'token': 'wrong'})
    assert code == 403
    code, data, _ = call('POST', '/api/login', {'token': panel.auth.token})
    assert code == 200 and data['csrf'], (code, data)
    csrf = data['csrf']
    cookie = next(c.value for c in jar if c.name == auth.CSRF_COOKIE)
    assert cookie == csrf

    code, data, _ = call('GET', '/api/status')
    assert code == 200 and data['runtime']['bubble'] == 'привет'
    assert data['runtime']['conversation_active'] is False
    assert data['runtime']['conversation']['active'] is False
    assert data['runtime']['clock']['jobs_active'] == 2
    assert data['runtime']['clock']['last_error'] is None
    assert data['runtime']['user_intents']['log']['level'] == 'off'
    assert data['runtime']['user_intents']['log']['lines'] == 0
    # the real snapshot helper reads the same shape from Brain.clock
    snap_panel = PanelMixin.__new__(PanelMixin)
    snap_panel.brain = SimpleNamespace(clock=Clock(now_wall=lambda: 1000.0))
    assert snap_panel._web_clock_snapshot()['jobs_active'] == 0
    assert snap_panel._web_clock_snapshot()['enabled'] is True
    code, data, _ = call('GET', '/api/schema')
    assert code == 200 and data['version'] and data['pages']
    code, data, _ = call('GET', '/api/actions')
    assert code == 200 and data['icon_patterns']['folder']

    # your own intents: CRUD, revision conflicts, a safe import and a dry-run test
    code, data, _ = call('GET', '/api/user-intents')
    assert code == 200 and data['version'] == 1 and data['revision'] == 0
    assert data['intents'] == []
    intent = {'id': 'lamp', 'name': 'Лампа', 'enabled': True,
              'phrases': ['сделай свет'], 'keywords': [],
              'action': {'type': 'say', 'value': 'Я бы включила, но лампы нет'},
              'speak': 'Я бы включила, но лампы нет', 'priority': 0,
              'requires_confirmation': False}
    captured = {'id': 'news', 'name': 'Новости', 'enabled': True,
                'phrases': ['новости'], 'keywords': [],
                'action': {'type': 'command', 'value': 'news'},
                'speak': 'Новости: {stdout}', 'capture': True, 'priority': 0,
                'voice_answer': False, 'bubble_answer': True, 'bubble_limit': 150,
                'voice_text': 'Голос: {stdout}', 'bubble_text': 'Бабла: {stdout}',
                'requires_confirmation': False}
    code, data, _ = call('PUT', '/api/user-intents',
                         {'version': 1, 'revision': 0, 'intents': [intent, captured]})
    assert code == 403, 'user intents without CSRF must fail'
    code, data, _ = call('PUT', '/api/user-intents',
                         {'version': 1, 'revision': 0, 'intents': [intent, captured]},
                         csrf=csrf)
    assert code == 200 and data['revision'] == 1 and data['intents'][0]['id'] == 'lamp'
    assert data['intents'][1]['id'] == 'news' and data['intents'][1]['capture'] is True
    assert data['intents'][0]['capture'] is False
    assert data['intents'][0]['bubble_limit'] == 1000
    store = user_intents.INTENTS_DIR
    assert (store / 'lamp' / 'intent.json').is_file()
    assert (store / 'news' / 'intent.json').is_file()
    assert json.loads((store / 'index.json').read_text(encoding='utf-8'))['revision'] == 1
    news = data['intents'][1]
    assert news['voice_answer'] is False and news['bubble_answer'] is True
    assert news['bubble_limit'] == 150
    assert news['voice_text'] == 'Голос: {stdout}'
    assert news['bubble_text'] == 'Бабла: {stdout}'
    code, data, _ = call('POST', '/api/user-intents/test', {'text': 'сделай свет'}, csrf=csrf)
    assert code == 200 and data['matched'] and data['intent']['id'] == 'lamp'
    assert data['score'] == 1.0 and data['source'] == 'user-intents'
    code, data, _ = call('POST', '/api/user-intents/test', {'text': 'новости'}, csrf=csrf)
    assert code == 200 and data['matched'] and data['intent']['capture'] is True
    code, data, _ = call('POST', '/api/user-intents/test', {'text': 'совсем другое'}, csrf=csrf)
    assert code == 200 and data['matched'] is False

    # the card's Test button runs the matched intent through the same bridge path
    code, data, _ = call('POST', '/api/user-intents/run', {'text': 'новости'})
    assert code == 403, 'running an intent without CSRF must fail'
    code, data, _ = call('POST', '/api/user-intents/run', {'text': 'новости'}, csrf=csrf)
    assert code == 200 and data['matched'] and data['ran'] is True
    assert data['intent']['id'] == 'news' and data['intent']['capture'] is True
    code, data, _ = call('POST', '/api/user-intents/run',
                         {'text': 'совсем другое'}, csrf=csrf)
    assert code == 200 and data['matched'] is False and data['ran'] is False

    # the action journal: authenticated read, filtered, CSRF on clearing
    code, data, _ = call('GET', '/api/user-intents/log?limit=25&intent=lamp&stage=match')
    assert code == 200 and data['items'] == [] and data['info']['level'] == 'off'
    assert bridge.intents_log_reads[-1] == (25, 'lamp', 'match')
    code, data, _ = call('POST', '/api/user-intents/log/clear')
    assert code == 403, 'clearing the journal without CSRF must fail'
    code, data, _ = call('POST', '/api/user-intents/log/clear', csrf=csrf)
    assert code == 200 and data['cleared'] is True and bridge.intents_log_clears == 1
    audit = panel.audit_tail(20)
    assert any(item.get('action') == 'intents-log-clear' for item in audit)
    # a clear publishes one safe summary; the browser listens for intents_log
    events = panel.bus.subscribe()
    try:
        code, data, _ = call('POST', '/api/user-intents/log/clear', csrf=csrf)
        assert code == 200
        seen = []
        while not events.empty():
            seen.append(events.get_nowait())
        assert [e['event'] for e in seen] == ['intents_log'], seen
        assert seen[0]['data']['lines'] == 0
    finally:
        panel.bus.unsubscribe(events)
    code, data, _ = call('GET', '/api/logs?name=intents&lines=20')
    assert code == 200 and data['name'] == 'intents'

    code, data, _ = call('PUT', '/api/user-intents',
                         {'version': 1, 'revision': 0, 'intents': []}, csrf=csrf)
    assert code == 409, (code, data)

    # ZIP export and import round-trip through the real HTTP face
    code, exported, headers = call('GET', '/api/user-intents/export.zip', raw=True)
    assert code == 200 and exported[:2] == b'PK'
    assert 'user_intents.zip' in headers.get('Content-Disposition', '')
    assert b'lamp' in exported
    # a bad archive is rejected before a single file is touched
    index_file = user_intents.INTENTS_DIR / user_intents.INDEX_FILE
    before = index_file.read_bytes()
    boundary = '----yumi-test-boundary'

    def upload_zip(payload, filename='user_intents.zip', token=csrf):
        body = (f'--{boundary}\r\n'
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f'Content-Type: application/zip\r\n\r\n').encode() + payload \
            + f'\r\n--{boundary}--\r\n'.encode()
        req = urllib.request.Request(base + '/api/user-intents/import.zip', data=body,
                                     method='POST', headers={
                                         'X-Yumi-CSRF': token or '',
                                         'Content-Type': f'multipart/form-data; boundary={boundary}'})
        try:
            with opener.open(req, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    code, data = upload_zip(b'{broken')
    assert code == 400 and index_file.read_bytes() == before
    code, data = upload_zip(exported, token=None)
    assert code == 403, 'a ZIP import without CSRF must fail'
    code, data = upload_zip(exported)
    assert code == 200 and data['revision'] == 2 and data['intents'][0]['id'] == 'lamp'
    assert data['signature']['status'] == 'unsigned' and data['files'] >= 3
    assert any(item.get('action') == 'user-intents-import-zip' for item in panel.audit_tail(20))

    # the official repository endpoints: read-only catalog, explicit install
    code, data, _ = call('GET', '/api/user-intents/remote')
    assert code == 200 and data['bundles'] == []
    code, data, _ = call('POST', '/api/user-intents/remote/install', {'id': 'nope'})
    assert code == 403, 'installing a remote bundle without CSRF must fail'
    code, data, _ = call('POST', '/api/user-intents/remote/install', {'id': 'nope'}, csrf=csrf)
    assert code == 400 and data['ok'] is False

    # the fact book: no model, explicit sources, CSRF on every mutation
    code, data, _ = call('GET', '/api/facts?lang=ru')
    assert code == 200 and data['items'][0]['id'] == 'test', (code, data)
    code, data, _ = call('POST', '/api/facts/check', {'path': '/tmp/facts.json'})
    assert code == 403
    code, data, _ = call('POST', '/api/facts/check', {'path': '/tmp/facts.json'}, csrf=csrf)
    assert code == 200 and data['ok'] and data['custom'] == 1, (code, data)
    code, data, _ = call('POST', '/api/facts/say', {'id': 'test'})
    assert code == 403
    code, data, _ = call('POST', '/api/facts/say', {'id': 'test'}, csrf=csrf)
    assert code == 200 and data['ok'] and bridge.said_facts[-1] == 'test', (code, data)

    # a browser save of a button keeps its declarative voice metadata
    full = {'label': 'Term', 'label_ru': 'Терм', 'icon': 'terminal', 'command': 'foot',
            'phrases': ['открой терминал'], 'speak': 'Ок', 'id': 'open_term',
            'priority': 3, 'requires_confirmation': True, 'entities': {'volume': True}}
    code, data, _ = call('PUT', '/api/actions', {'actions': [full]})
    assert code == 403, 'actions without CSRF must fail'
    code, data, _ = call('PUT', '/api/actions', {'actions': [full]}, csrf=csrf)
    assert code == 200 and data['saved'] == 1, (code, data)
    code, data, _ = call('GET', '/api/actions')
    assert code == 200 and data['actions'][0]['id'] == 'open_term'
    assert data['actions'][0]['requires_confirmation'] is True
    assert data['actions'][0]['entities'] == {'volume': True}

    # the pending requires_confirmation command can be answered from the browser
    code, data, _ = call('POST', '/api/nlu/confirm', {'ok': True})
    assert code == 403, 'a confirmation without CSRF must fail'
    code, data, _ = call('POST', '/api/nlu/confirm', {'ok': True}, csrf=csrf)
    assert code == 200 and data['ok'] is True, (code, data)

    # ---- transfer: diagnostics, mic state, permissions and chat ops
    code, data, _ = call('POST', '/api/doctor', {'sections': ['engines']})
    assert code == 403, 'doctor without CSRF must fail'
    code, data, _ = call('POST', '/api/doctor', {'sections': ['engines']}, csrf=csrf)
    assert code == 200 and data['summary']['ok'] is True, (code, data)
    code, data, _ = call('GET', '/api/models')
    assert code == 200 and data['models']['oww']['status'] == 'ok'
    code, data, _ = call('POST', '/api/models/verify', {}, csrf=csrf)
    assert code == 200 and data['checked'] == 2.0
    code, data, _ = call('POST', '/api/models/record', {'names': ['oww']}, csrf=csrf)
    assert code == 200 and data['saved'] == ['oww']

    code, data, _ = call('GET', '/api/permissions')
    assert code == 200 and data['allow'] == ['/tmp/ok']
    code, data, _ = call('POST', '/api/permissions/answer', {'decision': 'deny'})
    assert code == 403
    code, data, _ = call('POST', '/api/permissions/answer', {'decision': 'maybe'}, csrf=csrf)
    assert code == 400
    code, data, _ = call('POST', '/api/permissions/answer', {'decision': 'always'}, csrf=csrf)
    assert code == 200 and data['decision'] == 'always', (code, data)
    code, data, _ = call('POST', '/api/permissions/clear', {}, csrf=csrf)
    assert code == 200 and data['cleared'] is True

    code, data, _ = call('GET', '/api/voice/state')
    assert code == 200 and data['state']['state'] == 'watching'
    code, data, _ = call('POST', '/api/voice/pause', {}, csrf=csrf)
    assert code == 200 and data['state']['generation'] == 4
    code, data, _ = call('POST', '/api/voice/resume', {}, csrf=csrf)
    assert code == 200 and data['state']['generation'] == 5
    code, data, _ = call('POST', '/api/voice/release', {}, csrf=csrf)
    assert code == 200 and data['state']['generation'] == 6

    code, data, _ = call('POST', '/api/ask', {'text': '  включи свет  ', 'speak': True})
    assert code == 403, 'ask without CSRF must fail'
    code, data, _ = call('POST', '/api/ask', {'text': '  включи свет  ', 'speak': True}, csrf=csrf)
    assert code == 200 and data['queued'] is True, (code, data)
    assert bridge.ask_calls[-1] == ('включи свет', True)
    code, data, _ = call('POST', '/api/ask', {'text': '   '}, csrf=csrf)
    assert code == 400

    # the brain model list is separate from the /api/models file checksums
    code, data, _ = call('GET', '/api/chat/models')
    assert code == 200 and data['models'] == ['one', 'two'], (code, data)
    assert bridge.chat_models_reads >= 1
    code, data, _ = call('POST', '/api/chat/models/refresh', {})
    assert code == 403, 'a model refresh without CSRF must fail'
    code, data, _ = call('POST', '/api/chat/models/refresh', {}, csrf=csrf)
    assert code == 200 and data['models'] == ['one', 'two'], (code, data)
    assert bridge.chat_models_refreshes[-1] is None
    code, data, _ = call('POST', '/api/chat/models/refresh',
                         {'provider': 'cloud'}, csrf=csrf)
    assert code == 200 and data['provider'] == 'cloud', (code, data)
    assert bridge.chat_models_refreshes[-1] == 'cloud'
    code, data, _ = call('POST', '/api/chat/models/refresh',
                         {'provider': 'nope'}, csrf=csrf)
    assert code == 400

    # the shared provider registry: no key ever appears in an answer or an audit
    code, data, _ = call('GET', '/api/llm/providers')
    assert code == 200 and {p['id'] for p in data['providers']} == {'local', 'cloud'}, data
    assert all('key' not in p for p in data['providers'])
    code, data, _ = call('POST', '/api/llm/providers',
                         {'record': {'id': 'one', 'name': 'One', 'kind': 'ollama',
                                     'url': 'http://127.0.0.1:1', 'default_model': 'm',
                                     'enabled': True, 'models': []}, 'key': 'topsecret'},
                         csrf=csrf)
    assert code == 200, data
    new = [p for p in bridge.llm_providers()['providers'] if p['id'] == 'one'][0]
    assert 'topsecret' not in str(new)
    # a form draft is checked before saving, without creating anything or leaking the key
    draft_record = {'id': 'draft', 'name': 'Draft', 'kind': 'openai',
                    'url': 'https://example.test/v1', 'default_model': 'x',
                    'enabled': True, 'models': []}
    code, data, _ = call('POST', '/api/llm/providers/check',
                         {'record': draft_record, 'key': 'draftsecret'})
    assert code == 403, 'a draft check without CSRF must fail'
    code, data, _ = call('POST', '/api/llm/providers/check',
                         {'record': draft_record, 'key': 'draftsecret'}, csrf=csrf)
    assert code == 200 and data['models'] == ['one', 'two'], data
    assert 'draftsecret' not in str(data)
    assert bridge.llm_checks[-1] == ('draft', 'draftsecret')
    assert 'draft' not in {p['id'] for p in bridge.llm_providers()['providers']}
    assert all('draftsecret' not in str(item) for item in panel.audit_tail(20))
    code, data, _ = call('POST', '/api/llm/providers/check',
                         {'record': {**draft_record, 'id': 'BAD ID'}}, csrf=csrf)
    assert code == 400, data
    code, data, _ = call('POST', '/api/llm/providers/one/test', {}, csrf=csrf)
    assert code == 200 and data['ok'] and 'topsecret' not in str(data), data
    code, data, _ = call('POST', '/api/llm/providers/one/models/refresh', {}, csrf=csrf)
    assert code == 200 and data['models'] == ['one', 'two'], data
    code, data, _ = call('POST', '/api/llm/providers/one/select', {}, csrf=csrf)
    assert code == 200 and data['provider'] == 'one', data
    code, data, _ = call('POST', '/api/llm/providers/one/select', {})
    assert code == 403, 'select without CSRF must fail'
    code, data, _ = call('DELETE', '/api/llm/providers/one', csrf=csrf)
    assert code == 200, data          # the mock allows deleting the active one
    code, data, _ = call('DELETE', '/api/llm/providers/nope', csrf=csrf)
    assert code == 400, data
    code, data, _ = call('PUT', '/api/llm/providers/local',
                         {'record': {'id': 'renamed', 'name': 'Local', 'kind': 'ollama',
                                     'url': 'http://127.0.0.1:11434', 'default_model': 'm'}},
                         csrf=csrf)
    assert code == 400, 'the provider id cannot change'

    code, data, _ = call('GET', '/api/chat/history')
    assert code == 200 and data['messages'] == [] and data['rev'] == 0
    code, data, _ = call('POST', '/api/chat', {'text': 'привет'})
    assert code == 403, 'chat without CSRF must fail'
    code, data, _ = call('POST', '/api/chat', {'text': 'привет'}, csrf=csrf)
    assert code == 200 and [op['op'] for op in data['ops']] == ['insert', 'insert'], (code, data)
    assert data['rev'] == 2
    code, data, _ = call('GET', '/api/chat/ops?since=1')
    assert code == 200 and len(data['ops']) == 1 and data['rev'] == 2
    code, data, _ = call('GET', '/api/chat/history')
    assert code == 200 and len(data['messages']) == 2 and data['rev'] == 2
    code, data, _ = call('POST', '/api/chat/message/update',
                         {'id': 'm1', 'text': 'правка'}, csrf=csrf)
    assert code == 200 and data['ops'][0]['op'] == 'update'
    code, data, _ = call('POST', '/api/chat/message/remove', {'id': 'm2'}, csrf=csrf)
    assert code == 200 and data['ops'][0]['op'] == 'remove'
    code, data, _ = call('DELETE', '/api/chat/history', csrf=csrf)
    assert code == 200 and data['ops'][0]['op'] == 'clear'
    code, data, _ = call('GET', '/api/chat/history')
    assert code == 200 and data['messages'] == [] and data['rev'] == 5

    # the Talk field asks the local skills first; only the mind otherwise
    code, data, _ = call('POST', '/api/chat/command', {'text': 'включи свет'})
    assert code == 403, 'a command without CSRF must fail'
    code, data, _ = call('POST', '/api/chat/command', {'text': 'включи свет'}, csrf=csrf)
    assert code == 200 and data['kind'] == 'button' and data['queued'] is True, (code, data)
    assert bridge.command_calls[-1] == 'включи свет'
    code, data, _ = call('POST', '/api/chat/command', {'text': 'привет'}, csrf=csrf)
    assert code == 200 and data['kind'] == '' and bridge.command_calls[-1] == 'привет'
    code, data, _ = call('POST', '/api/chat/command', {'text': '   '}, csrf=csrf)
    assert code == 400

    code, data, _ = call('PATCH', '/api/settings', {'patch': {'chatter': False}})
    assert code == 403, 'a mutation without CSRF must fail'
    code, data, _ = call('PATCH', '/api/settings', {'patch': {'chatter': False}}, csrf=csrf)
    assert code == 200 and bridge.applied[-1] == {'chatter': False}
    assert data['settings']['chatter'] is False

    code, data, _ = call('PATCH', '/api/settings',
                         {'patch': {'conversation_mode': True}}, csrf=csrf)
    assert code == 200 and bridge.applied[-1] == {'conversation_mode': True}
    assert data['settings']['conversation_mode'] is True

    code, data, _ = call('GET', '/api/config/settings')
    assert code == 200 and data['writable'] and data['text'] == '{}'
    code, data, _ = call('PUT', '/api/config/settings',
                         {'data': {'chatter': False}}, csrf=csrf)
    assert code == 200 and bridge.saved[-1] == ('settings', {'chatter': False})
    code, data, _ = call('GET', '/api/config/nope')
    assert code == 400

    # voice pickers: engines, activation test, judge test, TTS sample
    code, data, _ = call('GET', '/api/voice/engines')
    assert code == 200 and data['activation']['vosk']['available'] is True
    code, data, _ = call('POST', '/api/voice/test-wake',
                         {'seconds': 5, 'ear': 'vosk'}, csrf=csrf)
    assert code == 200 and data['woke'] is True
    code, data, _ = call('POST', '/api/voice/listen',
                         {'seconds': 5, 'engine': 'nemotron'}, csrf=csrf)
    assert code == 200 and data['engine'] == 'nemotron'
    code, data, _ = call('POST', '/api/voice/listen',
                         {'seconds': 5, 'engine': 'gigaam'}, csrf=csrf)
    assert code == 200 and data['engine'] == 'gigaam'
    code, data, _ = call('POST', '/api/voice/test',
                         {'text': 'Привет', 'lang': 'ru'}, csrf=csrf)
    assert code == 200 and data['lang'] == 'ru'
    assert bridge.voice_calls[-4:] == [('wake', 5.0, 'vosk'), ('listen', 5.0, 'nemotron'),
                                       ('listen', 5.0, 'gigaam'),
                                       ('tts', 'Привет', 'ru')], bridge.voice_calls
    code, data, _ = call('GET', '/api/voice/mics')
    assert code == 200 and data['mics'] == [{'name': 'plughw:1,0', 'label': 'Headset'}], data

    # voice profiles: public status, CSRF on mutations, shared actions, live setting
    code, data, _ = call('GET', '/api/speaker')
    assert code == 200 and data['speaker']['profiles'] == [{'id': 'v1', 'label': 'Голос 1'}]
    assert 'embedding' not in json.dumps(data) and 'vector' not in json.dumps(data)
    for path, payload in (('enroll', {}), ('acquaintance', {}), ('test', {}),
                          ('rename', {'id': 'v1', 'label': 'Голос 2'}),
                          ('delete', {'id': 'v1'}), ('clear', {})):
        code, data, _ = call('POST', '/api/speaker/' + path, payload)
        assert code == 403, (path, code, data)
    code, data, _ = call('POST', '/api/speaker/enroll', {}, csrf=csrf)
    assert code == 200 and data['id'] == 'v1', (code, data)
    code, data, _ = call('POST', '/api/speaker/acquaintance', {}, csrf=csrf)
    assert code == 200 and data['ok'] is True and data.get('started') is True, (code, data)
    code, data, _ = call('POST', '/api/speaker/test', {}, csrf=csrf)
    assert code == 200 and data['speaker']['score'] == 0.91, (code, data)
    code, data, _ = call('POST', '/api/speaker/rename',
                         {'id': 'v1', 'label': 'Голос 2'}, csrf=csrf)
    assert code == 200 and data['label'] == 'Голос 2', (code, data)
    code, data, _ = call('POST', '/api/speaker/delete', {'id': 'v1'}, csrf=csrf)
    assert code == 200 and data['deleted'] == 'v1', (code, data)
    code, data, _ = call('POST', '/api/speaker/clear', {}, csrf=csrf)
    assert code == 200 and data['speaker']['participants'] == [], (code, data)
    assert [c[0] for c in bridge.speaker_calls] == [
        'enroll', 'acquaintance', 'test', 'rename', 'delete', 'clear'], bridge.speaker_calls
    code, data, _ = call('PATCH', '/api/settings',
                         {'patch': {'speaker_verify': True}}, csrf=csrf)
    assert code == 200 and data['settings']['speaker_verify'] is True
    code, data, _ = call('GET', '/api/status')
    assert code == 200 and data['runtime']['speaker']['enabled'] is True
    code, data, _ = call('PATCH', '/api/settings',
                         {'patch': {'speaker_verify': False}}, csrf=csrf)
    assert code == 200 and data['settings']['speaker_verify'] is False

    # notes: list, add (CSRF), search, edit, delete, clear
    code, data, _ = call('GET', '/api/notes')
    assert code == 200 and data['items'] == []
    code, data, _ = call('POST', '/api/notes', {'text': 'купить молоко'})
    assert code == 403, 'a note without CSRF must fail'
    code, data, _ = call('POST', '/api/notes',
                         {'text': 'Купить молоко и хлеб', 'title': 'Покупки'}, csrf=csrf)
    assert code == 200 and data['note']['id'] == 1, (code, data)
    note_id = data['note']['id']
    code, data, _ = call('POST', '/api/notes', {'text': 'Созвон с врачом'}, csrf=csrf)
    assert code == 200 and data['note']['id'] == 2
    code, data, _ = call('GET', '/api/notes?q=' + urllib.parse.quote('молоко'))
    assert code == 200 and [n['id'] for n in data['items']] == [note_id], data
    code, data, _ = call('GET', f'/api/notes/{note_id}')
    assert code == 200 and data['note']['title'] == 'Покупки'
    code, data, _ = call('PATCH', f'/api/notes/{note_id}',
                         {'text': 'Купить молоко, хлеб и сыр', 'title': 'Список'}, csrf=csrf)
    assert code == 200 and data['note']['text'].endswith('сыр')
    code, data, _ = call('POST', '/api/notes/clear', {}, csrf=csrf)
    assert code == 400, 'clearing needs "all": true'
    code, data, _ = call('DELETE', f'/api/notes/{note_id}', csrf=csrf)
    assert code == 200 and data['deleted'] is True
    code, data, _ = call('DELETE', f'/api/notes/{note_id}', csrf=csrf)
    assert code == 400, (code, data)
    code, data, _ = call('POST', '/api/notes/clear', {'all': True}, csrf=csrf)
    assert code == 200 and data['deleted'] == 1, (code, data)

    # quick replies: list, add (CSRF), duplicate/invalid guards, edit, search, delete, reset
    code, data, _ = call('GET', '/api/quick-replies')
    assert code == 200 and data['count'] > 0, (code, data)
    payload = {'phrase': 'teapot-test', 'answer': 'Kettle~', 'lang': 'en',
               'enabled': True, 'priority': 5}
    code, data, _ = call('POST', '/api/quick-replies', payload)
    assert code == 403, 'a quick reply without CSRF must fail'
    code, data, _ = call('POST', '/api/quick-replies', payload, csrf=csrf)
    assert code == 200 and data['item']['phrase'] == 'teapot-test', (code, data)
    qr_id = data['item']['id']
    code, data, _ = call('POST', '/api/quick-replies', payload, csrf=csrf)
    assert code == 400, 'the same phrase in the same language must not duplicate'
    code, data, _ = call('POST', '/api/quick-replies',
                         {'phrase': 'moon', 'answer': 'x', 'lang': 'klingon'}, csrf=csrf)
    assert code == 400, (code, data)
    code, data, _ = call('GET', f'/api/quick-replies/{qr_id}')
    assert code == 200 and data['item']['priority'] == 5
    code, data, _ = call('GET', '/api/quick-replies?q=' + urllib.parse.quote('teapot'))
    assert code == 200 and [q['id'] for q in data['items']] == [qr_id], data
    code, data, _ = call('PATCH', f'/api/quick-replies/{qr_id}',
                         {'enabled': False}, csrf=csrf)
    assert code == 200 and data['item']['enabled'] is False
    code, data, _ = call('DELETE', f'/api/quick-replies/{qr_id}', csrf=csrf)
    assert code == 200 and data['deleted'] is True
    code, data, _ = call('DELETE', f'/api/quick-replies/{qr_id}', csrf=csrf)
    assert code == 400, (code, data)
    code, data, _ = call('POST', '/api/quick-replies/reset', {}, csrf=csrf)
    assert code == 200 and data['count'] > 0, (code, data)
    code, data, _ = call('GET', '/api/quick-replies?q=' + urllib.parse.quote('teapot'))
    assert code == 200 and data['items'] == [], 'reset must drop added phrases'
    code, data, _ = call('GET', '/api/audit')
    assert code == 200 and not any('teapot-test' in str(i) for i in data['items']), \
        'the audit log must not carry the phrase itself'

    code, data, _ = call('GET', '/api/security/link')
    assert code == 404, 'the link must only be handed out by an explicit POST'
    code, data, _ = call('POST', '/api/security/link', csrf=csrf)
    assert code == 200 and '?t=' in data['url']
    code, data, _ = call('POST', '/api/security/rotate', csrf=csrf)
    assert code == 200 and panel.auth.token in data['url']
    code, data, _ = call('GET', '/api/status')
    assert code == 200, 'rotation must keep this session signed in'

    code, body, headers = call('GET', '/', raw=True)
    assert code == 200 and b'YUMI' in body
    assert 'Content-Security-Policy' in headers
    code, body, _ = call('GET', '/static/js/app.js', raw=True)
    assert code == 200 and b'PAGES' in body
    code, body, _ = call('GET', '/static/js/pages/dashboard.js', raw=True)
    assert code == 200 and b'export function render' in body
    code, body, _ = call('GET', '/static/js/pages/notes.js', raw=True)
    assert code == 200 and b'export function render' in body
    code, body, _ = call('GET', '/static/js/pages/quick-replies.js', raw=True)
    assert code == 200 and b'export function render' in body
    code, body, _ = call('GET', '/static/css/app.css', raw=True)
    assert code == 200 and b'--accent' in body
    code, body, headers = call('GET', '/art/icon', raw=True)
    assert code == 200 and headers.get('Content-Type', '').startswith('image/'), (code, headers)
    assert body.startswith(b'\x89PNG')
    code, body, headers = call('GET', '/favicon.ico', raw=True)
    assert code == 200 and headers.get('Content-Type', '').startswith('image/'), (code, headers)
    code, body, _ = call('GET', '/../moth_girl.py', raw=True)
    assert code == 404

    code, data, _ = call('GET', '/api/logs?name=nope')
    assert code == 400
    code, data, _ = call('GET', '/api/nope')
    assert code == 404

    # previews are limited to files the panel knows (recent, shelf, uploads)
    img = tmp / 'sample.png'
    img.write_bytes(b'\x89PNG\r\n\x1a\n')
    bridge.allowed.add(img.resolve())
    quoted = urllib.parse.quote(str(img))
    code, body, headers = call('GET', f'/api/file/preview?path={quoted}', raw=True)
    assert code == 200 and headers.get('Content-Type', '').startswith('image/'), (code, headers)
    stranger = tmp / 'stranger.png'
    stranger.write_bytes(b'\x89PNG\r\n\x1a\n')
    quoted = urllib.parse.quote(str(stranger))
    code, data, _ = call('GET', f'/api/file/preview?path={quoted}')
    assert code == 403, (code, data)

    # logout clears the cookies
    code, data, headers = call('POST', '/api/logout', csrf=csrf)
    assert code == 200
    code, data, _ = call('GET', '/api/status')
    assert code == 401

    # the panel's state is reported only when it changes: retries must not spam
    class Reporter(PanelMixin):
        def __init__(self):
            self.settings = dict(config.DEFAULT_SETTINGS)
            self.web_report = None
            self.said = []
            self.brain = self

        def say_text(self, text):
            self.said.append(text)

    r = Reporter()
    err = io.StringIO()
    with redirect_stderr(err):
        r._web_panel_report('on', 'http://127.0.0.1:1/?t=x')
        r._web_panel_report('on', 'http://127.0.0.1:1/?t=x')
        r._web_panel_report('off', 'port is busy')
        r._web_panel_report('off', 'port is busy')
        r._web_panel_report('on', 'http://127.0.0.1:1/?t=x')
    lines = err.getvalue().splitlines()
    assert len(lines) == 3, lines
    assert 'browser panel at' in lines[0]
    assert 'did not start' in lines[1]
    assert len(r.said) == 1, r.said

    print('ok')
finally:
    panel.stop()
    config.STATE_DIR = orig_state
    user_intents.INTENTS_FILE = orig_intents
    user_intents.INTENTS_DIR = orig_intents_dir
    shutil.rmtree(tmp, ignore_errors=True)
