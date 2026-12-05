#!/usr/bin/env python3
"""Her ears: local Vosk and faster-whisper over the microphone as a tiny HTTP server.

Yumi's app side (yumi/ears.py) starts this with a Python that has vosk (see
tools/stt_setup.sh) and asks it to listen: /listen?secs=8&lang=ru. The small models
(~45 MB each, Russian and English) are downloaded on the first use into
~/.local/share/yumi/stt; after that a phrase takes a moment.

The phrase itself is recognized by faster-whisper (a small whisper, int8 on the
CPU, also fully local): vosk stays only as the ear that notices the phrase has
ended, and whisper reads the tape and writes the words — it hears far better,
even the small model. The first listen downloads the whisper model (~460 MB)
into ~/.local/share/yumi/stt/whisper; when whisper is not there or fails, the
vosk's own words are used instead.

The microphone is read with whatever the desktop has: parecord, pw-record or arecord.
A particular microphone can be named (mic=... from the settings; /mics lists the ones
the current recorder can hear).
A click on her mic button starts a listen; vosk hears the end of the phrase, or
secs pass, or another click asks /stop. /wake is the same microphone held on longer:
vosk waits for the wake word (юми), and the moment it passes by the app gets the
phrase that follows — nothing is recognized twice. His word is a guess, so before
she wakes, the tape of the last seconds goes to whisper for a yes or a no.

Before the sound goes anywhere it is cleaned here: a one-pole high-pass (hum and
rumble go), a noise gate with a floor that follows the quiet (steady hiss and fan
die), and a webrtc voice detector (webrtcvad, best effort) that finds where speech
really ends, so the models do not guess the end from their own timing.

On top of the microphone there is a webrtc echo-cancel source (module-echo-cancel
over pactl, best effort): the chosen mic feeds it, the ears record from the clean
end, and her own sounds played into the echo-cancel sink are subtracted — she never
hears herself. When it cannot be set up, the ears fall back to the plain mic.

Two sizes per language: the small one is quick and always on, the big one hears
better still; the app asks for it with size=big in the settings (Hearing accuracy).
"""
import argparse
import atexit
import hashlib
import json
import os
import queue
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# the daemon runs in its own small venv and is started by its own path: the project
# root goes on the path so the ears can read the same router the mind uses
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from yumi import stt_stream   # live partials: true Nemotron stream, pseudo GigaAM
except Exception:                 # noqa: BLE001 - an old tree still hears whole phrases
    stt_stream = None

HOME = Path(os.environ.get('YUMI_STT_HOME') or Path.home() / '.local/share/yumi/stt')
STATE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'yumi' / 'stt' / 'port.json'
RATE = 16000                            # the small models want 16 kHz mono s16
MODELS = {                              # lang: size: (zip on alphacephei.com, folder inside it)
    'ru': {'small': ('vosk-model-small-ru-0.22', 'vosk-model-small-ru-0.22'),
           'big': ('vosk-model-ru-0.42', 'vosk-model-ru-0.42')},
    'en': {'small': ('vosk-model-small-en-us-0.15', 'vosk-model-small-en-us-0.15'),
           'big': ('vosk-model-en-us-0.22', 'vosk-model-en-us-0.22')},
}
WHISPER_SIZE = {'small': 'small',       # faster-whisper's own names for the sizes
                'big': 'large-v3'}
VERSION = 35                            # bumped when the protocol changes: stale twins are restarted
                                        # (35: /hearing publishes the live partial text while a phrase
                                        #     is still being said; /ping reports the stream dials)
                                        # (34: /ping reports the effective phrase tail and the early
                                        #     read; the trained ear stays warm between wakes, the
                                        #     models and the microphone have separate locks)
                                        # (33: the selected stt_engine reads and verifies the phrase;
                                        #     nemotron/gigaam no longer silently fall back to whisper,
                                        #     and the spare sweep ear uses the selected engine too)
                                        # (31: /wake and /listen may carry a speaker field; the
                                        #     local /speaker/* routes manage voice profiles)
                                        # (30: a medium-confidence OpenWakeWord name is confirmed by
                                        #     reading the tape: the name or a command must be heard,
                                        #     otherwise the moment is background talk and no wake)
                                        # (29: the phrase after the name is read from the tape first —
                                        #     Nemotron, whisper as its fallback, the small ear last;
                                        #     the stop ear's passing final no longer stands in for
                                        #     STT, it reads the room's music as readily as the user)
                                        # (22: the ear's veto softened into a rank: a deaf ear alone
                                        #     no longer silences a name-shaped word — the arbitrator
                                        #     weighs every ear, the judge reads a short fresh tape,
                                        #     and the wake keeps a jsonl diary of its doubts)
                                        # (21: the trained ear vetoes vosk's dreams when it hears nothing)
                                        # (20: whoever reads the tape judges — nemotron or whisper)
                                        # (19: the mute may be lifted (secs=0), a «стоп» shout
                                        #     gets through it, and the wide wake match keeps
                                        #     the word that follows the name)
WAKE_AFTER = 1.5                        # s of quiet after the name before she asks what you wanted
WAKE_TAPE = RATE * 8 * 2                # bytes of the recent sound the judge reads: ~8 s
WAKE_REJUDGE = 3.0                      # s before the judge reads the tape again after a dream
VAD_TAIL = 600                          # ms of quiet after speech: the phrase is really over
                                        # (the user's own dial: phrase_tail_ms)
EARLY_PAUSE_MS = 250                    # ms of quiet before the tape is read early: the
                                        # rest of the tail is the decoder's head start
PHRASE_MIN = 400                        # ms of voice after the name: a phrase, not a breath
WAKE_SENSITIVITY = {'normal': 1, 'strict': 0}  # edit-distance budget for a wake match
WAKE_WIDE = 3                 # when the judge is on duty, the pre-filter forgives three
WAKE_VOSK_FALLBACK = 4.0      # s: how long ago the stop ear's last final may stand —
                              # the name is believed a frame or two late, and may come
                              # at the phrase's very end: the big ear then reads an
                              # empty tape, the small ear's words are what was said
WAKE_READ = 4.0               # s of the tape the phrase ear reads after the name: a
                              # command is short, and a longer window buys latency,
                              # not words (the user's own dial: wake_read_s)
WAKE_SWEEP_S = 4.0            # s between the spare whisper ear's reads of the raw mic:
                              # rnnoise throws the name away under loud music; this ear
                              # hears what the microphone actually caught
WAKE_SWEEP_TAPE = 6.0         # s of raw sound one read spans (long enough for a name
                              # and a command, short enough not to stall the mic)
VOSK_STALE = 2.0              # s: how fresh the small ear's final must be for a caller
                              # that stands in for STT with it (fresh_vosk's slack): an
                              # older final is someone else's talk from before the wake

OWW_THRESHOLD = 0.5          # the trained ear's score that counts as her name
OWW_SURE = 0.7               # above it the name is sure: the judge is not asked
OWW_VETO = 0.2               # below it the ear hears nothing at all: with the arbitrator
                             # this is no longer a veto but a rank — a name-shaped word
                             # vosk wrote still reaches the judge (the rate limit keeps
                             # a video's speech from being read over and over)
OWW_HOLD = 0.35              # hysteresis: a believed candidate stays believed while the
                             # score keeps above this line — it takes a real drop, not a
                             # dip between the syllables, to close the door again
OWW_SPIKE = 2                # frames in a row above the threshold before a candidate is
                             # believed: one spike is a knock, a stretch is a name
OWW_POSITIVE_MS = 160.0      # ms the believed stretch must stand over the activation line:
                             # one loud frame alone is never enough, even with oww_spike 1
OWW_CONFIRM = True           # a medium-confidence name is checked against the tape: the
                             # phrase ear must hear the name or a command meant for her
OWW_CONFIRM_BELOW = 0.8      # scores below this line need that confirmation; a louder name
                             # is believed at once (the fast path keeps its latency)
OWW_REJECT_COOLDOWN = 5.0    # s of quiet after a rejected candidate: the same music must not
                             # be read over and over
OWW_MS = 80.0                # ms of sound one frame of the trained ear stands for
JUDGE_TAPE = 5.0             # s of tape the judge reads: some sound before the name,
                             # the name, what follows — not the whole 8 s shelf
JUDGE_TTL = 10.0             # s a judge's verdict stays fresh: an older answer speaks
                             # of a tape that is no longer on the table
ARB_IGNORE, ARB_FAST, ARB_JUDGE = 'IGNORE', 'FAST_WAKE', 'SEND_JUDGE'
OWW_CHUNK = 2560             # bytes of s16 sound per frame: 1280 samples, 80 ms —
                             # the exact step the streaming melspectrogram keeps step with
                              # letters: over music vosk writes «юноша» for «юми», and
                              # only whisper reading the tape tells a name from a dream
OWW_COOLDOWN = 2.0           # s of quiet after a wake before the ear may wake again:
                             # the same name still ringing on the air must not fire twice
WAKE_LEAD_MS = 1000.0        # ms of sound before the wake point that joins the phrase:
                             # OpenWakeWord answers a frame or two INTO the name, the
                             # head must be on the tape when STT reads it
WAKE_LISTEN = 15.0           # s the wake keeps listening for the phrase after the name
TAP_DIR = Path(os.environ.get('YUMI_TAP_DIR') or '/tmp/yumi')   # the ears' diary lives here
TAP_SEGMENT = 600.0                     # s of tape in one wav, then the next file starts
TAP_MAX_BYTES = 10 * 1024 * 1024        # a segment is no bigger than this: the diary is small
TAP_KEEP = 5                            # only the newest segments stay: the diary is a ring
TAP_LINES = 1000                        # recogn.txt holds the freshest this many lines

ECHO_SOURCE = 'yumi_ec'                 # the echo-cancel source the ears record through
ECHO_SINK = 'yumi_ec_sink'              # where her own sounds go, so they can be subtracted

NEMO_DIR = HOME / 'sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11'
                                        # the optional ear the settings may name
                                        # (stt_engine: 'nemotron'): a streaming 0.6b
                                        # transducer, ~650 MB, ru and en among 40 locales,
                                        # tools/nemotron_setup.sh puts it here
_echo = {'on': False, 'master': None, 'module': None, 'checked': 0.0, 'failed': 0}
_echo_gate = threading.Lock()   # echo_ready runs from several threads: one at a time

_mute_lock = threading.Lock()
_mute_until = 0.0                       # her ears are closed until this moment


def muted():
    """True while the ears are told to be deaf: her own voice is playing, so every
    chunk the recorder still gives is dropped before vosk, the detector or the
    judge's tape see it — she cannot wake to her own words"""
    with _mute_lock:
        return time.monotonic() < _mute_until


def mute_for(secs):
    """close the ears for this many seconds; a fresh call stretches the window,
    secs=0 opens them again (her voice stopped early: a «стоп», a click, a new line)"""
    global _mute_until
    with _mute_lock:
        _mute_until = max(_mute_until, time.monotonic() + secs) if secs > 0 else 0.0
# which command reads the mic, raw s16 mono RATE. pw-record before parecord: on some
# desktops parecord connects and then stays silent, so arecord gets the last word.
# {mic} in the third column is where a chosen microphone goes (the /mics endpoint lists them).
RECORDER = [
    ('pw-record', ['pw-record', '--raw', '--format', 's16', '--rate', str(RATE),
                   '--channels', '1', '-'], ['--target', '{mic}']),
    ('arecord', ['arecord', '-q', '-t', 'raw', '-f', 'S16_LE', '-r', str(RATE), '-c', '1', '-'],
     ['-D', '{mic}']),
    ('parecord', ['parecord', '--raw', '--format=s16le', f'--rate={RATE}',
                  '--channels=1', '--latency-msec=100', '-'], ['--device={mic}']),
]


def recorder_cmd(mic=None):
    """(name, argv) that reads the mic; a chosen microphone is named before the '-'"""
    for name, cmd, mic_args in RECORDER:
        if shutil.which(name):
            if mic:                     # the last '-' is the pipe: options go right before it
                cmd = cmd[:-1] + [a.format(mic=mic) for a in mic_args] + cmd[-1:]
            return name, cmd
    return None, None


