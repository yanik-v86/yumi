#!/usr/bin/env python3
"""Conversation mode: window, cancellation and context policy, without GTK.
Run: python3 tests/test_conversation_mode.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi.conversation import (  # noqa: E402
    Conversation, HISTORY_CAP, context_window, transcript,
)

# ---- open, extend, timeout -------------------------------------------------
conv = Conversation(timeout=10)
assert not conv.active and conv.id == 0
assert conv.begin(100.0, 'voice')
assert conv.active and conv.id == 1 and conv.exchanges == 1
assert conv.snapshot(100.0)['remaining'] == 10.0
assert conv.wait_start(101.0)
assert not conv.due(110.9)
assert conv.due(111.0)                    # 101 + 10
assert conv.expire(111.0, 'silence') and not conv.active
assert conv.id == 2 and conv.reason == 'silence'
assert not conv.expire(111.0)             # already closed

# a new phrase in the window extends it and does not rotate the id
conv = Conversation(timeout=10)
conv.begin(100.0, 'voice')
first_id = conv.id
conv.wait_start(101.0)
assert conv.extend(105.0, 'voice') and conv.id == first_id
assert conv.exchanges == 2 and conv.last_at == 105.0
assert conv.until == 115.0

# an ignored background phrase listens only for what is left, no reset
conv = Conversation(timeout=10)
conv.begin(100.0, 'voice')
conv.wait_start(100.0)
conv.wait_start(104.0, min(10, conv.remaining(104.0)))
assert conv.until == 110.0
assert conv.remaining(104.0) == 6.0

# a long answer must not expire the dialogue before the ears open
conv = Conversation(timeout=5)
conv.begin(100.0, 'voice')
conv.wait_start(100.0)
conv.extend(105.0)                 # a follow-up phrase arrived
conv.hold(120.0)                   # her answer is still being spoken
assert not conv.due(124.9)
assert conv.due(125.0)             # 120 + 5 from the last talk tick
assert conv.wait_start(125.0)
assert not conv.due(129.9)

# ---- stale callbacks cannot reopen a closed window ------------------------
conv = Conversation(timeout=10)
conv.begin(100.0)
cid = conv.id
conv.close('stop')
assert conv.stale(cid)
assert not conv.wait_start(200.0) and not conv.extend(200.0)
conv.begin(300.0, 'panel')
new_id = conv.id
assert not conv.stale(new_id) and new_id != cid

# a timeout changes the id too, so an in-flight listen is discarded
conv = Conversation(timeout=5)
conv.begin(100.0)
conv.wait_start(100.0)
cid = conv.id
conv.expire(106.0)
assert conv.stale(cid)

# ---- context policy: cold gap, active window, ordinary chat --------------
base, active, gap = 10, 20, 15 * 60
limit, reset = context_window(1000, 1000, True, base, active, gap)
assert (limit, reset) == (active, False)       # recent + active: bigger window

limit, reset = context_window(1000, 1000, False, base, active, gap)
assert (limit, reset) == (base, False)         # ordinary, cold but not stale

limit, reset = context_window(1000, 1000 - gap - 1, True, base, active, gap)
assert reset is True and limit == base         # big gap: caller drops old turns

# no last exchange yet: safe normal start, no reset
assert context_window(1000, 0, False, base, active, gap) == (base, False)

# hard cap: settings cannot inflate the prompt beyond HISTORY_CAP
limit, _ = context_window(1, 1, True, 4, 999, gap)
assert limit == HISTORY_CAP

# absurd settings still produce a usable window
limit, _ = context_window(1, 1, True, 0, 0, 0)
assert 2 <= limit <= HISTORY_CAP

# ---- the voices inside one window -----------------------------------------
conv = Conversation(timeout=10)
conv.begin(100.0, 'voice')
assert conv.add_participant('spk_01') is True
assert conv.add_participant('spk_01') is False      # the same voice is not a join event
assert conv.add_participant('spk_02') is True
assert conv.participant_seen('spk_02') is True
assert conv.participant_seen('spk_09') is False
assert conv.last_speaker == 'spk_09'
assert conv.join_events == 2
conv.last_route = 'chat'
snap = conv.snapshot(100.0)
assert snap['participants'] == ['spk_01', 'spk_02']
assert snap['last_speaker'] == 'spk_09' and snap['last_route'] == 'chat'
assert snap['join_events'] == 2
assert conv.remove_participant('spk_01') is True
assert conv.remove_participant('spk_01') is False
conv.clear_participants()
assert conv.snapshot(100.0)['participants'] == []
conv.add_participant('spk_01')
assert conv.close('timeout') and conv.snapshot(100.0)['participants'] == []
assert conv.join_events == 0 and conv.last_route == ''

# ---- the one transcript: voice and panel lines feed the same mind ----------
messages = [
    {'role': 'user', 'text': 'привет', 'speaker_label': 'Аня'},
    {'role': 'assistant', 'text': 'привет!'},
    {'role': 'system', 'text': 'ошибка: не дозвонилась'},
    {'role': 'user', 'text': 'потерянный вопрос', 'failed': True},
    {'role': 'user', 'text': 'секрет', 'tag': 'sassy'},
    {'role': 'user', 'text': '  как   дела  '},
]
turns = transcript(messages, 10, sassy=False)
assert turns == [
    {'role': 'user', 'content': 'Аня: привет'},
    {'role': 'assistant', 'content': 'привет!'},
    {'role': 'user', 'content': 'как дела'},
], turns
assert transcript(messages, 2, sassy=False)[-1]['content'] == 'как дела'
assert len(transcript(messages, 10, sassy=True)) == 4   # the brat's line returns
assert transcript(messages, 0, sassy=False) == []
assert transcript([], 5, sassy=False) == []
# an already signed line is not signed twice
assert transcript([{'role': 'user', 'text': 'Аня: привет',
                    'speaker_label': 'Аня'}], 5) == [
    {'role': 'user', 'content': 'Аня: привет'}]
conv.begin(200.0, 'voice')
assert conv.participants == set()                    # a fresh window starts with no voices

print('test_conversation_mode: ok')
