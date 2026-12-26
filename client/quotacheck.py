"""Collect and publish a quota snapshot every five minutes."""
import argparse

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from http.client import HTTPException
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
import quota_common
import quotacheck_engine as quota_snapshot
from quota_snapshot import STATE
from quota_wire import PORT, tail_ip
from outputs.relay import legacy_payload, publish, publish_ssh, snapshot

INTERVAL = 300


def collect(state, *, local_widget=False):
    report = quota_snapshot.collect(mode='scheduled')
    quota_snapshot.save_latest(state, report)
    rows = {key: item['windows'] if item['status'] == 'ok' else []
            for key, item in report['results'].items()}
    payload = snapshot(rows, int(time.time()))
    if local_widget:
        try:
            from render_quota import render_report
            render_report(WEB / 'quota-widget.html', report, state / 'QuotaCheck.html',
                          private_costs=payload.get('costs'), private='openai_api' in quota.PROVIDERS,
                          private_budget=payload.get('budgetUSD'))
        except Exception as error:
            print('Local widget failed:', type(error).__name__, flush=True)
    return payload


def export_snapshot(state):
    # The optional private consumer owns delivery retries, never provider queries.
    if (HERE / 'daily_quota.py').is_file():
        import daily_quota
        return daily_quota.run(HERE / 'drive.json', state / 'latest.json')
    return 0


LABEL = 'local.quotacheck'


def installed_jobs(agents, state):
    """Match by executable path as well as label. Never retire unrelated agents."""
    jobs = {}
    for pattern, script in [('*.quotacheck-live.plist', 'Live/runtime/live_quota.py'),
                            ('*.quotacheck-daily.plist', 'Daily/runtime/daily_quota.py'),
                            (LABEL + '.plist', 'runtime/quotacheck.py')]:
        for path in agents.glob(pattern):
            job = plistlib.loads(path.read_bytes())
            args = job.get('ProgramArguments', [])
            if job.get('Label') == path.stem and args[2:3] == [str(state / script)]:
                jobs[path] = job
            elif path.stem == LABEL:
                raise SystemExit('LaunchAgent name already in use')
    return jobs


