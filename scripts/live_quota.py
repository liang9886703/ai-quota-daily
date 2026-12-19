"""Collect and publish independently of the daily archive, every five minutes."""
import argparse
import fcntl
import json
import os
import plistlib
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import quota
from daily_quota import check
from quota_wire import IDS, PATH, PORT, UPLOAD_SOCKET, tail_ip, valid_snapshot

STATE = Path.home() / 'Library/Application Support/QuotaCheck/Daily'
INTERVAL = 300


def snapshot(results, collected_at):
    items = {key: dict(id=key, week=None, resetAt=None, fiveHour=None, current=None)
             for key in IDS}
    for provider, windows in results.items():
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
    return {'collectedAt': collected_at, 'items': list(items.values())}


def collect(state):
    with (state / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        with ThreadPoolExecutor(len(quota.SOURCES)) as pool:
            rows = {k: result[0] for k, result in zip(quota.SOURCES, pool.map(check, quota.SOURCES))}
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


def install(args):
    """Install a separate per-user LaunchAgent, reusing the daily collector's tools."""
    label = 'com.songskills.quotacheck-live'
    domain = f'gui/{os.getuid()}'
    folder = STATE.parent / 'Live'
    plist = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
    daily = plist.with_name('com.songskills.quotacheck-daily.plist')
    env = plistlib.loads(daily.read_bytes())['EnvironmentVariables']
    for name in ('agy', 'grok'):
        if not os.access(STATE / 'runtime/bin' / name, os.X_OK):
            raise SystemExit('Install the daily collector first')
    command = ['/usr/bin/python3', '-B', str(folder / 'live_quota.py'), '--once']
    if args.ssh:
        command.extend(['--ssh', args.ssh])
        if args.identity:
            command.extend(['--identity', str(args.identity.expanduser().resolve(strict=True))])
    else:
        command.extend(['--server', args.server, '--port', str(args.port)])
    folder.mkdir(parents=True, exist_ok=True)
    for name in ('quota.py', 'daily_quota.py', 'quota_wire.py', 'live_quota.py'):
        source = Path(__file__).resolve().with_name(name)
        if source != folder / name:
            shutil.copyfile(source, folder / name)
    plist.write_bytes(plistlib.dumps(dict(
        Label=label, ProgramArguments=command, WorkingDirectory=str(folder),
        EnvironmentVariables={k: env[k] for k in ('PATH', 'QUOTACHECK_CODEX_CLI')},
        RunAtLoad=True, StartInterval=INTERVAL,
        StandardOutPath=str(folder / 'job.log'), StandardErrorPath=str(folder / 'job-error.log'))))
    subprocess.run(['/bin/launchctl', 'bootout', domain + '/' + label], stderr=subprocess.DEVNULL)
    subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(plist)], check=True)
    print(f'Installed {label} ({INTERVAL}s)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--server', type=tail_ip)
    target.add_argument('--ssh', help='SSH destination, e.g. user@host')
    parser.add_argument('--identity', type=Path, help='SSH private key path')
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
    if not all((quota.BIN / name).is_file() for name in ('agy', 'grok')):
        quota.BIN = STATE / 'runtime/bin'
    STATE.mkdir(parents=True, exist_ok=True)
    while True:
        start = time.monotonic()
        try:
            data = collect(STATE)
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
