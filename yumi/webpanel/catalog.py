"""The browser panel's map of Yumi: every setting, where it belongs, and how to show it.

This module is deliberately free of GTK.  It is shared by the HTTP API (validation,
masking, documentation) and by the front-end, which asks ``GET /api/schema`` and draws
the forms itself.  Adding a setting to ``config.DEFAULT_SETTINGS`` is enough for it to
appear here: the fallback below fills a sensible control from the default's type.
"""
from __future__ import annotations

from pathlib import Path

from .. import config, engines, llm

# settings that must never travel to a browser in clear text; provider keys live
# in their own private file and are never part of settings.json
SECRET_KEYS = {
    'music_jellyfin_password', 'music_jellyfin_key',
}
MASK = '••••••••'

# the whole panel's navigation; a page may show more than one section
PAGES = [
    {'id': 'dashboard', 'icon': 'home', 'title': {'en': 'Overview', 'ru': 'Обзор'},
     'hint': {'en': 'What Yumi is doing right now', 'ru': 'Что Юми делает сейчас'}},
    {'id': 'chat', 'icon': 'chat', 'title': {'en': 'Talk', 'ru': 'Разговор'},
     'hint': {'en': 'Her mind, her diary and her voice', 'ru': 'Её мозги, дневник и голос'}},
    {'id': 'notes', 'icon': 'pencil', 'title': {'en': 'Notes', 'ru': 'Заметки'},
     'hint': {'en': 'Write by voice or type here, and find them again',
              'ru': 'Записать голосом или вручную и потом найти'}},
    {'id': 'quick-replies', 'icon': 'chat',
     'title': {'en': 'Quick replies', 'ru': 'Быстрые ответы'},
     'hint': {'en': 'Exact phrases she answers without a model: add, edit, delete',
              'ru': 'Точные фразы без модели: добавить, изменить, удалить'}},
    {'id': 'facts', 'icon': 'book', 'title': {'en': 'Facts', 'ru': 'Факты'},
     'hint': {'en': 'Checked facts with sources for her idle chatter',
              'ru': 'Проверенные факты с источниками для её болтовни'}},
    {'id': 'files', 'icon': 'box', 'title': {'en': 'Files', 'ru': 'Файлы'},
     'hint': {'en': 'Recent files, the shelf, convert and compress',
              'ru': 'Недавние, полка, конвертация и сжатие'}},
    {'id': 'music', 'icon': 'note', 'title': {'en': 'Music', 'ru': 'Музыка'},
     'hint': {'en': 'Her library and the room player', 'ru': 'Её библиотека и плеер в комнате'}},
    {'id': 'voice', 'icon': 'mic', 'title': {'en': 'Ears & voice', 'ru': 'Ушки и голос'},
     'hint': {'en': 'Wake word, microphones, TTS', 'ru': 'Имя, микрофоны, настоящий голос'}},
    {'id': 'doctor', 'icon': 'terminal', 'title': {'en': 'Diagnostics', 'ru': 'Диагностика'},
     'hint': {'en': 'Check the ears, the voice and the models',
              'ru': 'Проверка ушек, голоса и моделей'}},
    {'id': 'buttons', 'icon': 'grid', 'title': {'en': 'Buttons', 'ru': 'Кнопки'},
     'hint': {'en': 'Her ring and your own commands', 'ru': 'Кольцо и свои команды'}},
    {'id': 'user-intents', 'icon': 'terminal',
     'title': {'en': 'My phrases', 'ru': 'Мои фразы'},
     'hint': {'en': 'Your own intents: edit, import, export and test',
              'ru': 'Свои интенты: правка, импорт, экспорт и проверка'}},
    {'id': 'appearance', 'icon': 'palette', 'title': {'en': 'Look', 'ru': 'Внешний вид'},
     'hint': {'en': 'Colors, outfit, scale and screens', 'ru': 'Цвета, наряд, масштаб и экраны'}},
    {'id': 'providers', 'icon': 'grid',
     'title': {'en': 'Providers', 'ru': 'Провайдеры'},
     'hint': {'en': 'Mind providers, their models and keys',
              'ru': 'Провайдеры мозгов, их модели и ключи'}},
    {'id': 'settings', 'icon': 'gear', 'title': {'en': 'Settings', 'ru': 'Настройки'},
     'hint': {'en': 'Every switch and value, applied live', 'ru': 'Все переключатели и значения, вживую'}},
    {'id': 'memory', 'icon': 'book', 'title': {'en': 'Memory', 'ru': 'Память'},
     'hint': {'en': 'The diary of talks', 'ru': 'Дневник разговоров'}},
    {'id': 'configs', 'icon': 'file', 'title': {'en': 'Config files', 'ru': 'Конфиги'},
     'hint': {'en': 'The JSON files behind everything', 'ru': 'JSON-файлы, на которых всё держится'}},
    {'id': 'security', 'icon': 'lock', 'title': {'en': 'Security', 'ru': 'Безопасность'},
     'hint': {'en': 'Access, the link, sessions and the audit',
              'ru': 'Доступ, ссылка, сессии и журнал'}},
    {'id': 'logs', 'icon': 'terminal', 'title': {'en': 'Logs', 'ru': 'Журналы'},
     'hint': {'en': 'Her log, mind, ears, STT, judge, app, panel audit',
              'ru': 'Её лог, мозг, ушки, STT, судья, приложение, журнал панели'}},
]

# which page owns which section
SECTION_PAGE = {
    'behavior': 'settings', 'sound': 'settings', 'mind': 'settings',
    'prompts': 'settings',
    'dialogue': 'settings', 'ears': 'voice',
    'music': 'music', 'look': 'appearance', 'language': 'settings', 'web': 'security',
    'extra': 'settings', 'exports': 'configs',
}

SECTIONS = [
    {'id': 'behavior', 'title': {'en': 'Her behaviour', 'ru': 'Её поведение'},
     'hint': {'en': 'How she lives at the edge of the screen',
              'ru': 'Как она живёт у края экрана'}},
    {'id': 'sound', 'title': {'en': 'Voice and sound', 'ru': 'Голос и звук'},
     'hint': {'en': 'Her 8-bit blips or a real voice',
              'ru': 'Пищалка или настоящий голос'}},
    {'id': 'look', 'title': {'en': 'Look', 'ru': 'Внешний вид'},
     'hint': {'en': 'Colors, outfit, size', 'ru': 'Цвета, наряд, размер'}},
    {'id': 'language', 'title': {'en': 'Language', 'ru': 'Язык'},
     'hint': {'en': 'Interface and spoken lines', 'ru': 'Интерфейс и реплики'}},
    {'id': 'mind', 'title': {'en': 'Her mind', 'ru': 'Её мозги'},
     'hint': {'en': 'The local model, memory and commands',
              'ru': 'Локальная модель, память и команды'}},
    {'id': 'prompts', 'title': {'en': 'Prompts', 'ru': 'Промпты'},
     'hint': {'en': 'What she is told before she answers',
              'ru': 'Что ей говорят, прежде чем она отвечает'}},
    {'id': 'dialogue', 'title': {'en': 'Hands-free talk', 'ru': 'Диалог без имени'},
     'hint': {'en': 'The switch and the answer window, all in one place',
              'ru': 'Тумблер и окно ответа — всё в одном месте'}},
    {'id': 'ears', 'title': {'en': 'Her ears', 'ru': 'Её ушки'},
     'hint': {'en': 'What she hears and how she wakes',
              'ru': 'Что она слышит и как просыпается'}},
    {'id': 'music', 'title': {'en': 'Music', 'ru': 'Музыка'},
     'hint': {'en': 'Jellyfin, folders, servers', 'ru': 'Jellyfin, папки, серверы'}},
    {'id': 'web', 'title': {'en': 'Browser panel', 'ru': 'Веб-панель'},
     'hint': {'en': 'The address, the link and the session',
              'ru': 'Адрес, ссылка и сессия'}},
    {'id': 'extra', 'title': {'en': 'Small things', 'ru': 'Мелочи'},
     'hint': {'en': 'Weather, breaks and the rest', 'ru': 'Погода, перерывы и остальное'}},
]

