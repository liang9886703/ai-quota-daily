#!/usr/bin/python3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from quota import BIN, PROFILE, TZ, URL, QueryError, query


SERVICES = {
    'codex': ('codex', 'Codex'),
    'agy': ('antigravity', 'Antigravity'),
    'grok': ('grok', 'Grok / Cursor'),
    'gemini': ('gemini_web', 'Gemini 网页（已用）'),
}
LOGIN = {
    'agy': [BIN / 'agy', 'login'],
    'grok': [BIN / 'grok', 'login', '--oauth'],
    'gemini': ['open', '-na', 'Google Chrome', '--args', '--user-data-dir=' + str(PROFILE),
               '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
               '--disable-sync', '--app=' + URL],
}


def main(args):
    if len(args) == 2 and args[0] == 'login' and args[1] in LOGIN:
        return subprocess.call(LOGIN[args[1]])
    if set(args) - SERVICES.keys():
        sys.exit('用法：quota.command [codex agy grok gemini] 或 quota.command login [agy|grok|gemini]')
    print('AI 额度一查 · 北京时间', datetime.now(TZ).strftime('%m-%d %H:%M'), flush=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = {pool.submit(query, key): name for alias, (key, name) in SERVICES.items()
                if not args or alias in args}
        for job in as_completed(jobs):
            print('\n' + jobs[job])
            try:
                for row in job.result():
                    reset = row['resets_at_text']
                    suffix = '　重置 ' + reset if reset else ''
                    print(f"  {row['label']}　{row['percent']:g}%{suffix}", flush=True)
            except QueryError as error:
                print(f'  查询失败（{error}）', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
