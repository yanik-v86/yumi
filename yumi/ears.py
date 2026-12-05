"""Her ears: local faster-whisper reads the phrases, local Vosk hears their ends (no GTK here).

tools/stt_setup.sh puts a venv with vosk and faster-whisper into ~/.local/share/yumi/stt. The
first time she listens, this starts yumi/stt_daemon.py with that Python and keeps it warm; the
small Russian vosk model (~45 MB) and the small whisper model (~460 MB) are downloaded once on
the first listens. listen() returns the heard
text, '' when there was silence, and None when the ears cannot work at all (no vosk, no
microphone tool).
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config
from .stt_daemon import VERSION      # a running daemon older than this gets restarted

PY = Path(os.environ.get('YUMI_STT_PY') or Path.home() / '.local/share/yumi/stt/bin/python')
DAEMON = Path(__file__).resolve().parent / 'stt_daemon.py'
DIR = config.CACHE_DIR / 'stt'
STATE = DIR / 'port.json'
LOG = config.STATE_DIR / 'stt.log'      # what the daemon printed, for the troubleshooting
_sys_py_ok = None
_spawn_lock = threading.Lock()          # ears start from several threads: one daemon at a time
_proc = None          # the daemon this Yumi started (an adopted one is stopped by its pid)
_shutting_down = False # close() already said goodbye: no thread may start the daemon again


def close():
    """stop the STT daemon — Yumi's own child or an adopted one — and forbid new
    starts (a listening thread may still be running); safe to call more than once"""
    global _proc, _shutting_down
    _shutting_down = True
    p, _proc = _proc, None
    if p:
        try:
            p.terminate()               # our own child: the direct handle is the surest way
        except (OSError, AttributeError):
            pass
    pid = _file_pid()                   # the child died at once — or it was an adopted one
    if pid and p is None:
        try:
            os.kill(pid, signal.SIGTERM)
        except (OSError, TypeError):
            pass
    for _ in range(10):                 # 2 s: SIGTERM ends it at once; SIGKILL is for the stuck
        if pid is None or not _is_daemon(pid):
            return
        time.sleep(0.2)
    try:
        os.kill(pid, signal.SIGKILL)
    except (OSError, TypeError):
        pass


def _is_daemon(pid):
    """true when this pid really is our daemon's process: a recycled pid must never be signalled"""
    try:
        with open(f'/proc/{pid}/cmdline', 'rb') as f:
            return DAEMON.name in f.read().decode(errors='replace')
    except OSError:
        return False


def _file_pid():
    """the running daemon's pid: the port file's word first, then a scan of /proc
    (an old port file has no pid at all, yet the daemon may still be there)"""
    try:
        pid = json.loads(STATE.read_text()).get('pid')
    except (OSError, ValueError, AttributeError):
        pid = None
    if isinstance(pid, int) and _is_daemon(pid):
        return pid
    for name in os.listdir('/proc'):
        if name.isdigit() and _is_daemon(int(name)):
            return int(name)
    return None


def _ping(port, timeout=0.4):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=timeout) as r:
            info = json.loads(r.read().decode())
            return info if info.get('ok') else None
    except (OSError, ValueError):
        return None


def _state():
    """the running daemon's info, or None; a stale one (older code) is killed here"""
    try:
        info = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None
    port = info.get('port')
    ping = _ping(port) if port else None
    if not ping:
        return None
    if ping.get('pid') and ping.get('pid') != info.get('pid'):
        # the state file lied about the pid (an old adoption used to write the
        # wrong one, and a false pid made the stale twin unkillable): fix it here
        try:
            STATE.write_text(json.dumps({'port': port, 'pid': ping['pid'],
                                         'version': ping.get('version')}))
        except OSError:
            pass
    if ping.get('version') != VERSION:  # an older twin: its code predates this ears.py
        pid = ping.get('pid') or info.get('pid')
        try:
            os.kill(pid, signal.SIGTERM)
        except (OSError, TypeError, ProcessLookupError):
            pass
        for _ in range(15):             # 3 s: it must be dead and off the port before a
            if not _ping(port):         # fresh one starts, or the two will fight over
                break                   # the port and the loser ends up on a random one
            time.sleep(0.2)
        else:
            try:                        # stuck in teardown: no more mr. nice signal
                os.kill(pid, signal.SIGKILL)
            except (OSError, TypeError, ProcessLookupError):
                pass
            time.sleep(0.5)
        try:
            STATE.unlink()
        except OSError:
            pass
        return None
    return {'port': port, 'downloading': ping.get('downloading') or None}