# key -> section (anything not named lands in "extra")
KEY_SECTION = {
    'pinned': 'behavior', 'reactions': 'behavior', 'chatter': 'behavior',
    'chatter_facts': 'behavior', 'chatter_facts_file': 'behavior',
    'hourly_chimes': 'behavior', 'idle_nap': 'behavior', 'breaks': 'behavior',
    'gaze': 'behavior', 'voice_vol': 'sound', 'voice_kind': 'sound',
    'tts_ru_speaker': 'sound', 'tts_en_speaker': 'sound',
    'voice_en_ru': 'sound', 'tts_ru_model': 'sound', 'tts_pitch': 'sound',
    'timer_sound': 'sound', 'recolor': 'look', 'hue': 'look', 'scale': 'look',
    'outfit': 'look', 'ui_lang': 'language', 'speech_lang': 'language',
    'chat_provider': 'mind', 'chat_model': 'mind', 'chat_think': 'mind',
    'chat_fallback_provider': 'mind', 'chat_fallback_model': 'mind',
    'chat_fallback_after': 'mind', 'chat_quick': 'mind',
    'llm_providers': 'mind', 'embed_url': 'mind', 'embed_timeout': 'mind',
    'chat_stream': 'mind', 'sassy': 'mind', 'chat_history_n': 'mind',
    'chat_memory': 'mind', 'chat_one_thread': 'mind',
    'chat_commands_voice': 'mind',
    'prompt_system_ru': 'prompts', 'prompt_system_en': 'prompts',
    'prompt_sassy_ru': 'prompts', 'prompt_sassy_en': 'prompts',
    'prompt_recall_ru': 'prompts', 'prompt_recall_en': 'prompts',
    'prompt_summarize_system_ru': 'prompts', 'prompt_summarize_system_en': 'prompts',
    'prompt_summarize_user_ru': 'prompts', 'prompt_summarize_user_en': 'prompts',
    'prompt_hourly_joke_ru': 'prompts', 'prompt_hourly_joke_en': 'prompts',
    'prompt_joke_ru': 'prompts', 'prompt_joke_en': 'prompts',
    'prompt_joke_tired_ru': 'prompts', 'prompt_joke_tired_en': 'prompts',
    'prompt_music_name': 'prompts',
    'conversation_mode': 'dialogue', 'conversation_timeout_s': 'dialogue',
    'conversation_gap_reset_min': 'dialogue', 'conversation_history_n': 'dialogue',
    'notes_voice': 'mind',
    'embed_model': 'mind', 'nlu': 'mind', 'nlu_confidence': 'mind',
    'user_intents': 'mind', 'intents': 'mind',
    'intents_log_level': 'mind', 'intents_log_include_text': 'mind',
    'intents_log_max_chars': 'mind', 'intents_log_max_lines': 'mind',
    'user_intents_repo_url': 'mind', 'user_intents_trusted_keys': 'mind',
    'user_intents_require_signature': 'mind',
    'wake_ears': 'ears', 'wake_word': 'ears', 'wake_sensitivity': 'ears',
    'wake_confirm': 'ears', 'wake_stt_sweep': 'ears',
    'wake_model_size': 'ears', 'wake_ear': 'ears',
    'oww_spike': 'ears', 'oww_positive_ms': 'ears', 'oww_confirm': 'ears',
    'oww_confirm_below': 'ears', 'oww_reject_cooldown': 'ears',
    'wake_judge_log': 'ears', 'name_duck': 'ears', 'stt_size': 'ears',
    'stt_engine': 'ears', 'stt_beam': 'ears', 'stt_hotwords': 'ears',
    'stt_mic': 'ears', 'stt_echo': 'ears', 'stt_early_read': 'ears',
    'stt_selfmute': 'ears', 'speaker_verify': 'ears', 'speaker_threshold': 'ears',
    'stt_stream': 'ears', 'stt_stream_engine': 'ears',
    'stt_partial_interval_ms': 'ears',
    'speaker_min_ms': 'ears', 'speaker_join_policy': 'dialogue',
    'phrase_tail_ms': 'ears', 'wake_after': 'ears',
    'wake_read_s': 'ears',
    'tap_ears': 'ears', 'music_skill': 'music', 'music_source': 'music',
    'music_jellyfin': 'music', 'music_jellyfin_user': 'music',
    'music_jellyfin_password': 'music', 'music_jellyfin_key': 'music',
    'music_dirs': 'music', 'music_server': 'music', 'music_stream': 'music',
    'weather_city': 'extra', 'web_panel': 'web', 'web_panel_host': 'web',
    'web_panel_port': 'web', 'web_panel_open': 'web',
    'web_panel_session_hours': 'web',
}

# the short lists Brain cycles through in the in-world menu
CHOICES = {
    'ui_lang': ['en', 'ru'],
    'speech_lang': ['en', 'ru'],
    'chatter_facts': ['off', 'mixed', 'only'],
    'breaks': [0, 20, 30, 45, 60],
    'voice_vol': [0, 25, 50, 75, 100],
    'voice_kind': ['blips', 'tts'],
    'tts_ru_speaker': engines.RU_SPEAKERS,
    'tts_en_speaker': engines.EN_SPEAKERS,
    'tts_ru_model': engines.RU_MODELS,
    'stt_engine': ['whisper', 'nemotron', 'gigaam'],
    'stt_stream_engine': ['auto', 'nemotron', 'gigaam', 'vosk'],
    'stt_size': ['small', 'big'],
    'stt_echo': [True, False],
    'stt_early_read': [True, False],
    'stt_selfmute': [True, False],
    'wake_sensitivity': ['normal', 'strict'],
    'speaker_join_policy': ['addressed', 'strict', 'off'],
    'wake_confirm': [True, False],
    'wake_stt_sweep': [True, False],
    'wake_model_size': ['small', 'big'],
    'wake_ear': ['auto', 'oww', 'vosk'],
    'wake_judge_log': [True, False],
    'chat_history_n': [2, 4, 6, 10, 16, 24],
    'conversation_timeout_s': [5, 8, 10, 15, 20],
    'conversation_gap_reset_min': [5, 15, 30, 60],
    'conversation_history_n': [4, 10, 16, 20, 30],
    'music_source': ['auto', 'jellyfin', 'local'],
    'outfit': ['auto', 'off'],
    'web_panel_host': ['127.0.0.1', '0.0.0.0'],
    'intents_log_level': ['off', 'error', 'result', 'action', 'match', 'trace'],
}
# labels for choices (key:value); the front-end falls back to the raw value
CHOICE_LABELS = {
    'ui_lang': {'en': 'English', 'ru': 'Русский'},
    'speech_lang': {'en': 'English', 'ru': 'Русский'},
    'chatter_facts': {'off': {'en': 'none', 'ru': 'нет'},
                      'mixed': {'en': 'mixed with small talk', 'ru': 'вперемешку'},
                      'only': {'en': 'facts only', 'ru': 'только факты'}},
    'voice_kind': {'blips': {'en': '8-bit blips', 'ru': 'Пищалка'},
                   'tts': {'en': 'Real voice', 'ru': 'Настоящий'}},
    'tts_ru_speaker': {'kseniya': 'Kseniya', 'baya': 'Baya', 'xenia': 'Xenia',
                       'aidar': 'Aidar', 'eugene': 'Eugene'},
    'tts_ru_model': {'v5_6_ru': {'en': 'v5.6 (questions)', 'ru': 'v5.6 (вопросы)'},
                     'v4_ru': {'en': 'v4 (older)', 'ru': 'v4 (старая)'}},
    'stt_engine': {'whisper': 'Whisper', 'nemotron': 'Nemotron 0.6b',
                   'gigaam': {'en': 'GigaAM-v4 (Russian)', 'ru': 'GigaAM-v4 (русский)'}},
    'stt_stream_engine': {'auto': {'en': 'auto', 'ru': 'авто'},
                          'nemotron': 'Nemotron 0.6b',
                          'gigaam': {'en': 'GigaAM-v4 (Russian)', 'ru': 'GigaAM-v4 (русский)'},
                          'vosk': {'en': 'Vosk draft', 'ru': 'Vosk (черновик)'}},
    'stt_size': {'small': {'en': 'Lite', 'ru': 'Лёгкая'},
                 'big': {'en': 'Sharp', 'ru': 'Точная'}},
    'wake_sensitivity': {'normal': {'en': 'Normal', 'ru': 'Обычная'},
                         'strict': {'en': 'Strict', 'ru': 'Строгая'}},
    'speaker_join_policy': {'addressed': {'en': 'When addressed', 'ru': 'Когда обратился'},
                            'strict': {'en': 'Twice in a row', 'ru': 'Дважды подряд'},
                            'off': {'en': 'Never', 'ru': 'Никогда'}},
    'wake_model_size': {'small': {'en': 'Lite', 'ru': 'Лёгкая'},
                        'big': {'en': 'Sharp', 'ru': 'Точная'}},
    'wake_ear': {'auto': {'en': 'auto', 'ru': 'авто'},
                 'oww': 'openWakeWord', 'vosk': 'vosk'},
    'music_source': {'auto': {'en': 'auto', 'ru': 'авто'},
                     'jellyfin': 'Jellyfin',
                     'local': {'en': 'my folders', 'ru': 'мои папки'}},
    'outfit': {'auto': {'en': 'auto', 'ru': 'авто'},
               'off': {'en': 'none', 'ru': 'нет'}},
    'web_panel_host': {'127.0.0.1': {'en': 'this machine only', 'ru': 'только этот компьютер'},
                       '0.0.0.0': {'en': 'the local network', 'ru': 'локальная сеть'}},
    'intents_log_level': {
        'off': {'en': 'off', 'ru': 'выкл'},
        'error': {'en': 'errors', 'ru': 'ошибки'},
        'result': {'en': 'results', 'ru': 'результаты'},
        'action': {'en': 'actions', 'ru': 'действия'},
        'match': {'en': 'matches', 'ru': 'совпадения'},
        'trace': {'en': 'everything', 'ru': 'всё'},
    },
}

