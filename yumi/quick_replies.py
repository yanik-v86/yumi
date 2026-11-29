"""The little table of exact answers Yumi gives without asking a model.

The phrases live in the same sqlite file as her diary (``STATE_DIR/yumi.db``),
but in their own table.  They are managed from the web panel only: the GTK side
keeps the on/off switch and just reads them through :func:`reply`.  Exact
matching is deliberate — an instant answer must stay deterministic and take
microseconds; the diary's vector recall is for a different job.

No GTK here, no network, no secrets.
"""
import re
import sqlite3
import threading
import time
from pathlib import Path

from . import config

LANGS = ('any', 'ru', 'en')
MAX_PHRASE = 200
MAX_ANSWER = 1000
MAX_PRIORITY = 100

# The first-run set.  After that the table is the source of truth; editing this
# dict changes nothing until «Reset to starter set» is pressed in the panel.
SEED = {
    'ru': {
        'привет': 'Привет~', 'приветик': 'Приветик~', 'приветки': 'Приветки~',
        'здравствуй': 'Здравствуй~', 'здравствуйте': 'Здравствуйте~', 'салют': 'Салют~',
        'доброе утро': 'Доброе утро~', 'добрый день': 'Добрый день~',
        'добрый вечер': 'Добрый вечер~', 'доброй ночи': 'Спокойной ночи~',
        'спокойной ночи': 'Спокойной ночи~', 'пока': 'Пока~', 'до встречи': 'До встречи~',
        'до свидания': 'До свидания~', 'как дела': 'Нормально~', 'как ты': 'Я тут~',
        'как поживаешь': 'Да вроде ничего~', 'спасибо': 'Пожалуйста~',
        'спасибо тебе': 'Пожалуйста~', 'благодарю': 'Пожалуйста~',
        'ок': 'Ок~', 'окей': 'Ок~', 'ладно': 'Ладно~', 'ага': 'Ага~', 'угу': 'Угу~',
        'понятно': 'Поняла~', 'ясно': 'Ясно~', 'готово': 'Готово~',
    },
    'en': {
        'hi': 'Hi~', 'hello': 'Hello~', 'hey': 'Hey~', 'yo': 'Yo~',
        'good morning': 'Morning~', 'good afternoon': 'Afternoon~',
        'good evening': 'Evening~', 'good night': 'Good night~',
        'bye': 'Bye~', 'goodbye': 'Bye~', 'see you': 'See you~',
        'how are you': 'I am here~', 'thanks': 'You are welcome~',
        'thank you': 'You are welcome~', 'ty': 'You are welcome~',
        'ok': 'Okay~', 'okay': 'Okay~', 'got it': 'Got it~', 'sure': 'Sure~',
        'yep': 'Yep~', 'yeah': 'Yeah~', 'cool': 'Cool~', 'nice': 'Nice~',
    },
}

_LOCK = threading.RLock()
_CON = None
_PATH = None


def _db_file():
    """resolved on every use: tests and a changed STATE_DIR must not hit the real book"""
    return config.STATE_DIR / 'yumi.db'


def normalize(text):
    """one key for «Юми, привет!», «привет» and «  ПРИВЕТ  »"""
    line = re.sub(r'\s+', ' ', str(text or '').strip().lower().replace('ё', 'е'))
    line = re.sub(r'^(юми|yumi)\s*[,:!.\-]*\s*', '', line)
    return line.strip(' !?.,—-…')


def _row(cur):
    if not cur:
        return None
    rid, phrase, answer, key, lang, enabled, priority, created, updated = cur
    return {'id': rid, 'phrase': phrase, 'answer': answer, 'key': key, 'lang': lang,
            'enabled': bool(enabled), 'priority': priority,
            'created': created, 'updated': updated}


def _con():
    global _CON, _PATH
    with _LOCK:
        path = _db_file()
        if _CON is not None and _PATH == path:
            return _CON
        if _CON is not None:
            try:
                _CON.close()
            except sqlite3.Error:
                pass
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), timeout=5, check_same_thread=False)
        con.execute(
            'CREATE TABLE IF NOT EXISTS quick_replies ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT,'
            'phrase TEXT NOT NULL, answer TEXT NOT NULL, key TEXT NOT NULL,'
            "lang TEXT NOT NULL DEFAULT 'any', enabled INTEGER NOT NULL DEFAULT 1,"
            'priority INTEGER NOT NULL DEFAULT 0,'
            'created REAL NOT NULL, updated REAL NOT NULL)')
        con.execute('CREATE UNIQUE INDEX IF NOT EXISTS quick_replies_key'
                    ' ON quick_replies(lang, key)')
        con.execute('CREATE TABLE IF NOT EXISTS quick_meta ('
                    'key TEXT PRIMARY KEY, value TEXT)')
        con.commit()
        seeded = con.execute(
            "SELECT value FROM quick_meta WHERE key='seeded'").fetchone()
        if not seeded:
            if not con.execute('SELECT COUNT(*) FROM quick_replies').fetchone()[0]:
                now = time.time()
                for lang, rows in SEED.items():
                    for phrase, answer in rows.items():
                        con.execute(
                            'INSERT INTO quick_replies'
                            '(phrase, answer, key, lang, enabled, priority, created, updated)'
                            ' VALUES (?,?,?,?,1,0,?,?)',
                            (phrase, answer, normalize(phrase), lang, now, now))
            con.execute("INSERT INTO quick_meta(key, value) VALUES ('seeded','1')")
            con.commit()
        _CON, _PATH = con, path
        return con


