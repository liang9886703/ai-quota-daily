import json, os, shutil, subprocess, threading
from datetime import datetime
from quota_common import QueryError, TZ, classify, iso, window
from quotacheck_interface import QuotaProvider, Subscription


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


PROVIDER = QuotaProvider(
    'codex_cli', 'remaining', codex,
    (Subscription('codex', 'Codex', '#4285ff', order=10),))