# what each control is; everything else is inferred from the default
TYPES = {
    'scale': 'range', 'voice_vol': 'range', 'hue': 'range', 'breaks': 'select',
    'chat_history_n': 'select', 'conversation_timeout_s': 'select',
    'conversation_gap_reset_min': 'select', 'conversation_history_n': 'select',
    'web_panel_port': 'number',
    'web_panel_session_hours': 'number', 'phrase_tail_ms': 'number',
    'wake_after': 'number', 'wake_read_s': 'number', 'stt_beam': 'number',
    'stt_hotwords': 'text',
    'stt_stream': 'switch', 'stt_stream_engine': 'select',
    'stt_partial_interval_ms': 'number',
    'timer_sound': 'path', 'tts_pitch': 'range',
    'tts_ru_speaker': 'select', 'tts_en_speaker': 'select',
    'tts_ru_model': 'select',
    'music_jellyfin_password': 'password',
    'music_jellyfin_key': 'password', 'music_dirs': 'text',
    'llm_providers': 'textarea',   # hidden in the settings page: CRUD lives in #/providers
    'chat_fallback_provider': 'select', 'chat_fallback_model': 'select',
    'chat_fallback_after': 'range', 'chat_quick': 'switch', 'embed_timeout': 'range',
    'web_panel': 'switch', 'web_panel_open': 'switch',
    'speaker_verify': 'switch', 'speaker_join_policy': 'select',
    'speaker_threshold': 'range', 'speaker_min_ms': 'number',
    'nlu_confidence': 'range',
    'intents_log_level': 'select', 'intents_log_include_text': 'switch',
    'intents_log_max_chars': 'number', 'intents_log_max_lines': 'number',
    'user_intents_repo_url': 'text', 'user_intents_trusted_keys': 'textarea',
    'user_intents_require_signature': 'switch',
    'prompt_system_ru': 'textarea', 'prompt_system_en': 'textarea',
    'prompt_sassy_ru': 'textarea', 'prompt_sassy_en': 'textarea',
    'prompt_recall_ru': 'textarea', 'prompt_recall_en': 'textarea',
    'prompt_summarize_system_ru': 'textarea', 'prompt_summarize_system_en': 'textarea',
    'prompt_summarize_user_ru': 'textarea', 'prompt_summarize_user_en': 'textarea',
    'prompt_hourly_joke_ru': 'textarea', 'prompt_hourly_joke_en': 'textarea',
    'prompt_joke_ru': 'textarea', 'prompt_joke_en': 'textarea',
    'prompt_joke_tired_ru': 'textarea', 'prompt_joke_tired_en': 'textarea',
    'prompt_music_name': 'textarea',
}

RANGES = {
    'scale': (1, 4, 1), 'voice_vol': (0, 100, 5), 'hue': (0, 1, 0.01),
    'web_panel_port': (1024, 65535, 1), 'web_panel_session_hours': (1, 8760, 1),
    'phrase_tail_ms': (300, 3000, 50), 'wake_after': (0, 10, 0.1),
    'wake_read_s': (2, 10, 0.5), 'stt_beam': (1, 16, 1),
    'stt_partial_interval_ms': (100, 1000, 50),
    'conversation_timeout_s': (3, 30, 1),
    'chat_fallback_after': (0.2, 10, 0.2), 'embed_timeout': (0.1, 5, 0.1),
    'conversation_gap_reset_min': (1, 120, 1),
    'conversation_history_n': (2, 30, 1),
    'oww_spike': (1, 6, 1),
    'oww_positive_ms': (0, 1000, 20),
    'oww_confirm_below': (0.5, 1.0, 0.01),
    'oww_reject_cooldown': (0, 30, 0.5),
    'tts_pitch': (0.7, 1.5, 0.01),
    'speaker_threshold': (0.3, 1.0, 0.05),
    'speaker_min_ms': (200, 5000, 100),
    'nlu_confidence': (0.5, 1.0, 0.05),
    'intents_log_max_chars': (100, 8000, 100),
    'intents_log_max_lines': (100, 20000, 100),
}

