"""Collect and publish a quota snapshot every five minutes."""
import argparse
import fcntl
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from pathlib import Path

# A checkout keeps the components separate. LaunchAgent installs a flat runtime.
HERE = Path(__file__).resolve().parent
COLLECTOR = SERVER = WEB = HERE
if not (HERE / 'quota_snapshot.py').is_file():
    COLLECTOR = HERE.parent / 'collector'
    SERVER = HERE.parent / 'server'
    WEB = HERE.parent / 'web'
    sys.path[:0] = [str(COLLECTOR), str(SERVER), str(WEB)]

import quota
import quota_snapshot
from quota_snapshot import STATE
from quota_wire import IDS, PATH, PORT, UPLOAD_SOCKET, tail_ip, valid_snapshot

INTERVAL = 300


def snapshot(results, collected_at):
    items = {key: dict(id=key, week=None, resetAt=None, fiveHour=None, current=None)
             for key in IDS}
    data = {'collectedAt': collected_at, 'items': list(items.values())}
    for provider, windows in results.items():
        if provider == 'openai_api':
            if len(windows) == 1 and 'grant' in windows[0]:
                data['grant'] = windows[0]['grant']
            continue
        for w in windows:
            group, _, period = w['label'].rpartition(' · ')
            key = provider
            if provider == 'antigravity':
                key = {'Claude/GPT': 'claude', 'Gemini': 'antigravity'}.get(group)
            elif provider == 'gemini_web':
                key = 'web'
            if key not in items:
                continue
            item = items[key]
            value = w['remaining_percent']
            if period.lower() in ('每周', '每周限额', 'weekly limit', 'weekly'):
                item['week'] = value
                if w.get('reset_at'):
                    item['resetAt'] = int(datetime.fromisoformat(w['reset_at']).timestamp())
            elif period.lower() in ('5 小时', '5小时', '5 hours', '5 hour'):
                item['fiveHour'] = value
            elif key == 'web' and period.lower() in ('当前用量', 'current usage'):
                item['current'] = value
    return data


