"""Private organization costs via a fixed worker or an explicitly enabled scli."""
import fcntl
import json
import os
import re
import subprocess
import socket
import stat
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode

STATE = Path.home() / 'Library/Application Support/QuotaCheck/Costs'
RUNNER = Path.home() / '.codex/skills/agent-use-secrets/scripts/run.py'
HERE = Path(__file__).resolve().parent
SCLI = HERE / 'bin/scli' if HERE == STATE.parent / 'runtime' else Path.home() / '.local/bin/scli'
BUDGET = 100
DAY = 86400
ERRORS = {'costs_auth', 'costs_org', 'costs_response', 'costs_network', 'costs_empty',
          'costs_currency', 'costs_month', 'costs_rate_limit', 'costs_unconfigured'}


class CostsError(Exception):
    """Only fixed codes may leave the worker."""


def monthly_budget():
    """Keep the user's budget local, separate from the organization costs request."""
    try:
        raw = (STATE / 'budget-usd').read_text().strip()
    except FileNotFoundError:
        return BUDGET
    except (OSError, ValueError):
        return None
    return int(raw) if re.fullmatch('[1-9][0-9]{0,5}', raw) else None


def month(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m')


def get_page(params, key, organizations):
    # No proxies, redirects, raw body logging or model requests.
    connection = HTTPSConnection('api.openai.com', timeout=10)
    try:
        connection.request('GET', '/v1/organization/costs?' + urlencode(params), headers={
            'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise CostsError('costs_auth')
        if response.status == 429:
            raise CostsError('costs_rate_limit')
        if response.status != 200:
            raise CostsError('costs_network')
        # The fixed task maps exactly one organization-scoped Admin key.
        # A response may omit this header. Never mix organizations across pages.
        organization = response.getheader('openai-organization')
        if organization:
            organizations.add(organization)
            if len(organizations) > 1:
                raise CostsError('costs_org')
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise CostsError('costs_response')
        return json.loads(raw, parse_float=Decimal)
    finally:
        connection.close()


def aggregate(as_of, fetch):
    """One immutable UTC interval across all cursor pages. Never return a partial sum."""
    start = int(datetime.fromtimestamp(as_of, timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0).timestamp())
    if start == as_of:
        raise CostsError('costs_empty')
    params = dict(start_time=start, end_time=as_of, bucket_width='1d', limit=31)
    days, cursors = set(), set()
    total = Decimal(0)
    count = 0
    while True:
        page = fetch(dict(params))
        if (not isinstance(page, dict) or page.get('object') != 'page'
                or type(page.get('has_more')) is not bool or not isinstance(page.get('data'), list)
                or (page['has_more'] and not page['data'])):
            raise CostsError('costs_response')
        for bucket in page['data']:
            t, end = bucket['start_time'], bucket['end_time']
            if (type(t) is not int or type(end) is not int or t % DAY or not start <= t < as_of
                    or t in days or end not in (t + DAY, min(as_of, t + DAY))
                    or bucket.get('object') != 'bucket' or not isinstance(bucket['results'], list)):
                raise CostsError('costs_response')
            days.add(t)
            for row in bucket['results']:
                amount = row['amount']
                if row.get('object') != 'organization.costs.result':
                    raise CostsError('costs_response')
                if amount['currency'] not in ('usd', 'USD'):
                    raise CostsError('costs_currency')
                value = amount['value']
                if type(value) not in (Decimal, int):
                    raise CostsError('costs_response')
                value = Decimal(value)
                if not value.is_finite() or value.as_tuple().exponent < -18 or value.adjusted() > 11:
                    raise CostsError('costs_response')
                with localcontext() as ctx:
                    ctx.prec = 42
                    total += value
                count += 1
        cursor = page.get('next_page')
        if not page['has_more']:
            if cursor is not None:
                raise CostsError('costs_response')
            break
        if not isinstance(cursor, str) or not cursor or len(cursor) > 8192 or cursor in cursors or len(cursors) >= 31:
            raise CostsError('costs_response')
        cursors.add(cursor)
        params['page'] = cursor
    if not count:
        raise CostsError('costs_empty')
    if total.adjusted() > 11:
        raise CostsError('costs_response')
    return dict(month=month(as_of), asOf=as_of, spentUSD=format(total, 'f'), budgetUSD=BUDGET)


def worker():
    """Called only by an approved fixed task. No environment passed to any subprocess."""
    key = os.environ.get('OPENAI_ADMIN_KEY')
    if not key:
        return {'error': 'costs_unconfigured'}
    if key.startswith('sk-proj-'):
        return {'error': 'costs_auth'}
    organizations = set()
    try:
        return aggregate(int(time.time()), lambda params: get_page(params, key, organizations))
    except CostsError as exc:
        return {'error': str(exc)}
    except (HTTPException, OSError):
        return {'error': 'costs_network'}
    except (ArithmeticError, TypeError, ValueError, AttributeError, KeyError, RecursionError):
        return {'error': 'costs_response'}


def socket_path(uid):
    # Use the sticky system temp directory, independent of both users' HOME/TMPDIR.
    return f'/private/tmp/quotacheck-costs-{uid}.sock'


def peer_uid(conn):
    # Python on macOS does not expose getpeereid directly.
    if sys.platform == 'darwin':
        import ctypes
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        if ctypes.CDLL(None).getpeereid(conn.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
            raise OSError('peer unavailable')
        return uid.value
    import struct
    return struct.unpack('iII', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def send_summary(caller_uid):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3)
        conn.connect(socket_path(caller_uid))
        if peer_uid(conn) != caller_uid:
            return 1
        data = worker()
        conn.sendall(json.dumps(data).encode())
        return int('error' in data)


def run_worker():
    # The sole argument is pinned by root policy, never supplied by the caller.
    if len(sys.argv) != 2 or not re.fullmatch('[1-9][0-9]{0,9}', sys.argv[1]):
        return 1
    caller = int(sys.argv[1])
    if os.getuid() in (0, caller):
        return 1
    try:
        return send_summary(caller)
    except OSError:
        return 1


def exchange(task, worker_uid):
    path = socket_path(os.getuid())
    try:
        stale = os.lstat(path)
    except FileNotFoundError:
        pass
    else:
        if stale.st_uid != os.getuid() or not stat.S_ISSOCK(stale.st_mode):
            raise CostsError('costs_wrapper')
        os.unlink(path)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(path)
        try:
            # Other users can connect but neither side trusts an unverified peer.
            os.chmod(path, 0o622)
            listener.listen(1)
            job = subprocess.run(['/usr/bin/python3', '-IS', './scripts/run.py', task],
                                 cwd=RUNNER.parent.parent, capture_output=True, timeout=330)
            listener.settimeout(1)
            conn, _ = listener.accept()
            with conn:
                if peer_uid(conn) != worker_uid:
                    raise CostsError('costs_wrapper')
                conn.settimeout(1)
                with conn.makefile('rb') as stream:
                    raw = stream.read(513)
                if len(raw) > 512:
                    raise CostsError('costs_response')
                data = json.loads(raw)
            if job.returncode or job.stdout.strip() != b'OK':
                if not isinstance(data, dict) or set(data) != {'error'}:
                    raise CostsError('costs_wrapper')
            return data
        finally:
            os.unlink(path)


def scli_page(params):
    """Single organization, ungrouped, at most 31 daily buckets. Never log either stream."""
    if not SCLI.is_file():
        raise CostsError('costs_unconfigured')
    try:
        job = subprocess.run(
            [str(SCLI), 'openai', 'admin', 'GET', 'organization/costs?' + urlencode(params)],
            env={'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'},
            stdin=subprocess.DEVNULL, capture_output=True, timeout=190)
    except subprocess.TimeoutExpired:
        raise CostsError('costs_network') from None
    if job.returncode:
        status = job.stderr.partition(b'\n')[0]
        if status in (b'HTTP 401', b'HTTP 403'):
            raise CostsError('costs_auth')
        if status == b'HTTP 429':
            raise CostsError('costs_rate_limit')
        if status.startswith((b'HTTP ', b'scli: ')):
            raise CostsError('costs_network')
        raise CostsError('costs_wrapper')
    if len(job.stdout) > 2_000_000:
        raise CostsError('costs_response')
    page = json.loads(job.stdout, parse_float=Decimal)
    # scli does not expose organization headers. Never mix pages across invocations.
    if not isinstance(page, dict) or page.get('has_more') is not False:
        raise CostsError('costs_response')
    return page


def configured_costs():
    if (STATE / 'scli').is_file():
        if (STATE / 'task').exists() or (STATE / 'scli').stat().st_size:
            raise CostsError('costs_unconfigured')
        try:
            return aggregate(int(time.time()), scli_page)
        except (ArithmeticError, TypeError, ValueError, AttributeError, KeyError, RecursionError):
            raise CostsError('costs_response') from None
    task = (STATE / 'task').read_text().strip()
    if not re.fullmatch('[a-z][a-z0-9_-]{0,39}', task) or task == 'check' or not RUNNER.is_file():
        raise CostsError('costs_unconfigured')
    uid = int((STATE / 'worker-uid').read_text().strip())
    if uid <= 0 or uid == os.getuid():
        raise CostsError('costs_unconfigured')
    return exchange(task, uid)


def read_costs():
    """Never switch credential sources implicitly or fall back to a browser."""
    try:
        with (STATE / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data = configured_costs()
    except FileNotFoundError:
        raise CostsError('costs_unconfigured') from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise CostsError('costs_wrapper') from None
    if not isinstance(data, dict):
        raise CostsError('costs_response')
    if 'error' in data:
        code = data['error']
        raise CostsError(code if isinstance(code, str) and code in ERRORS else 'costs_response')
    if (set(data) != {'month', 'asOf', 'budgetUSD', 'spentUSD'} or type(data['asOf']) is not int
            or not 0 < data['asOf'] <= int(time.time())
            or type(data['budgetUSD']) is not int or data['budgetUSD'] != BUDGET
            or not isinstance(data['spentUSD'], str)
            or not re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,18})?', data['spentUSD'])):
        raise CostsError('costs_response')
    if data['month'] != month(data['asOf']) or data['month'] != month(time.time()):
        raise CostsError('costs_month')
    data['budgetUSD'] = monthly_budget()
    if data['budgetUSD'] is None:
        raise CostsError('costs_unconfigured')
    return data


def describe(data):
    with localcontext() as ctx:
        ctx.prec = 42
        amount = Decimal(data['spentUSD'])
        left = data['budgetUSD'] - amount
        label = '超预算' if left < 0 else '预算剩余'
        stamp = datetime.fromtimestamp(data['asOf'], timezone.utc).strftime('%Y-%m-%d %H:%M')
        return f'{stamp} UTC · 已消费 ${amount:f} / 月预算 ${data["budgetUSD"]} · {label} ${abs(left):f}'


if __name__ == '__main__':
    sys.exit(run_worker())
