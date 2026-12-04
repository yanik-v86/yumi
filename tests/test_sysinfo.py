#!/usr/bin/env python3
"""The «статус» command: warnings first, short points, two languages.
Run: python3 tests/test_sysinfo.py"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from yumi import chat, sysinfo  # noqa: E402

GB = 1024 ** 3


def snap(**kw):
    base = {
        'cpu': {'cores': 8, 'load1': 0.4, 'percent': 5},
        'memory': {'used': 4 * GB, 'total': 16 * GB, 'percent': 25},
        'disk': {'free': 100 * GB, 'total': 500 * GB, 'percent': 80},
        'battery': {'present': True, 'ac': False, 'percent': 80,
                    'status': 'Discharging', 'charging': False, 'plugged': False},
        'network': {'online': True, 'kind': 'wifi', 'name': 'Home'},
        'temperature': 52,
        'uptime': 2 * 86400 + 4 * 3600,
        'mind': {'provider': 'Local Ollama', 'model': 'test-model',
                 'available': True, 'enabled': True},
        'yumi_uptime': 5 * 60,
    }
    base.update(kw)
    return base


# a quiet machine: one dense line, no invented warnings
line = sysinfo.report(snap(), 'ru')
assert line['warnings'] == 0, line
assert line['text'].startswith('Статус: всё в норме • '), line['text']
for point in ('ЦП 5%', 'ОЗУ 4.0/16.0 ГБ', 'Диск: 100 ГБ свободно',
              'Батарея 80%, не заряжается', 'Сеть: Wi-Fi Home',
              'Температура 52°C', 'Мозги: Local Ollama — доступен, модель test-model',
              'ПК работает 2 д 4 ч', 'Юми онлайн 5 мин'):
    assert point in line['text'], (point, line['text'])
assert ' • ' in line['text'] and '\n' not in line['text'], line['text']
assert 'Процессор 5%' in line['spoken'] and 'гигабайт' in line['spoken'], line['spoken']
assert '2 дня 4 часа' in line['spoken'], line['spoken']
assert 'провайдер Local Ollama доступен' in line['spoken'], line['spoken']
assert 'Юми онлайн 5 минут' in line['spoken'], line['spoken']

# the same line in English
en = sysinfo.report(snap(), 'en')
assert en['text'].startswith('Status: all good • '), en['text']
assert 'CPU 5%' in en['text'] and 'RAM 4.0/16.0 GB' in en['text'], en['text']
assert 'Mind: Local Ollama — available, model test-model' in en['text'], en['text']
assert 'PC up 2d 4h' in en['text'] and 'Yumi online 5m' in en['text'], en['text']
assert 'RAM 4 of 16 gigabytes' in en['spoken'], en['spoken']

# what matters goes first: low battery, full memory, a hot box, no network
bad = snap(
    battery={'present': True, 'ac': False, 'percent': 7,
             'status': 'Discharging', 'charging': False, 'plugged': False},
    memory={'used': 15 * GB, 'total': 16 * GB, 'percent': 94},
    disk={'free': 2 * GB, 'total': 500 * GB, 'percent': 99},
    network={'online': False, 'kind': 'offline', 'name': ''},
    temperature=91,
    cpu={'cores': 4, 'load1': 4.2, 'percent': 105},
    mind={'provider': 'Cloud', 'model': 'deepseek', 'available': False, 'enabled': True},
)
badline = sysinfo.report(bad, 'ru')
assert badline['warnings'] >= 7, badline
assert badline['text'].startswith('Статус: есть важное • ! '), badline['text']
first = badline['text'].index('! Батарея 7%')
assert first < badline['text'].index('ЦП 105%'), badline['text']
assert '! Сеть: нет' in badline['text'] and '! Температура 91°C' in badline['text']
assert '! Мозги: Cloud — недоступен, модель deepseek' in badline['text'], badline['text']
assert 'Внимание: Батарея 7%' in badline['spoken'], badline['spoken']

# a selected but switched-off provider is not called «unavailable»; no provider at all is loud
off = sysinfo.report(snap(mind={'provider': 'Cloud', 'model': 'x',
                                'available': False, 'enabled': False}), 'ru')
assert 'Мозги: Cloud выключен, модель x' in off['text'], off['text']
missing = sysinfo.report(snap(mind={'provider': '', 'model': '',
                                    'available': False, 'enabled': False}), 'ru')
assert missing['text'].startswith(
    'Статус: есть важное • ! Мозги: провайдер не выбран'), missing['text']

# a desktop without a battery says so; an unreadable sensor just drops its point
desktop = snap(battery={'present': False, 'ac': True}, temperature=None)
text = sysinfo.report(desktop, 'ru')['text']
assert 'Питание от сети' in text and 'Температура' not in text, text

# no data at all: an honest answer, never a crash
empty = sysinfo.report({'cpu': {}, 'memory': {}, 'disk': {},
                        'battery': {}, 'network': {}, 'uptime': None}, 'ru')
assert empty['text'] == 'Статус недоступен', empty
assert sysinfo.report({}, 'en')['text'] == 'Status unavailable'

# the phrases that summon it, and the ones that must not
for phrase in ('статус', 'Юми, статус!', 'статус системы', 'покажи системный статус',
               'состояние системы', 'как система', 'как дела у компьютера',
               'что с системой', 'что у тебя с системой', 'проверь систему', 'system status',
               'show system status', 'status', 'status report', 'system check',
               "how's the system", 'how is the computer', 'check the system',
               "what's going on with the system"):
    assert chat.status_question(phrase), phrase
for phrase in ('статус заказа', 'привет', 'который час', 'какая погода',
               'как дела', 'systematic review', 'status of my order'):
    assert not chat.status_question(phrase), phrase

# the real machine answers with the same shape (never a crash, even without sensors)
real = sysinfo.snapshot()
assert isinstance(real, dict) and 'cpu' in real and 'network' in real
assert sysinfo.report(real, 'ru')['text']

print('test_sysinfo: ok')
