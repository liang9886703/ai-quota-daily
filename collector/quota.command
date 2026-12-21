#!/usr/bin/python3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from quota import API_PROFILE, API_URL, SOURCES, BIN, PROFILE, TZ, URL, QueryError, query


SERVICES = {
    'api': ('openai_api', 'OpenAI API'),
    'codex': ('codex', 'Codex'),
    'agy': ('antigravity', 'Antigravity'),
    'grok': ('grok', 'Grok / Cursor'),
    'gemini': ('gemini_web', 'Gemini 网页（已用）'),
}

def login_browser(profile, url):
    return ['open', '-na', 'Google Chrome', '--args', '--user-data-dir=' + str(profile),
            '--no-first-run', '--no-default-browser-check', '--disable-background-mode',
            '--disable-sync', '--app=' + url]


LOGIN = {
    'agy': [BIN / 'agy', 'login'],
    'grok': [BIN / 'grok', 'login', '--oauth'],
    'gemini': login_browser(PROFILE, URL),
    'api': login_browser(API_PROFILE, API_URL),
}


def main(args):
    if args == ['disable', 'api']:
        (API_PROFILE / 'enabled').unlink(missing_ok=True)
        print('已停用 API 赠额采集，保留专用浏览器登录。')
        return 0
    if len(args) == 2 and args[0] == 'login' and args[1] in LOGIN:
        if args[1] == 'api':
            API_PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
            print('请登录关联订阅的组织并核对 Credit grants，关闭专用 Chrome 后运行 quota.command api。')
        return subprocess.call(LOGIN[args[1]])
    if set(args) - SERVICES.keys():
        sys.exit('用法：quota.command [codex agy grok gemini api] 或 quota.command login [agy|grok|gemini|api] 或 disable api')
    print('AI 额度一查 · 北京时间', datetime.now(TZ).strftime('%m-%d %H:%M'), flush=True)
    failed = False
    with ThreadPoolExecutor(5) as pool:
        jobs = {pool.submit(query, key): name for alias, (key, name) in SERVICES.items()
                if (not args and key in SOURCES) or alias in args}
        for job in as_completed(jobs):
            print('\n' + jobs[job])
            try:
                for row in job.result():
                    if 'grant' in row:
                        g = row['grant']
                        print(f"  剩余 ${g['remainingCents']/100:.2f} / ${g['totalCents']/100:.2f}，{g['expires']} 到期")
                        if args == ['api']:
                            (API_PROFILE / 'enabled').touch(mode=0o600)
                        continue
                    reset = row['resets_at_text']
                    suffix = '　重置 ' + reset if reset else ''
                    print(f"  {row['label']}　{row['percent']:g}%{suffix}", flush=True)
            except QueryError as error:
                failed = True
                print(f'  查询失败（{error}）', flush=True)
    return int(failed and args == ['api'])


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