def collect(state, *, local_widget=False):
    with (state / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        report = quota_snapshot.collect(mode='scheduled')
        results = report['results']
        if local_widget:
            try:
                from render_quota import render_report
                render_report(WEB / 'quota-widget.html', report, state / 'Live/QuotaCheck.html')
                api = results.get('openai_api', {})
                print(datetime.now().isoformat(timespec='seconds'), 'widget', report['status'],
                      'api', api.get('error_code') or api.get('status', 'disabled'), flush=True)
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
                # A local rendering error must not interrupt phone updates.
                print('Local widget failed:', type(error).__name__, flush=True)
        rows = {key: item['windows'] for key, item in results.items() if item['status'] == 'ok'}
        return snapshot(rows, int(time.time()))


def publish(host, port, data):
    if not valid_snapshot(data):
        raise ValueError('Invalid quota snapshot')
    # No environment proxies, DNS names or redirects.
    connection = HTTPConnection(host, port, timeout=10)
    try:
        connection.request('PUT', PATH, json.dumps(data).encode(), {'Content-Type': 'application/json'})
        status = connection.getresponse().status
        if status != 204:
            raise HTTPException(f'Upload returned {status}')
    finally:
        connection.close()


def publish_ssh(host, identity, data):
    if not valid_snapshot(data):
        raise ValueError('Invalid quota snapshot')
    # Only a fixed command crosses the remote shell. The snapshot goes over stdin.
    command = (f"/usr/bin/curl -q --noproxy '*' --unix-socket {UPLOAD_SOCKET} "
               "-fsS --max-time 10 -o /dev/null -w '%{http_code}' "
               f"-X PUT --data-binary @- http://localhost{PATH}")
    args = ['/usr/bin/ssh', '-T', '-a', '-x', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
            '-oUpdateHostKeys=no', '-oClearAllForwardings=yes', '-oConnectTimeout=8']
    if identity:
        args.extend(['-oIdentitiesOnly=yes', '-i', str(identity)])
    result = subprocess.run([*args, '--', host, command], input=json.dumps(data).encode(),
                            capture_output=True, timeout=25, check=True)
    if result.stdout.strip() != b'204':
        raise HTTPException('Unexpected SSH upload response')


def live_label(agents, runtime):
    """Reuse an existing job for this runtime, even if its label predates the standalone app."""
    default = 'local.quotacheck-live'
    matches = []
    for path in agents.glob('*.quotacheck-live.plist'):
        job = plistlib.loads(path.read_bytes())
        if job.get('Label') == path.stem and str(runtime / 'live_quota.py') in job.get('ProgramArguments', []):
            matches.append(path.stem)
        elif path.stem == default:
            raise SystemExit('LaunchAgent name is in use by another runtime')
    if len(matches) > 1:
        raise SystemExit('Multiple LaunchAgents reference this QuotaCheck runtime')
    return matches[0] if matches else default


def install(args):
    """Install a complete per-user runtime from this checkout."""
    folder = STATE / 'Live'
    runtime = folder / 'runtime'
    agents = Path.home() / 'Library/LaunchAgents'
    label = live_label(agents, runtime)
    domain = f'gui/{os.getuid()}'
    service = domain + '/' + label
    plist = agents / (label + '.plist')
    codex = quota.find_codex()
    if not codex:
        raise SystemExit('Install Codex CLI or set QUOTACHECK_CODEX_CLI')
    source = args.bin_dir.expanduser().resolve() if args.bin_dir else quota.BIN
    if not args.bin_dir and not source.is_dir():
        source = runtime / 'bin'
    for name in ('agy', 'grok'):
        if not os.access(source / name, os.X_OK):
            raise SystemExit('Run bash collector/install.command first or specify --bin-dir')
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(source / name)], check=True)
    command = ['/usr/bin/python3', '-B', str(runtime / 'live_quota.py'), '--once']
    if args.local_widget:
        command.append('--local-widget')
    if args.ssh:
        command.extend(['--ssh', args.ssh])
        if args.identity:
            command.extend(['--identity', str(args.identity.expanduser().resolve(strict=True))])
    else:
        command.extend(['--server', args.server, '--port', str(args.port)])
    folder.mkdir(parents=True, exist_ok=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    job = dict(Label=label, ProgramArguments=command, WorkingDirectory=str(folder),
               EnvironmentVariables={'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
                                     'QUOTACHECK_CODEX_CLI': codex},
               RunAtLoad=True, StartInterval=INTERVAL,
               StandardOutPath=str(folder / 'job.log'), StandardErrorPath=str(folder / 'job-error.log'))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        (stage / 'runtime/bin').mkdir(parents=True)
        for source_file in (COLLECTOR / 'billing_page.py', COLLECTOR / 'grants.py', COLLECTOR / 'quota.py',
                            COLLECTOR / 'quota.command', COLLECTOR / 'quota_snapshot.py', SERVER / 'quota_wire.py',
                            WEB / 'render_quota.py', WEB / 'quota-widget.html', Path(__file__)):
            shutil.copy2(source_file, stage / 'runtime' / source_file.name)
        for name in ('agy', 'grok'):
            subprocess.run(['/bin/cp', '-cp', str(source / name), str(stage / 'runtime/bin' / name)], check=True)
        (stage / plist.name).write_bytes(plistlib.dumps(job))
        with (STATE / 'run.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            register(service, stage, runtime, plist)


def register(service, stage, runtime, plist):
    domain = service.rsplit('/', 1)[0]
    def ctl(*args, check=True):
        return subprocess.run(['/bin/launchctl', *args], check=check, capture_output=True)
    loaded = ctl('print', service, check=False).returncode == 0
    if loaded:
        ctl('bootout', service)
    changed = []
    try:
        for dest in (runtime, plist):
            backup = stage / ('old-' + dest.name)
            if dest.exists():
                dest.rename(backup)
            changed.append((dest, backup))
            (stage / dest.name).rename(dest)
        ctl('enable', service)
        ctl('bootstrap', domain, str(plist))
    except Exception:
        for dest, backup in reversed(changed):
            if dest.exists():
                dest.rename(stage / dest.name)
            if backup.exists():
                backup.rename(dest)
        if loaded:
            ctl('bootstrap', domain, str(plist))
        raise
    print(f'Installed {service} ({INTERVAL}s)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--server', type=tail_ip)
    target.add_argument('--ssh', help='SSH destination, e.g. user@host')
    parser.add_argument('--identity', type=Path, help='SSH private key path')
    parser.add_argument('--bin-dir', type=Path, help='Directory containing agy and grok')
    parser.add_argument('--local-widget', action='store_true',
                        help='Write a private Live/QuotaCheck.html from the same readings')
    parser.add_argument('--port', type=int, default=PORT)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--once', action='store_true')
    action.add_argument('--install', action='store_true', help='Install the five-minute macOS LaunchAgent')
    args = parser.parse_args()
    if args.identity and not args.ssh:
        parser.error('--identity requires --ssh')
    if args.ssh is not None and (not args.ssh or args.ssh.startswith('-') or args.port != PORT):
        parser.error('Use an SSH destination and configure its port in ~/.ssh/config')
    if not 1 <= args.port <= 65535:
        parser.error('Invalid port')
    if args.install:
        install(args)
        return 0
    if args.bin_dir:
        quota.BIN = args.bin_dir.expanduser().resolve()
    elif not quota.BIN.is_dir():
        quota.BIN = STATE / 'Live/runtime/bin'
    if not all(os.access(quota.BIN / name, os.X_OK) for name in ('agy', 'grok')):
        parser.error('Run bash collector/install.command or specify --bin-dir')
    STATE.mkdir(parents=True, exist_ok=True)
    while True:
        start = time.monotonic()
        try:
            data = collect(STATE, local_widget=args.local_widget)
            if data is not None and args.ssh:
                publish_ssh(args.ssh, args.identity, data)
            elif data is not None:
                publish(args.server, args.port, data)
            print(datetime.now().isoformat(timespec='seconds'), 'uploaded' if data else 'busy, skipped', flush=True)
        except (OSError, HTTPException, ValueError, subprocess.SubprocessError) as error:
            print(datetime.now().isoformat(timespec='seconds'), 'live quota failed:', type(error).__name__, flush=True)
            if args.once:
                return 1
        if args.once:
            return 0 if data else 2
        time.sleep(max(0, INTERVAL - (time.monotonic() - start)))


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
