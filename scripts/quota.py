"""Read usage without issuing model prompts. Only normalized data leaves this module."""
import json
import os
import re
import socket
import subprocess
import tempfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo


TZ = ZoneInfo('Asia/Shanghai')
BIN = Path(__file__).resolve().parent / 'bin'
PROFILE = Path.home() / 'Library/Application Support/QuotaCheck/Gemini'
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
URL = 'https://gemini.google.com/usage'
SOURCES = {
    'codex': ('codexbar_oauth', 'remaining'),
    'antigravity': ('agy_usage', 'remaining'),
    'grok': ('grok_usage', 'remaining'),
    'gemini_web': ('gemini_usage_page', 'used'),
}


class QueryError(Exception):
    """Only a fixed diagnostic code may be logged."""


def classify(message):
    rules = [
        ('tls', r'certificate|x509|ssl|tls|(-1200|-9816)\b'),
        ('timeout', r'timed? ?out|deadline exceeded'),
        ('network', r'\beof\b|network|connection|resolve host|dns|socket|offline|sending request'),
        ('rate_limit', r'rate.limit|too many requests|\b429\b'),
        ('auth', r'not (signed|logged) in|unauthori[sz]ed|authentication required|invalid_grant|please log in|login required|\b401\b'),
        ('forbidden', r'permission denied|forbidden|\b403\b'),
    ]
    for code, pattern in rules:
        if re.search(pattern, message, re.I):
            return code
    return 'command_failed'


def run(*args):
    try:
        proc = subprocess.run(args, cwd=BIN, timeout=35, capture_output=True,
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
        'label': label, 'percent': percent, 'resets_at_text': display,
        'remaining_percent': percent if kind == 'remaining' else other,
        'used_percent': percent if kind == 'used' else other,
        'reset_at': timestamp,
    }


def remaining(label, item):
    value = round(100 - float(item['usedPercent']), 1)
    return window(label, value, 'remaining', item.get('resetsAt'))


def codex():
    payload = json.loads(run(BIN / 'codexbar', 'usage', '--provider', 'codex',
                             '--source', 'oauth', '--json'))[0]
    if payload.get('error'):
        raise QueryError(classify(str(payload['error'])))
    usage = payload['usage']
    rows = []
    for key in ('primary', 'secondary'):
        item = usage.get(key)
        if item:
            minutes = item['windowMinutes']
            label = {300: '5 小时', 10080: '每周'}.get(minutes, f'{minutes} 分钟')
            rows.append(remaining(label, item))
    return rows


def antigravity():
    data = json.loads(run(BIN / 'agy', 'usage', '--json'))
    rows = []
    for line in data['response'].splitlines():
        if '\t' not in line:
            raise QueryError(classify(line))
        name, period, value, when = line.split('\t')
        name = name.replace(' Models', '').replace('Claude and GPT models', 'Claude/GPT')
        period = period.replace('Weekly Limit Remaining', '每周').replace('Five Hour Limit Remaining', '5 小时')
        rows.append(window(f'{name} · {period}', value.strip().removesuffix('%'), 'remaining', when))
    return rows


def grok():
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        data = json.loads(run(BIN / 'grok', 'usage', '--json', '--leader-socket', tmp + '/q.sock'))
    if data['status'] != 'ok':
        raise QueryError(classify(str(data)))
    period = data['period'].replace('weekly', '每周')
    return [remaining(f"{data['plan']} · {period}", data)]


class Page(HTMLParser):
    hidden = {'script', 'style', 'noscript', 'svg'}

    def __init__(self):
        super().__init__()
        self.skip = 0
        self.words = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.words.append(data.strip())


def parse_gemini(words):
    rows = []
    label = None
    for word in words:
        if re.fullmatch(r'当前用量|每周限额|current usage|weekly limit|\d+\s*(?:小时|hours?)', word, re.I):
            if label and percent is not None:
                rows.append(window(label, percent, 'used', reset))
            label, percent, reset = word, None, None
        elif label:
            usage = re.fullmatch(r'(?:已使用|已用|used)\s*([\d.]+)\s*[%％]|([\d.]+)\s*[%％]\s*used', word, re.I)
            when = re.fullmatch(r'(?:重置(?:时间)?|resets?(?:\s+at)?)[：:\s]*(.{1,48})', word, re.I)
            if usage:
                percent = usage.group(1) or usage.group(2)
            if when and '@' not in word:
                reset = when.group(1)
    if label and percent is not None:
        rows.append(window(label, percent, 'used', reset))
    if not rows and any(s.lower() in ('登录', 'sign in') for s in words):
        raise QueryError('auth')
    if not rows:
        raise QueryError('page_incomplete')
    return rows


def gemini_web():
    lock = PROFILE / 'SingletonLock'
    if lock.is_symlink():
        host, _, pid = os.readlink(lock).rpartition('-')
        if host != socket.gethostname() or not pid.isdecimal():
            raise QueryError('chrome_in_use')
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            pass  # Chrome can recover its own orphaned lock.
        else:
            raise QueryError('chrome_in_use')
    html = run(CHROME, '--headless=new', '--user-data-dir=' + str(PROFILE),
               '--disable-background-mode', '--disable-sync', '--no-first-run',
               '--disable-extensions', '--timeout=15000', '--dump-dom', URL)
    page = Page()
    page.feed(html)
    return parse_gemini(page.words)


QUERIES = {'codex': codex, 'antigravity': antigravity, 'grok': grok, 'gemini_web': gemini_web}


def query(provider):
    try:
        rows = QUERIES[provider]()
        if not rows:
            raise QueryError('parse_error')
        return rows
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        raise QueryError('parse_error') from None
    except OSError:
        raise QueryError('command_failed') from None