def _pactl_short(what):
    try:
        return subprocess.run(['pactl', 'list', 'short', what], capture_output=True,
                              text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def _echo_want(mic):
    """the mic the canceller should listen to: the chosen one, but never its own clean
    end (that would be a loop) and never a monitor of an output"""
    if mic and mic != ECHO_SOURCE and not mic.endswith('.monitor'):
        return mic
    return None


def _echo_enabled():
    """the canceller is best effort, so the user can turn it off: 'stt_echo': false in
    ~/.config/yumi/settings.json (the ears fall back to the plain chosen mic)"""
    try:
        st = json.loads((Path.home() / '.config' / 'yumi' / 'settings.json').read_text())
        return bool(st.get('stt_echo', True))
    except (OSError, ValueError):
        return True


def _ear_tuning():
    """the phrase's timing can be the user's own: 'phrase_tail_ms' (the quiet after
    speech that ends a phrase), 'wake_after' (the quiet after the name) and
    'stt_early_read' (read the tape while the tail is still running) in
    ~/.config/yumi/settings.json. Everything is clamped to the safe range; a
    missing or broken file keeps the defaults."""
    t = {'tail_ms': VAD_TAIL, 'wake_after': WAKE_AFTER, 'early_read': True,
         'stream': True, 'stream_engine': 'auto', 'partial_ms': 300}
    try:
        st = json.loads((Path.home() / '.config' / 'yumi' / 'settings.json').read_text())
    except (OSError, ValueError):
        return t
    try:
        t['tail_ms'] = max(300, min(3000, int(st.get('phrase_tail_ms') or VAD_TAIL)))
    except (TypeError, ValueError):
        pass
    try:
        t['wake_after'] = max(0.5, min(5.0, float(st.get('wake_after') or WAKE_AFTER)))
    except (TypeError, ValueError):
        pass
    try:
        t['early_read'] = bool(st.get('stt_early_read', True))
    except (TypeError, ValueError):
        pass
    # live partials while the phrase is still being said: the panel's dials.
    # 'auto' means the phrase engine if it streams (Nemotron, GigaAM), else vosk.
    try:
        t['stream'] = bool(st.get('stt_stream', True))
    except (TypeError, ValueError):
        pass
    stream_engine = str(st.get('stt_stream_engine') or 'auto').strip().lower()
    t['stream_engine'] = stream_engine if stream_engine in (
        'auto', 'nemotron', 'gigaam', 'vosk') else 'auto'
    try:
        t['partial_ms'] = max(100, min(1000, int(st.get('stt_partial_interval_ms') or 300)))
    except (TypeError, ValueError):
        pass
    return t


_EAR = _ear_tuning()                    # the user's own timing, when settings.json says so
VAD_TAIL, WAKE_AFTER = _EAR['tail_ms'], _EAR['wake_after']


def hotwords_text(*parts):
    """one short prompt for the phrase ear's decoder: the words it must keep whole.

    Whisper's small model turns a rare word into a string of similar sounds
    («анекдот» -> «о негдот») when nothing in the prompt mentions it. A hint is
    only spelling, never a second reading for the mind to judge: the other ear's
    own words are the best hint, because they came from the very same tape.
    """
    words = []
    for part in parts:
        if isinstance(part, (list, tuple)):
            part = ' '.join(str(p) for p in part)
        text = ' '.join(str(part or '').split())
        if text and text not in words:
            words.append(text)
    out = ', '.join(words)
    if len(out) > 300:            # a prompt as long as a paragraph biases everything
        out = ', '.join(out[:300].split(', ')[:-1])
    return out.strip(', ')


def fresh_hotwords(said, wake_t, until=None):
    """the stop ear's last final that landed *after* the name was believed.

    A final from before the name is somebody else's talk (or the phrase whose
    tail woke her) and would bend the reading toward the wrong words. Only a
    later final speaks for the phrase that followed the name.
    """
    now = time.monotonic() if until is None else until
    tail = [w for t, w in said if wake_t < t <= now and w]
    return hotwords_text(tail[-1] if tail else '')


def _wake_tuning():
    """the wake's own dials, when settings.json says so: the trained ear's
    thresholds ('oww_threshold', 'oww_sure', 'oww_hold', 'oww_veto'), its memory
    ('oww_window' s, 'oww_spike' frames, 'oww_positive_ms'), the judge's share
    ('judge_tape' s of sound, 'judge_rate' s between reads, 'judge_ttl' s a
    verdict stays fresh), the phonetic net ('wake_phonetic') and the debug
    wavs ('stt_diag_wav').
    Every dial keeps a safe default: an old settings.json wakes just as before."""
    t = {'stt_hotwords': '',
         'oww_threshold': OWW_THRESHOLD, 'oww_sure': OWW_SURE, 'oww_hold': OWW_HOLD,
         'oww_veto': OWW_VETO, 'oww_window': 3.0, 'oww_spike': OWW_SPIKE,
         'oww_positive_ms': OWW_POSITIVE_MS, 'oww_confirm': OWW_CONFIRM,
         'oww_confirm_below': OWW_CONFIRM_BELOW,
         'oww_reject_cooldown': OWW_REJECT_COOLDOWN,
         'judge_tape': JUDGE_TAPE, 'judge_rate': WAKE_REJUDGE,
         'judge_ttl': JUDGE_TTL, 'wake_phonetic': True,
         'stt_diag_wav': False, 'oww_cooldown': OWW_COOLDOWN,
         'wake_lead_ms': WAKE_LEAD_MS, 'wake_listen': WAKE_LISTEN,
         'wake_read_s': WAKE_READ, 'wake_vosk_fallback': WAKE_VOSK_FALLBACK,
         'wake_stt_sweep': True}
    # the phrase's own timing and the early read are dials too: the panel changes
    # them while the daemon is warm, and /listen reads TUNE on every phrase
    t.update(_ear_tuning())

    def clamp(key, lo, hi):
        try:
            t[key] = min(hi, max(lo, float(st[key])))
        except (TypeError, ValueError, KeyError):
            pass

    try:
        st = json.loads((Path.home() / '.config' / 'yumi' / 'settings.json').read_text())
    except (OSError, ValueError):
        return t
    for key in ('oww_threshold', 'oww_sure', 'oww_hold', 'oww_veto'):
        clamp(key, 0.0, 1.0)
    clamp('oww_window', 1.0, 10.0)
    clamp('oww_spike', 1.0, 6.0)
    clamp('oww_positive_ms', 0.0, 3000.0)
    clamp('oww_confirm_below', 0.0, 1.0)
    clamp('oww_reject_cooldown', 0.0, 60.0)
    clamp('judge_tape', 2.0, 8.0)
    clamp('judge_rate', 1.0, 30.0)
    clamp('judge_ttl', 2.0, 60.0)
    clamp('oww_cooldown', 0.0, 30.0)
    clamp('wake_lead_ms', 0.0, 4000.0)
    clamp('wake_listen', 5.0, 30.0)
    clamp('wake_read_s', 2.0, 10.0)
    clamp('wake_vosk_fallback', 0.0, 10.0)
    t['oww_spike'] = int(t['oww_spike'])
    # extra words the phrase ear should keep whole: «анекдот» used to come back
    # as «о негдот». The stop ear's own reading is a stronger, per-phrase hint;
    # these words are the fallback for a phrase vosk did not catch.
    t['stt_hotwords'] = hotwords_text(st.get('stt_hotwords', ''))
    for key in ('wake_phonetic', 'stt_diag_wav', 'oww_confirm', 'wake_stt_sweep'):
        try:
            t[key] = bool(st[key])
        except (TypeError, ValueError, KeyError):
            pass
    return t


TUNE = _wake_tuning()                   # the wake's dials, read at the start and
                                        # refreshed before every /wake: the browser
                                        # panel may change them while we are warm


def refresh_tune():
    """pick up the panel's changes to the wake dials without restarting the
    daemon: the settings file is the one source the app and the panel share"""
    TUNE.update(_wake_tuning())


def _default_sink():
    """the name of the output the desktop plays into right now, or None"""
    try:
        r = subprocess.run(['pactl', 'get-default-sink'], capture_output=True,
                           text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() or None


def _echo_sink_master():
    """the real output the canceller's sink feeds: the default one, but never the
    canceller's own sink (a reload after the claim would loop through itself)"""
    sinks = [line.split('\t')[1] for line in _pactl_short('sinks').splitlines()
             if '\t' in line]
    real = [s for s in sinks if s != ECHO_SINK and not s.startswith(ECHO_SINK + '.')]
    if not real:
        return False            # no real output: the canceller would loop through itself
    want = _default_sink()
    return want if want in real else real[0]


def _vol_pct(name):
    """the quietest channel's volume percent of a sink, or None; pactl's long text"""
    try:
        r = subprocess.run(['pactl', 'get-sink-volume', name], capture_output=True,
                           text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    pcts = [int(m) for m in re.findall(r'/\s*(\d+)\s*%', r.stdout)]
    return min(pcts) if pcts else None


def _uncap_real_sink():
    """the real output must never be quieter than the knob: after the claim the volume
    slider and keys turn the canceller's sink, so a real end left low (an old volume,
    a reload's restore) caps everything — cranked up full and still barely audible"""
    virtual = _vol_pct(ECHO_SINK)
    master = _echo_sink_master()
    real = _vol_pct(master) if master else None
    if virtual is None or real is None or real >= virtual:
        return
    subprocess.run(['pactl', 'set-sink-volume', master, f'{virtual}%'],
                   capture_output=True, timeout=3)
    log(f'the real output was quieter than the knob, raised it to {virtual}%')


def _claim_default_sink():
    """the sounds the computer itself plays go into the canceller's sink too, so her
    ears subtract them: a video's speech must not pass for a voice in the room"""
    if _default_sink() != ECHO_SINK:
        subprocess.run(['pactl', 'set-default-sink', ECHO_SINK],
                       capture_output=True, timeout=3)
        log("the computer's sounds now play through the canceller's sink")
        _uncap_real_sink()


def _echo_load(master):
    """pactl loads the webrtc echo-cancel around the mic; True when the clean end appeared"""
    sink_master = _echo_sink_master()
    if sink_master is False:
        log('echo-cancel refused: no real output for its sink')
        return False
    argv = ['pactl', 'load-module', 'module-echo-cancel',
            f'source_name={ECHO_SOURCE}', f'sink_name={ECHO_SINK}', 'aec_method=webrtc']
    if master:
        argv.append(f'source_master={master}')
    if sink_master:
        argv.append(f'sink_master={sink_master}')
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode == 0 and ECHO_SOURCE in _pactl_short('sources'):
        _claim_default_sink()
        try:
            _echo['module'] = int(r.stdout.strip())
        except ValueError:
            _echo['module'] = None
        _echo['master'] = master        # what the canceller listens to now
        log('echo-cancel is on' + (f' (master {master})' if master else ''))
        return True
    if r.stderr and r.stderr.strip():
        log('echo-cancel refused: ' + r.stderr.strip()[-120:])
    return False


def echo_ready(mic=None):
    """the name of the echo-cancel source to record through, or None when there is none:
    best effort, it loads over the chosen mic (her sounds into ECHO_SINK give it the echo
    to subtract). pactl is not free, so the state is re-checked at most every 20 s"""
    with _echo_gate:            # a race here loads the canceller twice: CPU twice over
        now = time.monotonic()
        if now - _echo['checked'] >= 20:
            _echo['checked'] = now
            if not _echo_enabled():     # off in the settings: plain mic only, take the
                ids = []                # canceller apart and give the desktop its sink back
                for line in _pactl_short('modules').splitlines():
                    p = line.split('\t')
                    if len(p) >= 3 and 'module-echo-cancel' in p[1] and ECHO_SOURCE in p[2]:
                        ids.append(p[0])
                for mid in ids:
                    subprocess.run(['pactl', 'unload-module', mid],
                                   capture_output=True, timeout=5)
                if _default_sink() == ECHO_SINK:
                    real = _echo_sink_master()
                    if real:
                        subprocess.run(['pactl', 'set-default-sink', real],
                                       capture_output=True, timeout=3)
                if ids or _echo['on']:
                    log('echo-cancel is off (stt_echo: false in the settings)')
                _echo['on'] = _echo['master'] = _echo['module'] = None
                return None
            if ECHO_SOURCE in _pactl_short('sources'):
                _echo['on'] = True
                _uncap_real_sink()      # the knob above the real end must not be capped
                ids = []                    # every canceller around the mic, oldest first
                for line in _pactl_short('modules').splitlines():
                    p = line.split('\t')
                    if len(p) >= 3 and 'module-echo-cancel' in p[1] and ECHO_SOURCE in p[2]:
                        try:
                            ids.append(int(p[0]))
                        except ValueError:
                            pass
                        for arg in p[2].split():     # what the running canceller listens to
                            if arg.startswith('source_master='):
                                _echo['master'] = arg.split('=', 1)[1] or None
                if ids:                     # one is enough: two webrtc ends burn the core
                    _echo['module'] = ids[-1]
                    for extra in ids[:-1]:  # a twin from an old race or a lost unload goes
                        subprocess.run(['pactl', 'unload-module', str(extra)],
                                       capture_output=True, timeout=5)
            elif _echo['failed'] < 3:       # it refused three times: give up until a restart
                _echo['on'] = _echo_load(_echo_want(mic))
                if not _echo['on']:
                    _echo['failed'] += 1
        if _echo['on'] and mic and _echo_want(mic) != _echo['master']:
            want = _echo_want(mic)
            _echo['master'] = want          # what it will listen to from now on
            if _echo['module'] is not None:
                subprocess.run(['pactl', 'unload-module', str(_echo['module'])],
                               capture_output=True, timeout=5)
            if not _echo_load(want):        # the reload failed: the plain mic is next best
                _echo['on'], _echo['master'], _echo['module'] = False, None, None
    return ECHO_SOURCE if _echo['on'] else None


def raw_source(mic=None):
    """a source for the spare wake ear: a plain capture beside a denoised end,
    or the chosen raw mic itself.

    rnnoise keeps the room pleasant but under loud music it swallows a quiet
    name: the trained ear and the small one then hear lyrics instead of «Юми»
    or «стоп». The spare ear needs the sound the microphone actually caught.
    Beside a denoised end that is the plain source under it; a raw mic already
    is plain and PipeWire gives the same source to a second reader. None says
    there is nothing usable (the canceller's own end, a monitor, no mic).
    """
    name = str(mic or '')
    if not name or name == ECHO_SOURCE or '.monitor' in name:
        return None
    if 'rnnoise' not in name and 'effect_output' not in name:
        # a raw capture source feeds a second reader too: the selected STT must
        # keep hearing a bare «стоп» while vosk is busy with the lyrics
        if name.startswith('alsa_input.') or 'capture' in name or 'input' in name:
            return name
        return None
    plain = []
    for line in _pactl_short('sources').splitlines():
        part = line.split('\t')
        if len(part) < 2:
            continue
        src = part[1].strip()
        if not src or src == name or src == ECHO_SOURCE or '.monitor' in src:
            continue
        if 'rnnoise' in src or 'effect_output' in src:
            continue
        if src.startswith('alsa_input.') or 'capture' in src or 'input' in src:
            plain.append(src)
    return plain[0] if plain else None


class Detector:
    """the voice detector around vosk (webrtcvad, best effort): it counts how much speech
    passed by and how long the quiet after it has been, so the end of a phrase is heard
    from the sound itself, not guessed from vosk's own timing"""

    FRAME = 960                      # bytes: exactly 30 ms of s16 mono at 16 kHz

    def __init__(self):
        try:
            import webrtcvad
            self.vad = webrtcvad.Vad(2)
        except Exception:            # noqa: BLE001 - no vad is no problem, vosk still works
            self.vad = None
        self.buf = b''
        self.speech_ms = 0           # how much voice has passed by in total
        self.silence_ms = 0          # quiet in a row right now

    def feed(self, chunk):
        """take the cleaned chunk into the frames; True while speech is on tape"""
        self.buf += chunk
        voiced = False
        while len(self.buf) >= self.FRAME:
            frame, self.buf = self.buf[:self.FRAME], self.buf[self.FRAME:]
            said = True              # a missing detector never cuts speech short
            if self.vad:
                try:
                    said = self.vad.is_speech(frame, RATE)
                except Exception:    # noqa: BLE001
                    said = True
            if said:
                voiced = True
                self.speech_ms += 30
                self.silence_ms = 0
            elif self.speech_ms:
                self.silence_ms += 30
        return voiced


def _out(argv):
    return subprocess.run(argv, capture_output=True, text=True, timeout=3).stdout


def _pw_mics():
    """pw-cli lists every source node; its node.name is what pw-record --target wants"""
    mics, cur = [], {}
    def flush():
        if cur.get('media.class') == 'Audio/Source':
            name = cur.get('node.name', '')
            if name and not name.endswith('.monitor'):   # a loopback of an output is no ear
                mics.append({'name': name, 'label': cur.get('node.description')
                             or cur.get('node.nick') or name})
    for line in _out(['pw-cli', 'ls', 'Node']).splitlines():
        s = line.strip()
        if s.startswith('id '):
            flush()
            cur = {}
        elif '=' in s:
            k, _, v = s.partition('=')
            cur[k.strip()] = v.strip().strip('"')
    flush()
    return mics


def _pactl_mics():
    """parecord picks a source with --device, the names live in pactl"""
    mics, name, label = [], None, None
    for line in _out(['pactl', 'list', 'sources']).splitlines():
        s = line.strip()
        if s.startswith('Source #'):    # the previous source is over: keep it
            if name and not name.endswith('.monitor'):
                mics.append({'name': name, 'label': label or name})
            name, label = None, None
        elif s.startswith('Name:'):
            name = s[5:].strip()
        elif s.startswith('Description:'):
            label = s[12:].strip()
    if name and not name.endswith('.monitor'):
        mics.append({'name': name, 'label': label or name})
    return mics


def _arecord_mics():
    """arecord picks a device with -D; the cards live in arecord -l (plughw resamples for us)"""
    mics = []
    for line in _out(['arecord', '-l']).splitlines():
        m = re.match(r'card (\d+): (.+?), device (\d+): (.+)', line.strip())
        if not m:
            continue
        card, cdesc, dev, ddesc = m.groups()
        cname = re.search(r'\[([^\]]*)\]', cdesc)
        dname = re.search(r'\[([^\]]*)\]', ddesc)
        label = ': '.join(x for x in ((cname.group(1) if cname else cdesc.strip()),
                                      (dname.group(1) if dname else ddesc.split(',')[0]).strip()) if x)
        mics.append({'name': f'plughw:{card},{dev}', 'label': label})
    return mics


def list_mics():
    """every microphone the current recorder can hear: [{'name': ..., 'label': ...}], [] when none;
    the echo-cancel source is ours, not a choice: it goes on top of whatever is picked"""
    name, _cmd = recorder_cmd()
    try:
        if name == 'pw-record':
            mics = _pw_mics() if shutil.which('pw-cli') else _pactl_mics()
        elif name == 'parecord':
            mics = _pactl_mics()
        elif name == 'arecord':
            mics = _arecord_mics()
        else:
            mics = []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [m for m in mics if m.get('name') != ECHO_SOURCE]


def log(msg):
    """one line into the ears' diary (/tmp/yumi/app.log): what the ears do and why"""
    print(f'[yumi-stt] {msg}', flush=True)


def _reap(proc):
    """stop a recorder off the answer's path: the caller has already sent
    terminate and moved on — this thread waits for the exit and closes its pipes
    (the microphone must not leave fds behind while the next phrase begins)"""
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait()
        except OSError:
            pass
    except OSError:
        pass
    finally:
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except (OSError, AttributeError):
                pass


OWW_WARM_TTL = 300.0            # s an unused trained ear may sit in RAM (~190 MB): after
                                # that the daemon lets it go and a new wake starts it again
OWW_WARM_CHECK = 60.0           # s between the idle timer's looks at the warm ear

# The trained ear is a process of its own (another venv, its own python + ONNX
# model): starting it costs ~0.8–1 s, and a wake used to pay that after every
# reply. One process now stays warm between wakes; it is reset with 'R' at the
# start of each wake and let go only after OWW_WARM_TTL of idleness.
_oww_lock = threading.Lock()
_oww_warm = {'key': None, 'proc': None, 'ear': None, 'idle_since': 0.0}


def _oww_new_ear(proc):
    """the per-wake view of a (warm) ear process: its counters start from zero,
    the process and its pipes are shared with the cache"""
    return {'proc': proc, 'buf': bytearray(), 'in': bytearray(), 'dead': False,
            'fed': 0, 'read': 0, 'warm': True}


def _oww_drain(proc):
    """read the ear's unread score lines without blocking: the pipe must be empty
    before 'R', or the reset's answer would be an old frame's score"""
    out = getattr(proc, 'stdout', None)
    if out is None:
        return
    try:
        while select.select([out], [], [], 0)[0]:
            if not os.read(out.fileno(), 4096):
                break
    except (OSError, ValueError, AttributeError):
        pass


def _oww_sync(proc, timeout=0.3):
    """align a reused ear: drain what the last wake left, reset it, read the
    reset's answer. True when the pipe answered — otherwise the process is no
    longer the one we left and the caller starts a fresh one."""
    _oww_drain(proc)
    try:
        proc.stdin.write(b'R')
        proc.stdin.flush()
    except (OSError, ValueError, AttributeError):
        return False
    out = getattr(proc, 'stdout', None)
    if out is None:
        return False
    buf = b''
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            ready = select.select([out], [], [], 0.05)[0]
        except (OSError, ValueError):
            return False
        if not ready:
            continue
        try:
            chunk = os.read(out.fileno(), 256)
        except (OSError, ValueError):
            return False
        if not chunk:
            return False
        buf += chunk
        if b'\n' in buf:
            return True
    return False


def _stop_oww_proc(proc):
    """stop a trained-ear process for good: terminate, a short wait, then kill;
    the pipes are closed so no fd outlives it"""
    if proc is None:
        return
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait()
        except OSError:
            pass
    except (OSError, TypeError):
        pass
    for name in ('stdin', 'stdout', 'stderr'):
        stream = getattr(proc, name, None)
        try:
            if stream is not None:
                stream.close()
        except (OSError, AttributeError):
            pass


def oww_ear_start(spawn=None, clock=time.monotonic):
    """the trained ear «Юми» as a little process beside the daemon: the oww
    venv may be another python than the daemon's, so it lives apart — fed the
    clean sound, it answers one score per frame; None when it cannot live here
    (no venv, no model), and vosk listens as before.

    The process is kept warm between wakes: an alive process with the same
    (python, model) key is drained, reset and handed out again; a dead one, a
    changed path or one idle past OWW_WARM_TTL is stopped and a new one starts.
    `spawn`/`clock` exist for the tests: no real python and no real time."""
    py = os.environ.get('YUMI_OWW_PY') or str(
        Path.home() / '.local/share/yumi/oww/bin/python')
    model = os.environ.get('YUMI_OWW_MODEL') or str(
        Path.home() / '.local/share/yumi/oww/models/yumi.onnx')
    if not (os.path.isfile(py) and os.path.isfile(model)):
        return None
    spawn = spawn or subprocess.Popen
    helper = Path(__file__).with_name('oww_ear.py')
    key = (py, model)
    stale = None
    ear = None
    with _oww_lock:                     # the cache and the idle timer share this
        now = clock()
        proc = _oww_warm['proc']
        idle = _oww_warm['idle_since']
        if proc is not None:
            expired = bool(idle) and now - idle >= OWW_WARM_TTL
            if (proc.poll() is None and not expired and key == _oww_warm['key']
                    and _oww_sync(proc)):
                ear = _oww_new_ear(proc)    # drain+reset above: the pipe is aligned
                _oww_warm['ear'] = ear
                _oww_warm['idle_since'] = 0.0
            else:
                stale = proc                 # dead, changed or too old: it goes
                _oww_warm.update(key=None, proc=None, ear=None, idle_since=0.0)
        if ear is None:
            try:
                proc = spawn([py, '-u', str(helper), model],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, bufsize=0)
            except (OSError, TypeError) as e:
                log('the trained ear will not start: ' + str(e)[-120:])
                proc = None
            if proc is not None:
                ear = _oww_new_ear(proc)
                _oww_warm.update(key=key, proc=proc, ear=ear, idle_since=0.0)
    if stale is not None:
        _stop_oww_proc(stale)           # the old process dies outside the cache lock
    return ear


def oww_ear_release(ear, clock=time.monotonic):
    """the wake is over but the process stays: only its idle clock starts. It
    is killed later, after OWW_WARM_TTL, by the timer or the next start."""
    if not ear:
        return
    proc = ear.get('proc')
    with _oww_lock:
        if _oww_warm['proc'] is proc:
            _oww_warm['idle_since'] = clock()


def oww_ear_expire(clock=time.monotonic):
    """let the warm ear go when it is dead or has been idle past OWW_WARM_TTL;
    True when a process was stopped"""
    with _oww_lock:
        proc = _oww_warm['proc']
        if proc is None:
            return False
        idle = _oww_warm['idle_since']
        if proc.poll() is None and not (idle and clock() - idle >= OWW_WARM_TTL):
            return False
        _oww_warm.update(key=None, proc=None, ear=None, idle_since=0.0)
    _stop_oww_proc(proc)
    log('the warm ear is let go (idle or gone)')
    return True


def oww_ear_shutdown():
    """the daemon is leaving: the warm process must not outlive it"""
    with _oww_lock:
        proc = _oww_warm['proc']
        _oww_warm.update(key=None, proc=None, ear=None, idle_since=0.0)
    if proc is None:
        return False
    _stop_oww_proc(proc)
    log('the warm ear stops with the daemon')
    return True


def oww_ear_watch():
    """the idle timer: a warm ear nobody uses is ~190 MB of RAM — look every
    OWW_WARM_CHECK s and let it go after OWW_WARM_TTL"""
    while True:
        time.sleep(OWW_WARM_CHECK)
        try:
            oww_ear_expire()
        except Exception:               # noqa: BLE001 - the timer must never die
            pass


_ear_lag = [0.0]               # last time the ear's backlog was complained about
_last_wake = [0.0]             # when the wake last handed over: the cooldown reads it


def oww_ear_score(ear, chunk, reset=False):
    """one frame of sound to the trained ear, its score back: b'' with reset
    only forgets what was heard; 0.0 when the ear is away, dead or too slow —
    vosk answers instead, nothing hangs on the little process"""
    if not ear or ear['dead']:
        return 0.0
    proc = ear['proc']
    if proc.poll() is not None:
        ear['dead'] = True
        return 0.0
    fed = 0
    try:
        if reset:
            proc.stdin.write(b'R')
            ear['in'] = bytearray()         # the frame on hold is forgotten too
            ear['fed'] = ear['read'] = 0
            fed = 1                         # the 'R' is one command and owes one
                                            # line back: both counters count it —
                                            # else read runs one ahead of fed
                                            # (SUMMARY read=fed+1 after a mute)
        else:
            # the chunks of the mic are not a multiple of the 80 ms frame, and
            # the whole remainder waits in `in` for the next chunk: dropping it
            # would leave holes in the stream, the melspectrogram would lose
            # its count of frames, and a spoken name would read as a murmur
            data = ear['in']
            data += chunk
            while len(data) >= OWW_CHUNK:
                proc.stdin.write(b'D' + struct.pack('<H', OWW_CHUNK)
                                 + bytes(data[:OWW_CHUNK]))
                del data[:OWW_CHUNK]
                fed += 1
            ear['in'] = data
        proc.stdin.flush()
    except (OSError, ValueError):
        ear['dead'] = True
        return 0.0
    n_frames = 1 if reset else fed          # the helper answers one line per frame
    ear['fed'] = ear.get('fed', 0) + fed
    buf = ear['buf']
    end = time.monotonic() + 0.3
    best = 0.0
    lines = 0
    while n_frames and time.monotonic() < end:
        r, _, _ = select.select([proc.stdout], [], [], 0.1)
        if not r:
            continue
        buf += os.read(proc.stdout.fileno(), 256)
        while b'\n' in buf:
            line, _, buf = buf.partition(b'\n')
            try:
                best = max(best, float(line))
            except ValueError:
                pass
            n_frames -= 1
            lines += 1
    ear['buf'] = buf
    ear['read'] = ear.get('read', 0) + lines
    lag = ear['fed'] - ear['read']
    if lag > 25 and time.monotonic() - _ear_lag[0] > 10:
        _ear_lag[0] = time.monotonic()
        log(f'the trained ear lags: {lag} frames (~{lag * 0.08:.1f} s) unread')
    return best


def ear_window_hi(hi, hi_t, score, now, keep=3.0):
    """the trained ear's best score of the last `keep` seconds: a fresh louder
    frame takes the top at once, and when the window runs out any new frame
    (even a quiet one) replaces it — so a silence after speech reads as silence"""
    if score > hi or now - hi_t > keep:
        return score, now
    return hi, hi_t


def fresh_vosk(said, wake_t, until=None, slack=0.0):
    """vosk's finals that stand around the wake (a few seconds before it, a few
    after): the phrase may have ended before the name was believed, and its
    first words after the wake are the command — what was said long before
    (someone else's talk) and long after (the tail the phrase ran into) stays
    out. The finals come from the stop ear, one (time, words) per phrase.
    `until` is the moment the caller stands at (the phrase's end): the window
    then reaches from `keep` seconds before the name up to that moment, so a
    phrase spoken slower than the window's tail is read whole instead of being
    cut at wake_t + keep — nothing later than that moment is on the list
    anyway, the finals are stamped as they land.
    `slack` is the freshness the readings that stand in for STT need: when the
    newest final in the window is older than `slack` seconds before the name,
    those words are someone else's talk from before the wake and say nothing
    about the phrase after it — '' answers, and the big ear reads the tape
    instead. 0 keeps the window exactly as the diary's alt wants it"""
    keep = TUNE['wake_vosk_fallback']
    end = wake_t + keep if until is None else until
    words = [(t, w) for t, w in said if wake_t - keep <= t <= end]
    if not words:
        return ''
    if slack and max(t for t, _ in words) < wake_t - slack:
        return ''
    return ' '.join(w for _, w in words)


def after_name(phrase_ms, quiet_s, age_s, listen_s):
    """the verdict on one moment after the name — pure, so the tests hold it:
    'greet' — only the name and a breath of sound stood after it, then the
    quiet came (the name's own tail is not a phrase: it used to leave
    phrase_ms in (0, 400), which satisfied neither the greeting (== 0) nor
    the endpoint (>= 400) — the wake then sat mute 15–120 s until the user
    spoke again or the window timed out);
    'end' — the phrase is over: voice, then VAD_TAIL of quiet after it;
    'ceiling' — the listen ran out (age_s over listen_s): whatever gathered
    goes to the ear, this wake waits no longer;
    None — the words may still be coming: keep listening.
    quiet_s is wall-clock quiet since the last voice (or the wake, whichever
    is later) — unlike the detector's own silence count it keeps moving when
    the tape runs dry, so the ceiling is reachable in every branch of the
    loop. The tail and the greeting wait come from TUNE, so the panel's dials
    act on the next phrase without a restart; the caller passes the current
    TUNE['wake_listen']."""
    tail_ms = TUNE.get('tail_ms', VAD_TAIL)
    wake_after = TUNE.get('wake_after', WAKE_AFTER)
    if phrase_ms >= PHRASE_MIN and quiet_s * 1000 >= tail_ms:
        return 'end'
    if phrase_ms < PHRASE_MIN and quiet_s > wake_after:
        return 'greet'
    if age_s > listen_s:
        return 'ceiling'
    return None


class EarStat:
    """the trained ear's memory of the last seconds, in one place: the current
    score, the best of the window, the average, how long the score stayed above
    the activation line and how many frames in a row it rose there. A candidate
    is believed when the score crosses the activation line `spike` frames in a
    row (a dip between syllables, still above the hold line, does not break the
    count) and stays believed while the score keeps above the hold line: one
    loud spike is a knock, a stretch of frames is a name, and the stretch must
    really end (below the hold line) for the door to close again.

    The scores of the different wake models are not comparable probabilities
    (nobody calibrated them against each other): these numbers only rank the
    moments inside this one model's scale, they are not shared across models."""

    def __init__(self, window=None, activation=None, hold=None, sure=None, spike=None):
        self.window = float(window or TUNE['oww_window'])
        self.activation = float(activation or TUNE['oww_threshold'])
        self.hold = float(hold or TUNE['oww_hold'])
        self.sure = float(sure or TUNE['oww_sure'])
        self.spike = int(spike or TUNE['oww_spike'])
        self.frames = deque()           # (t, score) of the last window
        self.streak = 0                 # frames in a row above the activation line
        self.active = False             # a candidate is believed right now
        self.active_t = 0.0             # when it was believed first

    def feed(self, score, now):
        """one frame's score in; the window slides, the state turns, and the
        stats dict the arbitrator reads comes back"""
        self.frames.append((now, score))
        while self.frames and now - self.frames[0][0] > self.window:
            self.frames.popleft()
        if score >= self.activation:
            self.streak += 1
        elif score < self.hold:
            self.streak = 0             # a dip between syllables (still above the hold
                                        # line) does not break the count of the stretch
        if not self.active and self.streak >= self.spike:
            self.active = True          # a stretch of frames is a name; one loud frame
            self.active_t = now         # alone is a knock, the room is full of those
        elif self.active and score < self.hold:
            self.active = False         # below the hold line: the name is over
        return self.stats(now)

    def stats(self, now=None):
        """the window in numbers: cur, hi, mean, pos_ms (the frames above the
        activation line, each worth its 80 ms), streak, active (and since when)"""
        scores = [s for _t, s in self.frames]
        hi = max(scores) if scores else 0.0
        mean = sum(scores) / len(scores) if scores else 0.0
        pos_ms = sum(1 for s in scores if s >= self.activation) * OWW_MS
        return {'cur': scores[-1] if scores else 0.0, 'hi': hi, 'mean': mean,
                'pos_ms': pos_ms, 'streak': self.streak, 'active': self.active,
                'since': self.active_t if self.active else 0.0}

    def reset(self):
        """everything forgotten: the mute ran out, her voice was on the air"""
        self.frames.clear()
        self.streak = 0
        self.active = False
        self.active_t = 0.0


def oww_wake_decision(stat):
    """the trained ear's verdict on one frame's stats: a believed candidate wakes
    her when the current frame stands on the sure line, or when the stretch's best
    stands over the threshold line — OpenWakeWord alone decides, no judge, no Vosk
    (разделы 2 и 6 ТЗ). The belief itself (a stretch of frames with its hold
    hysteresis) is EarStat's work: one loud spike alone never wakes her. The
    stretch must also last oww_positive_ms: a single frame at 0.9 is a knock on
    the desk or a cymbal, not a name."""
    if not stat or not stat.get('active'):
        return False
    if stat.get('streak', 0) * OWW_MS < TUNE['oww_positive_ms']:
        return False
    return stat['cur'] >= TUNE['oww_sure'] or stat['hi'] >= TUNE['oww_threshold']


_LAT = {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo', 'ж': 'zh',
        'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o',
        'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'ts',
        'ч': 'ch', 'ш': 'sh', 'щ': 'sh', 'ы': 'y', 'ь': '', 'ъ': '', 'э': 'e', 'ю': 'yu',
        'я': 'ya'}


def wake_words(value):
    """every name in the wake_word setting: «Юми, Юме, Юмэ, Захар» is four names.

    A single word (the old setting) stays a one-item list. A comma (or a
    semicolon) separates the names; the trained ear still knows only its one
    model, while the text ears read every name here.
    """
    words = []
    for part in str(value or '').replace(';', ',').split(','):
        name = ' '.join(part.split()).lower().replace('ё', 'е')
        if name:
            words.append(name)
    return words or ['юми']


def variants(word):
    """spellings the two models may write for the same sound: «юми» is also «yumi»,
    «umi» (they hear ю as one u or as yu), so the wake word works with either speech language"""
    lat = ''.join(_LAT.get(c, c) for c in word)
    out = {word, lat}
    if 'yu' in lat:
        out.add(lat.replace('yu', 'u', 1))
    return out


HEARSAY = {'юми': ['юме', 'юмей', 'юный', 'юлий', 'юма', 'юмэ', 'ими', 'ями',
                   'еми', 'еле', 'уме', 'умэ', 'юмми', 'юми-и', 'джуми',
                   'yumi', 'umi', 'yume', 'emi'],
           'yumi': ['yumi', 'yume', 'youmi', 'юми', 'юме', 'юный']}
HEARSAY_FILE = HOME / 'hearsay.json'

def hearsay_load(word):
    """what the ears remember writing for this wake word: the known hear-say above
    plus everything learned from the live sessions (~/.local/share/yumi/stt/hearsay.json)"""
    try:
        learned = json.loads(HEARSAY_FILE.read_text()) or {}
    except (OSError, ValueError):
        learned = {}
    out = set(HEARSAY.get(word, []))
    out.update(w for w in learned.get(word) or [] if isinstance(w, str) and w.strip())
    return {w.lower().replace('ё', 'е') for w in out}


def hearsay_save(word, heard):
    """a spelling of the wake word the ears had never met and yet it rang true:
    remember it, so next time it is a plain match, not a guess one letter away"""
    heard = ' '.join(heard.split()).lower().replace('ё', 'е')
    if not heard or ' ' in heard or len(heard) > 12:
        return                # the spelling is one token: «ю ми» is matched by the windows
    if len(heard) < 3 or not any(near(heard, s) <= 1 for s in variants(word)):
        return                # a stray sound must not grow into the name: «на» is not «юми»
    try:
        data = json.loads(HEARSAY_FILE.read_text()) if HEARSAY_FILE.exists() else {}
    except (OSError, ValueError):
        data = {}
    data[word] = [heard] + [w for w in data.get(word) or [] if w != heard][:40]
    try:
        HEARSAY_FILE.parent.mkdir(parents=True, exist_ok=True)
        HEARSAY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    except OSError:
        pass


def near(a, b, lim=None):
    """How many letters separate the two words (the hearsay of Vosk): one letter forgiven
    to short words, two to the long ones where one slips in anyway. lim overrides that
    (the judge's wide pre-filter). Returns the edit distance, or lim+1 when it is already
    over the budget."""
    if a == b:
        return 0
    if lim is None:
        lim = 2 if min(len(a), len(b)) >= 6 else 1
    if abs(len(a) - len(b)) > lim:
        return lim + 1
    # a plain edit distance, cut short: a substitution, insertion or deletion is fine
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            if min(cur) > lim and min(prev) > lim:
                return lim + 1
        prev = cur
    return prev[-1]


class Utterance:
    """the phrase on tape, kept for whisper to read: a little of the sound before
    the first voice (so the first word does not lose its head) and then the whole
    phrase with the quiet inside it; the room hiss before and after stays out"""

    LEAD = 6400                     # bytes: ~0.2 s of pre-speech sound on tape

    def __init__(self):
        self.lead = bytearray()
        self.buf = bytearray()
        self.lead_max = self.LEAD       # the lead's cap: the wake keeps the name's
                                        # head (a second of it on the tape), a listen
                                        # keeps a breath of the room before the voice

    def feed(self, chunk, voiced):
        """one cleaned chunk of s16 mono; True while a voice has ever passed by"""
        if voiced or self.buf:
            self.buf += chunk       # once the voice began, the inner quiet is a phrase's own
        else:
            self.lead += chunk
            if len(self.lead) > self.lead_max:
                del self.lead[:-self.lead_max]
        return self.buf

    def snapshot(self):
        """the phrase's bytes of s16 mono so far (lead included), without taking
        it off the tape: the early read must leave the recording whole"""
        return bytes(self.lead + self.buf) if self.buf else b''

    def take(self):
        """the phrase's bytes of s16 mono (lead included), or b'' when no voice passed"""
        out = self.snapshot()
        self.lead, self.buf = bytearray(), bytearray()
        return out


class EarlyRead:
    """read the phrase while its last quiet is still running: the decoder works
    during the tail, so the text is ready at the endpoint instead of after it.

    The tape is offered once the voice has stopped for EARLY_PAUSE_MS; a
    generation number guards the answer. A new voiced chunk means the phrase
    went on: the generation is bumped and the reading is thrown away, the
    recording continues and the final read is the ordinary one. One read runs
    at a time — a stale thread still alive blocks the next offer instead of
    piling decoders on the CPU (the final read may overlap it, never a third).
    """

    TIMEOUT = 8.0                    # s to wait for a running read at the endpoint

    def __init__(self, decode=None):
        self.decode = decode         # said pcm -> (text, ear, variants)
        self.gen = 0                 # the read's generation: a bumped one is stale
        self.result = None           # (gen, text, ear, variants) of the last read
        self.thread = None
        self.started = False         # an early read was attempted for this phrase
        self._for_gen = -1           # the generation a read was already started for

    @property
    def running(self):
        """True while a read is in flight: no second one is started over it"""
        return self.thread is not None and self.thread.is_alive()

    def offer(self, said, voiced, speech_ms, silence_ms, enabled=True):
        """offer a snapshot of the tape: True when a read was started. A phrase
        under PHRASE_MIN of voice, a silence under EARLY_PAUSE_MS, a voiced
        chunk (the phrase is still going), no decoder or a read already in
        flight is a no. One read per generation: the silence keeps offering
        the same tape and must not restart the decoder on every chunk."""
        if not enabled or self.decode is None or not said or voiced:
            return False
        if speech_ms < PHRASE_MIN or silence_ms < EARLY_PAUSE_MS:
            return False
        if self.running:
            return False
        if self._for_gen == self.gen:    # this generation was read already
            return False
        self.gen += 1
        gen = self.gen
        self._for_gen = gen              # before the thread: one read per gen
        self.result = None
        self.started = True
        self.thread = threading.Thread(target=self._work, args=(said, gen),
                                       name='yumi-early-read', daemon=True)
        self.thread.start()
        return True

    def invalidate(self):
        """the phrase went on: whatever the early read answers is stale"""
        self.gen += 1
        self.result = None

    def _work(self, said, gen):
        """the decoder in its own thread: its answer is kept only for the
        generation it was started with"""
        text, ear, variants = '', '', []
        try:
            text, ear, variants = self.decode(said)
        except Exception:            # noqa: BLE001 - best effort: the final read stands
            text, ear, variants = '', '', []
        if gen == self.gen:
            text = ' '.join(str(text).split()) if text else ''
            self.result = (gen, text, ear, variants)

    def take(self, async_result=None):
        """join the read and return its text, or None when it is stale, empty,
        failed or still running past TIMEOUT. async_result may name the thread
        to wait for; the one started by offer() is used by default."""
        thread = async_result if async_result is not None else self.thread
        if thread is not None:
            thread.join(timeout=self.TIMEOUT)
            if thread.is_alive():
                return None
        result = self.result
        if result is None or result[0] != self.gen:
            return None
        return result[1] or None

    @property
    def ear(self):
        """the engine that read the valid early answer, '' when there is none"""
        result = self.result
        return result[2] if result and result[0] == self.gen else ''

    @property
    def variants(self):
        """the variants of the valid early answer, [] when there is none"""
        result = self.result
        return list(result[3]) if result and result[0] == self.gen else []



def wake_at(text, spellings, budget=1):
    """what came after the wake word and the spelling the ears wrote it with, or (None, None);
    whole words only, right at the start of the phrase («юми» or behind a filler
    «а можно ми»), glued hear-say like «ю и ми» counts too: «юмизнает» must not wake her.
    budget is how many letters may differ from any known spelling (0 = exact only).
    A wide budget (the judge's pre-filter) never eats a word the strict one keeps:
    «юми кто играет» must not lose «кто» to a glued «юмикто» — the strict match is
    tried first, and the wide one only catches what the strict one missed."""
    if budget > 1:
        hit, said = wake_at(text, spellings, 1)
        if hit is not None:
            return hit, said
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in text.split()]
    toks = [t for t in toks if t]
    for n in (3, 2, 1):                     # the fullest hear-say first, near the start:
        for i in range(0, min(len(toks), 8) - n + 1):   # a name is said first, not deep
            said = ''.join(toks[i:i + n])                # glued hear-say like «ю и ми»
            # the wide filter runs behind the judge, and it forgives one letter more
            # when the hear-say begins with the name's own letter: over music the first
            # letter is the one that survives («юноша», «юный» for «юми»), while words
            # far from the name by their first letter stay outside the strict budget
            slack = 1 if budget > 1 and any(said[:1] == s[:1] for s in spellings) else 0
            # a wide budget may not outgrow the word itself: a hear-say of three or four
            # letters keeps all but one of its letters, or half the Russian speech
            # («что», «эта», «она», «они») becomes the name and the judge reads a lesson
            # video every few seconds; long hear-says («думаю» for «джуми») still pass
            cap = budget + slack
            if len(said) <= 4:
                cap = min(cap, 1)
            dist = min(near(said, s, cap) for s in spellings)
            if dist > cap:
                continue
            # a common word one letter from the name's hear-say («иди», «или», «уже»)
            # must not wake her: it counts as the name only when a true spelling of the
            # name fits the sound no worse than the stop word does (the same cap both
            # ways, so a wide pre-filter does not let the stop words win by a shorter cap)
            if any(near(said, w, cap) < dist for w in WAKE_STOPS):
                continue
            return ' '.join(toks[i + n:]), said
    return None, None


def name_exact(text, spellings):
    """True when a full spelling of the name stands verbatim near the start of the
    phrase: vosk heard it letter for letter, no judge is needed to believe it"""
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in text.split()]
    toks = [t for t in toks if t]
    known = set(spellings)
    for n in (3, 2, 1):                     # the same glued hear-says wake_at counts
        for i in range(0, min(len(toks), 8) - n + 1):
            if ''.join(toks[i:i + n]) in known:
                return True
    return False


WAKE_STOPS = {'иди', 'или', 'уже', 'ели', 'юли', 'умер', 'они'}    # the ears' false names: never wake on these
STOP_COMMANDS = {'стоп', 'стопи', 'останови', 'остановись', 'прекрати', 'stop'}
STOP_FILE = HOME / 'stop_words.json'       # extra stop words the user may add (a json list)
_stops_cache = {'t': 0.0, 'words': frozenset(STOP_COMMANDS)}
# the other two words that work without her name (как «стоп»): the same small ear
# hears them while she waits for «юми» — «тише» and «громче» turn the system knob
QUICK_DOWN = frozenset(('тише', 'тихо', 'потише', 'убавь', 'убавить', 'уменьши',
                        'уменьшить', 'quieter', 'softer', 'lower'))
QUICK_UP = frozenset(('громче', 'погромче', 'повысь', 'повысить', 'прибавь',
                      'прибавить', 'увеличь', 'увеличить', 'louder', 'up'))
QUICK_FILLERS = frozenset(('пожалуйста', 'please', 'чуть', 'немного', 'еще', 'ещё',
                           'громкость', 'звук', 'bit', 'little', 'a'))
_quick_cache = {'t': 0.0}                  # one shout must not turn the knob twice in one breath


def _stop_words():
    """her stop commands plus the ones the user added on disk (reread at most twice a second)"""
    now = time.monotonic()
    if now - _stops_cache['t'] > 5.0:
        words = set(STOP_COMMANDS)
        try:
            extra = json.loads(STOP_FILE.read_text())
            words.update(w.lower().replace('ё', 'е').strip()
                         for w in (extra if isinstance(extra, list) else []) if isinstance(w, str))
        except (OSError, ValueError):
            pass
        _stops_cache.update(t=now, words=words)
    return _stops_cache['words']


def stop_at(text):
    """True when a whole word of the phrase is one of her stop commands: «стоп»
    overrides everything she is busy with, even her own voice mid-word. A word one
    letter from a short command counts too: over the playing music the ears slip
    a letter («стоп» comes back as «стол», «стой»), and a shout that must stop her
    is not lost to one slip"""
    words = _stop_words()
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in (text or '').split()]
    return any(t in words or (len(t) >= 4 and any(near(t, w) <= 1
               for w in words if len(w) <= 6)) for t in toks if t)