TITLES = {
    'pinned': {'en': 'Stay out', 'ru': 'Не прятаться'},
    'reactions': {'en': 'System reactions', 'ru': 'Реакции на систему'},
    'chatter': {'en': 'Chatter', 'ru': 'Болтовня'},
    'chatter_facts': {'en': 'Facts in chatter', 'ru': 'Факты в болтовне'},
    'chatter_facts_file': {'en': 'Your fact book (JSON)', 'ru': 'Свой справочник фактов (JSON)'},
    'hourly_chimes': {'en': 'Time every hour', 'ru': 'Время каждый час'},
    'idle_nap': {'en': 'Nap when idle', 'ru': 'Дремать без тебя'},
    'breaks': {'en': 'Health breaks', 'ru': 'Перерывы для здоровья'},
    'gaze': {'en': 'Eyes follow the pointer', 'ru': 'Глаза следят за курсором'},
    'voice_vol': {'en': 'Voice volume', 'ru': 'Громкость голоска'},
    'voice_kind': {'en': 'Voice type', 'ru': 'Тип голоска'},
    'tts_ru_speaker': {'en': 'Russian voice', 'ru': 'Русский голос'},
    'tts_en_speaker': {'en': 'English voice', 'ru': 'Английский голос'},
    'voice_en_ru': {'en': 'English as Russian sounds', 'ru': 'Английский русскими звуками'},
    'tts_ru_model': {'en': 'Russian voice model', 'ru': 'Модель русского голоса'},
    'tts_pitch': {'en': 'Voice pitch', 'ru': 'Высота голоса'},
    'timer_sound': {'en': 'Timer sound', 'ru': 'Звук таймера'},
    'recolor': {'en': 'Wallpaper colors', 'ru': 'Цвета от обоев'},
    'hue': {'en': 'Manual hue', 'ru': 'Оттенок вручную'},
    'scale': {'en': 'Pixel scale', 'ru': 'Масштаб пикселей'},
    'outfit': {'en': 'Outfit', 'ru': 'Наряд'},
    'ui_lang': {'en': 'Interface language', 'ru': 'Язык интерфейса'},
    'speech_lang': {'en': 'Spoken language', 'ru': 'Язык реплик'},
    'chat_provider': {'en': 'Mind provider', 'ru': 'Провайдер мозгов'},
    'chat_model': {'en': 'Answer model', 'ru': 'Модель ответов'},
    'chat_think': {'en': 'Think before answering', 'ru': 'Думать перед ответом'},
    'chat_fallback_provider': {'en': 'Fallback provider', 'ru': 'Резервный провайдер'},
    'chat_fallback_model': {'en': 'Fallback model', 'ru': 'Резервная модель'},
    'chat_fallback_after': {'en': 'Fallback delay (s)', 'ru': 'Задержка резерва (с)'},
    'chat_quick': {'en': 'Instant short replies', 'ru': 'Мгновенные ответы'},
    'embed_timeout': {'en': 'Memory lookup timeout (s)', 'ru': 'Таймаут поиска в памяти (с)'},
    'chat_stream': {'en': 'Speak while answering', 'ru': 'Озвучивать по мере ответа'},
    'sassy': {'en': 'Sassy 18+', 'ru': 'Дерзкая 18+'},
    'prompt_system_ru': {'en': 'System prompt (Russian)', 'ru': 'Системный промпт (русский)'},
    'prompt_system_en': {'en': 'System prompt (English)', 'ru': 'Системный промпт (английский)'},
    'prompt_sassy_ru': {'en': 'Sassy prompt (Russian)', 'ru': 'Дерзкий промпт (русский)'},
    'prompt_sassy_en': {'en': 'Sassy prompt (English)', 'ru': 'Дерзкий промпт (английский)'},
    'prompt_recall_ru': {'en': 'Memory recall note (Russian)', 'ru': 'Заметка из памяти (русский)'},
    'prompt_recall_en': {'en': 'Memory recall note (English)', 'ru': 'Заметка из памяти (английский)'},
    'prompt_summarize_system_ru': {'en': 'Note summary: system (Russian)', 'ru': 'Пересказ заметки: система (русский)'},
    'prompt_summarize_system_en': {'en': 'Note summary: system (English)', 'ru': 'Пересказ заметки: система (английский)'},
    'prompt_summarize_user_ru': {'en': 'Note summary: request (Russian)', 'ru': 'Пересказ заметки: запрос (русский)'},
    'prompt_summarize_user_en': {'en': 'Note summary: request (English)', 'ru': 'Пересказ заметки: запрос (английский)'},
    'prompt_hourly_joke_ru': {'en': 'Hourly joke (Russian)', 'ru': 'Шутка про час (русский)'},
    'prompt_hourly_joke_en': {'en': 'Hourly joke (English)', 'ru': 'Шутка про час (английский)'},
    'prompt_joke_ru': {'en': 'Joke (Russian)', 'ru': 'Анекдот (русский)'},
    'prompt_joke_en': {'en': 'Joke (English)', 'ru': 'Анекдот (английский)'},
    'prompt_joke_tired_ru': {'en': 'Tired-of-jokes brush-off (Russian)', 'ru': 'Отшив от анекдотов (русский)'},
    'prompt_joke_tired_en': {'en': 'Tired-of-jokes brush-off (English)', 'ru': 'Отшив от анекдотов (английский)'},
    'prompt_music_name': {'en': 'Music name normalization', 'ru': 'Нормализация названия музыки'},
    'chat_history_n': {'en': 'Messages in the mind', 'ru': 'Сообщений в памяти'},
    'chat_one_thread': {'en': 'One thread: voice and chat',
                        'ru': 'Одна нить: голос и чат'},
    'chat_commands_voice': {'en': 'Voice commands from the Talk field',
                            'ru': 'Озвучивать команды из «Разговора»'},
    'conversation_mode': {'en': 'Keep talking without the name',
                          'ru': 'Продолжать без повтора имени'},
    'conversation_timeout_s': {'en': 'Seconds of silence before she stops',
                               'ru': 'Секунд тишины до конца диалога'},
    'conversation_gap_reset_min': {'en': 'Minutes before a talk starts fresh',
                                   'ru': 'Минут до нового разговора'},
    'conversation_history_n': {'en': 'Messages in an active talk',
                               'ru': 'Сообщений в активном диалоге'},
    'chat_memory': {'en': 'Remember older talks', 'ru': 'Помнить старые разговоры'},
    'embed_model': {'en': 'Embedding model', 'ru': 'Модель векторов'},
    'notes_voice': {'en': 'Notes by voice', 'ru': 'Заметки голосом'},
    'nlu': {'en': 'Voice commands', 'ru': 'Голосовые команды'},
    'nlu_confidence': {'en': 'Command confidence line',
                       'ru': 'Порог уверенности команды'},
    'user_intents': {'en': 'My own intents', 'ru': 'Мои интенты'},
    'intents_log_level': {'en': 'Action log level', 'ru': 'Уровень журнала действий'},
    'intents_log_include_text': {'en': 'Keep text previews',
                                 'ru': 'Записывать превью текста'},
    'intents_log_max_chars': {'en': 'Preview length', 'ru': 'Длина превью'},
    'intents_log_max_lines': {'en': 'Lines kept', 'ru': 'Хранить строк'},
    'user_intents_repo_url': {'en': 'Official intent repository',
                              'ru': 'Официальный репозиторий интентов'},
    'user_intents_trusted_keys': {'en': 'Trusted signature keys',
                                  'ru': 'Доверенные ключи подписи'},
    'user_intents_require_signature': {'en': 'Require a signature',
                                       'ru': 'Требовать подпись'},
    'intents': {'en': 'Intents mind', 'ru': 'Распознавание фраз'},
    'llm_providers': {'en': 'Mind providers', 'ru': 'Провайдеры мозгов'},
    'embed_url': {'en': 'Embedding address', 'ru': 'Адрес эмбеддингов'},
    'wake_ears': {'en': 'Wake on the name', 'ru': 'Будить по имени'},
    'wake_word': {'en': 'Wake word', 'ru': 'Имя для пробуждения'},
    'wake_sensitivity': {'en': 'Name matching', 'ru': 'Строгость имени'},
    'wake_confirm': {'en': 'Double-check name from phrase tape', 'ru': 'Перепроверять имя по фразе'},
    'wake_stt_sweep': {'en': 'Spare ear for noise and «стоп»',
                       'ru': 'Запасное ухо для шума и «стоп»'},
    'wake_model_size': {'en': 'Name ear size (vosk)', 'ru': 'Размер уха имени (vosk)'},
    'wake_ear': {'en': 'The ear that hears the name', 'ru': 'Ухо, которое слышит имя'},
    'oww_spike': {'en': 'Frames before the name is believed', 'ru': 'Кадров до веры в имя'},
    'oww_positive_ms': {'en': 'Name stretch length (ms)', 'ru': 'Длина растяжки имени (мс)'},
    'oww_confirm': {'en': 'Confirm a quiet name with the phrase ear',
                    'ru': 'Проверять тихое имя ухом фраз'},
    'oww_confirm_below': {'en': 'Confirmation line', 'ru': 'Порог проверки'},
    'oww_reject_cooldown': {'en': 'Quiet after a rejected name (s)',
                            'ru': 'Тишина после отвергнутого имени (с)'},
    'wake_judge_log': {'en': 'Judge log', 'ru': 'Лог судьи'},
    'name_duck': {'en': 'Duck sound on the name', 'ru': 'Приглушать звук при имени'},
    'stt_size': {'en': 'Phrase ear size', 'ru': 'Размер уха для фраз'},
    'stt_engine': {'en': 'Phrase judge (STT)', 'ru': 'Судья фраз (STT)'},
    'stt_beam': {'en': 'Reading width', 'ru': 'Ширина чтения'},
    'stt_hotwords': {'en': 'Word hints', 'ru': 'Подсказки слов'},
    'stt_mic': {'en': 'Microphone', 'ru': 'Микрофон'},
    'stt_echo': {'en': 'Echo canceller', 'ru': 'Подавление эха'},
    'stt_early_read': {'en': 'Read the phrase on the fly', 'ru': 'Читать фразу на ходу'},
    'stt_selfmute': {'en': 'Close ears while speaking', 'ru': 'Закрывать ушки, пока говорит'},
    'stt_stream': {'en': 'Words while you speak', 'ru': 'Слова, пока говоришь'},
    'stt_stream_engine': {'en': 'Partial reader', 'ru': 'Чтец промежуточных слов'},
    'stt_partial_interval_ms': {'en': 'Partial refresh (ms)', 'ru': 'Обновление промежуточных (мс)'},
    'speaker_verify': {'en': 'Recognise voices', 'ru': 'Различать голоса'},
    'speaker_threshold': {'en': 'Voice match line', 'ru': 'Порог совпадения голоса'},
    'speaker_min_ms': {'en': 'Clean voice for a new profile (ms)',
                       'ru': 'Чистого голоса для нового профиля (мс)'},
    'speaker_join_policy': {'en': 'When a new voice joins',
                            'ru': 'Когда присоединяется новый голос'},
    'phrase_tail_ms': {'en': 'Quiet before the phrase ends (ms)', 'ru': 'Тишина до конца фразы (мс)'},
    'wake_after': {'en': 'Quiet after the name (s)', 'ru': 'Тишина после имени (с)'},
    'wake_read_s': {'en': 'Phrase window after the name (s)',
                    'ru': 'Окно фразы после имени (с)'},
    'tap_ears': {'en': 'The ears\' diary', 'ru': 'Дневник ушек'},
    'music_skill': {'en': 'Music by voice', 'ru': 'Музыка голосом'},
    'music_source': {'en': 'Where songs come from', 'ru': 'Откуда брать песни'},
    'music_jellyfin': {'en': 'Jellyfin address', 'ru': 'Адрес Jellyfin'},
    'music_jellyfin_user': {'en': 'Jellyfin login', 'ru': 'Логин Jellyfin'},
    'music_jellyfin_password': {'en': 'Jellyfin password', 'ru': 'Пароль Jellyfin'},
    'music_jellyfin_key': {'en': 'Jellyfin API key', 'ru': 'API-ключ Jellyfin'},
    'music_dirs': {'en': 'Extra music folders', 'ru': 'Доп. папки с музыкой'},
    'music_server': {'en': 'Remote mpd', 'ru': 'Удалённый mpd'},
    'music_stream': {'en': 'Remote stream', 'ru': 'Поток с сервера'},
    'weather_city': {'en': 'Weather city', 'ru': 'Город для погоды'},
    'web_panel': {'en': 'Browser panel', 'ru': 'Панель в браузере'},
    'web_panel_host': {'en': 'Who can open it', 'ru': 'Кто может открыть'},
    'web_panel_port': {'en': 'Port', 'ru': 'Порт'},
    'web_panel_open': {'en': 'Open the browser on enable', 'ru': 'Открывать браузер при включении'},
    'web_panel_session_hours': {'en': 'Session lifetime (hours)', 'ru': 'Срок сессии (часов)'},
}

