"""Music player integration for Yumi.

Features:
- MPD (Music Player Daemon) integration via mpc command
- playerctl for MPRIS-compatible players (vlc, spotify, brave, etc.)
- "СТОП" (STOP) keyword to stop all playback
- Music library in the user's music folder (~/Музыка, resolved through xdg-user-dir)
- Hotkey support: next, previous, play/pause

Dependencies: mpc (for MPD), playerctl (for MPRIS players)
Optional: mpd for playing her own library
"""

import json
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

ENV = dict(os.environ)
ENV.pop('WAYLAND_SOCKET', None)


def _xdg_music_dir():
    """the user's music folder: xdg-user-dir, then the env, user-dirs.dirs, then the usual names"""
    home = Path.home()
    try:
        d = subprocess.run(['xdg-user-dir', 'MUSIC'],
                           capture_output=True, text=True, timeout=3)
        if d.returncode == 0:
            p = Path(d.stdout.strip())
            if p.is_dir() and p != home:
                return p
    except (OSError, subprocess.SubprocessError):
        pass

    candidates = []
    if os.environ.get('XDG_MUSIC_DIR'):
        candidates.append(Path(os.environ['XDG_MUSIC_DIR']))
    cfg = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config') / 'user-dirs.dirs'
    try:
        for line in cfg.read_text(encoding='utf-8', errors='replace').splitlines():
            line = line.strip()
            if line.startswith('XDG_MUSIC_DIR'):
                value = line.split('=', 1)[1].strip().strip('"')
                candidates.append(Path(value.replace('$HOME', str(home)).replace('${HOME}', str(home))))
                break
    except OSError:
        pass
    candidates += [home / 'Музыка', home / 'Music']   # localized systems rarely export the env
    for p in candidates:
        p = Path(os.path.expandvars(str(p))) if '$' in str(p) else p
        if p.is_dir() and p != home:
            return p
    return home / 'Music'


# Music directory - the user's music folder itself
_MUSIC_DIR = _xdg_music_dir()

# Track running processes
_running_processes = {'mpd': None, 'player': None}
_stop_event = threading.Event()

# what was sounding when «стоп» cut her off, so «юми, продолжи» brings that very
# track back instead of dealing a fresh random hand (see resume_music below)
_resume = {'mode': None, 'value': None}   # mode: mpd_file | tracks | file | dir | player


def _remember(mode, value):
    """keep the last thing that made sound — the memory survives «стоп»"""
    _resume['mode'] = mode
    _resume['value'] = value


def resume_available():
    """is there something to continue? asked by the panel and by the status"""
    return bool(_resume.get('mode')) or bool(_player_status()) or bool(get_mpd_status())

# the player the words answer to right now (the queue decides: Jellyfin
# streams and her folders sound on her mpd, the server's paths on the
# server's) and the mpd named by music_server, the middle of the chain
_MPDA = {'env': None}
_SERVER = {'env': None}
_STREAM = {'url': ''}   # the server's httpd stream the sound comes home by


def apply_settings(settings):
    """the middle of the chain, from her settings: 'music_server' names a
    remote mpd as 'password@host:port' — its library answers when Jellyfin
    sleeps, the songs play on the server and come home through the httpd
    stream 'music_stream' names (empty means the sound stays on the server)"""
    srv = str((settings or {}).get('music_server') or '').strip()
    _STREAM['url'] = str((settings or {}).get('music_stream') or '').strip()
    if not srv:
        _SERVER['env'] = None
        return
    host, _, port = srv.partition(':')
    pw, _, h = host.partition('@')
    env = dict(ENV)
    env['MPD_HOST'] = f'{pw}@{h}' if pw else h
    if port:
        env['MPD_PORT'] = port.strip()
    _SERVER['env'] = env


def get_music_dir():
    """Return the Yumi music directory path."""
    return _MUSIC_DIR


def _mpc(*args, timeout=1, mpd_env=None):
    """one mpc command: a CompletedProcess, or None when mpc/mpd are away
    (the address it knocks at is _MPDA — whoever plays now — or mpd_env when
    an exact player is named: her own one for the stream, the server's
    otherwise)"""
    if not shutil.which('mpc'):
        return None
    try:
        return subprocess.run(['mpc', *args], capture_output=True, text=True,
                              timeout=timeout,
                              env=mpd_env if mpd_env is not None
                              else (_MPDA['env'] or ENV))
    except (OSError, subprocess.SubprocessError):
        return None


