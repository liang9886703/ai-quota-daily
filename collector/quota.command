#!/usr/bin/python3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from costs import describe
from quota import PROVIDERS, SOURCES, BIN, TZ, QueryError, query



SERVICES = {
    'api': ('openai_api', 'OpenAI API'),
    'codex': ('codex', 'Codex'),
    'agy': ('antigravity', 'Antigravity'),
    'grok': ('grok', 'Grok / Cursor'),
    'gemini': ('gemini_web', 'Gemini 网页（已用）'),
}

SERVICES = {alias: pair for alias, pair in SERVICES.items() if pair[0] in PROVIDERS}
for key in SOURCES:
    if key not in {entry[0] for entry in SERVICES.values()}:
        SERVICES[key] = (key, key)


def login_browser(profile, url):
    return ['open', '-na', 'Google Chrome', '--args', '--user-data-dir=' + str(profile),
            '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
            '--disable-sync', '--app=' + url]


LOGIN = {
    'agy': [BIN / 'agy', 'login'],
    'grok': [BIN / 'grok', 'login', '--oauth'],
}
if 'gemini_web' in PROVIDERS:
    from providers.quotacheck_gemini_web import PROFILE, URL
    LOGIN['gemini'] = login_browser(PROFILE, URL)
LOGIN = {key: value for key, value in LOGIN.items() if key in SERVICES}


def main(args):
    if len(args) == 2 and args[0] == 'login' and args[1] in LOGIN:
        return subprocess.call(LOGIN[args[1]])
    if set(args) - SERVICES.keys():
        sys.exit('用法：quota.command [codex agy grok gemini api] 或 quota.command login [agy|grok|gemini]')
    print('AI 额度一查 · 北京时间', datetime.now(TZ).strftime('%m-%d %H:%M'), flush=True)
    failed = False
    with ThreadPoolExecutor(min(8, len(SERVICES))) as pool:
        jobs = {pool.submit(query, key): name for alias, (key, name) in SERVICES.items()
                if (not args and key in SOURCES) or alias in args}
        for job in as_completed(jobs):
            print('\n' + jobs[job])
            try:
                for row in job.result():
                    if 'costs' in row:
                        print('  ' + describe(row['costs']))
                        continue
                    reset = row['resets_at_text']
                    suffix = '　重置 ' + reset if reset else ''
                    print(f"  {row['label']}　{row['percent']:g}%{suffix}", flush=True)
            except QueryError as error:
                failed = True
                detail = ' · 本月尚无费用明细，金额未知' if str(error) == 'costs_empty' else ''
                print(f'  暂无（{error}）{detail}', flush=True)
    return int(failed and args == ['api'])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