HINTS = {
    'llm_providers': {'en': 'The provider list is edited on the Providers page. Keys are kept in a separate private file.',
                      'ru': 'Список провайдеров правится на странице «Провайдеры». Ключи лежат в отдельном приватном файле.'},
    'embed_url': {'en': 'Where embeddings are read, independent of the selected chat provider.',
                  'ru': 'Откуда брать векторы, независимо от выбранного провайдера чата.'},
    'chat_fallback_provider': {'en': 'One of the providers added below. Empty = no fallback.',
                               'ru': 'Один из добавленных ниже провайдеров. Пусто = без резерва.'},
    'chat_fallback_model': {'en': 'Model of the fallback provider; empty = its default.',
                            'ru': 'Модель резервного провайдера; пусто = его модель по умолчанию.'},
    'chat_fallback_after': {'en': 'If the main model stays silent this long, the fallback joins and the first answer wins.',
                            'ru': 'Если основная модель молчит столько секунд, подключается резерв; ответ даёт кто первым.'},
    'chat_quick': {'en': 'Off by default. Phrases are edited on the «Quick replies» page.',
                   'ru': 'По умолчанию выключено. Фразы правятся на странице «Быстрые ответы».'},
    'embed_timeout': {'en': 'A slow memory embedder gives way to hashed recall quickly, so chat is not held up.',
                      'ru': 'Медленный эмбеддер памяти быстро уступает хэш-поиску, чтобы чат не ждал.'},
    'pinned': {'en': 'She does not hide at the bottom edge.',
               'ru': 'Она не прячется у нижнего края.'},
    'reactions': {'en': 'Charger, Wi-Fi, downloads, screenshots, music.',
                  'ru': 'Зарядка, Wi-Fi, загрузки, скриншоты, музыка.'},
    'chatter': {'en': 'Quiet small talk while she is out, at most every 10 minutes.',
                'ru': 'Тихая болтовня, пока она снаружи, не чаще раза в 10 минут.'},
    'chatter_facts': {'en': 'Short real facts with sources, mixed into chatter or instead of it. The model never invents them.',
                      'ru': 'Короткие настоящие факты с источниками: вперемешку с болтовнёй или вместо неё. Модель их не придумывает.'},
    'chatter_facts_file': {'en': 'Empty = the built-in checked book. Add your own JSON on the Facts page (a path on this computer).',
                           'ru': 'Пусто = встроенный проверенный справочник. Свой JSON можно указать на странице «Факты» (путь на этом компьютере).'},
    'hourly_chimes': {'en': 'She reads the clock with a small joke every hour.',
                      'ru': 'Каждый час она говорит время с шуткой.'},
    'idle_nap': {'en': 'Dozes off when you have been away for a while.',
                 'ru': 'Засыпает, когда вас долго нет.'},
    'breaks': {'en': 'Water, eyes and a stretch every N minutes (0 = off).',
               'ru': 'Вода, глаза и разминка каждые N минут (0 = выкл).'},
    'gaze': {'en': 'Her eyes follow the pointer around the screen.',
             'ru': 'Её глаза следят за курсором по экрану.'},
    'timer_sound': {'en': 'Empty = her 8-bit chime. Any WAV or OGG file works.',
                    'ru': 'Пусто = её 8-битный колокольчик. Подойдёт WAV или OGG.'},
    'tts_ru_speaker': {'en': 'The Silero speaker for Russian lines. A voice change restarts the voice daemon (a few seconds).',
                       'ru': 'Голос Silero для русских реплик. Смена голоса перезапускает демон озвучки (несколько секунд).'},
    'tts_en_speaker': {'en': 'The Silero speaker for English lines (en_0 … en_117).',
                       'ru': 'Голос Silero для английских реплик (en_0 … en_117).'},
    'voice_en_ru': {'en': 'Read Latin words with Russian sounds through the Russian voice. The English Silero speaker is not used while this is on.',
                    'ru': 'Читает латинские слова русскими звуками через русский голос. Пока включено, английский голос Silero не используется.'},
    'tts_ru_model': {'en': 'v5.6 hears questions and exclamations; v4 is the older voice. Both live in the cache.',
                     'ru': 'v5.6 слышит вопросы и восклицания; v4 — старая модель. Обе лежат в кэше.'},
    'tts_pitch': {'en': '1.0 = as recorded, 1.2 = a proper squeak. Applies to both voices.',
                  'ru': '1.0 — как записано, 1.2 — уже пищалка. Работает для обоих голосов.'},
    'hue': {'en': 'Used when wallpaper colors are off. 0…1 around the color wheel.',
            'ru': 'Работает, когда цвета от обоев выключены. 0…1 по кругу цветов.'},
    'scale': {'en': 'Whole interface pixels. A restart is needed for the window itself.',
              'ru': 'Целые пиксели интерфейса. Для самого окна нужен перезапуск.'},
    'chat_model': {'en': 'Pick one of the models saved for the active provider on the Providers page; refresh its list there.',
                   'ru': 'Выберите одну из моделей активного провайдера, указанных на странице «Провайдеры»; список обновляется там же.'},
    'sassy': {'en': 'A bratty, swearing 18+ mood. Off by default; leaving it wipes its diary lines.',
              'ru': 'Дерзкая, матерящаяся натура 18+. По умолчанию выкл; при выключении её строки стираются.'},
    'prompt_system_ru': {'en': 'Who she is in Russian. Placeholders: {mood}, {manner}. Empty = built-in default.',
                         'ru': 'Кто она по-русски. Плейсхолдеры: {mood}, {manner}. Пусто = встроенный по умолчанию.'},
    'prompt_system_en': {'en': 'Who she is in English. Placeholders: {mood}, {manner}. Empty = built-in default.',
                         'ru': 'Кто она по-английски. Плейсхолдеры: {mood}, {manner}. Пусто = встроенный по умолчанию.'},
    'prompt_sassy_ru': {'en': 'Her «Sassy 18+» persona in Russian. Empty = built-in default.',
                        'ru': 'Её натура «Дерзкая 18+» по-русски. Пусто = встроенный по умолчанию.'},
    'prompt_sassy_en': {'en': 'Her «Sassy 18+» persona in English. Empty = built-in default.',
                        'ru': 'Её натура «Дерзкая 18+» по-английски. Пусто = встроенный по умолчанию.'},
    'prompt_recall_ru': {'en': 'The memory note prepended to context. Placeholder: {lines}.',
                         'ru': 'Заметка из памяти перед контекстом. Плейсхолдер: {lines}.'},
    'prompt_recall_en': {'en': 'The memory note prepended to context. Placeholder: {lines}.',
                         'ru': 'Заметка из памяти перед контекстом. Плейсхолдер: {lines}.'},
    'prompt_summarize_system_ru': {'en': 'System instruction for note summaries (Russian).',
                                   'ru': 'Системная инструкция для пересказа заметок (русский).'},
    'prompt_summarize_system_en': {'en': 'System instruction for note summaries (English).',
                                   'ru': 'Системная инструкция для пересказа заметок (английский).'},
    'prompt_summarize_user_ru': {'en': 'User request for note summaries. Placeholders: {title_block}, {title}, {text}.',
                                 'ru': 'Запрос на пересказ заметки. Плейсхолдеры: {title_block}, {title}, {text}.'},
    'prompt_summarize_user_en': {'en': 'User request for note summaries. Placeholders: {title_block}, {title}, {text}.',
                                 'ru': 'Запрос на пересказ заметки. Плейсхолдеры: {title_block}, {title}, {text}.'},
    'prompt_hourly_joke_ru': {'en': 'Hourly clock joke request. Placeholder: {hour}.',
                              'ru': 'Запрос шутки про час. Плейсхолдер: {hour}.'},
    'prompt_hourly_joke_en': {'en': 'Hourly clock joke request. Placeholder: {hour}.',
                              'ru': 'Запрос шутки про час. Плейсхолдер: {hour}.'},
    'prompt_joke_ru': {'en': 'Joke request. Placeholder: {topic}.',
                       'ru': 'Запрос анекдота. Плейсхолдер: {topic}.'},
    'prompt_joke_en': {'en': 'Joke request. Placeholder: {topic}.',
                       'ru': 'Запрос анекдота. Плейсхолдер: {topic}.'},
    'prompt_joke_tired_ru': {'en': 'Brush-off after too many jokes in a row. Placeholder: {count}.',
                             'ru': 'Отшив после слишком многих анекдотов подряд. Плейсхолдер: {count}.'},
    'prompt_joke_tired_en': {'en': 'Brush-off after too many jokes in a row. Placeholder: {count}.',
                             'ru': 'Отшив после слишком многих анекдотов подряд. Плейсхолдер: {count}.'},
    'prompt_music_name': {'en': 'Prompt for normalizing a spoken music name. Placeholders: {kind}, {query}. Examples of the original spelling (2Pac, Rammstein Sonne) are added automatically.',
                          'ru': 'Промпт для нормализации названия музыки. Плейсхолдеры: {kind}, {query}. Примеры исходного написания (2Pac, Rammstein Sonne) добавляются автоматически.'},
    'chat_memory': {'en': 'The sqlite diary in ~/.local/state/yumi/yumi.db.',
                    'ru': 'Дневник sqlite в ~/.local/state/yumi/yumi.db.'},
    'chat_one_thread': {'en': 'Spoken lines appear in the Talk page and both the voice and the panel carry the same recent context. Off = the old two separate threads.',
                        'ru': 'Реплики голосом появляются на странице «Разговор», и голос с панелью несут один и тот же недавний контекст. Выкл. = два отдельных потока, как раньше.'},
    'chat_commands_voice': {'en': 'A command typed in the Talk field answers in the transcript. Turn this on to also speak it and show her bubble.',
                            'ru': 'Команда из поля «Разговор» отвечает в общей ленте. Вкл. = ещё и озвучивать её и показывать баблу.'},
    'conversation_mode': {'en': 'After a chat answer she keeps listening for your next phrase. No wake word needed until she goes quiet. Off by default.',
                          'ru': 'После ответа она продолжает слушать следующую фразу — имя повторять не нужно, пока не наступит тишина. По умолчанию выкл.'},
    'conversation_timeout_s': {'en': 'How long she waits for a follow-up before returning to the wake word.',
                               'ru': 'Сколько она ждёт продолжения, прежде чем вернуться к ожиданию имени.'},
    'conversation_gap_reset_min': {'en': 'A pause longer than this starts a new dialogue: the old recent history is dropped, the memory diary stays.',
                                   'ru': 'Пауза дольше этого времени начинает новый разговор: старая недавняя история стирается, дневник памяти остаётся.'},
    'conversation_history_n': {'en': 'How many recent lines — spoken and typed — travel with a question while a dialogue is active (capped at 30).',
                               'ru': 'Сколько последних реплик — голосом и в чате — идёт с вопросом, пока диалог активен (не больше 30).'},
    'notes_voice': {'en': 'Say «запиши заметку …» to write one and «найди заметку про …» to search them.',
                    'ru': 'Скажи «запиши заметку …», чтобы записать, и «найди заметку про …», чтобы искать.'},
    'nlu_confidence': {'en': 'A fuzzy or keyword match under this line is left to the chat. 1.0 = whole phrases only.',
                       'ru': 'Нечёткое совпадение или keyword ниже порога уходит в чат. 1.0 = только целые фразы.'},
    'wake_word': {'en': 'Say it, then the question. Several names are allowed: «Юми, Юме, Юмэ, Захар». The trained ear knows only its own model; the other names are read from speech by the text ear.',
                  'ru': 'Скажи его, потом вопрос. Можно несколько имён через запятую: «Юми, Юме, Юмэ, Захар». Обученное ухо знает только свою модель, остальные имена слышит ухо, читающее речь.'},
    'oww_spike': {'en': 'A single loud frame is a knock or a cymbal; a name holds for a stretch. 2 is calmer than 1.',
                  'ru': 'Один громкий кадр — стук или тарелка; имя держится растяжкой. 2 спокойнее, чем 1.'},
    'oww_positive_ms': {'en': 'How long the trained ear must stay over the line. 160 ms = two frames; raise it on music.',
                        'ru': 'Сколько обученное ухо должно держаться выше линии. 160 мс = два кадра; поднимай на музыке.'},
    'oww_confirm': {'en': 'A name quieter than the line below is read from the tape: the phrase ear must hear «Юми» or a command. Background music is not a wake.',
                    'ru': 'Имя тише порога ниже читается с ленты: ухо фраз должно услышать «Юми» или команду. Фоновая музыка не будит.'},
    'oww_confirm_below': {'en': 'Scores below this need the tape check; louder names wake at once (0.8 = balanced).',
                          'ru': 'Оценки ниже этого проверяются по ленте; громкие имена будят сразу (0.8 — баланс).'},
    'oww_reject_cooldown': {'en': 'After a rejected candidate the same sound is not read again for this long.',
                            'ru': 'После отвергнутого кандидата тот же звук не читается заново столько секунд.'},
    'wake_stt_sweep': {'en': 'Noise suppression can erase a quiet name under loud music, and the small ear can write «стоп» as «листок» or «место». When this is on, a spare ear reads short slices of the raw microphone now and then with the selected STT: an addressed phrase wakes her even if the trained ear heard nothing, and a bare stop cuts the music. It reads a raw mic a second time too. Costs some CPU while she waits for her name.',
                       'ru': 'Шумоподавление может стереть тихое имя под громкой музыкой, а малое ухо — расслышать «стоп» как «листок» или «место». Когда включено, запасное ухо время от времени читает короткие куски сырого микрофона выбранным STT: обращённая фраза будит её, даже если обученное ухо ничего не услышало, а голое «стоп» останавливает музыку. Сырой микрофон оно тоже читает вторым читателем. Немного грузит процессор, пока она ждёт имя.'},
    'stt_engine': {'en': 'Who reads the phrase after the name: Whisper (default), Nemotron 0.6b (fast), or GigaAM-v4 (Russian only, steadier under music/noise, ~0.9 GB of ONNX). The chosen ear reads and verifies the tape; if it is away or silent, vosk rereads the same tape. GigaAM ignores stt_beam, stt_hotwords and stt_size.',
                   'ru': 'Кто читает фразу после имени: Whisper (по умолчанию), Nemotron 0.6b (быстрый) или GigaAM-v4 (только русский, устойчивее под музыку и шум, ~0,9 ГБ ONNX). Выбранное ухо читает и проверяет ленту; если его нет или оно молчит, ту же ленту перечитывает vosk. GigaAM не использует stt_beam, stt_hotwords и stt_size.'},
    'stt_beam': {'en': 'How many ways the ear keeps open while reading a phrase. A narrow (greedy) read is quick but can mangle rare words; a wider beam often keeps them whole and costs more CPU.',
                 'ru': 'Сколько вариантов ухо держит в уме, пока читает фразу. Узкое (жадное) чтение быстро, но может исковеркать редкое слово; шире — обычно точнее, но дороже по процессору.'},
    'stt_hotwords': {'en': 'Rare words whisper tends to mangle, comma-separated (for example: анекдот, терминал). Leave empty: the other ear already spells the words from the same recording. The hint goes to the decoder only and never enters the chat prompt.',
                     'ru': 'Редкие слова, которые ухо часто коверкает, через запятую (например: анекдот, терминал). Пусто — другое ухо уже подсказывает написание по той же записи. Подсказка идёт только в декодер и не попадает в промпт чата.'},
    'stt_early_read': {'en': 'The ear starts reading the phrase while the quiet of “Quiet before the phrase ends” still runs, so the answer comes about 0.3 s sooner. Off = read only after the silence has ended, as before.',
                       'ru': 'Ухо начинает читать фразу, пока ещё идёт тишина из «Тишина до конца фразы», поэтому ответ приходит примерно на 0,3 с раньше. Выкл — читать только после конца тишины, как раньше.'},
    'stt_stream': {'en': 'The browser panel shows the words while you speak; her desktop bubble never repeats the user\'s phrase. The final reading still lands about 0.3 s after the silence ends.',
                   'ru': 'Панель в браузере показывает слова, пока ты говоришь; её бабла на десктопе не повторяет фразу пользователя. Финальное чтение всё равно приходит примерно через 0,3 с после конца тишины.'},
    'stt_stream_engine': {'en': 'auto follows the phrase ear. Nemotron is true streaming at a fixed 560 ms window. GigaAM’s shipped ONNX is offline, so its partials are snapshots re-decoded every interval, not a chunked encoder. The Vosk draft is cheap and always available.',
                          'ru': 'авто повторяет ухо фраз. Nemotron — настоящий поток с фиксированным окном 560 мс. ONNX-модель GigaAM работает офлайн, поэтому её промежуточные слова — это снимки, заново прочитанные каждый интервал, а не потоковый энкодер. Vosk-черновик дешёвый и доступен всегда.'},
    'stt_partial_interval_ms': {'en': 'How often a partial reading is refreshed (100–1000 ms, 50 ms steps). Lower feels livelier and costs more CPU.',
                                'ru': 'Как часто обновляется промежуточное чтение (100–1000 мс, шаг 50). Меньше — живее и дороже по процессору.'},
    'phrase_tail_ms': {'en': 'How much quiet ends a phrase (300–3000 ms, 600 by default). Raise it if she cuts you off during pauses; lower it if answers come too slow.',
                       'ru': 'Сколько тишины завершает фразу (300–3000 мс, по умолчанию 600). Подними, если она перебивает на паузах; понизь, если ответы приходят слишком медленно.'},
    'speaker_verify': {'en': 'Profiles are kept in a private speakers.json file. Only profile labels and ids are shown in the panel; the voice vectors never leave the app.',
                       'ru': 'Профили лежат в приватном файле speakers.json. В панели видны только имена и id; вектора голосов наружу не уходят.'},
    'speaker_threshold': {'en': 'Cosine similarity needed to call a voice known. Lower it if she keeps asking who you are; raise it if she mistakes someone else for you.',
                          'ru': 'Косинусная близость, нужная чтобы считать голос знакомым. Понизь, если она всё время переспрашивает; повысь, если путает тебя с другим.'},
    'speaker_min_ms': {'en': 'Short or noisy windows never create a profile. 1200 ms is about two or three words. This bar is for enrolling or updating a profile, not for recognising a known voice: a short follow-up is still identified from the recent clean sound.',
                       'ru': 'Короткие и шумные окна профиль не создают. 1200 мс — примерно два-три слова. Это порог для создания или обновления профиля, а не для узнавания: короткая реплика продолжения всё равно узнаётся по последним секундам чистого звука.'},
    'speaker_join_policy': {'en': 'Addressed: one phrase aimed at her adds a new voice. Strict: two in a row. Off: only manually recorded voices join.',
                            'ru': 'Когда обратился: одна фраза в её адрес добавляет голос. Дважды подряд: нужно две фразы. Никогда: только вручную записанные голоса.'},
    'wake_read_s': {'en': 'How much of the phrase after the name the ear reads. A command is short: a longer window adds latency, not words.',
                    'ru': 'Сколько фразы после имени читает ухо. Команда короткая: длинное окно добавляет задержку, а не слова.'},
    'stt_mic': {'en': 'The list comes from the sound system; “auto” leaves the choice to the desktop.',
                'ru': 'Список берётся из звуковой системы; «авто» оставляет выбор рабочему столу.'},
    'music_source': {'en': 'Auto: Jellyfin at home, her folders away.',
                     'ru': 'Авто: Jellyfin дома, свои папки вне дома.'},
    'web_panel': {'en': 'Opens a local HTTP server. Off by default; the token is required.',
                  'ru': 'Открывает локальный HTTP-сервер. По умолчанию выкл; нужен токен.'},
    'web_panel_host': {'en': '127.0.0.1 keeps it on this machine. 0.0.0.0 exposes it to the LAN — only with a strong token and a firewall.',
                       'ru': '127.0.0.1 оставляет панель на этом компьютере. 0.0.0.0 открывает её в локальную сеть — только с надёжным токеном и файрволом.'},
    'web_panel_session_hours': {'en': 'How long the browser stays signed in before the token is asked again.',
                                'ru': 'Сколько браузер остаётся в системе, прежде чем снова спросить токен.'},
    'user_intents': {'en': 'Your own rules from ~/.config/yumi/user-intents/<id>/intent.json. Each rule has its own folder: keep scripts and other files beside intent.json and the command runs in that folder. Rules are matched after the built-in skills and buttons, need no ONNX retraining and work without a restart. A command can answer with its output: turn on “Use the command output”, put {stdout} in the reply, then choose Voice separately and Bubble separately. Voice text and Bubble text give each channel its own template (literal without {stdout}); Bubble limit clips the shown text to 1000 characters by default. The Test button on a card runs a matched intent with speech; Match? only checks the phrase. Edit them on the “My phrases” page or in intent.json by hand.',
                     'ru': 'Свои правила из ~/.config/yumi/user-intents/<id>/intent.json. У каждого правила своя папка: рядом с intent.json можно держать скрипты и другие файлы — команда запускается именно в этой папке. Правила проверяются после встроенных навыков и кнопок, не требуют дообучения ONNX и перезапуска. Команда может отвечать выводом: включи «Использовать вывод команды», поставь {stdout} в реплике и раздельно включи «Озвучивать отдельно» и «Пузыть отдельно». Голосовая реплика и Реплика в бабле дают каждому каналу свой шаблон (без {stdout} — дословно); Лимит бабла по умолчанию обрезает текст до 1000 символов. Кнопка «Проверить» на карточке запускает найденный интент с озвучкой; «Совпадение?» только проверяет фразу. Прави их на странице «Мои фразы» или прямо в intent.json.'},
    'user_intents_repo_url': {'en': 'HTTPS address of index.json (a base address ending in / works too). Empty = no remote lookups. Bundles are shown on the “My phrases” page.',
                              'ru': 'HTTPS-адрес index.json (подойдёт и адрес каталога со слешем на конце). Пусто = обращений к сети нет. Наборы показываются на странице «Мои фразы».'},
    'user_intents_trusted_keys': {'en': 'One Ed25519 public key per line as key_id:base64_key (32 raw bytes). A line without an id is used when it is the only key. Bad lines are ignored.',
                                  'ru': 'По одному публичному ключу Ed25519 на строку в формате key_id:base64_ключ (32 байта). Строка без id используется, если ключ один. Битые строки игнорируются.'},
    'user_intents_require_signature': {'en': 'Reject a remote catalog or bundle without a valid signature from a trusted key. Local ZIP archives may be unsigned.',
                                       'ru': 'Отклонять удалённый каталог и набор без корректной подписи доверенным ключом. Локальные ZIP-архивы могут быть без подписи.'},
    'intents_log_level': {'en': 'Cumulative levels: errors → results → actions → matches → '
                                'every step. Off writes nothing. Read and clear the journal '
                                'on the “My phrases” page; there is no GTK viewer.',
                          'ru': 'Уровни кумулятивные: ошибки → результаты → действия → '
                                'совпадения → все шаги. «Выкл» ничего не пишет. Читать и '
                                'очищать журнал можно на странице «Мои фразы»; в GTK '
                                'просмотрщика нет.'},
    'intents_log_include_text': {'en': 'Off: neither the heard phrase nor command output is '
                                       'kept. On: short previews appear in the journal. '
                                       'Commands and URLs are never written, at any level.',
                                 'ru': 'Выкл: ни услышанная фраза, ни вывод команды не '
                                       'сохраняются. Вкл: в журнале появляются короткие '
                                       'превью. Команды и URL не пишутся никогда, ни при '
                                       'каком уровне.'},
    'intents_log_max_chars': {'en': 'How much of one preview to keep (100–8000 characters).',
                              'ru': 'Сколько символов одного превью хранить (100–8000).'},
    'intents_log_max_lines': {'en': 'How many JSONL lines to keep in user-intents.log '
                                    '(100–20000); older lines are rotated away.',
                              'ru': 'Сколько строк JSONL хранить в user-intents.log '
                                    '(100–20000); старые строки стираются при ротации.'},
}