def stop_shout(text, names=()):
    """the phrase is a stop and nothing but a stop (her name may lead the shout):
    while her own voice plays, the words the ears pick up may be her own, so a
    stop through the closed ears counts only when the whole phrase is one —
    her «останови» inside a longer answer must never stop her mid-word"""
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in (text or '').split()]
    toks = [t for t in toks if t]
    if toks and names and (toks[0] in names
                           or any(near(toks[0], n, 1) <= 1 for n in names)):
        toks = toks[1:]                 # «юми» (or its hear-say) may lead the shout
    words = _stop_words()
    return bool(toks) and all(
        t in words or (len(t) >= 4 and any(near(t, w) <= 1
                     for w in words if len(w) <= 6)) or stop_mush(t, names)
        for t in toks)


_NOTE_TAIL = re.compile(r'\bзамет(?:к|ок)\w*|\bnotes?\b', re.IGNORECASE)


def note_command(text):
    """True when the phrase after the name clearly asks for the notes.  The
    trained ear misses «юми» now and then while the small one still hears both
    the name and the wish; the notes are one of the wishes that may wake her
    from the fallback (fallback_route below)"""
    return bool(_NOTE_TAIL.search(str(text or '')))


def fallback_route(text, hints=()):
    """what the small ear's tail is worth when the trained ear missed the name:
    'command', 'chat' or 'ignore' (yumi/addressing.py). The notes are always a
    command, even when the router's own words missed them. A broken import must
    never take the ears down: without the router only the notes pass."""
    if note_command(text):
        return 'command'
    try:
        from yumi.addressing import route
    except Exception:                   # noqa: BLE001 - the ears keep working without it
        return 'ignore'
    return route(text, hints)


def stt_wake_tail(text, spellings, hints=(), exact=False):
    """a name read by the spare phrase ear and the wish that followed it.

    The name must stand at the head of what was read (wake_at's own rule): a
    talk that merely mentions «Юми» deep inside a sentence stays a dream.
    The wish must also be meant for her (fallback_route) — lyrics with her name
    in them must not turn the microphone on.

    ``exact`` is for the case the trained ear is present: the spare ear then
    trusts only a letter-for-letter name from the settings, never a fuzzy
    hear-say.  A classroom recording once read «эти» as «эми» (a learned
    hear-say of «юми») and the verb after it turned the whole room into a
    command; an exact name cannot make that slip.
    """
    tail, _said = wake_at(text or '', spellings, 0 if exact else 1)
    if tail is None or fallback_route(tail, hints) == 'ignore':
        return None
    return tail


def wake_enrollment_allowed(text, alt=''):
    """A name followed by «давай познакомимся» is not a voiceprint sample.

    The wake used to auto-enroll every addressed phrase.  When the phrase was
    the acquaintance command itself, a fresh «Голос 1» profile appeared before
    the guided interview even started; brain.acquaintance_begin() then saw a
    known speaker and announced «Мы уже знакомы, Голос 1».  Let the interview
    create that profile instead.  A broken import keeps the old behaviour.
    """
    try:
        from yumi.addressing import acquaintance_command
    except Exception:                   # noqa: BLE001 - never break the wake over a label
        return True
    return not (acquaintance_command(text) or acquaintance_command(alt))


# ---- speaker diarisation (all pure modules; never import GTK here)
_join_candidates = {}                   # voice fingerprint -> one seen addressed phrase


def speaker_tune():
    """The four dials from settings.json, with safe defaults for an old file."""
    out = {'enabled': False, 'threshold': 0.65, 'min_ms': 1200,
           'join_policy': 'addressed'}
    try:
        from yumi import speaker as profiles
        st = json.loads((Path(os.environ.get('XDG_CONFIG_HOME') or
                              Path.home() / '.config') / 'yumi' / 'settings.json').read_text())
        if not isinstance(st, dict):
            return out
        out['enabled'] = st.get('speaker_verify') is True
        out['threshold'] = float(st.get('speaker_threshold', out['threshold']))
        out['min_ms'] = max(200, int(st.get('speaker_min_ms', out['min_ms'])))
        policy = st.get('speaker_join_policy', 'addressed')
        out['join_policy'] = policy if policy in ('addressed', 'strict', 'off') else 'addressed'
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        pass
    return out


def _speaker_field(status='disabled', pid=None, score=0.0, quality=False, ms=0, joined=None):
    """The public speaker field: no embedding, no paths, no fingerprints."""
    return {'status': status, 'id': pid, 'score': round(float(score), 4),
            'quality': bool(quality), 'ms': int(ms), 'joined_id': joined}


