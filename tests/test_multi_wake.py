#!/usr/bin/env python3
"""The wake name may be a list: «Юми, Юме, Юмэ, Захар».

The ears, the mind and the panel must read the same setting. The old single
word keeps working. Run: python3 tests/test_multi_wake.py
"""
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
from yumi import brain, stt_daemon as stt  # noqa: E402

names = 'Юми, Юме, Юмэ, Захар'
words = stt.wake_words(names)
assert words == ['юми', 'юме', 'юмэ', 'захар'], words
assert stt.wake_words('юми') == ['юми']
assert stt.wake_words('') == ['юми']

spellings = set()
for name in words:
    spellings |= stt.variants(name) | stt.hearsay_load(name)
for said, tail in (('Захар, включи музыку', 'включи музыку'),
                   ('юмэ погода', 'погода'),
                   ('Юме, привет', 'привет'),
                   ('Юми, таймер', 'таймер')):
    assert stt.wake_at(said, spellings)[0] == tail, said
assert stt.stop_shout('Захар стоп', spellings)
assert stt.stop_shout('юмэ стоп', spellings)

assert brain.drop_name('Захар, время!', names) == 'время'
assert brain.drop_name('Юмэ, привет', names) == 'привет'
assert brain.strip_wake_raw('Юме, расскажи анекдот', names) == 'расскажи анекдот'
assert brain.drop_name('Борис, где ключи?', names) == 'борис где ключи'
# a stray «на» from the previous phrase sat before the name on the tape: it
# used to turn «на юми включи музыку» into a library search for a song «на»
assert brain.drop_name('на юми включи музыку', names) == 'включи музыку'
assert brain.strip_wake_raw('На, Юми, включи музыку', names) == 'включи музыку'
assert brain.music_control_text('включи музыку', 'ru') == 'play'
assert brain.drop_name('Юми, время!') == 'время'           # the old single name

# the mind uses the same strict stop as the ears: «место» from a video must not
# cut the music, while a real shout under it still does
heard_spellings = brain._wake_spellings(names)
for said in ('стоп', 'Захар стоп', 'юмэ стоп', 'остановись', 'юмистоп'):
    assert brain.stop_command(said, heard_spellings), said
for talk in ('место', 'стой', 'яме сток', 'а зачем стоп', 'твой стол на авито'):
    assert not brain.stop_command(talk, heard_spellings), talk

src = (_root / 'yumi' / 'stt_daemon.py').read_text(encoding='utf-8')
assert 'for named in words:' in src and 'spellings |= variants(named)' in src, \
    'the ears read only one of the names'
print('ok: several wake names are heard and dropped by the mind')