def install(args, *, drive=None):
    """Install a complete per-user runtime from this checkout."""
    folder = STATE
    runtime = folder / 'runtime'
    agents = Path.home() / 'Library/LaunchAgents'
    label = LABEL
    jobs = installed_jobs(agents, STATE)
    if drive is None and any(p.stem.endswith('-daily') for p in jobs):
        raise SystemExit('Migrate with the private Drive installer to preserve delivery')
    domain = f'gui/{os.getuid()}'
    service = domain + '/' + label
    plist = agents / (label + '.plist')
    codex = quota.find_codex() if 'codex' in quota.SOURCES else ''
    if 'codex' in quota.SOURCES and not codex:
        raise SystemExit('Install Codex CLI or set QUOTACHECK_CODEX_CLI')
    source = args.bin_dir.expanduser().resolve() if args.bin_dir else quota.BIN
    if not args.bin_dir and not source.is_dir():
        source = next((x / 'bin' for x in (runtime, STATE / 'Live/runtime', STATE / 'Daily/runtime')
                       if (x / 'bin').is_dir()), runtime / 'bin')
    for name in quota.binaries():
        if not os.access(source / name, os.X_OK):
            raise SystemExit('Run bash collector/install.command first or specify --bin-dir')
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(source / name)], check=True)
    command = ['/usr/bin/python3', '-B', str(runtime / 'quotacheck.py'), '--once']
    if args.local_widget:
        command.append('--local-widget')
    if args.ssh:
        command.extend(['--ssh', args.ssh])
        if args.identity:
            command.extend(['--identity', str(args.identity.expanduser().resolve(strict=True))])
    elif args.server:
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
        shutil.copytree(HERE / 'outputs', stage / 'runtime/outputs',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(COLLECTOR / 'providers', stage / 'runtime/providers',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(quota.CONFIG, stage / 'runtime/config.json')
        if 'openai_api' in quota.PROVIDERS and (folder / 'Costs/scli').is_file():
            # launchd may not read a symlink into Documents. Stage only the CLI, never its credentials.
            source_cli = Path.home() / '.local/bin/scli'
            if not source_cli.is_file() or not os.access(source_cli, os.X_OK):
                raise SystemExit('Install scli before enabling API costs')
            target_cli = stage / 'runtime/bin/scli'
            shutil.copyfile(source_cli, target_cli)
            target_cli.chmod(0o700)
        if drive:
            script, config = drive
            shutil.copy2(script, stage / 'runtime/daily_quota.py')
            (stage / 'runtime/drive.json').write_text(json.dumps(config))
        elif (runtime / 'drive.json').exists():
            for file in ('daily_quota.py', 'drive.json'):
                shutil.copy2(runtime / file, stage / 'runtime' / file)
        for source_file in (*COLLECTOR.glob('*.py'),
                            COLLECTOR / 'quota.command', SERVER / 'quota_wire.py',
                            WEB / 'render_quota.py', WEB / 'quota-widget.html', Path(__file__)):
            shutil.copy2(source_file, stage / 'runtime' / source_file.name)
        for name in quota.binaries():
            subprocess.run(['/bin/cp', '-cp', str(source / name), str(stage / 'runtime/bin' / name)], check=True)
        (stage / plist.name).write_bytes(plistlib.dumps(job))
        register(service, stage, runtime, plist, [p for p in jobs if p != plist])


def register(service, stage, runtime, plist, legacy):
    domain = service.rsplit('/', 1)[0]
    def ctl(*args, check=True):
        return subprocess.run(['/bin/launchctl', *args], check=check, capture_output=True)
    loaded = ctl('print', service, check=False).returncode == 0
    if loaded:
        ctl('bootout', service)
    changed = []
    retired = []
    try:
        for old in legacy:
            old_service = domain + '/' + old.stem
            active = ctl('print', old_service, check=False).returncode == 0
            if active:
                ctl('bootout', old_service)
            retired.append((old, active))
            old.rename(stage / old.name)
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
        for old, active in reversed(retired):
            if (stage / old.name).exists():
                (stage / old.name).rename(old)
            if active:
                ctl('bootstrap', domain, str(old))
        if loaded:
            ctl('bootstrap', domain, str(plist))
        raise
    print(f'Installed {service} ({INTERVAL}s)')


def main(argv=None, *, drive=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--server', type=tail_ip)
    target.add_argument('--ssh', help='SSH destination, e.g. user@host')
    parser.add_argument('--identity', type=Path, help='SSH private key path')
    parser.add_argument('--bin-dir', type=Path, help='Directory containing agy and grok')
    parser.add_argument('--local-widget', action='store_true',
                        help='Write a private QuotaCheck.html from the same readings')
    parser.add_argument('--port', type=int, default=PORT)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--once', action='store_true')
    action.add_argument('--install', action='store_true', help='Install the five-minute macOS LaunchAgent')
    action.add_argument('--refresh', action='store_true')
    args = parser.parse_args(argv)
    if args.refresh:
        return subprocess.call(['/bin/launchctl', 'kickstart', f'gui/{os.getuid()}/{LABEL}'])
    if args.identity and not args.ssh:
        parser.error('--identity requires --ssh')
    if args.ssh is not None and (not args.ssh or args.ssh.startswith('-') or args.port != PORT):
        parser.error('Use an SSH destination and configure its port in ~/.ssh/config')
    if not 1 <= args.port <= 65535:
        parser.error('Invalid port')
    if args.install:
        install(args, drive=drive)
        return 0
    if (STATE / 'runtime/quotacheck.py').is_file() and (HERE != STATE / 'runtime' or os.getppid() != 1):
        parser.error('Use --refresh to trigger the installed collector')
    if args.bin_dir:
        quota.BIN = args.bin_dir.expanduser().resolve()
    elif not quota.BIN.is_dir():
        quota.BIN = STATE / 'runtime/bin'
    quota_common.BIN = quota.BIN
    if not all(os.access(quota.BIN / name, os.X_OK) for name in quota.binaries()):
        parser.error('Run bash collector/install.command or specify --bin-dir')
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        data = collect(STATE, local_widget=args.local_widget)
    except (OSError, ValueError) as error:
        print('Collection failed:', type(error).__name__, flush=True)
        return 1
    failed = 0
    try:
        if (STATE / 'Costs/legacy-relay').is_file():
            data = legacy_payload(data)
        if args.ssh:
            publish_ssh(args.ssh, args.identity, data)
        elif args.server:
            publish(args.server, args.port, data)
        print(datetime.now().isoformat(timespec='seconds'),
              'uploaded' if args.ssh or args.server else 'saved', flush=True)
    except (OSError, HTTPException, ValueError, subprocess.SubprocessError) as error:
        print('Upload failed:', type(error).__name__, flush=True)
        failed = 1
    try:
        return export_snapshot(STATE) or failed
    except Exception as error:
        print('Snapshot export failed:', type(error).__name__, flush=True)
        return 1


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
