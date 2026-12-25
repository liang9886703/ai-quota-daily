import re
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
BIN = Path(__file__).resolve().parent / 'bin'


class QueryError(Exception):
    """Only a fixed diagnostic code may be logged."""


def classify(message):
    rules = [
        ('tls', r'certificate|x509|ssl|tls|(-1200|-9816)\b'),
        ('timeout', r'timed? ?out|deadline exceeded'),
        ('network', r'\beof\b|network|connection|resolve host|dns|socket|offline|sending request'),
        ('rate_limit', r'rate.limit|too many requests|\b429\b'),
        ('auth', r'not (signed|logged) in|unauthori[sz]ed|authentication required|not authenticated|invalid_grant|please log in|login required|requires chatgpt|\b401\b'),
        ('forbidden', r'permission denied|forbidden|\b403\b'),
    ]
    for code, pattern in rules:
        if re.search(pattern, message, re.I):
            return code
    return 'command_failed'


def run(*args):
    try:
        proc = subprocess.run(args, cwd=BIN if BIN.is_dir() else BIN.parent, timeout=35, capture_output=True,
                              text=True, errors='replace')
    except subprocess.TimeoutExpired:
        raise QueryError('timeout') from None
    except OSError:
        raise QueryError('command_failed') from None
    if proc.returncode:
        raise QueryError(classify(proc.stderr + '\n' + proc.stdout[:2048]))
    return proc.stdout


def iso(value):
    return value.astimezone(TZ).isoformat(timespec='seconds')


def parse_reset(text, observed):
    """Retain ambiguous clock-only text without inventing the calendar date."""
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if dt.tzinfo:
            return iso(dt)
    except ValueError:
        pass
    match = re.fullmatch(r'(\d{1,2})[-月](\d{1,2})日?\s*(\d{1,2}):(\d{2})', text)
    if not match:
        return None
    for year in (observed.year, observed.year + 1):
        try:
            dt = datetime(year, *map(int, match.groups()), tzinfo=TZ)
        except ValueError:
            continue
        if -60 <= (dt - observed).total_seconds() <= 32 * 86400:
            return iso(dt)
    return None


def window_kind(label):
    period = label.rpartition(' · ')[2].lower()
    if period in ('每周', '每周限额', 'weekly limit', 'weekly'):
        return 'weekly'
    if period in ('5 小时', '5小时', '5 hours', '5 hour'):
        return '5h'
    if period in ('当前用量', 'current usage'):
        return 'current'
    return 'other'


def window(label, value, kind, reset=None, observed=None):
    percent = round(float(value), 4)
    if not 0 <= percent <= 100:
        raise ValueError('invalid percentage')
    other = round(100 - percent, 4)
    timestamp = parse_reset(reset, observed or datetime.now(TZ))
    display = reset or None
    if timestamp and reset and 'T' in reset:
        display = datetime.fromisoformat(timestamp).strftime('%m-%d %H:%M')
    return {
        'kind': window_kind(label), 'unit': 'percent',
        'label': label, 'percent': percent, 'resets_at_text': display,
        'remaining_percent': percent if kind == 'remaining' else other,
        'used_percent': percent if kind == 'used' else other,
        'reset_at': timestamp,
    }


def remaining(label, item):
    value = round(100 - float(item['usedPercent']), 1)
    return window(label, value, 'remaining', item.get('resetsAt'))
