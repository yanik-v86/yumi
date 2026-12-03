#!/usr/bin/env python3
"""«продолжи» must bring the song back audibly — and must not lie about it.
Run: python3 tests/test_music_resume.py"""
import copy
import sys
from pathlib import Path

import gi
gi.require_version('GdkPixbuf', '2.0')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from yumi import config, music, phrases  # noqa: E402
from yumi.brain import Brain  # noqa: E402
from yumi.sprites import Meta  # noqa: E402


class Result:
    returncode = 0
    stdout = ''
    stderr = ''


# PipeWire's real spelling: «application.process.id», not PulseAudio's «pid»
SINK = '\n'.join((
    'Sink Input #77',
    'Mute: {mute}',
    'application.process.id = "424242"',
    'application.process.binary = "mpd"',
))
state = {'muted': False}
calls = []


def fake_pactl(*args):
    calls.append(('pactl',) + args)
    if args[:2] == ('list', 'sink-inputs'):
        return type('R', (Result,), {'stdout': SINK.format(
            mute='yes' if state['muted'] else 'no')})()
    if len(args) == 3 and args[0] == 'set-sink-input-mute':
        state['muted'] = args[2] == '1'
        return Result()
    return None


def fake_playerctl(*args, **kwargs):
    calls.append(('playerctl',) + args)
    return type('R', (Result,), {'stdout': 'Playing' if args == ('status',) else ''})()


def fake_mpc(*args, **kwargs):
    calls.append(('mpc',) + args)
    return type('R', (Result,), {'stdout': '[playing] #1/1' if args == ('status',) else ''})()


saved = {k: getattr(music, k) for k in
         ('_pactl', '_playerctl', '_mpc', '_is_yumi_pid')}
saved_streams = list(music._muted_streams)
saved_resume = dict(music._resume)
try:
    music._pactl = fake_pactl
    music._playerctl = fake_playerctl
    music._mpc = fake_mpc
    music._is_yumi_pid = lambda pid: False

    stream = music._audio_streams()[0]
    assert stream == {'index': 77, 'muted': False, 'pid': '424242', 'binary': 'mpd'}, stream

    # «стоп» silences the song but mpd still says «playing»: that is not music
    music._mute_streams()
    assert state['muted'] is True and music._muted_streams
    assert music.is_mpd_playing() and not music.audible_now()

    # «продолжи» gives the sink input its voice back, whatever road it took
    music._resume.update(mode=None, value=None)
    assert music.resume_music() is True
    assert state['muted'] is False, 'the song was back in mpd but muted'
    assert music.audible_now()
    assert ('pactl', 'set-sink-input-mute', '77', '0') in calls

    # «включи музыку» after a stop had the same trap: play_music() stops the
    # stream again, so her own mpd must be unmuted after the player started
    music._mute_streams()
    assert state['muted'] is True
    assert music.music_control('play') is True
    assert state['muted'] is False and music.audible_now()
finally:
    for key, val in saved.items():
        setattr(music, key, val)
    music._muted_streams[:] = saved_streams
    music._resume.clear()
    music._resume.update(saved_resume)

# the line is spoken only after the player answered, and it tells the truth
settings = copy.deepcopy(config.DEFAULT_SETTINGS)
settings['ui_lang'] = settings['speech_lang'] = 'ru'
b = Brain(Meta(config.SPRITES, None), settings, {'intro_done': True},
          phrases.Speech(settings), lambda *_a: (10, 10))
b.said_music_resumed(True)
assert b.bubble['text'] in [line for line, _face in phrases.LINES['ru']['music_resume']]
b.said_music_resumed(False)
assert b.bubble['text'] in [line for line, _face in phrases.LINES['ru']['music_resume_fail']]
assert b.thinking is False

print('ok: resume unmutes the song and speaks only after the player answers')
