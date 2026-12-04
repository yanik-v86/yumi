"""A short, honest look at the machine Yumi lives on.

The «статус» command and the browser panel's Talk field both read this module:
what is worth knowing at a glance — the load, the memory, the disk, the battery,
the network, the temperature and how long the computer has been up.  Everything
is read from /proc, /sys or one small command, never from GTK, so the panel can
call it from an HTTP thread safely.

``snapshot()`` returns the numbers; ``report()`` turns them into the one dense
line she says: warnings first, then the quiet facts.  A missing sensor is not an
error — it simply drops its point instead of inventing one.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

PS = Path('/sys/class/power_supply')
THERMAL = Path('/sys/class/thermal')
HWMON = Path('/sys/class/hwmon')
NET = Path('/sys/class/net')


def _read(path, default=''):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def _int(path, default=None):
    try:
        return int(_read(path))
    except (TypeError, ValueError):
        return default


def _run(*cmd, timeout=1.0):
    """one small command, or '' when it is not installed or too slow; the C
    locale keeps nmcli's «active» marker in English («yes», not «да»)"""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, 'LC_ALL': 'C'}).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def _cpu():
    """the one-minute load as a part of all cores; a cheap stand-in for usage"""
    cores = os.cpu_count() or 1
    try:
        load = float(os.getloadavg()[0])
    except (OSError, AttributeError):
        return {'cores': cores, 'load1': 0.0, 'percent': None}
    return {'cores': cores, 'load1': round(load, 2),
            'percent': max(0, min(999, round(load / cores * 100)))}


def _memory():
    """(used, total) bytes from /proc/meminfo; MemAvailable is the honest free"""
    total = available = None
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            key, _, rest = line.partition(':')
            parts = rest.split()
            if not parts:
                continue
            value = int(parts[0]) * 1024
            if key == 'MemTotal':
                total = value
            elif key == 'MemAvailable':
                available = value
    except (OSError, ValueError):
        pass
    if total is None:
        try:
            total = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
            available = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
        except (AttributeError, OSError, ValueError):
            return {'used': None, 'total': None, 'percent': None}
    if available is None:
        available = total
    used = max(0, total - available)
    percent = round(used / total * 100) if total else None
    return {'used': used, 'total': total, 'percent': percent}


def _disk(path=None):
    """free and total bytes on the filesystem that holds her home"""
    target = Path(path or os.path.expanduser('~') or '/')
    try:
        usage = shutil.disk_usage(target)
    except OSError:
        try:
            usage = shutil.disk_usage('/')
        except OSError:
            return {'free': None, 'total': None, 'percent': None}
    percent = round((usage.total - usage.free) / usage.total * 100) if usage.total else None
    return {'free': usage.free, 'total': usage.total, 'percent': percent}


def _battery():
    """the first battery, its status and whether the mains is connected"""
    ac = False
    battery = None
    if PS.is_dir():
        for item in PS.iterdir():
            kind = _read(item / 'type')
            if kind == 'Mains' and _read(item / 'online') == '1':
                ac = True
            elif kind == 'Battery' and battery is None:
                status = _read(item / 'status')
                battery = {
                    'percent': _int(item / 'capacity'),
                    'status': status,
                    'charging': status.lower() in ('charging', 'full'),
                }
    if battery is None:
        return {'present': False, 'ac': ac}
    battery.update({'present': True, 'ac': ac,
                    'plugged': ac or battery['charging']})
    return battery


def _default_iface():
    """the interface of the default route from /proc/net/route, or ''"""
    try:
        for line in Path('/proc/net/route').read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 2 and fields[1] == '00000000':
                return fields[0]
    except OSError:
        pass
    return ''


def _is_wireless(iface):
    return ((NET / iface / 'wireless').exists()
            or (NET / iface / 'phy80211').exists())


def _ssid(iface):
    """the joined Wi-Fi name, when nmcli or iwgetid can tell it quickly"""
    out = _run('nmcli', '-t', '-f', 'active,ssid', 'dev', 'wifi', 'list', '--rescan', 'no')
    for line in out.splitlines():
        active, _, name = line.partition(':')
        if active.strip().lower() in ('yes', '1') and name.strip():
            return name.strip()
    out = _run('nmcli', '-t', '-f', 'GENERAL.CONNECTION', 'dev', 'show', iface)
    for line in out.splitlines():
        key, _, name = line.partition(':')
        if key == 'GENERAL.CONNECTION' and name.strip():
            return name.strip()
    return _run('iwgetid', '-r', iface).strip()


def _network():
    """online or not, wired or wireless, and the readable name"""
    iface = _default_iface()
    if not iface and NET.is_dir():
        try:
            iface = next((p.name for p in NET.iterdir()
                          if p.name != 'lo' and _read(p / 'operstate') == 'up'), '')
        except OSError:
            iface = ''
    if not iface:
        return {'online': False, 'kind': 'offline', 'name': ''}
    online = _read(NET / iface / 'operstate') in ('up', 'unknown')
    wireless = _is_wireless(iface)
    return {'online': online,
            'kind': 'wifi' if wireless else 'ethernet',
            'name': (_ssid(iface) if wireless else iface) or iface}