def _playerctl(*args, timeout=1):
    """one playerctl command: a CompletedProcess, or None when playerctl is away"""
    if not shutil.which('playerctl'):
        return None
    try:
        return subprocess.run(['playerctl', *args], capture_output=True, text=True,
                              timeout=timeout, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return None


def get_mpd_status():
    """Get MPD status via mpc, or None when mpd does not answer."""
    r = _mpc('status')
    if r is not None and r.returncode == 0 and r.stdout.strip():
        return r.stdout
    return None


def is_mpd_playing():
    """Check if MPD is currently playing."""
    status = get_mpd_status()
    if status is None:
        return False
    return 'playing' in status.lower()


def _mpd_ready():
    return get_mpd_status() is not None


def _ensure_mpd():
    """start the user's mpd when it is installed but quiet; True when it answers
    (on the server there is nobody to start: it either answers or not)"""
    if _mpd_ready() or _MPDA['env']:
        return _mpd_ready()
    if not shutil.which('mpd'):
        return False
    try:
        proc = subprocess.Popen(['mpd'], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=ENV,
                                start_new_session=True)
        _running_processes['mpd'] = proc.pid
    except (OSError, subprocess.SubprocessError):
        pass
    time.sleep(0.4)                    # the daemon takes a moment to open its port
    return _mpd_ready()


def _ensure_local():
    """her own mpd up for the stream home, whoever the session points at"""
    saved = _MPDA['env']
    _MPDA['env'] = None
    ok = _ensure_mpd()
    _MPDA['env'] = saved
    return ok


def _players():
    """names of the MPRIS players around, or '' when playerctl is away"""
    r = _playerctl('-l')
    return r.stdout.strip() if r is not None and r.returncode == 0 else ''


def _player_status():
    """the active player's state: 'Playing', 'Paused', 'Stopped', or ''"""
    r = _playerctl('status')
    return r.stdout.strip() if r is not None and r.returncode == 0 else ''


def _pactl(*args):
    """one pactl command: a CompletedProcess, or None when PipeWire is away"""
    if not shutil.which('pactl'):
        return None
    try:
        return subprocess.run(['pactl', *args], capture_output=True, text=True,
                              timeout=3, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return None


def _audio_streams():
    """what is actually sounding: (index, pid, binary, muted) for each sink input.

    A bare mpv or a browser tab need not publish MPRIS at all: playerctl then
    answers «Stopped» while the room is full of music. PipeWire/PulseAudio sees
    every stream, so this is the last line of the stop.
    """
    r = _pactl('list', 'sink-inputs')
    if r is None or r.returncode != 0:
        return []
    out, cur = [], {}
    for line in (r.stdout or '').splitlines():
        s = line.strip()
        if s.startswith('Sink Input #'):
            if cur.get('index') is not None:
                out.append(cur)
            cur = {'index': int(s.split('#', 1)[1].strip())}
        elif cur:
            if s.startswith('Mute:'):
                cur['muted'] = s.split(':', 1)[1].strip().lower().startswith('yes')
            elif s.startswith(('application.process.pid', 'application.process.id')):
                # PipeWire calls it «application.process.id», PulseAudio — «pid»;
                # without both names every stream looked like a stranger
                cur['pid'] = s.split('=', 1)[-1].strip().strip('"')
            elif s.startswith('application.process.binary'):
                cur['binary'] = s.split('=', 1)[-1].strip().strip('"')
    if cur.get('index') is not None:
        out.append(cur)
    return out


def _is_yumi_pid(pid):
    """is this stream hers (her own voice or a chime)? it must not be muted"""
    try:
        me = os.getpid()
        pid = int(pid)
        if pid == me:
            return True
        for _ in range(12):                       # paplay/pw-play are our children
            raw = Path(f'/proc/{pid}/status').read_text(encoding='utf-8')
            parent = int(next(l.split(':', 1)[1] for l in raw.splitlines()
                              if l.startswith('PPid:')))
            if parent == me:
                return True
            if parent in (0, pid):
                return False
            pid = parent
    except (OSError, ValueError, TypeError, StopIteration):
        return False
    return False


_muted_streams = []                 # streams silenced by «стоп», for «продолжи»


def _same_stream(a, b):
    """one sink input across two snapshots: the index is stable in PipeWire,
    the process id is the next best thing, and a nameless stream is recognised
    by its binary — a fresh mute must still find what an earlier stop silenced"""
    if (a.get('index') is not None and b.get('index') is not None
            and a['index'] == b['index']):
        return True
    if a.get('pid') is not None and b.get('pid') is not None:
        return a['pid'] == b['pid']       # the stream was recreated: pid still knows it
    if a.get('index') is not None and b.get('index') is not None:
        return False
    return bool(a.get('binary')) and a.get('binary') == b.get('binary')


def audible_now():
    """is sound really coming out — not just «mpc says playing»?

    A stop mutes the sink input; a muted song still reports «playing», so her
    «продолжи» must not call that a success until the stream has its voice back.
    """
    if not (_player_status().lower().startswith('playing') or is_mpd_playing()):
        return False
    streams = _audio_streams()
    if not streams:                # no pactl here: the player's word is all we have
        return True
    mine = [st for st in streams
            if str(st.get('binary') or '') in ('mpd', 'Music Player Daemon', 'ffplay')]
    return not mine or any(not st.get('muted') for st in mine)


def _mute_streams():
    """quiet every sounding stream playerctl cannot reach, but never her voice"""
    _muted_streams.clear()          # a new «стоп» starts a new set to bring back
    muted = []
    for st in _audio_streams():
        if st.get('muted') or _is_yumi_pid(st.get('pid')):
            continue
        r = _pactl('set-sink-input-mute', str(st['index']), '1')
        if r is None or r.returncode == 0:
            muted.append(st)
    _muted_streams.extend(muted)
    if muted:
        time.sleep(0.1)
        for st in _audio_streams():               # a stream may have appeared meanwhile
            if not st.get('muted') and not _is_yumi_pid(st.get('pid')):
                _pactl('set-sink-input-mute', str(st['index']), '1')
                if st not in _muted_streams:
                    _muted_streams.append(st)
    return bool(muted)


def _unmute_streams():
    """give the streams «стоп» silenced their voice back when she carries on"""
    if not _muted_streams:
        return False
    now = _audio_streams()
    for saved in _muted_streams:
        for st in now:
            if st.get('muted') and _same_stream(saved, st):
                _pactl('set-sink-input-mute', str(st['index']), '0')
    _muted_streams.clear()
    return True


def _unmute_own_streams():
    """the player she just started must actually be heard after a stop.

    «стоп» mutes every stream, including her own mpd; starting a new hand has to
    give that one its voice back, while a browser video the stop silenced stays
    quiet. Her own TTS stream is left alone either way.
    """
    for attempt in range(6):           # mpd may open its stream a beat after «play»
        found = False
        for st in _audio_streams():
            binary = str(st.get('binary') or '')
            if binary in ('Music Player Daemon', 'mpd', 'ffplay') or _is_yumi_pid(st.get('pid')):
                found = True
                _pactl('set-sink-input-mute', str(st['index']), '0')
        if found:
            return
        time.sleep(0.1)


def _still_playing():
    """is sound still coming out after a stop? playerctl can answer a moment
    late, and a command that merely ran is not the same as a quiet room"""
    if _player_status().lower().startswith(('playing', 'paused')):
        return True
    mpd = (get_mpd_status() or '').lower()
    return '[playing]' in mpd or '[paused]' in mpd


def play_music(file_path=None, directory=None):
    """Play music from her library using an available player.

    Args:
        file_path: Specific file to play, or None for the whole library
        directory: Directory to play from, defaults to the music dir

    Returns:
        True if playback started, False otherwise
    """
    # Stop any existing playback first
    stop_music(force=True)

    directory = Path(directory) if directory else _MUSIC_DIR
    if not directory.is_dir():
        return False

    _stop_event.clear()

    # mpd: load the library and play (mpc over TCP accepts only paths inside mpd's
    # music_directory, so the whole library root is the reliable way in)
    if _ensure_mpd():
        _mpc('clear')
        _mpc('add', str(directory))
        if not (_mpc('playlist').stdout or '').strip():
            _mpc('add', '/')
        _mpc('shuffle')                # a fresh deal of the queue: it never starts
                                       # with the same first song twice in a row
        _mpc('play')
        if is_mpd_playing():
            _unmute_own_streams()       # the stop muted mpd too: let this song out
            # keep the very song, not just the folder: «mpc stop» leaves the queue
            # standing, so a play on this same mpd brings that track back
            cur = _mpc('current', '-f', '%file%')
            file_ = (cur.stdout or '').strip() if cur and cur.returncode == 0 else ''
            if file_:
                _remember('mpd_file', {'file': file_,
                                       'env': dict(_MPDA['env']) if _MPDA['env'] else None})
            else:
                _remember('dir', str(directory))
            return True

    # fallback: ffplay over the first audio files of the directory (she picks one)
    if shutil.which('ffplay'):
        try:
            songs = sorted(p for p in directory.iterdir()
                           if p.suffix.lower() in ('.mp3', '.flac', '.ogg', '.opus', '.wav', '.m4a'))
        except OSError:
            songs = []
        if songs:
            song = file_path or random.choice(songs)   # a surprise first song, not the same one
            try:
                proc = subprocess.Popen(
                    ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', str(song)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=ENV, start_new_session=True
                )
                _running_processes['player'] = proc.pid
                _unmute_own_streams()
                _remember('file', str(song))   # «стоп» kills ffplay: keep the song
                return True
            except OSError:
                pass

    return False


def _mpd_path(p):
    """the path as the queue wants it: inside her music folder it goes by its
    relative name (mpd accepts only its own library), anywhere else as it is;
    on the server her folders mean nothing, so the path goes as it is"""
    p = str(p)
    if _MPDA['env']:
        return p
    try:
        return Path(p).resolve().relative_to(Path(_MUSIC_DIR).resolve()).as_posix()
    except (ValueError, OSError):
        return p


def play_tracks(tracks):
    """Play these tracks: stream urls (Jellyfin), her folders' paths and the
    server's paths, one queue.

    The player follows the songs: Jellyfin streams and her folders sound
    here on her mpd (ffplay in reserve), the server's paths (source 'server')
    build the queue on the server's mpd — and the sound is pulled home
    through its httpd stream ('music_stream'), not left on the server.

    Returns True when the first notes are audible.
    """
    tracks = [t for t in (tracks or []) if t]
    if not tracks:
        return False

    # Stop any existing playback first
    stop_music(force=True)
    _stop_event.clear()

    server = any(t.get('source') == 'server' for t in tracks)
    if server:
        # the sound comes home first: her mpd plays the server's httpd stream,
        # whatever the queue on the server is doing behind it
        if _STREAM['url'] and _ensure_local():
            _mpc('clear', mpd_env=ENV)
            _mpc('add', _STREAM['url'], mpd_env=ENV)
            _mpc('play', mpd_env=ENV)
        if _SERVER['env']:
            _MPDA['env'] = _SERVER['env']    # the queue is the server's business now
    else:
        _MPDA['env'] = None                  # streams and folders sound here

    if _ensure_mpd():
        _mpc('clear')
        for t in tracks:
            if t.get('url'):
                _mpc('add', t['url'])
            elif t.get('path'):
                _mpc('add', _mpd_path(t['path']))
        if (_mpc('playlist').stdout or '').strip():
            # the first track in the queue is the one we announce: random must
            # not pick another, or what she says and what plays diverge
            _mpc('random', 'off')
            _mpc('play')
            if is_mpd_playing():
                _unmute_own_streams()
                _remember('tracks', tracks)   # the exact queue to bring back on «продолжи»
                return True
        else:
            _mpc('clear')          # nothing went in: the queue stays clean

    if _MPDA['env']:
        return False               # the server plays, or nothing does

    # fallback: ffplay over the first track — a url or a file, it plays both
    src = tracks[0].get('url') or tracks[0].get('path')
    if src and shutil.which('ffplay'):
        try:
            proc = subprocess.Popen(
                ['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet', str(src)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=ENV, start_new_session=True
            )
            _running_processes['player'] = proc.pid
            _unmute_own_streams()
            _remember('tracks', tracks)   # ffplay's fallback: the same queue on resume
            return True
        except OSError:
            pass

    return False


def play_query(kind, query='', settings=None):
    """Find music in the library that is awake (Jellyfin at home, the mpd on
    the server when Jellyfin sleeps, her folders away from both) and play it.

    Args:
        kind: 'song' (the name of one song), 'artist', 'album' (the songs of
              one singer or one album), 'random' (a surprise), 'play' (just
              «включи музыку»: her folders the old way, Jellyfin a queue of
              random songs)
        query: the words of the name, '' for a surprise

    Returns a small report for her bubble: {'ok', 'track', 'source', 'count',
    'query'} — the track is (artist, title) of the song that came first.
    """
    report = {'ok': False, 'track': None, 'source': 'local', 'count': 0,
              'kind': kind, 'query': query or ''}
    try:
        from . import library
        res = library.resolve(settings or {}, kind, query or '')
    except Exception:
        return report

    tracks = res.get('tracks') or []
    report['source'] = res.get('source', 'local')
    asked = str(query or '').strip()

    if not tracks and kind in ('song', 'artist', 'album') and asked:
        # nothing was found under the name as the ears heard it: the tags may
        # be latin while the words were said in Russian — her mind spells the
        # name the way the covers do, and the whole chain is asked again
        try:
            from . import chat
            fixed = chat.music_name(settings or {}, kind, query)
        except Exception:
            fixed = ''
        if fixed:
            asked = fixed
            res = library.resolve(settings or {}, kind, fixed)
            tracks = res.get('tracks') or []
            report['source'] = res.get('source', report['source'])

    if kind == 'song' and tracks and asked:
        # "включи рамштайн" is a song wish in words but an artist in meaning:
        # when the name matches the artist far more than the titles, play the
        # artist's songs instead of one accidental title match
        words = library._tokens(asked)
        if words:
            def _hit(field, t):
                hay = ' '.join(library._tokens(t.get(field, '')))
                return all(w in hay for w in words)
            artist_hits = sum(1 for t in tracks if _hit('artist', t))
            title_hits = sum(1 for t in tracks if _hit('title', t))
            if artist_hits >= max(1, len(tracks) * 0.6) and title_hits <= len(tracks) * 0.3:
                res_a = library.resolve(settings or {}, 'artist', asked)
                a_tracks = res_a.get('tracks') or []
                if a_tracks:
                    kind = 'artist'
                    report['kind'] = 'artist'
                    res = res_a
                    tracks = a_tracks
                    report['source'] = res.get('source', report['source'])

    if kind == 'play':
        if report['source'] != 'local':   # jellyfin or the server: a queue of
            tracks = (res.get('lib') or library.Local(settings or {})).random(25)
        else:                      # her own folders: the old full-library way
            report['ok'] = play_music()
            return report

    if not tracks:
        return report

    if kind == 'song' and len(tracks) == 1:
        # the one song you asked for goes first, and after it the library
        # keeps going: silence after one track is a poor way to listen
        lib = res.get('lib') or library.Local(settings or {})
        for extra in lib.random(1):
            if extra != tracks[0]:
                tracks.append(extra)

    first = tracks[0]
    report['track'] = (first.get('artist', ''), first.get('title', ''))
    report['count'] = len(tracks)
    report['ok'] = play_tracks(tracks)
    return report


def stop_music(force=False):
    """Stop all playback: MPRIS players, MPD, and any process we started.

    Args:
        force: also stop processes we spawned (ffplay leftovers)

    A stop is not done when the command returns: playerctl can pick another
    player than the one with the sound, and MPD can be on the server. Some
    players (a bare mpv, a tab in Firefox) publish no MPRIS at all, so every
    remaining audio stream is muted too. Verify the room is quiet and repeat
    once before reporting success — otherwise «стоп» silently leaves the
    video in the browser playing.
    """
    # silence the streams first: playerctl talks to D-Bus and may take a couple
    # of seconds to answer, while a shout must quiet a bare mpv or a browser
    # video right away. Her own voice is left alone (see _is_yumi_pid).
    _mute_streams()

    player_cmds = (('stop',), ('--all-players', 'stop'))
    for args in player_cmds:
        _playerctl(*args, timeout=0.7)   # a stuck player must not hold a shout

    # mpd of this session, and the others that may be sounding: her own one
    # (the httpd stream lives there) and the server's (the queue behind it)
    targets = [_MPDA['env']]
    for env in (_SERVER['env'], ENV):
        if env and env not in targets:
            targets.append(env)
    for env in targets:
        _mpc('stop', timeout=0.7, mpd_env=env)

    # Processes we spawned ourselves
    if force:
        for name, pid in list(_running_processes.items()):
            if pid:
                try:
                    os.killpg(os.getpgid(pid), 15)
                except (OSError, ProcessLookupError):
                    try:
                        os.kill(pid, 15)
                    except (OSError, ProcessLookupError):
                        pass
            _running_processes[name] = None

    time.sleep(0.15)                    # MPRIS answers a beat after the command
    if _still_playing():
        for args in player_cmds:
            _playerctl(*args, timeout=0.7)
        for env in targets:
            _mpc('stop', timeout=0.7, mpd_env=env)
    quiet = not _still_playing()
    _stop_event.set()
    return quiet


def next_track():
    """Skip to the next track on the player that is actually playing."""
    if _player_status().lower().startswith(('playing', 'paused')):
        r = _playerctl('next')
        return r is not None and r.returncode == 0
    if _mpd_ready():
        r = _mpc('next')
        return r is not None and r.returncode == 0
    return False


def previous_track():
    """Go back to the previous track on the player that is actually playing."""
    if _player_status().lower().startswith(('playing', 'paused')):
        r = _playerctl('previous')
        return r is not None and r.returncode == 0
    if _mpd_ready():
        r = _mpc('prev')
        return r is not None and r.returncode == 0
    return False


def now_playing():
    """Who plays right now: (artist, title) of the track that has the sound,
    or None when the room is quiet or no names are to be had.

    MPRIS players (vlc, spotify, a browser) answer first — they play even when
    her own mpd is up; her library answers through mpc. A track on pause still
    has a name: «кто играет» may be asked about it too. A file with no tags
    still has a name: its own — «трек 7.mp3» reads poorly, so the file stem
    is the title («Синтвейв для ночных разработчиков», a real answer).
    """
    def split(out):
        artist, _, title = (out or '').strip().partition('\t')
        if artist or title:
            return artist, title
        return None

    if _player_status():
        r = _playerctl('metadata', '--format', '{{artist}}\t{{title}}')
        if r is not None and r.returncode == 0:
            names = split(r.stdout)
            if names:
                return names
    if _mpd_ready():
        r = _mpc('current', '-f', '%artist%\t%title%\t%file%')
        if r is not None and r.returncode == 0:
            artist, _, rest = (r.stdout or '').strip().partition('\t')
            title, _, file_ = rest.partition('\t')
            if artist or title:
                return artist, title
            if file_:                  # no tags at all: the file name is the song
                title = Path(file_).stem
                return '', title
    return None


def _jellyfin_item_id(file_or_url):
    m = re.search(r'/Audio/([0-9a-fA-F]+)/stream', str(file_or_url or ''))
    return m.group(1) if m else ''


def like_playing(settings=None):
    """Add the track that is playing right now to favorites.

    Jellyfin tracks are marked favorite on the server; local tracks are kept in
    ~/.local/share/yumi/favorites.json. Returns a report dict for the UI/voice.
    """
    report = {'ok': False, 'track': None, 'source': None, 'reason': 'nothing'}
    artist, title, file_ = '', '', ''
    if _mpd_ready():
        r = _mpc('current', '-f', '%artist%\t%title%\t%file%')
        if r is not None and r.returncode == 0:
            artist, _, rest = (r.stdout or '').strip().partition('\t')
            title, _, file_ = rest.partition('\t')
    if not file_:
        np = now_playing()
        if np:
            report['track'] = np
            report['reason'] = 'unsupported'
        return report

    if not title:
        title = Path(file_).stem
    report['track'] = (artist, title)

    jid = _jellyfin_item_id(file_)
    if jid:
        try:
            from . import library
            jf = library.Jellyfin(settings or {})
            if jf.favorite(jid, True):
                report['ok'] = True
                report['source'] = 'jellyfin'
                return report
        except Exception:
            pass
        report['reason'] = 'jellyfin'
        report['source'] = 'jellyfin'
        return report

    try:
        fav = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'yumi' / 'favorites.json'
        fav.parent.mkdir(parents=True, exist_ok=True)
        items = []
        if fav.exists():
            items = json.loads(fav.read_text(encoding='utf-8'))
            if not isinstance(items, list):
                items = []
        entry = {'artist': artist, 'title': title, 'path': str(file_)}
        if not any(str(it.get('path')) == entry['path'] for it in items if isinstance(it, dict)):
            items.append(entry)
            fav.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
        report['ok'] = True
        report['source'] = 'local'
    except Exception:
        report['reason'] = 'local'
    return report


def service_start():
    """mpd comes up with her: the systemd user service, or a bare mpd when systemd is away"""
    if _mpd_ready():
        return True
    if shutil.which('systemctl'):
        try:
            r = subprocess.run(['systemctl', '--user', 'start', 'mpd.service'],
                               capture_output=True, timeout=8, env=ENV)
            if r.returncode == 0:
                return _ensure_mpd()
        except (OSError, subprocess.SubprocessError):
            pass
    return _ensure_mpd()               # a bare mpd reads ~/.config/mpd/mpd.conf itself


def service_stop():
    """mpd goes down with her: the playback dies first, then the daemon"""
    _playerctl('stop')
    _mpc('stop')
    if shutil.which('systemctl'):
        try:
            subprocess.run(['systemctl', '--user', 'stop', 'mpd.service'],
                           capture_output=True, timeout=8, env=ENV)
        except (OSError, subprocess.SubprocessError):
            pass
    pid = _running_processes.get('mpd')     # a bare mpd we spawned ourselves
    if pid:
        try:
            os.kill(pid, 15)
        except (OSError, ProcessLookupError):
            pass
        _running_processes['mpd'] = None


def _default_sink():
    """the system's default output sink name, or None when pactl is away"""
    if not shutil.which('pactl'):
        return None
    try:
        r = subprocess.run(['pactl', 'get-default-sink'], capture_output=True,
                           text=True, timeout=3, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return None
    name = r.stdout.strip()
    return name if r.returncode == 0 and name else None


def _sink_volume(name=None):
    """the system output's volume percent (the quietest channel), or None"""
    try:
        r = subprocess.run(['pactl', 'get-sink-volume', name or '@DEFAULT_SINK@'],
                           capture_output=True, text=True, timeout=3, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return None
    pcts = [int(m) for m in re.findall(r'/\s*(\d+)\s*%', r.stdout)]
    return min(pcts) if pcts else None


def _mpd_volume():
    """the volume mpd itself mixes, in percent, or None when it will not say"""
    m = re.search(r'(\d+)\s*%', (_mpc('volume').stdout or ''))
    return int(m.group(1)) if m else None


def read_volume():
    """the loudness right now, in percent: mpd's own when she plays on the
    server (the local sinks have nothing to do with that sound), the system's
    otherwise; None when the knob is away"""
    if _MPDA['env']:
        return _mpd_volume()
    name = _default_sink()
    return _sink_volume(name) if name else None


def system_volume(cmd):
    """The loudness: 'volume_up' and 'volume_down' step it by 10,
    'volume N' sets it to N (10..100).

    On the server the mpd mixer is turned (the sound lives there), on this
    machine the system output's. Returns the new volume percent, or None when
    the knob would not turn.
    """
    if _MPDA['env']:
        cur = _mpd_volume()
        if cur is None:
            cur = 50
        if cmd == 'volume_up':
            new = min(100, cur + 10)
        elif cmd == 'volume_down':
            new = max(0, cur - 10)
        else:
            try:                            # 'volume 50' from the voice parser
                new = int(str(cmd).split(None, 1)[1].strip('%'))
            except (ValueError, IndexError):
                return None
            new = min(100, max(10, new))
        r = _mpc('volume', str(new))
        return new if r is not None and r.returncode == 0 else None

    name = _default_sink()
    if not name:
        return None
    cur = _sink_volume(name)
    if cur is None:
        cur = 50
    if cmd == 'volume_up':
        new = min(100, cur + 10)
    elif cmd == 'volume_down':
        new = max(0, cur - 10)
    else:
        try:                            # 'volume 50' from the voice parser
            new = int(str(cmd).split(None, 1)[1].strip('%'))
        except (ValueError, IndexError):
            return None
        new = min(100, max(10, new))    # «громкость 10-100»: the range she obeys
    try:
        r = subprocess.run(['pactl', 'set-sink-volume', name, f'{new}%'],
                           capture_output=True, timeout=3, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return None
    return new if r.returncode == 0 else None


def resume_music():
    """«юми, продолжи»: the very track «стоп» cut off comes back. Not «включи
    музыку» — that deals a fresh random hand; this one keeps the last song.
    A still-loaded player or a paused queue is simply carried on; a song we
    started ourselves and killed is played again from what we remembered.
    A stream muted by the stop (mpv, a browser tab) gets its voice back too.
    """
    def finished(ok):
        # rebuilding a queue starts with another stop, which mutes the stream
        # again; the last word must be that the new song is audible, not muted
        if ok:
            _unmute_streams()
            _unmute_own_streams()
        return bool(ok)

    _unmute_streams()
    # a paused player keeps its track and its place: just carry on
    if _player_status().lower().startswith('paused'):
        r = _playerctl('play')
        if r is not None and r.returncode == 0:
            return finished(True)
    if '[paused]' in (get_mpd_status() or '').lower():
        r = _mpc('play')
        if r is not None and r.returncode == 0:
            return finished(True)

    mode, value = _resume.get('mode'), _resume.get('value')
    if mode == 'mpd_file' and value:
        saved = _MPDA['env']
        _MPDA['env'] = value.get('env')
        try:
            r = _mpc('play')
            if r is not None and r.returncode == 0 and is_mpd_playing():
                return finished(True)
        finally:
            _MPDA['env'] = saved
        # the queue was dealt out again since: put that one song back
        return finished(play_tracks([{'path': value['file']}]))
    if mode == 'tracks' and value:
        return finished(play_tracks(value))
    if mode == 'file' and value:
        return finished(play_tracks([{'path': value}]))
    if mode == 'dir' and value:
        return finished(play_music(directory=value))
    if mode == 'player':
        r = _playerctl('play')
        if r is not None and r.returncode == 0:
            return finished(True)
    # no memory: mpd keeps its queue through a stop, so a plain play still
    # resumes the track that was on; failing that, her library starts
    return finished(music_control('play'))


def music_control(cmd):
    """One entry for her voice and menu: 'play', 'pause', 'play_pause',
    'next', 'previous', 'stop', 'resume' (the track «стоп» cut off), plus the
    system volume: 'volume_up', 'volume_down', 'volume N' (10..100).

    «Включи музыку» ('play') is always her own library: never a toggle of some
    other player that happens to be around. The true toggle 'play_pause' is
    kept for the hotkey and the menu button. 'pause' only quiets what plays.
    """
    if cmd == 'stop':
        if _player_status().lower().startswith('playing'):
            # whatever has the sound now is the track to bring back — an outside
            # player wins over an older memory of her own mpd
            _remember('player', True)
        return stop_music(force=True)

    if cmd == 'resume':
        return resume_music()

    if cmd == 'play':                  # «включи музыку»: hers, from the top
        _unmute_streams()              # a stream muted by «стоп» speaks again
        if is_mpd_playing():
            ok = True
        elif _mpd_ready():             # her library was paused: resume it
            r = _mpc('play')
            ok = r is not None and r.returncode == 0 and is_mpd_playing()
        else:
            ok = play_music()          # nothing of hers going: start the library
                                       # (play_music silences the other players first)
        if ok:
            _unmute_own_streams()      # the fresh mpd stream must not stay muted
        return ok

    if cmd == 'pause':                 # «пауза»: quiet, without losing the track
        if _player_status().lower().startswith('playing'):
            r = _playerctl('pause')
            return r is not None and r.returncode == 0
        if '[playing]' in (get_mpd_status() or '').lower():
            r = _mpc('pause')
            return r is not None and r.returncode == 0
        return False

    if cmd == 'play_pause':           # the hotkey and the menu: a true toggle
        _unmute_streams()
        state = _player_status().lower()
        if state.startswith(('playing', 'paused')):   # a player with media: just toggle it
            r = _playerctl('play-pause')
            ok = r is not None and r.returncode == 0
        elif _mpd_ready():                            # her own player is on: pause or resume
            _mpc('toggle')
            st = (get_mpd_status() or '').lower()
            ok = '[playing]' in st or '[paused]' in st
        else:
            ok = play_music()                         # nothing going on: start her library
        if ok:
            _unmute_own_streams()
        return ok

    if cmd == 'next':
        return next_track()

    if cmd == 'previous':
        return previous_track()

    if cmd in ('volume_up', 'volume_down') or cmd.startswith('volume '):
        return system_volume(cmd)      # «тише», «громче», «громкость 50»: the whole system

    return False
