#!/usr/bin/env python3
"""Install the bundled worker and scripts with an existing set of verified binaries."""
import argparse
import fcntl
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from quota import find_codex


LABEL = 'com.songskills.quotacheck-daily'
SCRIPTS = Path(__file__).resolve().parent
STATE = Path.home() / 'Library/Application Support/QuotaCheck/Daily'
PLIST = Path.home() / 'Library/LaunchAgents' / f'{LABEL}.plist'
DOMAIN = f'gui/{os.getuid()}'
SERVICE = f'{DOMAIN}/{LABEL}'


def launchctl(*args, check=True):
    return subprocess.run(['/bin/launchctl', *args], check=check, stdout=subprocess.DEVNULL,
                          stderr=None if check else subprocess.DEVNULL)


def definition(hour, minute, codex_cli):
    start = hour * 60 + minute
    times = [divmod(start + offset, 60) for offset in (0, 15, 30, 45)]
    return {
        'Label': LABEL,
        'ProgramArguments': ['/usr/bin/python3', '-B', str(STATE / 'runtime/daily_quota.py'),
                             str(STATE / 'config.json')],
        'WorkingDirectory': str(STATE),
        'EnvironmentVariables': {
            'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin',
            'QUOTACHECK_CODEX_CLI': codex_cli,
        },
        'StartCalendarInterval': [{'Hour': h, 'Minute': m} for h, m in times],
        'StartInterval': 900,
        'RunAtLoad': True,
        'StandardErrorPath': str(STATE / 'job-error.log'),
    }


def deploy(temp, marker):
    """Restore the last installed runtime and LaunchAgent if registration fails."""
    loaded = launchctl('print', SERVICE, check=False).returncode == 0
    if loaded:
        launchctl('bootout', SERVICE)
    changed = []
    try:
        for target in (STATE / 'runtime', STATE / 'config.json', PLIST):
            saved = temp / ('old-' + target.name)
            if target.exists():
                target.rename(saved)
            changed.append((target, saved))
            (temp / target.name).rename(target)
        if marker:
            (STATE / marker).touch()
        launchctl('enable', SERVICE)
        launchctl('bootstrap', DOMAIN, str(PLIST))
    except Exception:
        for target, saved in reversed(changed):
            if target.exists():
                target.rename(temp / ('failed-' + target.name))
            if saved.exists():
                saved.rename(target)
        if marker:
            (STATE / marker).unlink(missing_ok=True)
        if loaded:
            launchctl('bootstrap', DOMAIN, str(PLIST))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quota-command', type=Path, default=SCRIPTS / 'quota.command',
                        help='Use the bin directory next to this existing QuotaCheck installation')
    parser.add_argument('--drive-folder', type=Path, required=True)
    parser.add_argument('--hour', type=int, default=6)
    parser.add_argument('--minute', type=int, default=30)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--run-now', action='store_const', const='run-now', dest='marker')
    action.add_argument('--retry-failed', action='store_const', const='retry-failed', dest='marker')
    args = parser.parse_args()
    if not (0 <= args.hour <= 23 and 0 <= args.minute <= 59 and args.hour * 60 + args.minute < 1395):
        parser.error('Choose a start time between 00:00 and 23:14')
    source = args.quota_command.expanduser().resolve().parent / 'bin'
    folder = args.drive_folder.expanduser().resolve()
    if not folder.is_dir() or not os.access(folder, os.W_OK):
        parser.error('Choose the mounted, writable Drive tasks folder')
    codex_cli = find_codex()
    if not codex_cli:
        parser.error('Install the official Codex CLI or set QUOTACHECK_CODEX_CLI')
    binaries = ('agy', 'grok')
    for name in binaries:
        if not os.access(source / name, os.X_OK):
            parser.error('Run install.command first or specify --quota-command')
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(source / name)], check=True)

    STATE.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STATE, prefix='install-') as directory:
        temp = Path(directory)
        runtime = temp / 'runtime'
        runtime.mkdir()
        for name in ('quota.command', 'quota.py', 'daily_quota.py'):
            shutil.copy2(SCRIPTS / name, runtime / name)
        (runtime / 'bin').mkdir()
        for name in binaries:
            subprocess.run(['/bin/cp', '-cp', str(source / name), str(runtime / 'bin' / name)], check=True)
        config = {'quota_command': str(STATE / 'runtime/quota.command'), 'drive_folder': str(folder),
                  'hour': args.hour, 'minute': args.minute}
        (temp / 'config.json').write_text(json.dumps(config, ensure_ascii=False, indent=2) + '\n')
        (temp / PLIST.name).write_bytes(plistlib.dumps(definition(args.hour, args.minute, codex_cli)))
        subprocess.run(['/usr/bin/plutil', '-lint', str(temp / PLIST.name)], check=True)
        with (STATE / 'run.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            deploy(temp, args.marker)
    print(f'已注册 {LABEL}，每天 {args.hour:02d}:{args.minute:02d}（北京时间）')


if __name__ == '__main__':
    os.umask(0o077)
    main()
