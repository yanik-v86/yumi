#!/usr/bin/env python3
"""«стоп» must quiet every player, not only playerctl's current pick.

playerctl can answer from one browser instance while the video sounds in
another, and a bare mpv publishes no MPRIS at all: PipeWire still sees its
stream, so the stop must mute it (and «продолжи» give the voice back). Run:
python3 tests/test_music_stop.py
"""
import os
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_root))
from yumi import music  # noqa: E402


class Result:
    returncode = 0
    stdout = ''
    stderr = ''


state = {'mpris': 'Playing', 'mpd': '[playing]',
         '424242': False,           # mpv: a player with no MPRIS at all
         'pwplay': False,           # a raw PipeWire stream with no process fields
         'her_mpd': False,          # the mpd she starts on «включи музыку»
         str(os.getpid()): False}   # her own voice: never muted
calls = []


def fake_playerctl(*args, **kwargs):
    calls.append(('playerctl',) + args)
    if args == ('status',):
        return type('R', (Result,), {'stdout': state['mpris']})()
    if args == ('stop',):
        return Result()                      # accepted, but the chosen player ignores it
    if args == ('--all-players', 'stop'):
        state['mpris'] = 'Stopped'           # the second try reaches the player with sound
        return Result()
    return None


def fake_mpc(*args, **kwargs):
    calls.append(('mpc',) + args)
    if args == ('status',):
        return type('R', (Result,), {'stdout': state['mpd']})()
    if args == ('stop',):
        state['mpd'] = '[stopped]'
        return Result()
    return None


def stream_list():
    out = []
    for pid, binary, index in (('424242', 'mpv', '10'), (str(os.getpid()), 'pw-play', '11')):
        out.append('\n'.join((f'Sink Input #{index}',
                              f'\tMute: {"yes" if state[pid] else "no"}',
                              f'\tapplication.process.pid = {pid}',
                              f'\tapplication.process.binary = "{binary}"')))
    out.append('\n'.join(('Sink Input #12',
                          f'\tMute: {"yes" if state["pwplay"] else "no"}',
                          '\tapplication.name = "pw-play"')))
    out.append('\n'.join(('Sink Input #13',
                          f'\tMute: {"yes" if state["her_mpd"] else "no"}',
                          '\tapplication.process.binary = "Music Player Daemon"')))
    return type('R', (Result,), {'stdout': '\n'.join(out)})()


def fake_pactl(*args):
    calls.append(('pactl',) + args)
    if args == ('list', 'sink-inputs'):
        return stream_list()
    if len(args) == 3 and args[0] == 'set-sink-input-mute':
        state[{'10': '424242', '11': str(os.getpid()), '12': 'pwplay',
               '13': 'her_mpd'}[args[1]]] = args[2] == '1'
        return Result()
    return None


orig = (music._playerctl, music._mpc, music._pactl, music._is_yumi_pid)
try:
    music._playerctl = fake_playerctl
    music._mpc = fake_mpc
    music._pactl = fake_pactl
    music._is_yumi_pid = lambda pid: str(pid) == str(os.getpid())
    assert music.stop_music(force=True) is True, 'stop returned before the room was quiet'
    assert ('playerctl', 'stop') in calls
    assert ('playerctl', '--all-players', 'stop') in calls, 'other players were left sounding'
    assert any(c[0] == 'mpc' and c[1] == 'stop' for c in calls)
    assert state['mpris'] == 'Stopped' and state['mpd'] == '[stopped]'
    assert state['424242'] is True, 'a player without MPRIS kept sounding'
    assert state['pwplay'] is True, 'a stream with no process fields kept sounding'
    assert state[str(os.getpid())] is False, 'her own voice was muted'
    assert ('pactl', 'set-sink-input-mute', '10', '1') in calls
    # playerctl may stall on D-Bus: a shout must quiet the stream before that
    mute_i = next(i for i, c in enumerate(calls)
                  if c[:2] == ('pactl', 'set-sink-input-mute'))
    stop_i = next(i for i, c in enumerate(calls) if c[:2] == ('playerctl', 'stop'))
    assert mute_i < stop_i, 'the room kept sounding while playerctl was asked to stop'
    # a newly started song must be heard, but a video muted by the stop stays quiet
    state['her_mpd'] = True
    music._unmute_own_streams()
    assert state['her_mpd'] is False, 'the song she just started stayed muted'
    assert state['424242'] is True, 'a stopped video was unmuted by a new song'
    assert music._unmute_streams() and state['424242'] is False, 'continue left mpv muted'
    assert state['pwplay'] is False, 'continue left the raw stream muted'
finally:
    music._playerctl, music._mpc, music._pactl, music._is_yumi_pid = orig
    music._muted_streams.clear()

src = (_root / 'yumi' / 'music.py').read_text(encoding='utf-8')
assert "'--all-players', 'stop'" in src, 'stop lost the all-players fallback'
assert 'if _still_playing():' in src, 'stop no longer verifies the room is quiet'
assert '_mute_streams()' in src, 'stop lost the no-MPRIS fallback'
assert src.index('_mute_streams()') < src.index("player_cmds ="), \
    'the room must go quiet before playerctl is asked'
assert '_playerctl(*args, timeout=0.7)' in src and \
    "_mpc('stop', timeout=0.7, mpd_env=env)" in src, \
    'a stuck player may still hold a shout for seconds'
assert '_unmute_streams()' in src and 'if cmd == \'resume\':' in src, \
    'continue does not give the stream its voice back'
assert src.count('_unmute_own_streams()') >= 3, \
    'a song she starts is still muted by the stop that came before it'
print('ok: stop reaches every player, even one without MPRIS, and verifies silence')