def validate(payload):
    """clean one record for storage; raises ValueError with a plain message"""
    data = payload if isinstance(payload, dict) else {}
    phrase = ' '.join(str(data.get('phrase') or '').split())
    answer = ' '.join(str(data.get('answer') or '').split())
    key = normalize(phrase)
    lang = str(data.get('lang') or 'any').strip().lower()
    if lang not in LANGS:
        raise ValueError('language must be any, ru or en')
    if not phrase or len(phrase) > MAX_PHRASE:
        raise ValueError(f'phrase must be 1..{MAX_PHRASE} characters')
    if not key:
        raise ValueError('the phrase has nothing to match')
    if not answer or len(answer) > MAX_ANSWER:
        raise ValueError(f'answer must be 1..{MAX_ANSWER} characters')
    try:
        priority = int(data.get('priority') or 0)
    except (TypeError, ValueError):
        raise ValueError('priority must be a number')
    if not -MAX_PRIORITY <= priority <= MAX_PRIORITY:
        raise ValueError(f'priority must be -{MAX_PRIORITY}..{MAX_PRIORITY}')
    return {'phrase': phrase, 'answer': answer, 'key': key, 'lang': lang,
            'enabled': bool(data.get('enabled', True)), 'priority': priority}


def get(rid):
    with _LOCK:
        cur = _con().execute('SELECT * FROM quick_replies WHERE id=?', (int(rid),)).fetchone()
    return _row(cur)


def list(q='', limit=500, lang=''):
    """all records, newest first on priority; `q` searches phrase/answer/key"""
    where, args = [], []
    q = str(q or '').strip()
    if q:
        where.append('(phrase LIKE ? OR answer LIKE ? OR key LIKE ?)')
        args.extend([f'%{q}%'] * 3)
    if str(lang or '') in LANGS[1:]:
        where.append('lang IN (?, ?)')
        args.extend([str(lang), 'any'])
    sql = 'SELECT * FROM quick_replies'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY priority DESC, key ASC LIMIT ?'
    try:
        limit = min(1000, max(1, int(limit)))
    except (TypeError, ValueError):
        limit = 500
    args.append(limit)
    with _LOCK:
        rows = _con().execute(sql, args).fetchall()
    return [_row(r) for r in rows]


def count():
    with _LOCK:
        return _con().execute('SELECT COUNT(*) FROM quick_replies').fetchone()[0]


def phrases(lang='en'):
    """the normalized phrases the panel shows as instantly answered"""
    lang = 'ru' if str(lang) == 'ru' else 'en'
    with _LOCK:
        rows = _con().execute(
            'SELECT DISTINCT key FROM quick_replies WHERE enabled=1 AND lang IN (?, ?)'
            ' ORDER BY key', (lang, 'any')).fetchall()
    return [r[0] for r in rows]


def reply(text, lang='en'):
    """the stored answer for an exact phrase, or None to ask the model"""
    key = normalize(text)
    if not key:
        return None
    lang = 'ru' if str(lang) == 'ru' else 'en'
    with _LOCK:
        hit = _con().execute(
            'SELECT answer FROM quick_replies WHERE enabled=1 AND key=? AND lang IN (?, ?)'
            ' ORDER BY priority DESC, CASE WHEN lang=? THEN 1 ELSE 0 END DESC, id DESC LIMIT 1',
            (key, lang, 'any', lang)).fetchone()
    return hit[0] if hit else None


def add(payload):
    clean = validate(payload)
    now = time.time()
    with _LOCK:
        con = _con()
        try:
            cur = con.execute(
                'INSERT INTO quick_replies'
                '(phrase, answer, key, lang, enabled, priority, created, updated)'
                ' VALUES (?,?,?,?,?,?,?,?)',
                (clean['phrase'], clean['answer'], clean['key'], clean['lang'],
                 int(clean['enabled']), clean['priority'], now, now))
        except sqlite3.IntegrityError:
            raise ValueError('this phrase and language already exist')
        con.commit()
        rid = cur.lastrowid
    return get(rid)


def update(rid, payload):
    old = get(rid)
    if not old:
        return None
    merged = {**old, **(payload if isinstance(payload, dict) else {})}
    merged.pop('id', None)
    clean = validate(merged)
    with _LOCK:
        con = _con()
        try:
            con.execute(
                'UPDATE quick_replies SET phrase=?, answer=?, key=?, lang=?, enabled=?,'
                ' priority=?, updated=? WHERE id=?',
                (clean['phrase'], clean['answer'], clean['key'], clean['lang'],
                 int(clean['enabled']), clean['priority'], time.time(), int(rid)))
        except sqlite3.IntegrityError:
            raise ValueError('this phrase and language already exist')
        con.commit()
    return get(rid)


def delete(rid):
    with _LOCK:
        con = _con()
        cur = con.execute('DELETE FROM quick_replies WHERE id=?', (int(rid),))
        con.commit()
    return cur.rowcount > 0


def reset():
    """restore the starter set; the panel asks for confirmation first"""
    with _LOCK:
        con = _con()
        con.execute('DELETE FROM quick_replies')
        now = time.time()
        for lang, rows in SEED.items():
            for phrase, answer in rows.items():
                con.execute(
                    'INSERT INTO quick_replies'
                    '(phrase, answer, key, lang, enabled, priority, created, updated)'
                    ' VALUES (?,?,?,?,1,0,?,?)',
                    (phrase, answer, normalize(phrase), lang, now, now))
        con.execute("INSERT OR REPLACE INTO quick_meta(key, value) VALUES ('seeded','1')")
        con.commit()
    return count()