def _temperature():
    """the hottest readable sensor in whole °C, or None"""
    found = []
    if THERMAL.is_dir():
        for zone in THERMAL.glob('thermal_zone*/temp'):
            value = _int(zone)
            if value is not None:
                found.append(value / 1000.0)
    if HWMON.is_dir():
        for point in HWMON.glob('hwmon*/temp*_input'):
            value = _int(point)
            if value is not None:
                found.append(value / 1000.0)
    found = [c for c in found if 0 < c < 150]
    return round(max(found)) if found else None


def _uptime():
    try:
        return int(float(_read('/proc/uptime').split()[0]))
    except (ValueError, IndexError):
        try:
            return int(time.clock_gettime(time.CLOCK_BOOTTIME))
        except (AttributeError, OSError):
            return None


def snapshot():
    """all the numbers the report may use; a failed part is simply None"""
    return {
        'cpu': _cpu(),
        'memory': _memory(),
        'disk': _disk(),
        'battery': _battery(),
        'network': _network(),
        'temperature': _temperature(),
        'uptime': _uptime(),
    }


def _plural_ru(n, one, few, many):
    """1 час, 2 часа, 5 часов"""
    n %= 100
    if 11 <= n <= 19:
        return many
    d = n % 10
    return one if d == 1 else few if 2 <= d <= 4 else many


def _plural_en(n, one, many):
    return one if n == 1 else many


def _gb(value):
    return value / (1024 ** 3)