SPEAKER_ID_MIN_MS = 800       # a known voice is recognised from a short follow-up too


def speaker_voice(pcm, text='', join=False, wake=False, hints=(), enroll_pcm=None):
    """Verify (and sometimes enroll) the voice behind one phrase.

    ``wake`` enrolls a new or unknown voice at once (the first profile is made
    by the name itself); ``join`` may add a newcomer who addressed her without
    a name.  A short or noisy tape only produces quality=False — no profile.

    ``pcm`` is the tape used for recognition.  ``enroll_pcm`` is the phrase
    itself when the caller has a longer ring for the voice print: a follow-up
    is identified from the ring (like the wake does), while ``speaker_min_ms``
    stays the bar for enrolling or updating a profile.  Without this split a
    five-second speaker_min_ms turned every normal short follow-up into
    «unknown, quality=False» and the dialogue closed after one phrase.
    """
    tune = speaker_tune()
    phrase = enroll_pcm if isinstance(enroll_pcm, (bytes, bytearray)) and enroll_pcm else pcm
    ms = int(len(phrase or b'') / (RATE * 2.0) * 1000)
    if not tune['enabled'] or not pcm:
        return _speaker_field(ms=ms)
    try:
        from yumi import speaker as profiles, speaker_sherpa
        from yumi.addressing import addressee, route
    except ImportError:
        return _speaker_field(ms=ms)
    quality = ms >= tune['min_ms'] and bool(speaker_sherpa.quality(phrase, tune['min_ms']))
    # Identifying an already known voice does not need the whole enrollment
    # tape: 3D-Speaker is ready well under a second.  Keep speaker_min_ms for
    # the profile quality, but never let it swallow a short continuation.
    verify_ms = max(400, min(int(tune['min_ms']), SPEAKER_ID_MIN_MS))
    if not speaker_sherpa.quality(pcm, verify_ms):
        return _speaker_field('unknown', ms=ms)
    vec = speaker_sherpa.embedding(pcm, verify_ms)
    if vec is None:
        return _speaker_field(ms=ms)    # the model is away: the old path still works
    found = profiles.verify(vec, tune['threshold'])
    field = _speaker_field(found['status'], found['id'], found['score'], quality, ms)

    may_join = False
    if (wake or join) and found['status'] == 'unknown':
        # A near-miss is the same person saying a different phrase: 3D-Speaker
        # gives 0.35-0.95 for one voice depending on the words.  Add the reading
        # to the closest profile instead of creating a new «Голос 2» — a generic
        # label can never be spoken as a name, so the user would hear «мы ещё не
        # знакомы» right after her own wake word.  A follow-up has no name in it,
        # so it cannot join a profile, but it must still recognise the voice that
        # opened the dialogue: otherwise the second phrase of a conversation is
        # thrown away and she stops answering until her name is said again.
        # Only a genuinely new voice (below SOFT_MATCH_SCORE) gets a fresh
        # profile, and only on a wake or an addressed join.
        near_id, near_score = profiles.closest(vec)
        if near_id and near_score >= profiles.SOFT_MATCH_SCORE and quality:
            pid = profiles.add_sample(near_id, vec)
            if pid:
                field = _speaker_field('known', pid, near_score, quality, ms)
        elif wake and quality:
            may_join = True
    if (join and quality and found['status'] == 'unknown'
            and field['status'] != 'known' and tune['join_policy'] != 'off'):
        may_join = route(text, hints) != 'ignore' and addressee(text) == 'yumi'
        if may_join and tune['join_policy'] == 'strict':
            fingerprint = hashlib.sha256(
                json.dumps([round(x, 3) for x in vec[:32]]).encode()).hexdigest()[:16]
            if _join_candidates.get(fingerprint) == 1:
                may_join = True
            else:
                _join_candidates.clear()
                _join_candidates[fingerprint] = 1
                may_join = False
    if may_join:
        source = 'wake' if wake else 'join'
        pid = profiles.enroll(vec, source=source)
        if pid:
            field = _speaker_field('known', pid, found['score'], quality, ms, pid)
            _join_candidates.clear()
    return field


def speaker_record(secs=4.0, lang='ru'):
    """Record one phrase for a manual enroll/check; (speaker field, model error, vec, text).

    The manual buttons work even while the daily gate is off: they are how you
    teach her a voice before switching the gate on.
    """
    tune = speaker_tune()
    try:
        from yumi import speaker as profiles, speaker_sherpa
    except ImportError:
        return _speaker_field(), 'no speaker module', None, ''
    if not speaker_sherpa.available():
        return _speaker_field(), (speaker_sherpa.model_info().get('error') or 'no model'), None, ''
    res = Handler.ears.listen(lang, secs, quiet=min(6.0, secs), size='small')
    if not res or not res.get('pcm'):
        return _speaker_field(), 'nothing was heard', None, str((res or {}).get('text') or '')
    pcm = res['pcm']
    text = str(res.get('text') or '')
    ms = int(len(pcm) / (RATE * 2.0) * 1000)
    quality = ms >= tune['min_ms'] and bool(speaker_sherpa.quality(pcm, tune['min_ms']))
    if not quality:
        return _speaker_field('unknown', ms=ms), 'not enough clear voice', None, text
    vec = speaker_sherpa.embedding(pcm, tune['min_ms'])
    if vec is None:
        return _speaker_field(ms=ms), 'the voice could not be read', None, text
    found = profiles.verify(vec, tune['threshold'])
    field = _speaker_field(found['status'], found['id'], found['score'], True, ms)
    return field, None, vec, text


def stop_mush(text, spellings=()):
    """the stop may arrive glued to her name («юмистоп» for «юми стоп», the pause
    drowns in the music and the ear writes one word): a word counts when it ends
    in a stop command and what stands before it is her name as the ears spell
    it — «стопка» stays a box, «приостанови» stays a word. The trained ear also
    has its latin quirks on the noise («umistop», «mistop»): a word ending in
    the english 'stop' with a short head counts too"""
    words = _stop_words()
    for tok in (t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
                for t in (text or '').split()):
        if not tok or tok in words:
            continue
        for w in (x for x in words if len(x) >= 4):
            if tok.endswith(w):
                head = tok[:-len(w)]
                if head and (head in spellings
                             or any(near(head, s, 1) <= 1 for s in spellings)):
                    return True
        if tok.endswith('stop') and 2 <= len(tok) - 4 <= 4:
            return True                 # «umistop», «mistop»: the ear's latin mush
        for s in spellings:
            if near(tok, s + 'стоп', 2) <= 2:
                return True             # «юмистоп»: the pause drowned, one word stands
    return False


_STOP_LEAD = frozenset(('я', 'на', 'а', 'ну', 'и', 'да', 'вот', 'ой', 'эй',
                        'так', 'ещё', 'еще'))


def stop_exact(text, spellings=()):
    """A shout and nothing else: an exact stop word, with at most one of her
    names in front. The small ear writes «стой» for the lyrics and «место» for
    a glued «юмистоп»; the wide hear-say rules used to let both cut the music.
    The spare GigaAM ear reads a clear «стоп» under music, so a real shout does
    not need a one-letter forgiveness here — talk from a video does not stop.
    A stray particle before the word («я стоп», «на стоп») is forgiven: it is
    the tail of the previous phrase, and waiting for another final cost four
    seconds in the live log.
    """
    clean = str(text or '').lower().replace('ё', 'е')
    toks = [t.strip('.,!?"«»…:;()[]') for t in re.split(r'[\s\-—]+', clean)]
    toks = [t for t in toks if t]
    if not toks:
        return False
    words = _stop_words()
    if ' '.join(toks) in words:         # a stop word the user added may be a phrase
        return True
    if len(toks) > 2:
        return False
    if len(toks) == 2:
        name, cmd = toks
        named = spellings and (name in spellings
                               or any(near(name, s, 1) <= 1 for s in spellings))
        if not (named or name in _STOP_LEAD):
            return False
        toks = [cmd]
    word = toks[0]
    if word in words:
        return True
    # the pause may drown so that the name and the stop arrive as one word, but
    # the join must be exact: «место» is a place, not «юмистоп»
    return any(word == s + w for s in spellings for w in words)


def quick_volume(text, spellings=()):
    """A bare «тише»/«громче» in the passing speech — the volume turns without
    her name, just as «стоп» stops her. Only a short whole phrase counts: her
    name may lead it, a polite word may follow, and one letter may slip over the
    music; a long sentence that happens to carry the word is background talk.
    Returns 'volume_down' / 'volume_up', or None when the phrase is not one.
    """
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in (text or '').split()]
    toks = [t for t in toks if t]
    if spellings and toks and (toks[0] in spellings
                               or any(near(toks[0], s, 1) <= 1 for s in spellings)):
        toks = toks[1:]                    # «юми тише»: the name may lead it too
    if not toks or len(toks) > 4:
        return None
    words = QUICK_DOWN | QUICK_UP
    hits = []
    for t in toks:
        close = lambda group: (len(t) >= 4 and any(near(t, w) <= 1
                               for w in group if len(w) <= 6))
        if t in words or close(words):
            hits.append(t)
        elif t not in QUICK_FILLERS:
            return None                    # other words: not a bare volume wish
    if not hits:
        return None
    down = any(t in QUICK_DOWN or (len(t) >= 4 and any(near(t, w) <= 1
               for w in QUICK_DOWN if len(w) <= 6)) for t in hits)
    up = any(t in QUICK_UP or (len(t) >= 4 and any(near(t, w) <= 1
             for w in QUICK_UP if len(w) <= 6)) for t in hits)
    if down == up:                         # both or neither: not a clear wish
        return None
    return 'volume_down' if down else 'volume_up'


def _quick_ready(gap=0.8):
    """one phrase, one step: a final re-heard on the tail of the same shout must
    not walk the loudness down ten percent at a time"""
    now = time.monotonic()
    if now - _quick_cache['t'] < gap:
        return False
    _quick_cache['t'] = now
    return True


_PHON_MAP = str.maketrans({'ю': 'у', 'ё': 'о', 'ы': 'и', 'э': 'е',
                           'б': 'п', 'д': 'т', 'г': 'к', 'з': 'с', 'ж': 'ш',
                           'в': 'ф', 'щ': 'ш', 'ц': 'т',
                           'ь': '', 'ъ': '', 'й': ''})


def phon_key(word):
    """how a careless ear spells the word, one sound to a class: the vowels slip
    (ю heard as у, и as ы, э as е), the voiced consonants hush into their quiet
    twins (б into п, д into т), the soft signs and the glides go, and the
    doubled letters fold into one («юмми» sounds as «юми»). Not a distance, a
    spelling of the sound itself: the slips a half-heard name suffers collapse
    into the same key, so «дюми», «уми» and «юмы» all ring as «уми»"""
    out = word.translate(_PHON_MAP)
    return ''.join(c for i, c in enumerate(out) if i == 0 or c != out[i - 1])


def phon_candidate(text, spellings):
    """a candidate the letter budget missed but the sound keeps: a token near
    the start of the phrase whose careless-ear key rings as the name's own key.
    (after, said) like wake_at answers, or (None, None); a stop word's key never
    counts («иди» and «уже» do not dress up as the name) and the token must have
    three letters at least — the short ones keep their letter budget instead"""
    keys = {phon_key(s): s for s in spellings if len(s) >= 3}
    stops = {phon_key(w) for w in WAKE_STOPS}
    toks = [t.strip('.,!?"«»…:;()[]-—').lower().replace('ё', 'е')
            for t in text.split()]
    toks = [t for t in toks if t]
    for n in (3, 2, 1):                     # the fullest hear-say first, near the start
        for i in range(0, min(len(toks), 4) - n + 1):
            said = ''.join(toks[i:i + n])
            if len(said) < 3:
                continue
            key = phon_key(said)
            if key in stops or key not in keys:
                continue
            return ' '.join(toks[i + n:]), said
    return None, None


def confirmed_wake(text, score, fallback, spellings, hints=(), ear='',
                   confirm=None, below=None):
    """True when a wake the trained ear half-believed is worth waking for.

    A loud name (score at or above oww_confirm_below) is believed at once: the
    fast path keeps its latency.  A medium one (0.5–0.8) is checked against the
    tape the phrase ear already read: the name itself, a command, or a phrase
    clearly meant for her must be there.  Background music that made the ear
    ring without a word meant for Yumi stays a dream.  The weakest reader (vosk
    on the tape) must hear the name itself — its command-shaped readings of the
    room are exactly what used to wake her for nothing.  A fallback wake already
    came from vosk's own name and routed tail, so it is trusted as before."""
    if fallback:
        return True
    if confirm is None:
        confirm = TUNE['oww_confirm']
    if below is None:
        below = TUNE['oww_confirm_below']
    if not confirm or score >= below:
        return True
    if not text:
        return False
    named = wake_at(text, spellings, 1)[0] is not None \
        or name_exact(text, spellings) \
        or phon_candidate(text, spellings)[0] is not None
    if named:
        return True
    if ear == 'vosk':
        return False
    return fallback_route(text, hints) != 'ignore'


class Arbiter:
    """the middle mind between the ears and the judge: it weighs the trained
    ear's window, the voice detector and vosk's letters, and says which way
    every half-heard moment goes — past everything at once (FAST_WAKE), to the
    judge for a reading (SEND_JUDGE) or nowhere (IGNORE). It replaces nobody:
    the ears keep hearing as they did, it only decides who is worth the judge's
    seconds. A deaf trained ear alone is no veto any more, only a lower rank:
    a name-shaped word another ear wrote still opens the way. It also holds the
    judge's doorman's keys: a rate window between reads, and no fragment sent
    twice — the same words on the same sound are not read twice over."""

    def __init__(self, rate=None, ttl=None):
        self.rate = float(rate or TUNE['judge_rate'])
        self.ttl = float(ttl or TUNE['judge_ttl'])
        self.last_t = 0.0               # when the judge was last sent to
        self.last_fp = None             # (said, tape fingerprint) of the last fragment sent
        self.sent = 0                   # fragments that went to the judge
        self.held = 0                   # candidates the doorman held back (rate, busy, same)
        self.ignored = 0                # moments with no signs at all

    def decide(self, stat, exact, cand, phon, vad, close=None):
        """(action, reason) for this moment. The trained ear speaks first (its
        score is its rank in its own model's scale), then what the other ears
        heard: exact = vosk spelled the name letter for letter, cand = a name
        shaped word within the wake budget, phon = the same only by sound, close
        = the word stands one letter from a known spelling (a far mush of three
        letters' distance is not a confident candidate, it is ordinary speech),
        vad = a voice was on the air. The old absolute veto lives here as a rank
        only: below the deaf line the way is still open for a name-shaped word
        with a voice behind it — what stays closed is the way for anything else."""
        if stat is not None and hasattr(stat, 'stats'):
            stat = stat.stats()             # the ear's object, or the dict it answers
        hi = stat['hi'] if stat else 0.0
        cur = stat.get('cur', hi) if stat else 0.0
        streak = stat.get('streak', 0) if stat else 0
        if exact:
            return ARB_FAST, 'name_exact'
        # the sure line wakes her at once, but only in a stretch: one loud frame
        # in a row is what a video's voice does too, and a judge's second costs
        # less than an answer to nobody (the stretch is the ear's own hysteresis)
        if streak >= TUNE['oww_spike'] and cur >= TUNE['oww_sure']:
            return ARB_FAST, 'ear_sure'
        if stat and stat['active'] and hi >= TUNE['oww_threshold']:
            return ARB_JUDGE, 'ear_strong'      # 0.5–0.7, held by the hysteresis: ask the judge
        if hi >= TUNE['oww_veto']:
            if cand and vad:
                return ARB_JUDGE, 'ear_low_cand'    # 0.2–0.5, a voice, a near-name
            return ARB_IGNORE, 'ear_low'
        if phon:
            return ARB_JUDGE, 'phonetic'            # a deaf ear is no veto for a name-shaped sound
        if cand and close and vad:
            return ARB_JUDGE, 'vosk_close'
        return ARB_IGNORE, 'deaf'

    def may_send(self, said, fragment, now, busy):
        """True when the judge may read this fragment now: nothing of his is
        still on the table (busy), the rate window has passed, and the fragment
        is not the very one he already read (the words and the sound together
        are the fragment's fingerprint). A send is booked here, so the caller
        needs no second bookkeeping."""
        if busy:
            self.held += 1
            return False, 'busy'
        if now - self.last_t < self.rate:
            self.held += 1
            return False, 'rate'
        fp = (said or '', hashlib.md5(fragment).hexdigest())
        if fp == self.last_fp:
            self.held += 1
            return False, 'same'
        self.last_t, self.last_fp = now, fp
        self.sent += 1
        return True, 'ok'