CONFIG_FILES = {
    'settings': {'path': lambda: config.CONFIG_DIR / 'settings.json',
                 'title': {'en': 'Settings', 'ru': 'Настройки'}, 'kind': 'settings'},
    'actions': {'path': lambda: config.ACTIONS_FILE,
                'title': {'en': 'Custom buttons', 'ru': 'Свои кнопки'}, 'kind': 'actions'},
    'tts': {'path': lambda: config.CONFIG_DIR / 'tts.json',
            'title': {'en': 'Voice profile', 'ru': 'Профиль голоса'}, 'kind': 'json'},
    'stress': {'path': lambda: config.CONFIG_DIR / 'stress.json',
               'title': {'en': 'Stress marks', 'ru': 'Ударения'}, 'kind': 'json'},
    'palette': {'path': lambda: config.CONFIG_DIR / 'palette.json',
                'title': {'en': 'Palette override', 'ru': 'Своя палитра'}, 'kind': 'json'},
    'state': {'path': lambda: config.STATE_DIR / 'state.json',
              'title': {'en': 'Saved state', 'ru': 'Сохранённое состояние'}, 'kind': 'state'},
    'webpanel': {'path': lambda: Path(config.CONFIG_DIR) / 'webpanel.json',
                 'title': {'en': 'Panel access', 'ru': 'Доступ к панели'}, 'kind': 'secret'},
}


