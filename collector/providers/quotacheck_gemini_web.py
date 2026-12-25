import os, re, socket
from pathlib import Path
from html.parser import HTMLParser
from quota_common import QueryError, run, window

PROFILE = Path.home() / 'Library/Application Support/QuotaCheck/Gemini'
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
URL = 'https://gemini.google.com/usage'

from quotacheck_interface import QuotaProvider, Subscription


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
    return run(CHROME, '--headless=new', '--user-data-dir=' + str(profile),
               '--disable-background-mode', '--disable-sync', '--no-first-run',
               '--disable-extensions', '--timeout=15000', '--dump-dom', url)


def gemini_web():
    html = chrome_page(PROFILE, URL)
    page = Page()
    page.feed(html)
    return parse_gemini(page.words)


PROVIDER = QuotaProvider(
    'gemini_usage_page', 'used', gemini_web,
    (Subscription('web', 'Gemini Web', '#ef4444', order=50),))