def downloading():
    """what the ears daemon fetches this second (a name like «vosk ru (~45 MB)»),
    '' when it runs but fetches nothing, None when it is not running at all"""
    st = _state()
    if not st:
        return None
    return st.get('downloading') or ''


def _python():
    """the venv's Python if it is there, else the system one if it can run the daemon"""
    global _sys_py_ok
    if PY.exists():
        return PY
    if _sys_py_ok is None:
        try:
            _sys_py_ok = subprocess.run(
                [sys.executable, '-c', 'import vosk'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except OSError:
            _sys_py_ok = False
    return sys.executable if _sys_py_ok else None


def _ensure():
    """the running daemon's port, starting it if needed; None if it cannot be"""
    if _shutting_down:                  # she is leaving: no new daemon rises behind her
        return None
    DIR.mkdir(parents=True, exist_ok=True)
    info = _state()
    if info:
        return info
    with _spawn_lock:           # a race here spawns twin daemons: two vosks, two recorders
        global _proc
        if _shutting_down:              # close() happened while we waited for the lock
            return None
        info = _state()
        if info:
            return info         # the other thread won the start: its daemon is good enough
        py = _python()
        if not py:
            return None
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            log = open(LOG, 'ab')           # the daemon's prints live here, for the troubleshooting
            _proc = subprocess.Popen([str(py), str(DAEMON)], start_new_session=True,
                                     stdout=log, stderr=log)
        except OSError:
            _proc = None
            return None
        if _shutting_down:                  # close() ran while the daemon was being born
            try:
                _proc.terminate()
            except OSError:
                pass
            return None
        for _ in range(50):                 # 10 s: importing vosk is quick, the first model download is not
            info = _state()
            if info:
                return info
            time.sleep(0.2)
        return None


def mics():
    """the microphones the ears can hear: [{'name': ..., 'label': ...}], [] when none or no ears"""
    info = _ensure()
    if not info:
        return []
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/mics", timeout=5) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return []
    return data.get('mics') if isinstance(data.get('mics'), list) else []


def hearing(port=None):
    """the words the ears are reading right now: the daemon's /hearing snapshot
    {'ok', 'gen', 'text', 'final', 'engine', 'source', 'at'}, or None when the
    daemon is away or the answer is unreadable.  ``port`` skips the state ping
    for a caller that already has the running daemon's info."""
    if port is None:
        info = _ensure()
        if not info:
            return None
        port = info.get('port')
    if not port:
        return None
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/hearing', timeout=1.5) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _start_watch(info, on_partial):
    """a daemon thread that feeds the streamed partials while /listen or /wake blocks.

    Returns ``(stop_event, thread)``; the loop ends within one /hearing timeout
    after the event is set.  Partials are a display: a gone daemon, a broken
    answer or a callback that raises is swallowed, and the authoritative text
    still comes from the blocking call's own answer.
    """
    stop = threading.Event()
    if not info or not on_partial:
        return stop, None
    port = info.get('port')

    def watch():
        last = None
        while not stop.wait(0.12):      # ~8 polls a second: no partial slips by
            try:
                snap = hearing(port)
            except Exception:           # noqa: BLE001 - the ears are away, not a crash
                snap = None
            if snap is None or stop.is_set():
                continue
            key = (snap.get('gen'), str(snap.get('text') or ''),
                   bool(snap.get('final')))
            if key == last:
                continue
            last = key
            thread.last_gen = snap.get('gen')   # the final callback keeps the same gen
            try:
                on_partial(snap)
            except Exception:           # noqa: BLE001 - a display must not kill the ear
                pass

    thread = threading.Thread(target=watch, daemon=True)
    thread.last_gen = None
    thread.start()
    return stop, thread


def _stop_watch(watch, timeout=2.0):
    """end the poller and wait a bounded moment for its in-flight /hearing."""
    if not watch:
        return
    stop, thread = watch
    stop.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout)


def _finish_watch(watch, on_partial, text, data, engine):
    """one last partial with the authoritative text the blocking call returned."""
    if not on_partial:
        return
    gen = getattr(watch[1], 'last_gen', None) if watch else None
    if gen is None and isinstance(data, dict):
        gen = data.get('gen')
    try:
        on_partial({'gen': 0 if gen is None else gen, 'text': str(text or ''),
                    'final': True, 'engine': engine or '', 'source': ''})
    except Exception:                   # noqa: BLE001 - display only
        pass


def listen(lang='ru', secs=7, size='small', mic=None, engine=None, beam=5, join=False,
           on_partial=None, partial_ms=300):
    """hear one phrase: {'text': the words whisper read, 'vosk': the words vosk read,
    'speaker': optional {status,id,score,quality,ms,joined_id}} ('' for silence, None
    when the ears are not set up). ``join=1`` lets an addressed newcomer enroll.
    An older daemon simply has no speaker field, which is fine.  ``on_partial``
    gets streamed /hearing snapshots (and one final one with the real text);
    ``partial_ms`` is the cadence the daemon was asked to produce them at."""
    info = _ensure()
    if not info:
        return None
    q = {'lang': lang, 'secs': round(secs, 1), 'size': size, 'beam': beam}
    if engine and engine != 'whisper':
        q['engine'] = engine
    if mic:
        q['mic'] = mic
    if join:
        q['join'] = 1
    url = f"http://127.0.0.1:{info['port']}/listen?" + urllib.parse.urlencode(q)
    watch = _start_watch(info, on_partial)
    try:
        try:
            # the first listen may download the model (~45 MB), hence the generous timeout
            with urllib.request.urlopen(url, timeout=max(300, secs + 10)) as r:
                data = json.loads(r.read().decode())
        except (urllib.error.URLError, OSError, ValueError):
            return None
    finally:
        _stop_watch(watch)
    if 'error' in data:
        return None
    out = {'text': str(data.get('text') or ''), 'vosk': str(data.get('vosk') or '')}
    if isinstance(data.get('speaker'), dict):
        out['speaker'] = data['speaker']
    _finish_watch(watch, on_partial, out['text'], data, engine)
    return out


def wake(lang='ru', word='юми', secs=20, size='small', mic=None,
         sensitivity='normal', confirm=True, model_size=None, judge_log=False, engine=None,
         oww_ear=None, hints=None, beam=5, on_partial=None, partial_ms=300):
    """wait for the wake word (say «Юми» and she is all ears): a dict
    {'woke': bool, 'text': what came after the word, '' when it was said alone,
     'alt': what the stop ear read around the name — the other reading,
     'fallback': the name came from vosk rather than the trained ear,
     'stop': the stop word was heard without a name,
     'cmd': 'volume_down'/'volume_up' — «тише»/«громче» without a name,
     'verdict': {'matched', 'reason', 'fallback'}},
    or None when the ears cannot work at all. A manual listen takes the mic over.
    hints are the user's own phrases/keywords from actions.json: the fallback
    router uses them to know a custom button's wish.  ``on_partial``/``partial_ms``
    work as in listen(): streamed snapshots while this long window is open."""
    info = _ensure()
    if not info:
        return None
    q = {'lang': lang, 'word': word, 'secs': round(secs, 1), 'size': size,
         'sensitivity': sensitivity, 'confirm': '1' if confirm else '0',
         'judge_log': '1' if judge_log else '0', 'beam': beam}
    if engine and engine != 'whisper':
        q['engine'] = engine
    if model_size:
        q['model_size'] = model_size
    if oww_ear:
        q['oww_ear'] = oww_ear
    if mic:
        q['mic'] = mic
    if hints:
        q['hints'] = json.dumps([str(h) for h in hints if str(h).strip()][:64],
                                ensure_ascii=False)
    url = f"http://127.0.0.1:{info['port']}/wake?" + urllib.parse.urlencode(q)
    watch = _start_watch(info, on_partial)
    try:
        try:
            with urllib.request.urlopen(url, timeout=max(300, secs + 10)) as r:
                data = json.loads(r.read().decode())
        except (urllib.error.URLError, OSError, ValueError):
            return None
    finally:
        _stop_watch(watch)
    verdict = data.get('verdict') if isinstance(data.get('verdict'), dict) else None
    if verdict is None:                 # an older daemon: build a small verdict here
        verdict = {
            'matched': bool(data.get('woke')),
            'reason': ('stop_command' if data.get('stop')
                       else 'volume_command' if data.get('cmd')
                       else 'matched' if data.get('woke') else 'no wake in this window'),
            'fallback': bool(data.get('fallback')),
        }
    out = {'woke': bool(data.get('woke')), 'text': str(data.get('text') or ''),
           'alt': str(data.get('alt') or ''),
           'fallback': bool(data.get('fallback')),
           'stop': bool(data.get('stop')), 'cmd': str(data.get('cmd') or ''),
           'verdict': verdict}
    if isinstance(data.get('speaker'), dict):
        out['speaker'] = data['speaker']
    _finish_watch(watch, on_partial, out['text'], data, engine)
    return out


def speaker_request(route, payload=None):
    """The local /speaker/* routes: a dict, or {'ok': False, 'error': ...} when
    the daemon is away (the panel shows the error instead of crashing)."""
    info = _ensure()
    if not info:
        return {'ok': False, 'error': 'the ears are not available'}
    url = f"http://127.0.0.1:{info['port']}/speaker/{route}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method='POST' if data is not None else 'GET',
                                 headers={'Content-Type': 'application/json'} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            result = json.loads(r.read().decode())
        return result if isinstance(result, dict) else {'ok': False, 'error': 'bad answer'}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {'ok': False, 'error': str(exc)[:160]}


def speaker_status():
    return speaker_request('status')


def speaker_enroll(label=None, info=None, secs=None, lang=None):
    payload = {}
    if label:
        payload['label'] = str(label)[:64]
    if isinstance(info, dict) and info:
        payload['info'] = info
    if secs is not None:
        try:
            payload['secs'] = float(secs)
        except (TypeError, ValueError):
            pass
    if lang:
        payload['lang'] = str(lang)[:8]
    return speaker_request('enroll', payload)


def speaker_test():
    return speaker_request('test', {})


def speaker_rename(pid, label):
    return speaker_request('rename', {'id': str(pid), 'label': str(label)})


def speaker_update(pid, label=None, info=None):
    payload = {'id': str(pid)}
    if label:
        payload['label'] = str(label)[:64]
    if isinstance(info, dict) and info:
        payload['info'] = info
    return speaker_request('update', payload)


def speaker_delete(pid):
    return speaker_request('delete', {'id': str(pid)})


def tap(on, lang='ru', size='small', mic=None):
    """the ears' diary: everything the microphone hears goes to /tmp/yumi — the sound
    into ears-*.wav and the heard words into recogn.txt («time - phrase»), in the
    daemon's own thread; True/False when the daemon answered, None when it is away"""
    info = _ensure() if on else _state()    # off needs no daemon: the wish is on disk
    if not info:
        if on:
            return None
        try:
            DIR.mkdir(parents=True, exist_ok=True)
            (DIR / 'tap.json').write_text(json.dumps({'on': False, 'want': {}}))
        except OSError:
            pass
        return False
    q = {'on': 1 if on else 0, 'lang': lang, 'size': size}
    if mic:
        q['mic'] = mic
    url = f"http://127.0.0.1:{info['port']}/tap?" + urllib.parse.urlencode(q)
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return bool(data.get('on'))


def stop():
    """one more click on her mic button: she stops waiting for the phrase"""
    info = _state()
    if info:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/stop", timeout=1)
        except (urllib.error.URLError, OSError):
            pass


def mute(secs=6.0):
    """the ears close for this many seconds: her own voice is playing, so she must
    not hear herself (no canceller needed); best effort — the ears being away is fine"""
    info = _state()
    if not info:
        return
    try:
        urllib.request.urlopen(
            f"http://127.0.0.1:{info['port']}/mute?secs={round(float(secs), 1)}", timeout=1)
    except (urllib.error.URLError, OSError):
        pass


def unmute():
    """the ears open again: her voice stopped early (a click, a «стоп») and the mute
    the sound scheduled must not keep them shut any longer (best effort)"""
    info = _state()
    if not info:
        return
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/mute?secs=0", timeout=1)
    except (urllib.error.URLError, OSError):
        pass
