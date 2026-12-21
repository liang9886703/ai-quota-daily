"""Wait for the visible billing table using a private pipe to the dedicated Chrome instance."""
import json
import os
import select
import subprocess
import time
from html import escape


class VerificationPending(Exception):
    """The site has not released the billing page to the signed-in user."""


def billing_table(chrome, profile, url, *, timeout=55):
    # Chrome reads fd 3 and writes fd 4. Keep these private, with no debugging TCP port.
    cmd = ['/bin/sh', '-c', 'exec "$@" 3<&0 4>&1 </dev/null >/dev/null', 'chrome',
           chrome, '--no-startup-window', '--user-data-dir=' + str(profile), '--disable-background-mode',
           '--disable-sync', '--no-first-run', '--disable-extensions', '--remote-debugging-pipe']
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    ident = 0

    def call(method, params=None, session=None):
        nonlocal ident
        ident += 1
        message = dict(id=ident, method=method, params=params or {})
        if session:
            message['sessionId'] = session
        proc.stdin.write(json.dumps(message).encode() + b'\0')
        proc.stdin.flush()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if b'\0' not in buffer:
                if not select.select([proc.stdout], [], [], remaining)[0]:
                    raise TimeoutError()
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk or len(buffer) > 4_000_000:
                    raise OSError('Chrome pipe closed')
                buffer.extend(chunk)
                continue
            raw, _, rest = buffer.partition(b'\0')
            buffer[:] = rest
            result = json.loads(raw)
            if result.get('id') == ident:
                if 'error' in result and method != 'Runtime.evaluate':
                    raise OSError('Chrome command failed')
                return result.get('result', {})

    # Only return visible credit table cells. Never read session data or other page contents.
    check = r"""(() => {
        const text = document.body?.innerText || '';
        if (/^(Sign in|Log in|Email address|登录|邮箱地址)$/im.test(text)) return ['auth'];
        if (location.origin !== 'https://platform.openai.com' ||
            !location.pathname.endsWith('/billing/credit-grants')) return ['redirect'];
        if (/请稍候|just a moment/i.test(document.title)) return ['verification'];
        if (/No credit grants found|暂无赠额/i.test(text)) return ['none'];
        const tables = Array.from(document.querySelectorAll('table')).filter(t => t.offsetWidth);
        const rows = tables.flatMap(t => Array.from(t.rows).filter(r=>r.offsetWidth && r.cells.length === 4)
            .map(r => Array.from(r.cells,c=>c.innerText.trim())));
        if (rows.length && rows.some(row=>row[2].includes('$'))) return ['table',rows];
        return ['loading'];
    })()"""
    pending = False
    try:
        target = call('Target.createTarget', {'url': 'about:blank', 'background': True,
                                              'newWindow': True, 'windowState': 'minimized'})['targetId']
        session = call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']
        call('Page.navigate', {'url': url}, session)
        while time.monotonic() < deadline:
            result = call('Runtime.evaluate', {'expression': check, 'returnByValue': True}, session)
            state = result.get('result', {}).get('value') or ['no-evaluation']
            if state[0] != 'no-evaluation':
                pending = state[0] == 'verification'
            if state[0] == 'table':
                return '<table>' + ''.join('<tr>' + ''.join('<td>' + escape(v) + '</td>' for v in row)
                                          + '</tr>' for row in state[1]) + '</table>'
            if state[0] == 'auth':
                return '<p>Sign in</p>'
            if state[0] == 'none':
                return '<p>No credit grants found</p>'
            time.sleep(1)
        raise TimeoutError()
    except TimeoutError:
        if pending:
            raise VerificationPending() from None
        raise
    finally:
        try:
            proc.stdin.write(b'{"id":0,"method":"Browser.close"}\0')
            proc.stdin.flush()
        except OSError:
            pass
        try:
            proc.wait(6)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdin.close()
        proc.stdout.close()