def _provider_choices(settings=None):
    """ids of the providers GTK and the settings page may switch between"""
    source = settings if isinstance(settings, dict) else config.DEFAULT_SETTINGS
    active = str(source.get('chat_provider') or '')
    ids = [r['id'] for r in llm.providers(source)
           if r['enabled'] or r['id'] == active]
    return ids or [active or llm.DEFAULT_PROVIDERS[0]['id']]


def _choice_value(key, value, settings=None):
    if key in ('chat_provider', 'chat_fallback_provider') and not str(value):
        return {'en': 'off', 'ru': 'выкл'}
    if key == 'chat_fallback_model' and not str(value):
        return {'en': 'default model', 'ru': 'модель по умолчанию'}
    if key in ('chat_provider', 'chat_fallback_provider'):
        source = settings if isinstance(settings, dict) else config.DEFAULT_SETTINGS
        rec = llm.get(source, value) or {}
        return rec.get('name') or value
    return CHOICE_LABELS.get(key, {}).get(str(value), value)


def _outfit_choices():
    try:
        from ..sprites import Meta
        return ['auto', 'off'] + Meta.outfits(config.SPRITES)
    except Exception:
        return ['auto', 'off']


def _entry(key, default, settings=None):
    kind = TYPES.get(key)
    if kind is None:
        if isinstance(default, bool):
            kind = 'switch'
        elif isinstance(default, int):
            kind = 'number'
        elif isinstance(default, float):
            kind = 'range'
        elif isinstance(default, list):
            kind = 'list'
        else:
            kind = 'text'
    if key == 'hue':
        kind = 'range'
    choices = None
    if key == 'outfit':
        choices = _outfit_choices()
    elif key == 'chat_provider':
        choices = _provider_choices(settings)
    elif key == 'chat_model':
        choices = llm.model_choices(settings)
    elif key == 'chat_fallback_provider':
        source = settings if isinstance(settings, dict) else config.DEFAULT_SETTINGS
        ids = [r['id'] for r in llm.providers(source) if r['enabled']]
        choices = [''] + ids   # the same provider may back up with another model
    elif key == 'chat_fallback_model':
        source = settings if isinstance(settings, dict) else config.DEFAULT_SETTINGS
        rec = llm.get(source, source.get('chat_fallback_provider')) or {}
        names = [str(n).strip() for n in (rec.get('models') or []) if str(n).strip()]
        if rec.get('default_model'):
            names.append(rec['default_model'])
        choices = [''] + list(dict.fromkeys(names))
    elif key in CHOICES:
        choices = list(CHOICES[key])
    elif key == 'stt_mic':
        choices = [None]  # filled by the live status (microphones)
    if kind == 'select' and not choices:
        kind = 'text'
    elif kind == 'text' and choices:
        kind = 'select'
    rng = RANGES.get(key)
    section = KEY_SECTION.get(key, 'extra')
    return {
        'key': key,
        'section': section,
        'page': SECTION_PAGE.get(section, 'settings'),
        'type': kind,
        'default': default,
        'title': TITLES.get(key) or {'en': key.replace('_', ' ').title(), 'ru': key},
        'hint': HINTS.get(key) or {},
        'choices': choices,
        'choice_labels': {str(v): _choice_value(key, v, settings) for v in (choices or [])},
        'hidden': key == 'llm_providers',
        'min': rng[0] if rng else None,
        'max': rng[1] if rng else None,
        'step': rng[2] if rng else None,
        'secret': key in SECRET_KEYS,
        'restart': key == 'scale',
        'live': key not in ('scale',),
    }


