"""Read usage without issuing model prompts. Only normalized data leaves this module."""
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

from grants import parse_grant


TZ = ZoneInfo('Asia/Shanghai')
BIN = Path(__file__).resolve().parent / 'bin'
PROFILE = Path.home() / 'Library/Application Support/QuotaCheck/Gemini'
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
URL = 'https://gemini.google.com/usage'
API_PROFILE = PROFILE.parent / 'OpenAI'
API_URL = 'https://platform.openai.com/settings/organization/billing/credit-grants'
SOURCES = {
    'codex': ('codex_cli', 'remaining'),
    'antigravity': ('agy_usage', 'remaining'),
    'grok': ('grok_usage', 'remaining'),
    'gemini_web': ('gemini_usage_page', 'used'),
}


# Separate opt-in profile. Never read or copy the user's normal browser profile.
if (API_PROFILE / 'enabled').is_file():
    SOURCES['openai_api'] = ('openai_credit_grants', 'remaining')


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


def find_codex():
    # launchd does not inherit the interactive shell's PATH.
    configured = os.environ.get('QUOTACHECK_CODEX_CLI')
    candidates = [configured] if configured else [
        'codex',
        '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex',
        '/Applications/Codex.app/Contents/Resources/codex',
    ]
    for path in candidates:
        executable = shutil.which(path)
        if executable:
            return os.path.abspath(executable)
    return None


def read_codex_limits(executable, timeout=35):
    """Use the CLI's stdio protocol without creating a thread or starting a turn."""
    with subprocess.Popen([executable, 'app-server', '--stdio'], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        def send(message):
            proc.stdin.write((json.dumps(message) + '\n').encode())
            proc.stdin.flush()

        def receive(request_id):
            for line in proc.stdout:
                message = json.loads(line)
                if 'method' in message or message.get('id') != request_id:
                    continue
                if message.get('error'):
                    raise QueryError(classify(str(message['error'])))
                return message['result']
            raise QueryError('command_failed')

        # Bound both replies, including an unresponsive server in a worker thread.
        timed_out = False

        def expire():
            nonlocal timed_out
            timed_out = True
            proc.kill()

        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            send({'method': 'initialize', 'id': 1, 'params': {'clientInfo': {
                'name': 'quotacheck', 'title': 'QuotaCheck', 'version': '1.0.0'}}})
            receive(1)
            send({'method': 'initialized'})
            send({'method': 'account/rateLimits/read', 'id': 2})
            return receive(2)
        finally:
            timer.cancel()
            timer.join()
            proc.stdin.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if timed_out:
                raise QueryError('timeout') from None


def codex():
    executable = find_codex()
    if not executable:
        raise QueryError('command_failed')
    payload = read_codex_limits(executable)
    buckets = payload.get('rateLimitsByLimitId') or {}
    usage = buckets.get('codex') or payload.get('rateLimits') or {}
    if usage.get('limitId') not in (None, 'codex'):
        raise QueryError('parse_error')
    rows = []
    for key in ('primary', 'secondary'):
        item = usage.get(key)
        if item:
            minutes = item.get('windowDurationMins')
            label = {300: '5 小时', 10080: '每周', None: key}.get(minutes, f'{minutes} 分钟')
            reset = item.get('resetsAt')
            if reset is not None:
                reset = iso(datetime.fromtimestamp(reset, TZ))
            rows.append(window(label, 100 - item['usedPercent'], 'remaining', reset))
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


def chrome_page(profile, url):
    lock = profile / 'SingletonLock'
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
    if url == API_URL:
        from billing_page import VerificationPending, billing_table
        try:
            return billing_table(CHROME, profile, url)
        except VerificationPending:
            raise QueryError('verification_pending') from None
        except TimeoutError:
            raise QueryError('timeout') from None
    return run(CHROME, '--headless=new', '--user-data-dir=' + str(profile),
               '--disable-background-mode', '--disable-sync', '--no-first-run',
               '--disable-extensions', '--timeout=15000', '--dump-dom', url)


def gemini_web():
    html = chrome_page(PROFILE, URL)
    page = Page()
    page.feed(html)
    return parse_gemini(page.words)


def openai_api():
    if not API_PROFILE.is_dir():
        raise QueryError('auth')
    html = chrome_page(API_PROFILE, API_URL)
    grant = parse_grant(html, datetime.now(TZ).date())
    if grant is None:
        page = Page()
        page.feed(html)
        if any(re.fullmatch('登录|sign in|log in|email address|邮箱地址', w, re.I) for w in page.words):
            raise QueryError('auth')
        if any('No credit grants found' in w for w in page.words):
            raise QueryError('no_grant')
        raise QueryError('page_incomplete')
    row = window('API 赠额', 100 * grant['remainingCents'] / grant['totalCents'], 'remaining')
    return [dict(row, grant=grant)]


QUERIES = {'openai_api': openai_api, 'codex': codex, 'antigravity': antigravity, 'grok': grok, 'gemini_web': gemini_web}


def query(provider):
    try:
        rows = QUERIES[provider]()
        if not rows:
            raise QueryError('parse_error')
        return rows
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError):
        raise QueryError('parse_error') from None
    except OSError:
        raise QueryError('command_failed') from None
