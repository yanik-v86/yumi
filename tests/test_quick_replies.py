#!/usr/bin/env python3
"""The sqlite table of instant answers: CRUD, exact matching and chat lookup."""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import chat, config, quick_replies  # noqa: E402


def close():
    if quick_replies._CON is not None:
        try:
            quick_replies._CON.close()
        except Exception:
            pass
    quick_replies._CON = None
    quick_replies._PATH = None


old_state = config.STATE_DIR
tmp = Path(tempfile.mkdtemp(prefix='yumi-quick-replies-'))
close()
config.STATE_DIR = tmp

try:
    # a new book gets the starter set once; an emptied one stays empty
    seeded = sum(len(rows) for rows in quick_replies.SEED.values())
    assert quick_replies.count() == seeded
    assert quick_replies.reply('  Юми, ПРИВЕТ!  ', 'ru') == 'Привет~'
    assert quick_replies.reply('привет', 'en') is None
    assert 'привет' in quick_replies.phrases('ru')

    # create
    item = quick_replies.add({'phrase': ' teapot ', 'answer': 'Kettle~',
                              'lang': 'en', 'priority': 5, 'enabled': True})
    assert item['id'] > 0 and item['key'] == 'teapot' and item['enabled'] is True
    assert quick_replies.reply('Teapot?', 'en') == 'Kettle~'
    assert [i['id'] for i in quick_replies.list(q='teapot')] == [item['id']]
    try:
        quick_replies.add({'phrase': 'teapot', 'answer': 'dup', 'lang': 'en'})
        raise AssertionError('a duplicate must not be stored')
    except ValueError:
        pass
    try:
        quick_replies.add({'phrase': 'x', 'answer': 'y', 'lang': 'klingon'})
        raise AssertionError('an unknown language must not be stored')
    except ValueError:
        pass

    # a shared phrase with a higher priority wins over the language-specific row
    shared = quick_replies.add({'phrase': 'teapot', 'answer': 'TOP~', 'lang': 'any',
                                'priority': 9})
    assert quick_replies.reply('teapot', 'en') == 'TOP~'

    # partial edit (the panel's enable/disable button) and full edit
    quick_replies.update(item['id'], {'enabled': False})
    assert quick_replies.get(item['id'])['enabled'] is False
    quick_replies.update(item['id'], {'phrase': 'kettle', 'answer': 'Teapot~',
                                      'lang': 'en', 'priority': 5, 'enabled': True})
    assert quick_replies.reply('kettle', 'en') == 'Teapot~'
    assert quick_replies.reply('teapot', 'en') == 'TOP~', 'the shared row remains'

    # delete, then empty the whole table: seeding must not come back by itself
    assert quick_replies.delete(shared['id']) is True
    assert quick_replies.delete(shared['id']) is False
    for row in quick_replies.list(limit=1000):
        quick_replies.delete(row['id'])
    assert quick_replies.count() == 0
    assert quick_replies.reply('привет', 'ru') is None
    assert quick_replies.reset() == seeded
    assert quick_replies.reply('привет', 'ru') == 'Привет~'

    # chat sees the same table: the panel and the voice share one answer source
    talk = [{'role': 'system', 'content': 'you are Yumi'},
            {'role': 'user', 'content': 'Юми, привет!'}]
    on = {'speech_lang': 'ru', 'chat_quick': True}
    assert chat.quick_reply(on, talk) == 'Привет~'
    assert chat.quick_reply({'speech_lang': 'ru'}, talk) is None
    assert chat.quick_reply(on, [{'role': 'user', 'content': 'привет'}]) is None
    assert 'привет' in chat.quick_phrases('ru')

    print('ok: quick replies live in sqlite and can be edited, searched and reset')
finally:
    close()
    config.STATE_DIR = old_state
    shutil.rmtree(tmp, ignore_errors=True)