def schema(settings=None):
    """the complete form map; `settings` makes provider choices reflect the registry"""
    keys = list(config.DEFAULT_SETTINGS.keys())
    # keys the code reads but the defaults forgot: show them too, never hide a knob
    for extra in ('music_jellyfin_key',):
        if extra not in keys:
            keys.append(extra)
    entries = []
    for key in keys:
        default = config.DEFAULT_SETTINGS.get(key)
        if key == 'music_jellyfin_key':
            default = ''
        entries.append(_entry(key, default, settings))
    return {
        'version': __import__('yumi').__version__,
        'pages': PAGES,
        'sections': SECTIONS,
        'settings': entries,
        'files': {k: {'title': v['title'], 'kind': v['kind'],
                      'path': str(v['path']())} for k, v in CONFIG_FILES.items()},
        'secret_mask': MASK,
    }


def coerce(key, value):
    """validate and normalize one value from a browser; raises ValueError"""
    default = config.DEFAULT_SETTINGS.get(key, '')
    if key == 'llm_providers':
        return llm.normalize_list(value)
    if key in ('hue',):
        if value in (None, ''):
            return None
        number = float(value)
        if not 0 <= number <= 1:
            raise ValueError('hue must be between 0 and 1')
        return round(number, 4)
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'on', 'yes')
        return bool(value)
    if key in ('chatter_facts', 'intents_log_level', 'stt_stream_engine'):
        mode = str(value or '').strip().lower()
        if mode not in CHOICES[key]:
            raise ValueError(f'{key} must be one of {", ".join(CHOICES[key])}')
        return mode
    if isinstance(default, int) and not isinstance(default, bool):
        number = int(value)
        rng = RANGES.get(key)
        if rng and not rng[0] <= number <= rng[1]:
            raise ValueError(f'{key} must be between {rng[0]} and {rng[1]}')
        return number
    if isinstance(default, float):
        number = float(value)
        rng = RANGES.get(key)
        if rng and not rng[0] <= number <= rng[1]:
            raise ValueError(f'{key} must be between {rng[0]} and {rng[1]}')
        return number
    if isinstance(default, list):
        if isinstance(value, str):
            value = [v.strip() for v in value.split(',') if v.strip()]
        if not isinstance(value, list):
            raise ValueError(f'{key} must be a list')
        return [str(v) for v in value]
    if default is None and value in (None, ''):
        return None
    if key == 'stt_mic' and value in (None, '', 'auto', 'None'):
        return None
    text = '' if value is None else str(value)
    limit = 16000 if str(key).startswith('prompt_') else 4000
    if len(text) > limit:
        raise ValueError(f'{key} is too long')
    return text


def redact(settings):
    """a copy safe to send: secrets keep only the fact that they are set"""
    out = dict(settings)
    for key in SECRET_KEYS:
        value = str(out.get(key) or '')
        out[key] = MASK if value else ''
        out.setdefault(f'{key}__set', bool(value))
    return out


def is_masked(value):
    return isinstance(value, str) and value == MASK


def validate_settings_patch(patch):
    """{key: value} -> normalized patch; unknown keys are rejected"""
    if not isinstance(patch, dict):
        raise ValueError('settings patch must be an object')
    clean = {}
    known = set(config.DEFAULT_SETTINGS) | {'music_jellyfin_key'}
    for key, value in patch.items():
        if key not in known:
            raise ValueError(f'unknown setting: {key}')
        if key in SECRET_KEYS and is_masked(value):
            continue
        clean[key] = coerce(key, value)
    return clean