def _duration(seconds, lang):
    """('2 д 4 ч', '2 дня 4 часа') or the English pair"""
    days, rest = divmod(int(seconds), 86400)
    hours = rest // 3600
    ru = str(lang) == 'ru'
    if days:
        text = f'{days} д {hours} ч' if ru else f'{days}d {hours}h'
        spoken = (f'{days} {_plural_ru(days, "день", "дня", "дней")} '
                  f'{hours} {_plural_ru(hours, "час", "часа", "часов")}') if ru else \
                 f'{days} {_plural_en(days, "day", "days")} {hours} {_plural_en(hours, "hour", "hours")}'
        return text, spoken
    if hours:
        text = f'{hours} ч' if ru else f'{hours}h'
        spoken = (f'{hours} {_plural_ru(hours, "час", "часа", "часов")}' if ru
                  else f'{hours} {_plural_en(hours, "hour", "hours")}')
        return text, spoken
    minutes = max(1, rest // 60)
    text = f'{minutes} мин' if ru else f'{minutes}m'
    spoken = (f'{minutes} {_plural_ru(minutes, "минута", "минуты", "минут")}' if ru
              else f'{minutes} {_plural_en(minutes, "minute", "minutes")}')
    return text, spoken


def _points(snap, lang):
    """(severity, written, spoken) for every point that has data: 0 is quiet,
    1 is a warning, 2 is the most important thing on the machine"""
    ru = str(lang) == 'ru'
    out = []

    cpu = snap.get('cpu') or {}
    if cpu.get('percent') is not None:
        pct = cpu['percent']
        out.append((1 if pct >= 90 else 0, f'ЦП {pct}%' if ru else f'CPU {pct}%',
                    f'Процессор {pct}%' if ru else f'CPU {pct}%'))

    mem = snap.get('memory') or {}
    if mem.get('total'):
        used, total = mem['used'], mem['total']
        pct = mem.get('percent')
        written = (f'ОЗУ {_gb(used):.1f}/{_gb(total):.1f} ГБ' if ru
                   else f'RAM {_gb(used):.1f}/{_gb(total):.1f} GB')
        spoken = (f'Память {round(_gb(used))} из {round(_gb(total))} гигабайт'
                  if ru else
                  f'RAM {round(_gb(used))} of {round(_gb(total))} gigabytes')
        out.append((1 if (pct or 0) >= 90 else 0, written, spoken))

    disk = snap.get('disk') or {}
    if disk.get('total'):
        free = _gb(disk['free'])
        written = (f'Диск: {free:.0f} ГБ свободно' if ru
                   else f'Disk: {free:.0f} GB free')
        spoken = (f'Диск: {round(free)} '
                  f'{_plural_ru(round(free), "гигабайт", "гигабайта", "гигабайт")} свободно'
                  if ru else f'Disk: {round(free)} gigabytes free')
        low = (disk.get('percent') or 0) >= 92 or free < 5
        out.append((1 if low else 0, written, spoken))

    battery = snap.get('battery') or {}
    if battery.get('present'):
        pct = battery.get('percent')
        if pct is not None:
            if battery.get('plugged'):
                full = (str(battery.get('status') or '').lower() == 'full') or pct >= 99
                written = (f'Батарея {pct}%, заряжена' if ru and full
                           else f'Батарея {pct}%, заряжается' if ru
                           else f'Battery {pct}%, full' if full
                           else f'Battery {pct}%, charging')
                spoken = written
                severity = 0
            else:
                written = (f'Батарея {pct}%, не заряжается' if ru
                           else f'Battery {pct}%, on battery')
                spoken = written
                severity = 2 if pct <= 10 else 1 if pct <= 20 else 0
            out.append((severity, written, spoken))
    elif battery.get('ac'):
        out.append((0, 'Питание от сети' if ru else 'On mains power',
                    'Питание от сети' if ru else 'On mains power'))

    net = snap.get('network') or {}
    if 'online' in net:
        if net.get('online'):
            name = net.get('name') or ''
            if net.get('kind') == 'wifi':
                written = (f'Сеть: Wi-Fi {name}' if ru else f'Network: Wi-Fi {name}').strip()
                spoken = written
            else:
                written = (f'Сеть: Ethernet {name}' if ru else f'Network: Ethernet {name}').strip()
                spoken = written
        else:
            written = 'Сеть: нет' if ru else 'Network: offline'
            spoken = 'Сети нет' if ru else written
        out.append((0 if net.get('online') else 1, written, spoken))

    temp = snap.get('temperature')
    if temp is not None:
        written = f'Температура {temp}°C' if ru else f'Temperature {temp}°C'
        spoken = (f'Температура {temp} '
                  f'{_plural_ru(temp, "градус", "градуса", "градусов")}'
                  if ru else f'Temperature {temp} degrees')
        out.append((1 if temp >= 85 else 0, written, spoken))

    # what answers for her: the selected provider, whether it is reachable and
    # the model that is wired into her mind
    mind = snap.get('mind') or {}
    if mind:
        provider = str(mind.get('provider') or '').strip()
        model = str(mind.get('model') or '').strip()
        model_text = (f'модель {model}' if model else 'модель не выбрана') if ru else \
                     (f'model {model}' if model else 'no model selected')
        if not provider:
            written = 'Мозги: провайдер не выбран' if ru else 'Mind: no provider selected'
            spoken = written
            severity = 2
        elif not mind.get('enabled', True):
            written = (f'Мозги: {provider} выключен, {model_text}' if ru
                       else f'Mind: {provider} is off, {model_text}')
            spoken = written
            severity = 1
        elif mind.get('available'):
            written = (f'Мозги: {provider} — доступен, {model_text}' if ru
                       else f'Mind: {provider} — available, {model_text}')
            spoken = (f'Мозги: провайдер {provider} доступен, {model_text}' if ru
                      else f'Mind: provider {provider} is available, {model_text}')
            severity = 0
        else:
            written = (f'Мозги: {provider} — недоступен, {model_text}' if ru
                       else f'Mind: {provider} — unavailable, {model_text}')
            spoken = (f'Мозги: провайдер {provider} недоступен, {model_text}' if ru
                      else f'Mind: provider {provider} is unavailable, {model_text}')
            severity = 1
        out.append((severity, written, spoken))

    uptime = snap.get('uptime')
    if uptime is not None:
        text, spoken = _duration(uptime, lang)
        out.append((0, f'ПК работает {text}' if ru else f'PC up {text}',
                    f'Компьютер работает {spoken}' if ru else f'PC up {spoken}'))

    yumi = snap.get('yumi_uptime')
    if yumi is not None:
        text, spoken = _duration(yumi, lang)
        out.append((0, f'Юми онлайн {text}' if ru else f'Yumi online {text}',
                    f'Юми онлайн {spoken}' if ru else f'Yumi online {spoken}'))

    return out


def report(snap, lang='ru'):
    """the dense line she says: warnings first, then the quiet facts.

    Returns ``{'text': ..., 'spoken': ..., 'warnings': n}``.  The written line
    keeps short points (« • »), while the voice gets separate sentences and
    units spelt out — a real voice reads «ГБ» and «°C» badly.
    """
    ru = str(lang) == 'ru'
    points = sorted(_points(snap, lang), key=lambda item: -item[0])
    warnings = sum(1 for severity, _, _ in points if severity)
    if not points:
        return {'text': 'Статус недоступен' if ru else 'Status unavailable',
                'spoken': 'Статус недоступен' if ru else 'Status unavailable',
                'warnings': 0}
    written = ' • '.join(('! ' if severity else '') + text
                         for severity, text, _ in points)
    spoken = '. '.join(('Внимание: ' if (ru and severity) else
                        'Warning: ' if severity else '') + text
                       for severity, _, text in points)
    head = 'Статус' if ru else 'Status'
    if not warnings:
        head += ': всё в норме' if ru else ': all good'
    else:
        head += ': есть важное' if ru else ': attention needed'
    return {'text': head + ' • ' + written,
            'spoken': head + '. ' + spoken + '.',
            'warnings': warnings}