class Diag:
    """the wake's book of doubts (/tmp/yumi/wake.jsonl): one JSON line for every
    moment a candidate appeared — what each ear said, where the arbitrator sent
    it and why, what the judge answered and how the story ended. It is what the
    wake metrics read (tools/wake_metrics.py), and the only place the reasons
    of a lost wake can be found after the fact."""

    def __init__(self, on):
        self.on = bool(on)

    def event(self, **fields):
        if not self.on:
            return
        fields['timestamp'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        try:
            TAP_DIR.mkdir(parents=True, exist_ok=True)
            with open(TAP_DIR / 'wake.jsonl', 'a', encoding='utf-8') as f:
                f.write(json.dumps(fields, ensure_ascii=False) + '\n')
        except OSError:
            pass


def judge_wav(fragment):
    """the judge's fragment on the shelf (/tmp/yumi/judge-*.wav), when the debug
    wavs are asked for (stt_diag_wav in the settings): the sound the judge read,
    the few newest of them stay — it is a debug mode, not a diary"""
    if not TUNE['stt_diag_wav'] or not fragment:
        return
    try:
        TAP_DIR.mkdir(parents=True, exist_ok=True)
        with wave.open(str(TAP_DIR / time.strftime('judge-%Y%m%d-%H%M%S.wav')), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(fragment)
        for old in sorted(TAP_DIR.glob('judge-*.wav'))[:-5]:
            old.unlink()
    except OSError:
        pass


def wake_feed_wav(tape):
    """what the trained ear was fed through the whole wake, on the shelf
    (/tmp/yumi/wake_feed.wav, one file, rewritten every wake) when stt_diag_wav
    asks: with it a deaf ear is a measurement, not a guess"""
    if not tape:
        return
    try:
        TAP_DIR.mkdir(parents=True, exist_ok=True)
        with wave.open(str(TAP_DIR / 'wake_feed.wav'), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(bytes(tape))
    except OSError:
        pass


_judge = threading.Lock()   # one whisper reading at a time, wake to wake


def transcribe_model(model, pcm, lang, hotwords=None, beam=1):
    """s16 mono through a whisper that is already in hand ('' for silence): a function
    of its own so a thread may read with a model the lock will not hand out again
    (an RLock is open to its own thread only). hotwords leans the reading toward
    the wake word: the small whisper keeps dropping a short name said into the
    room — «юми» comes back as «умень» or not at all. beam: a wider beam guesses a
    tangled phrase better (the phrase reads take 5, the wake judge stays at 1 —
    its answer is wanted fast, and a name is not a tangled phrase)"""
    import numpy as np
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    # the spare wake ear reads in its own thread; one model at a time, or its
    # reading and the phrase's reading walk over each other
    with _judge:
        try:
            segments, _info = model.transcribe(
                audio, language=lang or None, beam_size=beam, vad_filter=True,
                condition_on_previous_text=False, hotwords=hotwords)
        except TypeError:       # an older faster-whisper knows no hotwords
            segments, _info = model.transcribe(
                audio, language=lang or None, beam_size=beam, vad_filter=True,
                condition_on_previous_text=False)
        return ' '.join(s.text for s in segments).strip()


def transcribe_nemo_model(rec, pcm, lang):
    """s16 mono RATE through the streaming Nemotron transducer ('' for silence, None
    when the reading fails): a streaming reader, so the whole tape goes in as if it
    had just been heard, and the final text comes out once the sound is over"""
    import numpy as np
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    stream = rec.create_stream()
    try:
        stream.set_option('language', lang if lang in ('ru', 'en') else 'auto')
    except (TypeError, ValueError, RuntimeError):
        try:
            stream.set_option(language=lang)
        except Exception:               # noqa: BLE001 - the model reads on without it
            pass
    stream.accept_waveform(RATE, audio)
    stream.input_finished()
    while rec.is_ready(stream):
        rec.decode_stream(stream)
    try:
        text = json.loads(rec.get_result_as_json_string(stream)).get('text', '')
    except Exception:                   # noqa: BLE001 - a plain result is a fine fallback
        res = rec.get_result(stream)
        text = res[0] if isinstance(res, (tuple, list)) and res else str(res)
    return ' '.join(str(text).split())


def transcribe_gigaam_model(model, pcm, lang):
    """s16 mono RATE through the exported GigaAM-v4 RNN-T graph ('' for silence,
    or for any language but Russian). The raw head speaks the commands' language:
    lowercase, no punctuation; the e2e head is only a fallback when it is empty.
    No beam, hotword or size dial applies to this graph."""
    if lang and str(lang).split('-')[0].lower() != 'ru':
        return ''
    readings = model.transcribe_pcm(pcm)
    text = str(readings.get('raw') or readings.get('e2e') or '')
    return ' '.join(text.split())


class Ears:
    """downloads the models one by one and answers one listen at a time"""

    def __init__(self):
        self.models = {}
        self.wsp = {}                   # faster-whisper models, one per (lang, size)
        self.nemo = None                # the streaming Nemotron ear, loaded on the first need
        self.nemo_beam = 0              # the beam this recognizer was built with; a changed
                                        # panel dial rebuilds it on the next phrase
        self.giga = None                # the exported GigaAM-v4 ONNX ear, loaded once when chosen
        self.error = None
        self.busy = False
        self.abort = False
        self.kind = None                # what the lock holds now: 'listen' or 'wake'
        self.dl = None                  # a model's name while it downloads: the bubble's fuel
        # Two locks, not one: the microphone is one at a time (a listen or a wake
        # holds it while recording), while the models and the engine calls may be
        # reached by the spare sweep ear or the early read beside that recording.
        # They used to share a lock, so a sweep read stood still for the whole wake
        # and the phrase ear waited for it — the last syllable then took seconds.
        self.mic_lock = threading.RLock()
        self.mlock = threading.RLock()  # the model caches and every engine call
        self.tap = Tap(self)
        # the live hearing: what the ears think is being said right now, read by
        # the app through /hearing while the phrase is still running. A generation
        # number makes a stale publisher harmless: begin() bumps it, a set from
        # an older phrase is ignored.
        self.hearing = {'gen': 0, 'text': '', 'final': True,
                        'engine': '', 'source': '', 'at': 0.0}
        self._hearing_lock = threading.Lock()

    def hearing_begin(self, engine=''):
        """a new phrase starts: bump the generation and reset the live text"""
        with self._hearing_lock:
            gen = int(self.hearing.get('gen', 0)) + 1
            self.hearing.update({'gen': gen, 'text': '', 'final': True,
                                 'engine': str(engine or ''), 'source': '',
                                 'at': time.monotonic()})
            return gen

    def hearing_set(self, gen, text, source='', final=False):
        """publish a partial for the generation `gen`; False when it is stale"""
        text = ' '.join(str(text or '').split())
        with self._hearing_lock:
            if gen != self.hearing.get('gen'):
                return False
            self.hearing['text'] = text
            self.hearing['final'] = bool(final)
            self.hearing['source'] = str(source or '')
            self.hearing['at'] = time.monotonic()
            return True

    def hearing_final(self, gen, text, source=''):
        """the authoritative text of the phrase that just ended"""
        return self.hearing_set(gen, text, source, True)

    def hearing_clear(self, gen=None):
        """forget the live text: a stop, a quick word, or no phrase at all"""
        with self._hearing_lock:
            if gen is not None and gen != self.hearing.get('gen'):
                return
            self.hearing['text'] = ''
            self.hearing['final'] = True
            self.hearing['at'] = time.monotonic()

    def hearing_snapshot(self):
        """a copy of the live hearing for the HTTP thread (never a live dict)"""
        with self._hearing_lock:
            return dict(self.hearing)

    def model(self, lang, size='small'):
        """the recognizer's factory: the model folder, downloaded on the first need;
        one model per language is kept in mind — a size switch lets the old one go"""
        from vosk import Model
        with self.mlock:
            key = (lang, size if size in MODELS.get(lang, MODELS['ru']) else 'small')
            if key in self.models:
                return self.models[key]
            zip_name, folder = MODELS[key[0]][key[1]]
            path = HOME / folder
            if not path.exists():
                self.dl = f'vosk {lang} (~45 MB)'
                try:
                    download(zip_name, folder)
                finally:
                    self.dl = None
            m = Model(str(path))
            # no eviction of the same-language twin: the tap wants the small model while
            # the wake wants the big one, and throwing the other out made the two reload
            # each other forever (a big model is ~1.9 GB, and under swap that jams the
            # lock everything else waits on); both stay, they fit in memory together
            self.models[key] = m
            return m

    def whisper(self, lang, size='small'):
        """the faster-whisper model for a language, downloaded and loaded on the first
        need; one model is kept per language — a size switch lets the old one go"""
        from faster_whisper import WhisperModel
        with self.mlock:
            name = WHISPER_SIZE.get(size if size in WHISPER_SIZE else 'small')
            key = (lang, name)
            if key in self.wsp:
                return self.wsp[key]
            path = HOME / 'whisper'      # the models live with the rest of the ears
            path.mkdir(parents=True, exist_ok=True)
            log(f'whisper: loading {name} ({lang})...')
            if not (path / ('models--Systran--faster-whisper-' + name)).exists():
                size = '~460 MB' if name == 'small' else '~1.5 GB'
                self.dl = f'whisper {name} ({lang}, {size})'
            try:
                # cpu_threads: without it the judge takes a thread per core and grabs
                # the whole laptop for seconds on every near-miss; two read the tape
                # just as fast per watt
                m = WhisperModel(name, device='cpu', compute_type='int8',
                                 cpu_threads=2, download_root=str(path))
            finally:
                self.dl = None
            for other in [k for k in self.wsp if k[0] == lang and k != key]:
                del self.wsp[other]
            self.wsp[key] = m
            log(f'whisper: {name} is ready')
            return m

    def nemotron(self, beam=5):
        """the streaming Nemotron 0.6b transducer, or None: the ear the settings may
        name (stt_engine: 'nemotron', tools/nemotron_setup.sh puts it in); loaded once
        and shared by every language (the language is set on the stream itself).
        The decode keeps several paths open: a greedy 0.6b ear turns rare words into
        «бапушки» instead of «пушкин», which the mind then has to answer."""
        if not (NEMO_DIR / 'encoder.int8.onnx').exists():
            return None
        import sherpa_onnx
        beam = max(1, min(16, int(beam or 5)))
        with self.mlock:
            if self.nemo is not None and self.nemo_beam == beam:
                return self.nemo
            method = 'modified_beam_search' if beam > 1 else 'greedy_search'
            try:
                self.nemo = sherpa_onnx.OnlineRecognizer.from_transducer(
                    tokens=str(NEMO_DIR / 'tokens.txt'),
                    encoder=str(NEMO_DIR / 'encoder.int8.onnx'),
                    decoder=str(NEMO_DIR / 'decoder.int8.onnx'),
                    joiner=str(NEMO_DIR / 'joiner.int8.onnx'),
                    num_threads=2, sample_rate=RATE, feature_dim=80,
                    decoding_method=method,
                    **({'max_active_paths': beam} if beam > 1 else {}))
                self.nemo_beam = beam
            except Exception as e:      # noqa: BLE001 - a failed ear is no tragedy
                log('nemotron will not load, whisper reads instead: ' + str(e)[-120:])
                self.nemo, self.nemo_beam = None, 0
                return None
            log(f'nemotron: the 0.6b ear is ready (beam {beam})')
        return self.nemo

    def gigaam(self):
        """the exported GigaAM-v4 reader, or None: stt_engine may name it, and
        tools/gigaam_setup.sh puts ~900 MB of ONNX graphs in $YUMI_STT_HOME.
        Russian only, no torch in this venv; whisper keeps the fallback duty."""
        try:
            from yumi import gigaam_onnx
        except ImportError:
            return None
        if not gigaam_onnx.available():
            return None
        with self.mlock:
            if self.giga is None:
                try:
                    self.giga = gigaam_onnx.load(threads=2)
                    log('gigaam: the exported rnnt ear is ready')
                except Exception as e:      # noqa: BLE001 - a failed ear is no tragedy
                    log('gigaam will not load, whisper reads instead: ' + str(e)[-120:])
                    self.giga = None
                    return None
        return self.giga

    def transcribe(self, pcm, lang, size='small', beam=5, hotwords=None):
        """bytes of s16 mono RATE through faster-whisper: the words it hears ('' for
        silence). vad_filter keeps the quiet out (whisper dreams on silence), and the
        chain is not carried on (so one dream does not write the next); beam 5 reads
        a tangled phrase better than the judge's quick beam 1. hotwords is a short
        spelling hint for rare words (the stop ear's reading of the same tape), not
        a second answer for the mind to arbitrate"""
        with self.mlock:                # the engine is called one at a time
            return transcribe_model(self.whisper(lang, size), pcm, lang,
                                    hotwords=hotwords, beam=beam)

    def vosk_read(self, said, lang):
        """the phrase's bytes (s16 mono RATE) through vosk's own small ear: one fresh
        recognizer over the whole tape, its finals joined — the reading the light ear
        gives when the big one is silent or away. Not the words it wrote while the
        sound was coming (those belong to the stop channel): the tape is read anew,
        so the text answers for the phrase as a whole"""
        from vosk import KaldiRecognizer
        import json as _json
        text = ''
        with self.mlock:                # one engine call at a time
            try:
                rec = KaldiRecognizer(self.model(lang, 'small'), RATE)
                rec.SetWords(False)
                for i in range(0, len(said), 4000):
                    if rec.AcceptWaveform(said[i:i + 4000]):
                        text = ' '.join((text + ' ' + _json.loads(
                            rec.FinalResult() or '{}').get('text', '')).split())
                text = ' '.join((text + ' ' + _json.loads(
                    rec.FinalResult() or '{}').get('text', '')).split())
            except Exception as e:      # noqa: BLE001 - no vosk: no fallback
                log('the small ear would not read the tape: ' + str(e)[-120:])
                return ''
        return text

    def read_tape_engine(self, said, lang, size='small', engine='whisper', beam=5,
                         hotwords=None):
        """read the tape with the selected engine only: (text, ear, variants).

        No hidden substitution with another big STT. The caller decides whether
        silence should fall back to vosk or be treated as no addressed phrase.
        """
        with self.mlock:                # one engine call at a time: the spare sweep
            return self._read_tape_engine(  # ear and the early read never race it
                said, lang, size=size, engine=engine, beam=beam, hotwords=hotwords)

    def _read_tape_engine(self, said, lang, size='small', engine='whisper', beam=5,
                          hotwords=None):
        """read_tape_engine's body, already under the models' lock"""
        text, ear = '', ''
        variants = []
        if engine == 'nemotron':
            nrec = self.nemotron(beam)
            if nrec:
                try:
                    ntext = transcribe_nemo_model(nrec, said, lang)
                    variants.append(('nemotron', ntext))
                    if ntext:
                        text, ear = ntext, 'nemotron'
                except Exception as e:  # noqa: BLE001 - it is best effort
                    variants.append(('nemotron', ''))
                    log('nemotron failed: ' + str(e)[-120:])
            else:
                log('nemotron is not available')
        elif engine == 'gigaam':
            gmodel = self.gigaam()
            if gmodel:
                try:
                    gtext = transcribe_gigaam_model(gmodel, said, lang)
                    variants.append(('gigaam', gtext))
                    if gtext:
                        text, ear = gtext, 'gigaam'
                except Exception as e:  # noqa: BLE001 - it is best effort
                    variants.append(('gigaam', ''))
                    log('gigaam failed: ' + str(e)[-120:])
            else:
                log('gigaam is not available')
        else:
            try:
                wtext = self.transcribe(said, lang, size, beam, hotwords)
                variants.append(('whisper', wtext))
                if wtext:
                    text, ear = wtext, 'whisper'
            except Exception as e:      # noqa: BLE001 - whisper is best effort
                variants.append(('whisper', ''))
                log('whisper failed: ' + str(e)[-120:])
        return text, ear, variants

    def read_tape(self, said, lang, size='small', engine='whisper', beam=5,
                  hotwords=None):
        """the phrase's bytes (s16 mono RATE) and who read them:
        (text, ear, variants). The ear the settings name reads first — Nemotron
        0.6b, GigaAM-v4 or Whisper. The selected engine is the one that judges
        the tape: when it is silent, away or failed, the small vosk ear reads the
        same tape anew instead of silently substituting another big STT. variants
        lists only engines that actually participated, in order."""
        text, ear, variants = self.read_tape_engine(
            said, lang, size=size, engine=engine, beam=beam, hotwords=hotwords)
        if not text:                    # the chosen ear was silent or away: the tape
            back = self.vosk_read(said, lang)   # is read again by the small ear
            variants.append(('vosk', back))
            if back:
                log(f'the chosen ear was silent: the small ear read it as {back!r}')
                text, ear = back, 'vosk'
        return text, ear, variants

    def transcribe_said(self, said, lang, size='small', engine='whisper', beam=5,
                        hotwords=None):
        """the phrase's bytes (s16 mono RATE) as words: read_tape's text and the
        variants of engines that actually participated"""
        text, _ear, variants = self.read_tape(said, lang, size, engine, beam, hotwords)
        return text, variants

    def _stream_open(self, se, lang, size, beam):
        """the live partial reader for the chosen engine, or None: Nemotron is a
        true incremental stream, GigaAM is re-read from its growing tape by a
        background worker (its ONNX graph is offline), everything else publishes
        vosk's own partial only. size is unused here; the phrase engines have no
        small/big dial."""
        if stt_stream is None:
            return None
        try:
            if se == 'nemotron':
                rec = self.nemotron(beam)
                return stt_stream.NemoStream(rec, lang) if rec is not None else None
            if se == 'gigaam':
                if self.gigaam() is None:
                    return None

                def decode(pcm):
                    try:
                        with self.mlock:        # one model read at a time
                            return transcribe_gigaam_model(self.gigaam(), pcm, lang)
                    except Exception:       # noqa: BLE001 - a failed read is silence
                        return ''

                return stt_stream.GigaStream(decode, TUNE.get('partial_ms', 300))
        except Exception as e:              # noqa: BLE001 - no stream, the phrase still reads
            log('the live stream would not open: ' + str(e)[-120:])
            return None
        return None

    def listen(self, lang, secs, quiet, size='small', mic=None, engine='whisper', beam=5,
               join=False):
        """hear one phrase: text, vosk's reading, the tape and (optionally) who said it"""
        from vosk import KaldiRecognizer
        import selectors
        echo = echo_ready(mic)
        if echo and not (shutil.which('pw-record') or shutil.which('parecord')):
            echo = None                 # arecord cannot aim at a PipeWire source: plain mic then
        name, cmd = recorder_cmd(echo or mic)
        if not name:
            raise RuntimeError('no parecord, pw-record or arecord for the microphone')
        # vosk only hears where the phrase ends here (whisper reads the words):
        # the small model is enough for that, the big one is not worth its gigabytes
        model = self.model(lang, 'small')
        with self.mic_lock:                 # one listen at a time
            if self.busy:
                return None                 # the app never does this, but just in case
            self.busy, self.abort = True, False
            proc = None                     # the recorder may never be born: the finally checks
            sel = None                      # the selector may never be born too
            live = None                     # the live partial reader, once opened
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                self.busy = False
                raise RuntimeError(f'the microphone would not start: {e}')
            try:
                sel = selectors.DefaultSelector()
                sel.register(proc.stdout, selectors.EVENT_READ)
                rec = KaldiRecognizer(model, RATE)
                rec.SetWords(False)
                det = Detector()
                utt = Utterance()           # the phrase on tape, for whisper to read
                ring = bytearray()          # the clean sound, for the voice print
                RING_MAX = RATE * 8 * 2     # 8 s: the same ring the wake uses
                early_hint = [TUNE.get('stt_hotwords', '')]

                def early_decode(pcm):
                    """the early read: the selected ear over the snapshot, with the
                    stop ear's current partial as its spelling hint (the final read
                    gets that ear's final as a hint, the words are the same)"""
                    return self.read_tape(pcm, lang, size, engine, beam, early_hint[0])

                early = EarlyRead(early_decode)     # the phrase read during its tail
                # the live hearing: one stream (Nemotron), one pseudo-stream
                # (GigaAM) or vosk's own partial, published while the phrase runs
                stream_on = bool(TUNE.get('stream', True)) and stt_stream is not None
                se = (stt_stream.resolve_engine(TUNE.get('stream_engine', 'auto'), engine)
                      if stream_on else 'vosk')
                gen = self.hearing_begin(se) if stream_on else 0
                live = self._stream_open(se, lang, size, beam) if stream_on else None
                last_pub = 0.0
                last_pub_text = ''
                # the sound arrives already hushed: the noise-canceling source the
                # settings pick does the cleaning, the ears take it as it comes —
                # every millisecond of python filtering went to the hearing instead
                t0 = time.monotonic()
                heard = False               # at least one byte of sound has arrived
                end_t = 0.0                 # when the phrase was heard to end: the clock
                tail_ms = TUNE.get('tail_ms', VAD_TAIL)     # of the answer's latency
                early_on = bool(TUNE.get('early_read', True))
                while time.monotonic() - t0 < secs:
                    # the panel's dials act on the next phrase, not the next daemon:
                    # read them every cycle, so a changed tail is live at once
                    tail_ms = TUNE.get('tail_ms', VAD_TAIL)
                    early_on = bool(TUNE.get('early_read', True))
                    if self.abort:
                        end_t = time.monotonic()
                        break
                    if not sel.select(1.0):               # nothing to read for a second
                        if not heard and time.monotonic() - t0 > quiet:
                            # the recorder hangs around but gives not a byte: a setup
                            # problem (parecord on some desktops), not silence
                            raise RuntimeError(f'{name} gave no sound')
                        continue
                    chunk = os.read(proc.stdout.fileno(), 1600)     # ~0.05 s of audio
                    if not chunk:
                        # the recorder is gone: a clean exit is the phrase end, a crash
                        # is worth its last words in the error
                        die, err = proc.poll(), ''
                        if die:
                            try:
                                err = ' ' + proc.stderr.read().decode(errors='replace')[-200:]
                            except OSError:
                                pass
                        if die not in (None, 0):
                            raise RuntimeError(f'{name} died ({die}){err}'.rstrip())
                        end_t = time.monotonic()
                        break
                    heard = True
                    if muted():
                        continue        # she is speaking: the ears are closed
                    ring += chunk
                    if len(ring) > RING_MAX:
                        del ring[:-RING_MAX]
                    voiced = det.feed(chunk)              # the voice detector follows the frames
                    utt.feed(chunk, voiced)               # the phrase collects on the tape whole
                    if live is not None:
                        try:
                            with self.mlock:              # the recognizer is called alone
                                live.feed(chunk)
                        except Exception as e:            # noqa: BLE001 - a dead stream is no stream
                            log('the live stream stopped: ' + str(e)[-120:])
                            try:
                                live.close()
                            except Exception:             # noqa: BLE001 - close is best effort
                                pass
                            live = None
                    # vosk's own partial is the instant draft for every engine:
                    # read once here, reused by the early hint and the quiet check
                    vpart = json.loads(rec.PartialResult() or '{}').get('partial', '')
                    now = time.monotonic()
                    if stream_on and (now - last_pub >= TUNE.get('partial_ms', 300) / 1000.0
                            or not last_pub_text):
                        last_pub = now
                        eng_text = ''
                        if live is not None:
                            try:
                                with self.mlock:  # the early read may share the model
                                    eng_text = live.partial() or ''
                            except Exception:     # noqa: BLE001 - a dead stream is no draft
                                eng_text = ''
                        pub = eng_text or vpart
                        src = se if eng_text else 'vosk'
                        if pub and pub != last_pub_text:
                            if self.hearing_set(gen, pub, src):
                                last_pub_text = pub
                    if voiced:
                        early.invalidate()   # the phrase went on: the snapshot is stale
                    elif early_on and det.speech_ms >= PHRASE_MIN \
                            and det.silence_ms >= EARLY_PAUSE_MS and not early.running:
                        # the voice has been quiet for a quarter of the tail: the
                        # decoder gets the rest of it as a head start. A new voice
                        # later invalidates the generation and the tape reads anew.
                        early_hint[0] = hotwords_text(vpart, TUNE.get('stt_hotwords', ''))
                        early.offer(utt.snapshot(), voiced, det.speech_ms,
                                    det.silence_ms, True)
                    if rec.AcceptWaveform(chunk):         # vosk heard the phrase end
                        end_t = time.monotonic()
                        break
                    # a click or a knock passes the detector for a moment: a breath of
                    # speech (under 0.4 s) is not yet a phrase, so the quiet after it
                    # does not end the listen — the real words may still be coming
                    # a streamed phrase ends sooner: its live text is already on screen,
                    # so 300 ms of quiet is enough to hand the authoritative reading over
                    end_tail = min(tail_ms, 300) if (stream_on and live is not None) else tail_ms
                    if det.speech_ms >= PHRASE_MIN and det.silence_ms >= end_tail:
                        end_t = time.monotonic()
                        break                             # the voice died down: the phrase is over
                    if time.monotonic() - t0 > quiet and not vpart:
                        end_t = time.monotonic()
                        break                             # nothing but quiet: do not wait
                if not end_t:
                    end_t = time.monotonic()   # the window ran out: the answer starts here
                said = utt.take()
                # the live reader is done with the phrase: Nemotron's own stream
                # already holds the finished words (the same audio, the same
                # engine), so it can stand as the authoritative reading without a
                # second full decode; GigaAM's snapshot worker is stopped here so
                # it does not fight the final read for the model lock.
                live_text = ''
                if live is not None and not self.abort:
                    try:
                        if se == 'nemotron':    # the early read may share the model
                            with self.mlock:
                                live_text = live.finish() or ''
                        else:                   # GigaAM stops its own worker before the read
                            live_text = live.finish() or ''
                    except Exception:       # noqa: BLE001 - the batch read still stands
                        live_text = ''
                # on a stop/click the answer is not needed: do not wait for the
                # early decoder on the response path (it may still be thinking)
                early_text = None if self.abort else early.take()
                early_hit = bool(early_text) and len(said) >= RATE
                early_state = ('off' if not early.started else
                               'hit' if early_hit else 'miss')
                text = ''
                ear = ''
                vtext = ' '.join(json.loads(rec.FinalResult() or '{}').get('text', '').split())
                # The stop ear read this very tape, so its words are a safe spelling
                # hint: whisper keeps «анекдот» whole instead of writing «о негдот».
                # The hint goes to the decoder only — the mind still gets one reading.
                hint = hotwords_text(vtext, TUNE.get('stt_hotwords', ''))
                variants = []
                # an aborted listen (a stop word, a click) needs no words: the
                # small ear's last reading stands in, the engines are not waited for
                if len(said) >= RATE and not self.abort:   # under a second is a breath
                    variants.append(('vosk', vtext))
                    if early_hit:             # the tail was long enough for the early read
                        text, ear, tape_variants = early_text, early.ear, early.variants
                    elif live_text and engine == 'nemotron' and se == 'nemotron':
                        # the live stream read this very tape: no second decode
                        text, ear = live_text, 'nemotron'
                        tape_variants = [('nemotron', live_text)]
                    else:
                        text, ear, tape_variants = self.read_tape(
                            said, lang, size, engine, beam, hint)
                    for eng, val in tape_variants:
                        eng_name = eng
                        if eng == 'vosk' and any(e == 'vosk' for e, _ in variants):
                            eng_name = 'vosk-tape'
                        variants.append((eng_name, val))
                    self.tap.note_variants(variants)
                if not text:                  # whisper silent or away: vosk's words stand in
                    text = vtext
                    ear = ear or 'vosk'
                if stream_on:                 # the phrase's authoritative reading replaces the draft
                    self.hearing_final(gen, text, ear or se)
                    if self.abort:
                        self.hearing_clear(gen)
                # one line per phrase: the tail that ended it, ms from that end to
                # the ready text and whether the early read carried the answer
                if det.speech_ms >= PHRASE_MIN:  # a phrase, not a silent poll
                    read_ms = int((time.monotonic() - end_t) * 1000.0)
                    log(f'STT {ear or engine} tail={tail_ms} read={read_ms} '
                        f'early={early_state}')
                # the same tape goes to STT and to the voice-print ear; only the
                # public verdict leaves the daemon, never the raw embedding.
                # The ring gives a known voice enough clean sound even when the
                # follow-up itself is short; enrolling still uses the phrase.
                tape = bytes(ring[-RING_MAX:]) or said
                field = speaker_voice(tape, text or vtext, join=join, enroll_pcm=said)
                return {'text': text, 'vosk': vtext, 'pcm': said, 'speaker': field}
            finally:
                # the answer must not wait for a dying recorder: terminate is sent
                # here, the wait and the pipes are let go by a short-lived thread
                if live is not None:
                    try:
                        live.close()
                    except Exception:       # noqa: BLE001 - closing is best effort
                        pass
                if sel is not None:
                    try:
                        sel.close()
                    except OSError:
                        pass
                if proc is not None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    threading.Thread(target=_reap, args=(proc,),
                                     name='yumi-reap-listen', daemon=True).start()
                self.busy = False

    def wake(self, lang, word, secs, size='small', mic=None,
             sensitivity='normal', confirm=True, model_size=None, judge_log=False,
             engine='whisper', oww_ear='auto', diag=False, hints=None, beam=5):
        """wait for the wake word, keeping the microphone on:
        {'woke': True, 'text': the phrase after it} — the name was heard, the phrase came
        {'woke': True, 'text': ''} — the name alone, a phrase may still come
        {'woke': False, 'stop': True, ...} — «стоп» was heard: everything stops now
        {'woke': False, 'cmd': 'volume_down'|'volume_up', ...} — «тише»/«громче»
            without her name: the knob turns, as with the stop word
        {'woke': False, ...} — quiet the whole 'secs', or called off by /stop, or busy.
        OpenWakeWord with yumi.onnx is the only ear that decides (раздел 2 ТЗ) — Vosk,
        Nemotron and Whisper stay out of the wake decision: vosk runs as the light
        independent «стоп» channel (it works in every state, раздел 9), and after the
        name the phrase is heard out by the VAD endpointing and read from the tape by
        the configured ear — Nemotron first, whisper as its fallback (раздел 7), with
        the phrase's head restored from the ring buffer. The stop ear's passing final
        is not the command: over music it reads the room better than the user, so only
        a wake that came from that ear keeps its tail (tmp/verdict.txt).
        When the trained ear misses the name but vosk has both the name and a tail,
        the tail is routed (yumi/addressing.py): a command or a phrase meant for her
        may wake her, background talk stays a dream. `hints` are the user's own
        phrases/keywords from actions.json, so a custom button is known here too.
        When the chosen mic is denoised, a spare whisper ear also reads short
        slices of the raw microphone: rnnoise can erase a name under loud music,
        and the phrase ear must still hear an addressed command."""
        import selectors
        from vosk import KaldiRecognizer
        echo = echo_ready(mic)
        if echo and not (shutil.which('pw-record') or shutil.which('parecord')):
            echo = None                 # arecord cannot aim at a PipeWire source: plain mic then
        name, cmd = recorder_cmd(echo or mic)
        if not name:
            raise RuntimeError('no parecord, pw-record or arecord for the microphone')
        words = wake_words(word)            # one name, or «Юми, Юме, Захар»
        word = words[0]
        diag = Diag(diag or judge_log)      # the book of doubts: diag=1 or the diary switch
        # all the names share one spelling book: «Юми стоп», «Захар стоп» and a
        # hearsay «юный» all count, whichever of them was said
        spellings = set()
        exact_spellings = set()         # the settings' own names, no fuzzy hear-say
        for named in words:             # do not shadow the recorder's name below
            exact_spellings |= variants(named)
            spellings |= variants(named) | hearsay_load(named)
        hints = [str(h) for h in (hints or ()) if str(h).strip()][:64]   # actions.json's voice
        if self.busy:                       # a wake or a listen already owns the mic:
            return {'woke': False, 'text': None}   # answer at once, before anything runs

        # the ring of the last ~8 s of clean sound: the phrase's head (the name's
        # own beginning among it) goes to STT from here after the wake (раздел 10)
        ring = bytearray()
        wake_pcm = b''                   # the tape the phrase ear read, for the voice print
        RING_MAX = RATE * 8 * 2          # 8 s of s16 mono
        # A denoised mic may swallow the name under music: keep a reader on the
        # untouched one for the spare phrase ear. A raw mic gets a second reader
        # too: GigaAM must hear a bare «стоп» while vosk reads the lyrics.
        sweep_mic = raw_source(mic) if (TUNE['wake_stt_sweep']
                                       and name in ('pw-record', 'parecord')) else None
        sweep_proc = None
        sweep_ring = bytearray() if sweep_mic else None
        sweep_q = queue.Queue() if sweep_mic else None
        sweep_stop = threading.Event()
        sweep_thread = None
        spare_model = None              # handed to the worker before the wake takes the mic

        def judge_note(what):
            """one line into the wake's diary (judge.log): what the ear heard and why
            it woke or stayed quiet — without it a failed wake is a guess. The judge
            itself is gone (OpenWakeWord alone decides), the diary stays."""
            if not judge_log:
                return
            TAP_DIR.mkdir(parents=True, exist_ok=True)
            try:
                with open(TAP_DIR / 'judge.log', 'a', encoding='utf-8') as f:
                    f.write(f'{time.strftime("%H:%M:%S")} {what}\n')
            except OSError:
                pass

        def diag_base(state, voiced=False):
            """the fields every diary line carries (раздел 11 ТЗ): the state
            (SLEEP/LISTENING/SPEAKING), whether the VAD hears a voice now, whether
            her own voice is on the air (the mute) and whether the AEC is on"""
            return {'state': state, 'vad_active': bool(voiced),
                    'wake_threshold': TUNE['oww_threshold'],
                    'tts_active': muted(), 'aec_active': bool(_echo['on'])}

        def wake_latency():
            """ms from the first voice on the air to now: the wake's latency"""
            return round((time.monotonic() - voice_t0) * 1000.0) if voice_t0 else None

        def wake_result(text, why, score=0.0, variants=None, source=''):
            """the wake's answer and its diary line"""
            if stream_on:           # the live draft is replaced by the real reading
                self.hearing_final(gen, text, source or se)
            # the diary takes the wake's word too: without it a line of
            # recogn.txt never says the name was heard and what was read
            # after it — the name stands first unless the reading already
            # begins with it (the lead often carries the name into STT)
            head = text.split()[0] if text else ''
            heard = text if head in spellings else f'{word} {text}'.strip()
            if variants:
                self.tap.note_variants(variants)
            else:
                self.tap.note(heard)
            diag.event(arbitration='WAKE', reason=why, wake_candidate=True,
                       wake_detected=True, wake_score=round(score, 4),
                       wake_latency_ms=wake_latency(),
                       buffer_duration_ms=round(len(ring) / (RATE * 2.0), 2),
                       judge_called=False, final_wake=True,
                       **diag_base('LISTENING'))
            # The word's own phrase (wake_pcm) is usually 1–2 s — too short for
            # a voice vector when speaker_min_ms is 3 s, so verification always
            # said 'unknown'.  The ring holds the last ~8 s ending at the wake
            # and is the same length whether the name was heard by the trained
            # ear or only by vosk; use it for the print, keep wake_pcm for STT.
            tape = bytes(ring[-RING_MAX:]) or wake_pcm
            alt = vosk_fallback() or ''
            who = speaker_voice(tape, text or '',
                                wake=wake_enrollment_allowed(text, alt))
            # the voice verdict belongs in the same diary as the wake itself:
            # without it a failed recognition is a guess (score and duration
            # only — never the embedding or the audio).
            judge_note(f'VOICE {who["status"]} id={who["id"]} '
                       f'score={who["score"]} ms={who["ms"]} '
                       f'tape_s={round(len(tape) / (RATE * 2.0), 1)}')
            return {'woke': True, 'text': text, 'alt': alt,
                    'speaker': who,
                    'fallback': bool(fallback_wake),
                    'verdict': {'matched': True, 'reason': str(why)[:120],
                                'fallback': bool(fallback_wake),
                                'candidate': str(text)[:200]}}

        def vosk_fallback(until=None, slack=0.0):
            """vosk's finals around the wake, while they are fresh (fresh_vosk):
            the trained ear believes the name a frame or two late, and the name
            may stand at the phrase's very end — then the big ear reads an
            empty tape, and the small ear's words are the only reading of what
            was actually said (раздел 10 ТЗ). `until` passes the phrase's end
            down, so the fast path reads a slow phrase whole; `slack` the
            freshness that same path needs before it skips the big ear"""
            return fresh_vosk(vosk_said, wake_t, until, slack)

        def greet_or_fallback(why):
            """nothing followed the name: her turn to greet — unless the small
            ear's fresh final holds the phrase the name stood at the end of.
            That final is the weakest source the wake has: over music it reads the
            room, so only words meant for her stand in (fallback_route) — anything
            else is background talk and she asks what you wanted instead.
            A medium-confidence trained ear is not believed on a greeting alone:
            None says the caller must read the tape and confirm first."""
            text = vosk_fallback()
            if text and fallback_route(text, hints) != 'ignore':
                judge_note(f'WAKE vosk fallback ({text!r})')
                return wake_result(text, 'vosk_fallback', wake_score,
                                   variants=[('vosk', text)], source='vosk')
            if fallback_wake or not TUNE['oww_confirm'] \
                    or wake_score >= TUNE['oww_confirm_below']:
                return wake_result('', why, wake_score)
            return None

        def stop_result(text, state):
            """the stop's answer and its diary line: «стоп» overrides everything,
            and the record of when it happened is part of the wake's story"""
            if stream_on:
                self.hearing_clear(gen)
            diag.event(arbitration='STOP', reason='stop_command', vosk_text=text,
                       judge_called=False, final_wake=False, **diag_base(state))
            judge_note(f'STOP {text!r}')
            return {'woke': False, 'stop': True, 'text': text}

        def quick_result(cmd, text):
            """a bare «тише»/«громче» passed the small ear without her name: the
            diary keeps it, the app turns the knob (same road as the stop word)"""
            if stream_on:
                self.hearing_clear(gen)
            diag.event(arbitration='QUICK', reason=cmd, vosk_text=text,
                       judge_called=False, final_wake=False, **diag_base('SLEEP'))
            judge_note(f'QUICK {cmd} {text!r}')
            return {'woke': False, 'cmd': cmd, 'text': text}

        def sweep_worker():
            """the spare read lives in its own thread. The wake loop must
            keep feeding Vosk: a big ear can think for seconds, and a «стоп»
            spoken in that pause would otherwise be lost before anyone
            heard it. Only the last seconds of raw sound are snapshotted."""
            while not sweep_stop.wait(WAKE_SWEEP_S):
                if sweep_ring is None or sweep_q is None:
                    return
                try:
                    tape = bytes(sweep_ring[-int(WAKE_SWEEP_TAPE * RATE * 2):])
                    if len(tape) < RATE:    # a breath, not a name and a command
                        continue
                    text, ear, variants = self.read_tape_engine(
                        tape, lang, size=size, engine=engine, beam=min(beam, 5),
                        hotwords=hotwords_text(TUNE.get('stt_hotwords', '')))
                except Exception as e:      # noqa: BLE001 - best effort ear
                    log(f'spare wake ear failed: {e}'[-160:])
                    continue
                if text and not sweep_stop.is_set():
                    sweep_q.put((text, ear, variants))

        if sweep_mic:
            # preload the selected ear before the wake takes the mic: the spare
            # worker must not ask for it while the wake owns the microphone/lock
            try:
                if engine == 'nemotron':
                    spare_model = self.nemotron(beam)
                elif engine == 'gigaam':
                    spare_model = self.gigaam()
                else:
                    spare_model = self.whisper(lang, size)
                if spare_model is None:
                    raise RuntimeError(f'{engine} is not available')
            except Exception as e:          # noqa: BLE001 - no model, no spare ear
                log(f'spare wake ear model failed: {e}'[-160:])
                sweep_mic, sweep_ring, sweep_q = None, None, None

        with self.mic_lock:                 # one microphone at a time
            if self.busy:
                return {'woke': False, 'text': None}
            self.busy, self.abort, self.kind = True, False, 'wake'
            proc = None                     # the recorder may never be born: the finally checks
            diag_wav = bool(TUNE['stt_diag_wav']) or bool(diag)
            ear_tape = bytearray() if diag_wav else None
            ear_oww = None                  # the trained ear is born inside, released in the
                                            # finally and kept warm for the next wake
            voiced = False                  # the last chunk had a voice on it
            live = None                     # the live partial reader, opened on the name
            try:
                # the recorder is born first: whatever fails after it is cleaned
                # up by the finally below. The trained ear is born after the busy
                # check, inside the lock — born on a busy path it would never reach
                # the finally and would haunt the RAM as an orphan (a new ~190 MB
                # ear every call that found the wake busy — the oom killer's
                # dinner). It dies with this wake, a new one is born on the next.
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                except OSError as e:
                    raise RuntimeError(f'the microphone would not start: {e}') from e
                if sweep_mic and spare_model is not None:
                    # a second reader on the plain source: PipeWire gives it to
                    # both at once, and the spare ear hears what rnnoise threw away
                    _, sweep_cmd = recorder_cmd(sweep_mic)
                    if sweep_cmd:
                        try:
                            sweep_proc = subprocess.Popen(
                                sweep_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                            os.set_blocking(sweep_proc.stdout.fileno(), False)
                            judge_note(f'spare wake ear on {sweep_mic} ({engine})')
                            # its reading runs beside the loop: the stop ear must
                            # keep getting sound while the selected engine thinks, or a
                            # shout of «стоп» falls on deaf ears
                            sweep_thread = threading.Thread(
                                target=sweep_worker, name='yumi-spare-wake-ear',
                                daemon=True)
                            sweep_thread.start()
                        except OSError as e:
                            log(f'spare wake ear would not start: {e}'[-160:])
                            sweep_mic, sweep_ring, sweep_q = None, None, None
                if oww_ear in ('auto', 'oww'):
                    ear_oww = oww_ear_start()
                    if oww_ear == 'oww' and ear_oww is None:
                        log('the trained ear is not here: wake will not hear the name')
                    elif ear_oww is not None:
                        log('the trained ear «Юми» is on duty: OpenWakeWord alone decides')
                sel = selectors.DefaultSelector()
                sel.register(proc.stdout, selectors.EVENT_READ)
                try:
                    # the stop ear: the small vosk reads the sound as it
                    # comes, so «стоп» works in every state (раздел 9 ТЗ) — the
                    # name decision never touches it
                    rec = KaldiRecognizer(self.model(lang, 'small'), RATE)
                    rec.SetWords(False)
                except Exception as e:      # noqa: BLE001 - no vosk: no stop channel
                    log('the stop ear will not start: ' + str(e)[-120:])
                    rec = None
                det = Detector()            # one detector for the whole window: its state lives
                                            # on between the chunks
                t0 = time.monotonic()
                heard = False               # at least one byte of sound has arrived
                last_chunk = t0             # when the recorder last gave a byte
                respawns = 0                # how many times the recorder restarted
                was_muted = False           # her voice was on the air when the last chunk came
                woken = False               # the name has passed by: LISTENING now
                fallback_wake = False       # the name came from vosk, not the trained ear
                wake_t = 0.0                # when the name was believed
                wake_score = 0.0            # the ear's best score of the wake
                voice_t0 = 0.0              # when a voice first came: the wake latency
                last_voice_t = 0.0          # wall clock of the last voiced chunk: the quiet
                                            # after the name is counted from here, not from
                                            # the detector's frame count (which freezes when
                                            # the tape runs dry)
                was_voiced = False          # a voice was on the last chunk
                phrase_ms = 0.0             # speech since the name: the phrase gathers
                heard_after = ''            # the old ear's words past the name (vosk fallback)
                vosk_said = []              # (time, words) of the stop ear's finals
                                            # of this window: the fallback's memory
                ear_stat = EarStat()        # the trained ear's hysteresis window
                utt = None                  # the phrase on tape, LISTENING only
                ear_note = [0.0]            # when the ear's last loud frame was noted
                cool_note = [False]         # the cooldown logged once a window, not a storm
                reject_until = [0.0]        # the same rejected sound must not ring again at once
                judge_note(f'WAKE open {secs:.0f} s (OpenWakeWord only)')
                # the live hearing: SLEEP publishes nothing, the name starts it.
                # The reader is opened lazily so a window that never wakes does
                # not load a streaming model for nothing.
                stream_on = bool(TUNE.get('stream', True)) and stt_stream is not None
                se = (stt_stream.resolve_engine(TUNE.get('stream_engine', 'auto'), engine)
                      if stream_on else 'vosk')
                gen = self.hearing_begin(se) if stream_on else 0
                last_pub = 0.0
                last_pub_text = ''
                live_off = False            # opening already failed once: do not retry

                def ensure_live():
                    """open the chosen live reader once, right after the name"""
                    nonlocal live, live_off
                    if not stream_on or live is not None or live_off:
                        return live
                    live = self._stream_open(se, lang, size, beam)
                    if live is None:
                        live_off = True     # no stream this window: vosk's draft stands
                    return live

                def read_and_confirm():
                    """read the phrase tape and check a medium-confidence name.
                    Returns the wake answer, or None when the moment was background
                    talk: the caller resets the ears and keeps listening in the same
                    window (no recorder restart, no fresh model load)."""
                    nonlocal utt, wake_pcm
                    said = utt.take() if utt is not None else b''
                    wake_pcm = said
                    window = said[:int(TUNE['wake_read_s'] * RATE * 2)]
                    text, ear = '', ''
                    if len(window) >= RATE // 2:      # under half a second is a breath
                        diag.event(arbitration='STT', reason='phrase_end', stt_start=True,
                                   judge_called=False, final_wake=False,
                                   **diag_base('LISTENING', voiced))
                        # a final that landed after the name read the same phrase:
                        # lend its spelling to whisper, never to the mind's prompt
                        hint = hotwords_text(
                            fresh_hotwords(vosk_said, wake_t, time.monotonic()),
                            TUNE.get('stt_hotwords', ''))
                        text, ear, tape_variants = self.read_tape(
                            window, lang, size, engine, beam, hint)
                        if text and ear == 'vosk' and fallback_route(text, hints) == 'ignore':
                            # the weakest ear read the background: an honest «не расслышала»
                            # (she asks what you wanted) beats a confident wrong command
                            judge_note(f'WAKE {ear} stays out ({text!r})')
                            text, ear = '', ''
                        diag.event(arbitration='STT', reason='stt_done', stt_text=text,
                                   stt_by=ear, judge_called=False, final_wake=False,
                                   **diag_base('LISTENING', voiced))
                    else:
                        tape_variants = []
                    vosk_alt = vosk_fallback() or ''
                    variants = []
                    if vosk_alt or vosk_said:
                        variants.append(('vosk', vosk_alt))
                    for eng, val in tape_variants:
                        name = eng
                        if eng == 'vosk' and any(e == 'vosk' for e, _ in variants):
                            name = 'vosk-tape'
                        variants.append((name, val))
                    if not text and heard_after and (fallback_wake or ear_oww is None):
                        # the wake came from the small ear's own words: the tape may be
                        # empty (the phrase ended before the wake) — its tail is the
                        # phrase, and fallback_route already let it through when it was
                        # not the trained ear that woke
                        text = heard_after
                        if not any(e == 'vosk' for e, _ in variants):
                            variants.append(('vosk', heard_after))
                        judge_note(f'WAKE vosk name tail ({text!r})')
                    # a vosk-only wake (no trained ear at all) already came from
                    # that ear's own name and a routed tail: it is trusted as the
                    # fallback it is, not re-judged by the tape
                    if not confirmed_wake(text, wake_score,
                                          fallback_wake or ear_oww is None,
                                          spellings, hints, ear):
                        diag.event(arbitration='REJECT', reason='unconfirmed',
                                   stt_text=text, stt_by=ear,
                                   wake_score=round(wake_score, 4),
                                   judge_called=False, final_wake=False,
                                   **diag_base('LISTENING', voiced))
                        judge_note(f'WAKE rejected (score={wake_score:.2f}, text={text!r})')
                        if tape_variants:
                            self.tap.note_variants(variants)
                        return None
                    return wake_result(text, 'phrase_after_name' if text else 'name_alone',
                                       wake_score,
                                       variants=variants if tape_variants else None,
                                       source=ear or se)

                def reset_candidate():
                    """forget the rejected moment and listen on: the ears start clean,
                    the ring and the stop ear's finals speak no more of that sound."""
                    nonlocal woken, fallback_wake, wake_t, wake_score, heard_after
                    nonlocal utt, det, phrase_ms, last_voice_t, voice_t0, was_voiced
                    nonlocal wake_pcm, live, last_pub_text
                    wake_pcm = b''
                    if live is not None:    # the live stream held the rejected words
                        try:
                            live.close()
                        except Exception:   # noqa: BLE001 - closing is best effort
                            pass
                        live = None
                    last_pub_text = ''
                    woken, fallback_wake = False, False
                    wake_t, wake_score, heard_after = 0.0, 0.0, ''
                    utt, det, phrase_ms = None, Detector(), 0.0
                    last_voice_t = voice_t0 = 0.0
                    was_voiced = False
                    vosk_said.clear()
                    del ring[:]
                    cool_note[0] = False
                    ear_stat.reset()
                    if ear_oww is not None:
                        oww_ear_score(ear_oww, b'', reset=True)
                    _last_wake[0] = time.monotonic()
                    reject_until[0] = time.monotonic() + TUNE['oww_reject_cooldown']
                    if stream_on:       # the rejected moment is not the phrase on screen
                        self.hearing_clear(gen)

                def finish_phrase():
                    """the phrase ended (or the window did): answer, or reject and
                    keep the same wake window alive."""
                    answer = read_and_confirm()
                    if answer is None:
                        reset_candidate()
                    return answer

                def wake_from_vosk(words, fallback=False, book=None, budget=1):
                    """the small ear's own reading of the name and the phrase: its
                    head comes off the ring, the rest is read by the phrase ear;
                    fallback says the trained ear missed the name (not the
                    wake_ear: vosk mode, where vosk is the only ear).
                    ``book``/``budget`` let a trained-ear window demand the exact
                    name from the settings instead of a fuzzy hear-say."""
                    nonlocal woken, fallback_wake, wake_t, wake_score, heard_after, utt, det, phrase_ms
                    tail, said = wake_at(words, book if book is not None else spellings, budget)
                    if tail is None:
                        return False
                    woken = True
                    ensure_live()          # the phrase after the name gets a live draft
                    fallback_wake = bool(fallback)
                    wake_t = time.monotonic()
                    wake_score = 0.0
                    _last_wake[0] = wake_t
                    heard_after = tail or ''
                    judge_note(f'WAKE vosk ({words!r})')
                    diag.event(arbitration='CANDIDATE', reason='vosk_name',
                               vosk_text=words, wake_candidate=True,
                               judge_called=False, final_wake=False,
                               **diag_base('LISTENING', voiced))
                    lead = int(TUNE['wake_lead_ms'] * RATE * 2 / 1000.0)
                    utt = Utterance()
                    utt.lead = bytearray(ring[-lead:]) if lead else bytearray()
                    utt.lead_max = max(utt.LEAD, len(utt.lead))
                    det = Detector()
                    phrase_ms = 0.0
                    return True

                def spare_ear(now):
                    """collect what the spare ear read from the raw mic. A stop
                    shout wins over everything, just as it does for Vosk — rnnoise
                    may eat the name and Vosk the command, but the raw tape still
                    holds «Юми, стоп». Otherwise a name at the head plus a wish
                    meant for her wakes her at once (the phrase is already read)."""
                    nonlocal woken, fallback_wake, wake_t, wake_score
                    nonlocal heard_after, utt
                    if not sweep_q or muted() or self.abort:
                        return None
                    try:
                        text, ear, variants = sweep_q.get_nowait()
                    except queue.Empty:
                        return None
                    if not text:
                        return None
                    # the 6 s slice can hold a whole sentence from the video,
                    # so only a stop and nothing else counts here — «твой стол
                    # на авито» must never cut the music
                    if stop_exact(text, spellings):
                        judge_note(f'STT sweep STOP ({text!r}) by={ear}')
                        return stop_result(text, 'LISTENING' if woken else 'SLEEP')
                    if woken:
                        return None
                    # The trained ear is the authority: when it is here, the
                    # spare ear may only act on a letter-for-letter name from
                    # the settings.  A fuzzy hear-say over a classroom recording
                    # read «эти» as «эми» and answered the room.
                    exact = ear_oww is not None
                    tail = stt_wake_tail(text, exact_spellings if exact else spellings,
                                         hints, exact=exact)
                    judge_note(f'STT sweep ({text!r}) tail={tail!r} by={ear}')
                    if tail is None:
                        return None
                    diag.event(arbitration='CANDIDATE', reason='stt_sweep',
                               stt_text=text, stt_by=ear, wake_candidate=True,
                               judge_called=False, final_wake=False,
                               **diag_base('LISTENING', voiced))
                    woken = True
                    ensure_live()          # the name passed: the live draft starts here
                    fallback_wake = True       # the trained ear missed it
                    wake_t = now
                    wake_score = 0.0
                    _last_wake[0] = now
                    heard_after = tail
                    utt = None                 # the whole phrase is already in `text`
                    return wake_result(tail, 'stt_sweep', 0.0, variants=variants,
                                       source=ear)

                while time.monotonic() - t0 < secs:
                    if self.abort:
                        break               # /stop, or a listen that needs the microphone
                    if not sel.select(0.5):
                        if not heard and time.monotonic() - t0 > 8:
                            raise RuntimeError(f'{name} gave no sound')
                        if woken:
                            now = time.monotonic()
                            verdict = after_name(phrase_ms,
                                                 now - max(last_voice_t, wake_t),
                                                 now - wake_t, TUNE['wake_listen'])
                            if verdict == 'greet':
                                # the name passed by, nothing followed it: her turn
                                # to greet — unless the small ear just finalised
                                # the phrase the name stood at the end of. A medium
                                # trained ear must be confirmed from the tape first.
                                answer = greet_or_fallback('name_alone')
                                if answer is not None:
                                    return answer
                                break   # the tape goes to confirmation below
                            if verdict in ('end', 'ceiling'):
                                if verdict == 'ceiling':
                                    judge_note('woken: listen ran out after %.1f s'
                                               % (now - wake_t))
                                answer = finish_phrase()
                                if answer is not None:
                                    return answer
                                continue    # background talk: the same window listens on
                        # the recorder went dumb mid-window (a source yanked away, a
                        # driver's sulks): the ears must not wait out the whole wake
                        # deaf — the recorder starts over, the stop ear and the
                        # detector with it, and whatever the gap tore goes
                        if heard and time.monotonic() - last_chunk > 6:
                            proc.terminate()
                            try:
                                proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                            respawns += 1
                            if respawns > 3:
                                raise RuntimeError(f'{name} keeps going dumb')
                            log(f'the microphone went dumb, {name} starts again ({respawns})')
                            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                                    stderr=subprocess.PIPE)
                            sel.register(proc.stdout, selectors.EVENT_READ)
                            last_chunk = time.monotonic()
                            if rec is not None:
                                rec = KaldiRecognizer(self.model(lang, 'small'), RATE)
                                rec.SetWords(False)
                            vosk_said.clear()   # the finals spoke of sound before the gap
                            det = Detector()
                            del ring[:]             # the gap tore the stream: a stitched
                                                    # phrase would read as a dream
                            if ear_oww is not None:
                                oww_ear_score(ear_oww, b'', reset=True)   # the ear forgets it too
                            ear_stat.reset()
                            utt = None
                            voice_t0 = 0.0
                            was_voiced = False
                            if live is not None:    # the gap tore the stream too
                                try:
                                    live.close()
                                except Exception:   # noqa: BLE001 - closing is best effort
                                    pass
                                live = None
                                last_pub_text = ''
                        continue
                    chunk = os.read(proc.stdout.fileno(), 4000)     # ~0.125 s of audio
                    last_chunk = time.monotonic()
                    if not chunk:
                        die, err = proc.poll(), ''
                        if die:
                            try:
                                err = ' ' + proc.stderr.read().decode(errors='replace')[-200:]
                            except OSError:
                                pass
                        if die not in (None, 0):
                            raise RuntimeError(f'{name} died ({die}){err}'.rstrip())
                        break               # the stream is over: what is on the tape stands
                    if sweep_proc is not None and sweep_ring is not None:
                        # the plain mic runs beside the denoised one; read it
                        # without blocking the wake loop, keep only its last
                        # six seconds for the spare phrase ear
                        try:
                            raw_chunk = os.read(sweep_proc.stdout.fileno(), 4000)
                        except (BlockingIOError, OSError):
                            raw_chunk = b''
                        if raw_chunk:
                            sweep_ring += raw_chunk
                            keep = int(WAKE_SWEEP_TAPE * RATE * 2)
                            if len(sweep_ring) > keep:
                                del sweep_ring[:-keep]
                    heard = True
                    voiced = det.feed(chunk)            # the voice detector follows the frames
                    if voiced:
                        last_voice_t = time.monotonic() # the quiet after the name is counted
                                                        # from the last voice, not from the
                                                        # frame counter (which stops at the
                                                        # end of the tape)
                    if voiced and not was_voiced and not voice_t0:
                        voice_t0 = time.monotonic()     # a voice began: the latency clock runs
                    was_voiced = voiced
                    if muted():
                        # she is speaking: the ears are shut to her own voice — the
                        # trained ear, the ring and the tape do not see it. But «стоп»
                        # must cut her off mid-word: the stop ear keeps running, and
                        # through the closed ears only a stop and nothing else counts
                        if rec is not None and rec.AcceptWaveform(chunk):
                            words = ' '.join(json.loads(
                                rec.FinalResult() or '{}').get('text', '').split())
                            if stop_exact(words, spellings):
                                return stop_result(words, 'SPEAKING')
                        was_muted = True
                        continue
                    if was_muted:               # the mute ran out mid-window: her voice
                        was_muted = False       # stays out of the stop ear, the ring,
                        if rec is not None:     # the detector and the ear's memory
                            rec = KaldiRecognizer(self.model(lang, 'small'), RATE)
                            rec.SetWords(False)
                        vosk_said.clear()       # the finals may have been her own voice
                        det = Detector()
                        del ring[:]             # the buffer held only her voice: it goes
                        if ear_oww is not None:
                            oww_ear_score(ear_oww, b'', reset=True)   # the ear forgets her voice too
                        ear_stat.reset()
                        utt = None
                        voice_t0 = 0.0
                        was_voiced = False
                        if live is not None:    # her own voice never entered the stream
                            try:
                                live.close()
                            except Exception:   # noqa: BLE001 - closing is best effort
                                pass
                            live = None
                            last_pub_text = ''
                    # the stop ear: «стоп» overrides everything, wake word or not —
                    # in SLEEP a stop word in the passing speech stops her (as it
                    # always did), in LISTENING only a phrase that is a stop and
                    # nothing else does («останови музыку» is a command: it goes
                    # to STT, not to the stop)
                    if rec is not None:
                        final = bool(rec.AcceptWaveform(chunk))
                        if final:
                            words = ' '.join(json.loads(
                                rec.FinalResult() or '{}').get('text', '').split())
                            if words and not woken:
                                # SLEEP: the tap's diary takes the passing phrases
                                # (the tap thread pauses while the wake owns the mic).
                                # LISTENING: the phrase after the name is read from
                                # the tape and noted once as the final wake result —
                                # logging the small ear's segments too would double it
                                self.tap.note(words)
                            if words:               # the small ear's readings stand by
                                vosk_said.append(   # when the big ear reads nothing
                                    (time.monotonic(), words))
                                del vosk_said[:-20]  # only the recent phrases stay
                        else:
                            words = json.loads(rec.PartialResult() or '{}').get('partial', '')
                        if stop_exact(words, spellings):
                            # only a finalised segment counts when she is all ears:
                            # the small ear writes «сто» for a half-heard song, and
                            # that must not cut the music. A real shout finalises
                            # quickly enough, and GigaAM hears it whole under music.
                            if not woken or final:
                                if woken and words:
                                    # the stop ear finalised a segment while we were
                                    # listening for a phrase: the early return skips
                                    # wake_result, so keep that segment in the diary
                                    self.tap.note(' '.join(words.split()))
                                return stop_result(words, 'LISTENING' if woken else 'SLEEP')
                        # «тише» / «громче» без имени: the same little ear, the same
                        # bypass as «стоп» — while she waits for her name the words
                        # turn the knob. Finals only: a partial re-heard frame after
                        # frame must not walk the loudness down ten at a time. Once
                        # she is all ears (woken) the phrase belongs to STT instead.
                        if final and words and not woken:
                            cmd = quick_volume(words, spellings)
                            if cmd and _quick_ready():
                                return quick_result(cmd, words)
                    else:
                        words = ''
                    # the ring: every chunk lands here (not only the loud
                    # ones — the phrase's head must be whole for STT)
                    ring += chunk
                    if len(ring) > RING_MAX:
                        del ring[:-RING_MAX]
                    if ear_tape is not None:
                        ear_tape += chunk
                    # the trained ear, SLEEP only: once the name is believed its
                    # work is done, the phrase is nobody's but the user's
                    if ear_oww is not None and not woken:
                        score = oww_ear_score(ear_oww, chunk)
                        if judge_log and score >= 0.1 and \
                                time.monotonic() - ear_note[0] > 0.5:
                            ear_note[0] = time.monotonic()
                            judge_note(f'EAR {score:.2f}')
                        stat = ear_stat.feed(score, time.monotonic())
                        if stat['active']:
                            # a rejected moment just passed: the same music must not
                            # be read over and over; a real name waits out this short
                            # quiet (oww_reject_cooldown)
                            if time.monotonic() < reject_until[0]:
                                pass
                            # a wake just handed over: the same name still ringing on
                            # the air must not wake her twice (cooldown, configurable)
                            elif time.monotonic() - _last_wake[0] < TUNE['oww_cooldown']:
                                if not cool_note[0]:
                                    cool_note[0] = True
                                    judge_note(f'WAKE held by cooldown (hi={stat["hi"]:.2f})')
                            elif oww_wake_decision(stat):
                                # the name is believed: OpenWakeWord alone decided
                                woken = True
                                ensure_live()      # the phrase after the name is streamed
                                fallback_wake = False
                                wake_t = time.monotonic()
                                wake_score = stat['hi']
                                _last_wake[0] = wake_t
                                judge_note(f'WAKE oww (hi={stat["hi"]:.2f}, '
                                           f'cur={stat["cur"]:.2f})')
                                diag.event(arbitration='CANDIDATE', reason='oww_stretch',
                                           wake_candidate=True,
                                           wake_score=round(stat['hi'], 4),
                                           judge_called=False, final_wake=False,
                                           **diag_base('LISTENING', voiced))
                                # the phrase's head comes off the ring: OpenWakeWord
                                # answers a frame or two INTO the name, the head must
                                # be on the tape when STT reads it
                                lead = int(TUNE['wake_lead_ms'] * RATE * 2 / 1000.0)
                                utt = Utterance()
                                utt.lead = bytearray(ring[-lead:]) if lead else bytearray()
                                utt.lead_max = max(utt.LEAD, len(utt.lead))
                                ear_stat.reset()    # the window starts over with her listening
                                det = Detector()    # the phrase's own count of speech and quiet
                                phrase_ms = 0.0
                    if ear_oww is not None and not woken and words:
                        # the trained ear missed the name, but the small one
                        # heard both it and a tail: a command, a phrase meant
                        # for her or a note may wake her; background talk is
                        # not addressed and stays a dream (yumi/addressing.py).
                        # With the trained ear present only its names from the
                        # settings count here: a learned one-letter hear-say
                        # turned ordinary words («ему», «вами») into the name.
                        tail, said = wake_at(words, exact_spellings, 0)
                        if tail is not None and fallback_route(tail, hints) != 'ignore':
                            wake_from_vosk(words, fallback=True,
                                           book=exact_spellings, budget=0)
                    elif ear_oww is None and not woken and words:
                        # no trained ear (wake_ear: vosk, or auto without the
                        # model): the name from vosk's own words, the way the ears
                        # worked before the trained one arrived — not deaf, as before
                        wake_from_vosk(words)
                    answer = spare_ear(time.monotonic())
                    if answer is not None:
                        return answer
                    if woken:
                        # LISTENING: the phrase after the name gathers on the tape,
                        # its end comes from the same VAD endpointing as ever — and
                        # from the one verdict that covers every shape of what may
                        # follow the name (the (0, 400) ms breath used to satisfy
                        # neither branch and the wake sat mute until the window died)
                        ensure_live()   # a reset may have dropped the stream; reopen
                        if utt is not None:
                            utt.feed(chunk, voiced)
                        if voiced:
                            phrase_ms += len(chunk) / (RATE * 2.0) * 1000.0
                        now = time.monotonic()
                        if live is not None:
                            try:
                                with self.mlock:      # the recognizer is called alone
                                    live.feed(chunk)
                            except Exception as e:    # noqa: BLE001 - a dead stream is no stream
                                log('the live stream stopped: ' + str(e)[-120:])
                                try:
                                    live.close()
                                except Exception:     # noqa: BLE001 - close is best effort
                                    pass
                                live = None
                                live_off = True    # do not hammer a broken stream
                        if stream_on and (
                                now - last_pub >= TUNE.get('partial_ms', 300) / 1000.0
                                or not last_pub_text):
                            last_pub = now
                            eng_text = ''
                            if live is not None:
                                try:
                                    with self.mlock:  # the spare ear may share the model
                                        eng_text = live.partial() or ''
                                except Exception:     # noqa: BLE001 - a dead stream is no draft
                                    eng_text = ''
                            pub = eng_text or words
                            src = se if eng_text else 'vosk'
                            if pub and pub != last_pub_text:
                                if self.hearing_set(gen, pub, src):
                                    last_pub_text = pub
                        verdict = after_name(phrase_ms, now - max(last_voice_t, wake_t),
                                             now - wake_t, TUNE['wake_listen'])
                        if verdict == 'end':
                            # the voice died down: the phrase is over — read it and
                            # confirm a medium name; background talk keeps listening
                            answer = finish_phrase()
                            if answer is not None:
                                return answer
                            continue
                        if verdict == 'greet':
                            # the name alone: her turn to greet, unless the small
                            # ear's fresh final holds the phrase; a medium ear is
                            # confirmed from the tape first
                            answer = greet_or_fallback('name_alone')
                            if answer is not None:
                                return answer
                            break       # the tape goes to confirmation below
                        if verdict == 'ceiling':
                            judge_note('woken: listen ran out after %.1f s'
                                       % (now - wake_t))
                            answer = finish_phrase()
                            if answer is not None:
                                return answer
                            break       # the window is over: no more listening to do
                if not woken:
                    diag.event(arbitration='TIMEOUT',
                               reason='aborted' if self.abort else 'no_wake',
                               judge_called=False, final_wake=False,
                               **diag_base('SLEEP', voiced))
                    if stream_on:
                        self.hearing_clear(gen)
                    return {'woke': False, 'text': None}
                # the name was heard and the window is over (a timeout or /stop):
                # read what the tape holds and let a medium name be confirmed.
                # The read is the same one the phrase-end path uses: the configured
                # ear first (Nemotron when the settings name it), whisper as its
                # fallback, the small ear last (раздел 7 ТЗ). The stop ear's passing
                # final is no longer the command: it read the air the whole time and
                # over music it reads the room better than the user («я ведь»,
                # «июне включи музыку»), so a wrong reading would reach the mind
                # instead of the right one (tmp/verdict.txt). Only a wake that came
                # from that ear keeps its tail: there the phrase was over before the
                # wake and the tape is empty, so those words are the phrase (and
                # fallback_route let them through already).
                answer = read_and_confirm()
                if answer is not None:
                    return answer
                if stream_on:
                    self.hearing_clear(gen)
                return {'woke': False, 'text': None}
            finally:
                if live is not None:
                    try:
                        live.close()
                    except Exception:       # noqa: BLE001 - closing is best effort
                        pass
                if diag_wav and ear_tape:
                    wake_feed_wav(ear_tape)     # what the ear heard, for the shelf
                fed = ear_oww.get('fed', 0) if ear_oww else 0
                read = ear_oww.get('read', 0) if ear_oww else 0
                judge_note(f'SUMMARY fed={fed} read={read}')
                if ear_oww is not None:         # the little ear stays warm for the next
                    oww_ear_release(ear_oww)    # wake: only its idle clock starts here
                if proc is not None:            # the recorder was born: it dies with the call
                    try:
                        proc.terminate()
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    except OSError:
                        pass
                    finally:
                        try:
                            proc.stdout.close()
                        except OSError:
                            pass
                        try:
                            proc.stderr.close()
                        except OSError:
                            pass
                sweep_stop.set()                # the spare ear's thread ends with the wake
                if sweep_proc is not None:      # the spare reader dies with the wake
                    try:
                        sweep_proc.terminate()
                        sweep_proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        sweep_proc.kill()
                        sweep_proc.wait()
                    except OSError:
                        pass
                    finally:
                        for stream in (sweep_proc.stdout, sweep_proc.stderr):
                            try:
                                stream.close()
                            except OSError:
                                pass
                self.busy = False
                self.kind = None

    def stop(self):
        self.abort = True


class Tap:
    """the ears' diary: while it is on, its own thread keeps a recorder on the same
    microphone the listens and wakes use (PipeWire reads a source twice with no fuss),
    writes the sound into wav files in TAP_DIR (a fresh one every TAP_SEGMENT) and the
    heard phrases into TAP_DIR/recogn.txt as «time - phrase». It never touches the
    listens' lock: she answers the mic button while the tape goes on."""

    def __init__(self, ears):
        self.ears = ears
        self.file_lock = threading.Lock()   # recogn.txt's writers, not the microphone's
        self.on = False
        self.gen = 0                    # bumped on every change: the running loop gives up
        self.lines = 0                  # how many lines recogn.txt holds right now
        self.want = {'mic': None, 'lang': 'ru', 'size': 'small'}

    def set(self, on, mic=None, lang='ru', size='small'):
        """the app's wish: the diary on or off (a new mic or model restarts the tape)"""
        want = {'mic': mic, 'lang': lang,
                'size': size if size in ('small', 'big') else 'small'}
        with self.file_lock:
            if bool(on) and self.on and self.want == want:
                return self.status()    # already taping exactly this: nothing to restart
            self.want, self.on = want, bool(on)
            self.gen += 1               # whatever runs now winds down
            if self.on:
                threading.Thread(target=self._work, args=(self.gen,), daemon=True).start()
            save_tap_state(self.on, want)
        return self.status()

    def status(self):
        return {'on': self.on, 'dir': str(TAP_DIR), **(self.want if self.on else {})}

    def note(self, text):
        """one phrase into recogn.txt («time - phrase»), from the tap's own loop or
        from the wake's: while the wake holds the microphone the tap pauses its own
        recognizer, and the wake's finished phrases stand in for the diary's (one
        vosk stream instead of two on the same sound); only the freshest TAP_LINES
        lines stay, the old ones are rolled off"""
        if not text:
            return
        self._write_line(tap_line(text))

    def note_variants(self, variants, now=None):
        """one recognition event with engine variants into recogn.txt.
        Only engines that actually participated should be included."""
        items = [(str(e or '').strip(), ' '.join(str(t or '').split()))
                 for e, t in (variants or ()) if str(e or '').strip()]
        if not items:
            return
        self._write_line(tap_variants_line(items, now=now))

    def _write_line(self, line):
        with self.file_lock:
            try:
                TAP_DIR.mkdir(parents=True, exist_ok=True)
                with open(TAP_DIR / 'recogn.txt', 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except OSError:
                return
            self.lines += 1
            if self.lines > TAP_LINES:
                self.lines = tap_roll(TAP_DIR / 'recogn.txt', self.lines)

    def _work(self, mygen):
        """keep a recorder on tape; if it dies on its own, it goes again after a pause"""
        while self.on and self.gen == mygen:
            mic = self.want['mic']      # the diary hears the plain mic, not the clean end:
                                        # the canceller stays with one reader, and her own
            name, cmd = recorder_cmd(mic)   # voice stays on the tape (it is a diary)
            if not name:
                log('tap: no parecord, pw-record or arecord for the microphone')
                return
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                log(f'tap: the microphone would not start ({e}), again in 3 s')
                time.sleep(3)
                continue
            try:
                self._follow(proc, mygen, name)
            finally:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                except OSError:
                    pass
                finally:
                    for f in (proc.stdout, proc.stderr):
                        try:
                            f.close()
                        except OSError:
                            pass
            if self.on and self.gen == mygen:
                log(f'tap: {name} stopped on its own, again in 2 s')
                time.sleep(2)

    def _prune(self, keep=TAP_KEEP):
        """the diary is a ring: only the newest segments stay on the shelf"""
        try:
            for old in sorted(TAP_DIR.glob('ears-*.wav'))[:-keep]:
                old.unlink()
        except OSError:
            pass

    def _follow(self, proc, mygen, name):
        """the tape: the sound goes into the wav files and into vosk as it comes"""
        from vosk import KaldiRecognizer
        import selectors
        model = self.ears.model(self.want['lang'], self.want['size'])   # a local ref: it
        TAP_DIR.mkdir(parents=True, exist_ok=True)                      # outlives the tap
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        rec = KaldiRecognizer(model, RATE)
        rec.SetWords(False)
        det = Detector()
        seg = {'wav': None, 't0': 0.0, 'bytes': 0}
        self.lines = 0                     # how many lines recogn.txt holds right now
        try:
            with open(TAP_DIR / 'recogn.txt', encoding='utf-8') as f:
                self.lines = sum(1 for _ in f)
        except OSError:
            pass

        def say(text):
            """one phrase into recogn.txt, «time - phrase»"""
            self.note(text)

        def put(chunk):
            """the sound into the segment file: a fresh wav every TAP_SEGMENT seconds
            or TAP_MAX_BYTES, whichever comes first; old segments go off the shelf"""
            if (not seg['wav'] or seg['bytes'] >= TAP_MAX_BYTES
                    or time.monotonic() - seg['t0'] > TAP_SEGMENT):
                if seg['wav']:
                    seg['wav'].close()
                seg['wav'] = wave.open(str(TAP_DIR / time.strftime('ears-%Y%m%d-%H%M%S.wav')),
                                       'wb')
                seg['wav'].setnchannels(1)
                seg['wav'].setsampwidth(2)
                seg['wav'].setframerate(RATE)
                seg['t0'], seg['bytes'] = time.monotonic(), 0
                self._prune()
            seg['wav'].writeframes(chunk)
            seg['bytes'] += len(chunk)

        try:
            while self.on and self.gen == mygen:
                if not sel.select(1.0):
                    continue
                chunk = os.read(proc.stdout.fileno(), 4000)     # ~0.125 s of audio
                if not chunk:
                    die = proc.poll()
                    if die not in (None, 0):
                        log(f'tap: {name} died ({die})')
                    break
                put(chunk)                          # the diary keeps the untouched sound
                if self.ears.busy and self.ears.kind == 'wake':
                    continue        # the wake's own recognizer reads the same sound: its
                                    # finished phrases stand in for the diary's words, and
                                    # one vosk stream burns CPU instead of two
                voiced = det.feed(chunk)            # the voice detector follows the frames
                if rec.AcceptWaveform(chunk):       # vosk heard the phrase end
                    say(json.loads(rec.FinalResult() or '{}').get('text', ''))
            say(json.loads(rec.FinalResult() or '{}').get('text', ''))
        finally:
            if seg['wav']:
                seg['wav'].close()


def download(zip_name, folder):
    """fetch and unpack a small model (~45 MB) from alphacephei.com, once per language"""
    HOME.mkdir(parents=True, exist_ok=True)
    url = f'https://alphacephei.com/vosk/models/{zip_name}.zip'
    log(f'downloading {zip_name} (~45 MB, once)...')
    tmp = HOME / (zip_name + '.part.zip')
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, 'wb') as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
    with zipfile.ZipFile(tmp) as z:
        z.extractall(HOME)
    tmp.unlink()
    if not (HOME / folder).exists():
        raise RuntimeError(f'{zip_name} did not unpack as expected')
    log(f'{zip_name} is in {HOME / folder}')


class Handler(BaseHTTPRequestHandler):
    ears = None

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == '/ping':
            refresh_tune()              # the panel's live dials, not the import-time ones
            return self._json({'ok': True, 'error': self.ears.error, 'version': VERSION,
                               'pid': os.getpid(),
                               'profile': ' '.join(sorted(MODELS)),
                               'recorder': recorder_cmd()[0],
                               'aec': bool(_echo['on']), 'tap': self.ears.tap.status(),
                               'mute': muted(), 'nemo': (NEMO_DIR / 'encoder.int8.onnx').exists(),
                               'gigaam': (HOME / 'gigaam' / 'full' / 'rnnt_encoder.onnx').exists(),
                               'downloading': self.ears.dl,
                               'tail': int(TUNE.get('tail_ms', VAD_TAIL)),
                               'early': bool(TUNE.get('early_read', True)),
                               'stream': bool(TUNE.get('stream', True)),
                               'stream_engine': str(TUNE.get('stream_engine', 'auto')),
                               'partial_ms': int(TUNE.get('partial_ms', 300))})
        if u.path == '/tap':
            # the ears' diary: /tap?on=1&lang=ru&size=small&mic=... starts it, on=0 stops,
            # a bare /tap just tells the state
            if q.get('on'):
                on = q['on'][0] not in ('', '0', 'false', 'no')
                mic = (q.get('mic') or [None])[0] or None
                lang = (q.get('lang') or ['ru'])[0]
                size = (q.get('size') or ['small'])[0]
                try:
                    st = self.ears.tap.set(on, mic=mic, lang=lang, size=size)
                except Exception as e:      # noqa: BLE001 - any failure is reported over HTTP
                    self.ears.error = str(e)
                    return self._json({'error': str(e)}, 500)
                return self._json({'ok': True, **st})
            return self._json({'ok': True, **self.ears.tap.status()})
        if u.path == '/mics':
            # the microphones this recorder can hear, for Settings → Her ears → Microphone
            return self._json({'ok': True, 'recorder': recorder_cmd()[0], 'mics': list_mics()})
        if u.path == '/speaker/status':
            try:
                from yumi import speaker as profiles, speaker_sherpa
                return self._json({
                    'ok': True, 'enabled': speaker_tune()['enabled'],
                    'profiles': [{'id': p['id'], 'label': p['label']}
                                 for p in profiles.list()],
                    'model': speaker_sherpa.model_info(),
                    'diag': profiles.diag(),
                })
            except Exception as e:          # noqa: BLE001 - a broken store must not kill /ping
                return self._json({'ok': False, 'error': str(e)[:200]})
        if u.path == '/mute':
            # her ears close for a while (system.play_file asks, while her own voice
            # plays): nothing she says reaches vosk or the judge until it runs out
            try:
                secs = min(60.0, max(0.0, float((q.get('secs') or ['5'])[0])))
            except ValueError:
                secs = 5.0
            if secs:
                mute_for(secs)
            return self._json({'ok': True, 'mute': muted()})
        if u.path == '/stop':
            self.ears.stop()
            return self._json({'ok': True})
        engine = (q.get('engine') or ['whisper'])[0] or 'whisper'
        try:
            beam = max(1, min(16, int((q.get('beam') or ['5'])[0])))
        except (TypeError, ValueError):
            beam = 5
        if u.path == '/wake':
            try:
                secs = min(300.0, max(5.0, float((q.get('secs') or ['20'])[0])))
            except ValueError:
                secs = 20.0
            lang = (q.get('lang') or ['ru'])[0]
            word = ' '.join((q.get('word') or ['юми'])[0].split()) or 'юми'
            size = (q.get('size') or ['small'])[0]
            mic = (q.get('mic') or [None])[0] or None
            sensitivity = (q.get('sensitivity') or ['normal'])[0]
            confirm = q.get('confirm') and q['confirm'][0] not in ('', '0', 'false', 'no')
            model_size = (q.get('model_size') or ['small'])[0]
            judge_log = q.get('judge_log') and q['judge_log'][0] not in ('', '0', 'false', 'no')
            diag = q.get('diag') and q['diag'][0] not in ('', '0', 'false', 'no')
            oww_ear = (q.get('oww_ear') or ['auto'])[0]
            try:
                hints = json.loads((q.get('hints') or ['[]'])[0])
            except (TypeError, ValueError):
                hints = []
            if not isinstance(hints, list):
                hints = []
            hints = [str(h) for h in hints if str(h).strip()][:64]
            refresh_tune()                  # the panel's dials are live, not a restart away
            try:
                res = self.ears.wake(lang, word, secs, size=size, mic=mic,
                                     sensitivity=sensitivity, confirm=confirm,
                                     model_size=model_size, judge_log=judge_log,
                                     engine=engine, oww_ear=oww_ear, diag=diag,
                                     hints=hints, beam=beam)
            except Exception as e:          # noqa: BLE001 - any failure is reported over HTTP
                self.ears.error = str(e)
                log(f'wake failed: {e}'[-300:])   # and into the daemon's diary, not just HTTP
                return self._json({'error': str(e)}, 500)
            answer = {'ok': True, 'woke': res['woke'], 'text': res.get('text'),
                      'alt': res.get('alt'),
                      'fallback': bool(res.get('fallback')),
                      'stop': bool(res.get('stop')),
                      'cmd': str(res.get('cmd') or '')}
            if 'speaker' in res:            # old clients ignore it
                answer['speaker'] = res['speaker']
            return self._json(answer)
        if u.path == '/hearing':
            # the live hearing: the partial text while the phrase is still being
            # said, and the final once it is over (one generation, one snapshot)
            return self._json({'ok': True, **self.ears.hearing_snapshot()})
        if u.path != '/listen':
            return self._json({'error': 'no such path'}, 404)
        refresh_tune()                  # a word hint changed in the panel is live too
        if self.ears.busy and self.ears.kind == 'wake':
            # the mic button was clicked while she was waiting for her name:
            # the wake-word wait gives the microphone up to this listen
            self.ears.abort = True
        try:
            secs = min(30.0, max(1.0, float((q.get('secs') or ['7'])[0])))
        except ValueError:
            secs = 7.0
        lang = (q.get('lang') or ['ru'])[0]
        size = (q.get('size') or ['small'])[0]
        mic = (q.get('mic') or [None])[0] or None
        join = q.get('join') and q['join'][0] in ('1', 'true', 'yes', 'on')
        try:
            res = self.ears.listen(lang, secs, quiet=min(6.0, secs), size=size, mic=mic,
                                   engine=engine, beam=beam, join=join)
        except Exception as e:          # noqa: BLE001 - any failure is reported over HTTP
            self.ears.error = str(e)
            return self._json({'error': str(e)}, 500)
        payload = {'ok': True, 'text': res['text'], 'vosk': res.get('vosk', '')}
        if 'speaker' in res:            # an old client just ignores the new field
            payload['speaker'] = res['speaker']
        self._json(payload)

    def _body(self):
        """One small JSON object from a local POST; bad bodies are empty objects."""
        try:
            size = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            return {}
        if size <= 0 or size > 65536:
            return {}
        try:
            data = json.loads(self.rfile.read(size).decode('utf-8'))
        except (OSError, UnicodeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_POST(self):
        """Voice-profile management; the daemon binds 127.0.0.1 only."""
        path = urllib.parse.urlparse(self.path).path
        if path not in ('/speaker/enroll', '/speaker/test',
                        '/speaker/rename', '/speaker/delete', '/speaker/update'):
            return self._json({'error': 'no such path'}, 404)
        body = self._body()
        try:
            from yumi import speaker as profiles, speaker_sherpa
        except ImportError:
            return self._json({'ok': False, 'error': 'no speaker module'})
        if path in ('/speaker/enroll', '/speaker/test'):
            if not speaker_sherpa.available():
                return self._json({'ok': False, 'error': speaker_sherpa.model_info().get('error')
                                   or 'speaker model is not available'})
            secs = body.get('secs', 4.0)
            try:
                secs = min(20.0, max(2.0, float(secs)))
            except (TypeError, ValueError):
                secs = 4.0
            lang = str(body.get('lang') or 'ru')[:8]
            field, error, vec, text = speaker_record(secs=secs, lang=lang)
            if error:
                return self._json({'ok': False, 'error': error, 'speaker': field, 'text': text})
            if path == '/speaker/enroll':
                info = body.get('info') if isinstance(body.get('info'), dict) else None
                label = body.get('label')
                if isinstance(info, dict) and not label:
                    label = info.get('name')
                before_ids = {p['id'] for p in profiles.list()}
                pid = profiles.enroll(vec, label=label, source='manual', info=info)
                profile = profiles.profile(pid) if pid else None
                created = bool(pid) and pid not in before_ids
                return self._json({'ok': bool(pid), 'id': pid, 'text': text, 'created': created,
                                   'profile': profile, 'profiles': profiles.list()})
            return self._json({'ok': True, 'speaker': field, 'id': field['id'], 'text': text})
        pid = str(body.get('id') or '')
        if path == '/speaker/rename':
            info = body.get('info') if isinstance(body.get('info'), dict) else None
            label = body.get('label')
            ok = profiles.update_info(pid, info or {}, label=label) if (info or label) else profiles.rename(pid, label)
        elif path == '/speaker/update':
            info = body.get('info') if isinstance(body.get('info'), dict) else {}
            label = body.get('label')
            ok = profiles.update_info(pid, info, label=label)
        else:
            ok = profiles.delete(pid)
        profile = profiles.profile(pid) if pid else None
        return self._json({'ok': bool(ok), 'profile': profile, 'profiles': profiles.list()})

    def log_message(self, *_a):         # the log stays for real problems
        pass


def read_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None


def write_state(port, pid=None):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    # pid of the daemon that serves this port, not of whoever happens to write the file:
    # a false pid here makes the stale twin unkillable (ears.py would shoot a corpse)
    STATE.write_text(json.dumps({'port': port, 'pid': pid if pid else os.getpid(),
                                 'version': VERSION}))


def tap_line(text, now=None):
    """one line of recogn.txt: «time - phrase»"""
    stamp = time.strftime('%H:%M:%S', time.localtime(now if now is not None else time.time()))
    return f'{stamp} - {text}'


def tap_variants_line(variants, now=None):
    """one line of recogn.txt with engine variants: only engines that actually ran.
    variants: iterable of (engine, text), in participation order."""
    stamp = time.strftime('%H:%M:%S', time.localtime(now if now is not None else time.time()))
    parts = [stamp]
    for engine, text in variants or ():
        name = str(engine or '').strip() or 'engine'
        heard = ' '.join(str(text or '').split())
        parts.append(f'{name}: {heard or "—"}')
    return ' | '.join(parts)


def tap_roll(path, lines):
    """recogn.txt is rewritten without its oldest lines, the freshest TAP_LINES stay;
    the line count after the roll comes back (the old one when the file would not move)"""
    try:
        with open(path, encoding='utf-8') as f:
            keep = f.readlines()[-TAP_LINES:]
        with open(path, 'w', encoding='utf-8') as f:
            f.writelines(keep)
        return len(keep)
    except OSError:
        return lines


def save_tap_state(on, want=None):
    """the diary's wish across the daemon's restarts: it resumes tapping by itself"""
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        (STATE.parent / 'tap.json').write_text(
            json.dumps({'on': bool(on), 'want': want or {}}, ensure_ascii=False))
    except OSError:
        pass


def load_tap_state():
    """what the diary was asked last, or None when it was off (or was never asked)"""
    try:
        d = json.loads((STATE.parent / 'tap.json').read_text())
    except (OSError, ValueError):
        return None
    if not (isinstance(d, dict) and d.get('on')):
        return None
    w = d.get('want') or {}
    return {'mic': w.get('mic'), 'lang': w.get('lang') or 'ru',
            'size': w.get('size') if w.get('size') in ('small', 'big') else 'small'}


def ping_info(port, timeout=0.5):
    """the twin's /ping dict, or None when nobody answers there"""
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=timeout) as r:
            d = json.loads(r.read().decode())
            return d if d.get('ok') else None
    except (OSError, ValueError):
        return None


def try_forget(port):
    """remove the port file only if it is still ours"""
    try:
        info = read_state()
        if info and info.get('port') == port:
            STATE.unlink()
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser(description="Yumi's ears: a local Vosk over the microphone, HTTP")
    ap.add_argument('--port', type=int, default=8766)
    args = ap.parse_args()

    try:
        import vosk                     # noqa: F401 - the reason tools/stt_setup.sh exists
    except ImportError:
        sys.stderr.write('yumi-stt: no vosk here (run tools/stt_setup.sh)\n')
        sys.exit(1)

    Handler.ears = Ears()
    resumed = load_tap_state()
    if resumed:                         # the diary keeps taping across the daemon's restarts
        Handler.ears.tap.set(True, **resumed)
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    except OSError:                     # the port is taken: a twin may already be there
        for _ in range(15):             # 3 s: the winner writes its state at once, and a stale
            info = read_state()         # version (one ears.py is about to kill) frees the port
            twin = ping_info(info.get('port')) if info else None
            if twin and twin.get('version') == VERSION:
                # the twin on the port stays the daemon: the state file keeps ITS pid,
                # not ours — a false pid would make it unkillable when the code moves on
                write_state(info['port'], twin.get('pid') or info.get('pid'))
                log(f'already running on port {info["port"]}')
                return
            try:
                server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
                break
            except OSError:
                time.sleep(0.2)
        else:
            # nobody answers and the port does not free: it belongs to someone else.
            # A second daemon on a random port would be an orphan nobody ever shuts
            # down (gigabytes of models burning forever), so there is no second daemon.
            log(f'port {args.port} is held and no twin of mine answers there — I quit')
            sys.exit(1)
    port = server.server_address[1]
    write_state(port)
    atexit.register(try_forget, port)
    atexit.register(oww_ear_shutdown)        # the warm ear must not outlive the daemon
    threading.Thread(target=oww_ear_watch, name='yumi-oww-warm', daemon=True).start()
    signal.signal(signal.SIGTERM, goodbye)   # a SIGTERM leaves through atexit: the port file is forgotten
    log(f'listening on 127.0.0.1:{port}')
    server.serve_forever()


def goodbye(*_):
    raise SystemExit(0)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
