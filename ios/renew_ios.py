#!/usr/bin/python3
"""Renew this Mac's known QuotaCheck install, never uninstall it or launch it."""
import argparse
import calendar
import contextlib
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
from pathlib import Path

HOME = Path.home()
ROOT = HOME / 'Library/Application Support/QuotaCheck/Renewal'
LABEL = 'com.songskills.quotacheck-renew'
PLIST = HOME / 'Library/LaunchAgents' / (LABEL + '.plist')
HOUR = 3600
WINDOW = 48 * HOUR
WARNING = 12 * HOUR
PROFILE = 'embedded.mobileprovision'
WIDGET = 'PlugIns/QuotaWidget.appex'
CACHE = [HOME / 'Library/Developer/Xcode/UserData/Provisioning Profiles',
         HOME / 'Library/MobileDevice/Provisioning Profiles']


class Retry(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Retry(reason)


def run(*args, timeout=40):
    try:
        return subprocess.run(args, check=True, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout).stdout
    except subprocess.CalledProcessError as e:
        # Never log device IDs, provisioning data or raw command output.
        label = args[1] if args[0] == 'xcrun' else Path(args[0]).name
        raise Retry(f'{label} exit {e.returncode}') from None


def write(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2) + '\n')
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text())


def device(udid, *args, timeout=30):
    with tempfile.TemporaryDirectory(dir=ROOT) as work:
        result = Path(work) / 'result.json'
        run('xcrun', 'devicectl', 'device', *args, '--device', udid,
            '--timeout', str(timeout), '--json-output', result, timeout=timeout + 15)
        return read(result)['result']


def installed(cfg):
    apps = device(cfg['udid'], 'info', 'apps', '--bundle-id', cfg['bundle'])['apps']
    require(len(apps) == 1 and apps[0]['bundleIdentifier'] == cfg['bundle']
            and apps[0]['builtByDeveloper'], 'original app not found')
    return [apps[0]['version'], apps[0]['bundleVersion']]


def profile(path):
    return plistlib.loads(run('security', 'cms', '-D', '-i', path))


def inspect(app, cfg):
    run('codesign', '--verify', '--deep', '--strict', app)
    expiries = []
    versions = []
    for path, suffix in ((app, ''), (app / WIDGET, '.widget')):
        info = plistlib.loads((path / 'Info.plist').read_bytes())
        bundle = cfg['bundle'] + suffix
        require(info['CFBundleIdentifier'] == bundle and info['QuotaIP'] == cfg['host']
                and info['QuotaGroup'] == cfg['group'], 'unexpected application configuration')
        p = profile(path / PROFILE)
        require(cfg['udid'] in p['ProvisionedDevices'] and cfg['team'] in p['TeamIdentifier'],
                'profile is not for the expected device and team')
        signed = plistlib.loads(run('codesign', '-d', '--entitlements', ':-', path))
        for ent in (signed, p['Entitlements']):
            require(ent['application-identifier'] == cfg['team'] + '.' + bundle
                    and cfg['group'] in ent.get('com.apple.security.application-groups', []),
                    'wrong app identifier or missing App Group')
        expiries.append(calendar.timegm(p['ExpirationDate'].utctimetuple()))
        versions.append([info['CFBundleShortVersionString'], info['CFBundleVersion']])
    require(versions[0] == versions[1], 'inconsistent widget build')
    return dict(expires=expiries, version=versions[0])


def restore_profiles():
    for index, folder in enumerate(CACHE):
        backup = ROOT / 'profiles' / str(index)
        for saved in backup.glob('*.mobileprovision'):
            dest = folder / saved.name
            if dest.exists():
                # Never replace a profile Xcode has just written.
                saved.unlink()
            else:
                saved.rename(dest)


@contextlib.contextmanager
def refresh_profiles(cfg, current):
    # Xcode reuses matching cached profiles. Temporarily set aside only this
    # app's profiles that do not extend the installed expiration date.
    try:
        for index, folder in enumerate(CACHE):
            for path in folder.glob('*.mobileprovision'):
                if path.is_symlink():
                    continue
                try:
                    p = profile(path)
                except (Retry, plistlib.InvalidFileException):
                    continue
                ids = [cfg['team'] + '.' + cfg['bundle'] + s for s in ('', '.widget')]
                app_id = p.get('Entitlements', {}).get('application-identifier')
                if app_id not in ids or cfg['udid'] not in p.get('ProvisionedDevices', []):
                    continue
                if calendar.timegm(p['ExpirationDate'].utctimetuple()) > current['expires'][ids.index(app_id)]:
                    continue
                backup = ROOT / 'profiles' / str(index)
                backup.mkdir(parents=True, exist_ok=True)
                path.rename(backup / path.name)
        yield
    finally:
        restore_profiles()


def build(cfg, current, dry=False):
    project = ROOT / 'project'
    out = ROOT / ('preflight' if dry else 'build')
    cmd = ['xcodebuild', '-project', project / 'QuotaCheck.xcodeproj', '-scheme', 'QuotaCheck',
           '-configuration', 'Debug', '-destination', 'platform=iOS,id=' + cfg['udid'],
           '-derivedDataPath', out, 'DEVELOPMENT_TEAM=' + cfg['team'],
           'CURRENT_PROJECT_VERSION=' + str(int(current['version'][1]) + 1)]
    if not dry:
        cmd.extend(['-allowProvisioningUpdates', '-allowProvisioningDeviceRegistration'])
    with contextlib.nullcontext() if dry else refresh_profiles(cfg, current):
        run(*cmd, 'build', timeout=480)
    return out / 'Build/Products/Debug-iphoneos/QuotaCheck.app'


def preflight(cfg, current):
    require(installed(cfg) == current['version'], 'installed version mismatch')
    candidate = inspect(build(cfg, current, dry=True), cfg)
    require(candidate['version'] == [current['version'][0], str(int(current['version'][1]) + 1)],
            'build number did not advance')
    log('preflight OK: device, app, widget, entitlements and build number')


def validate_update(current, candidate, now):
    require(candidate['version'] == [current['version'][0], str(int(current['version'][1]) + 1)],
            'unexpected build version')
    require(len(candidate['expires']) == 2 and min(candidate['expires']) > now + WINDOW
            and all(a > b for a, b in zip(candidate['expires'], current['expires'])),
            'Apple did not extend both profiles')


def renew(cfg, current, now):
    version = installed(cfg)
    pending = ROOT / 'pending.json'
    app = ROOT / 'build/Build/Products/Debug-iphoneos/QuotaCheck.app'
    candidate = read(pending) if pending.exists() else None
    if candidate and version == candidate['version']:
        # An install can succeed just before a network disconnect.
        require(inspect(app, cfg) == candidate, 'unconfirmed build')
        return candidate
    require(version == current['version'], 'installed version changed; check before updating')
    if not candidate or min(candidate['expires']) <= now + WINDOW or not app.is_dir():
        app = build(cfg, current)
        candidate = inspect(app, cfg)
        validate_update(current, candidate, now)
        write(pending, candidate)
    else:
        require(inspect(app, cfg) == candidate, 'pending build changed')
        validate_update(current, candidate, now)
    require(installed(cfg) == current['version'], 'device version changed during build')
    device(cfg['udid'], 'install', 'app', str(app), timeout=120)
    require(installed(cfg) == candidate['version'], 'install not yet confirmed')
    return candidate

def log(text):
    print(datetime.now().isoformat(timespec='seconds'), text, flush=True)


def notify():
    # Local notification only. No credentials, push service or network dependency.
    run('/usr/bin/osascript', '-e',
        'display notification "自动续签未完成。请解锁 iPhone、连接 Mac，并检查 Xcode 登录状态。" '
        'with title "订阅额度 · 签名即将或已经到期" sound name "Glass"')


def check(force=False):
    state = ROOT / 'state.json'
    current = read(state)
    cfg = read(ROOT / 'config.json')
    now = int(time.time())
    remaining = min(current['expires']) - now
    if remaining > WINDOW:
        if force or now >= current.get('nextCheck', 0):
            log('valid until ' + datetime.fromtimestamp(min(current['expires'])).isoformat())
            current['nextCheck'] = min(now + 24 * HOUR, min(current['expires']) - WINDOW)
            write(state, current)
        return 0
    if not force and now < current.get('nextCheck', 0):
        return 0
    try:
        updated = renew(cfg, current, now)
        write(state, updated)
    except Exception as e:
        log('retry: ' + (str(e) if isinstance(e, Retry) else type(e).__name__))
        current['nextCheck'] = now + HOUR - 60
        if remaining <= WARNING and now >= current.get('nextWarning', 0):
            try:
                notify()
                current['nextWarning'] = now + 12 * HOUR
            except Exception:
                log('notification unavailable')
        write(state, current)
        return 1
    (ROOT / 'pending.json').unlink(missing_ok=True)
    log('verified build ' + updated['version'][1] + ' until ' +
        datetime.fromtimestamp(min(updated['expires'])).isoformat())
    return 0


def setup(args):
    project = args.project.resolve()
    require(not (ROOT / 'config.json').exists() and not PLIST.exists(), 'already configured')
    info = plistlib.loads((args.app / 'Info.plist').read_bytes())
    team = profile(args.app / PROFILE)['TeamIdentifier'][0]
    cfg = dict(udid=args.device, team=team, bundle=info['CFBundleIdentifier'],
               host=info['QuotaIP'], group=info['QuotaGroup'])
    current = inspect(args.app, cfg)
    require(installed(cfg) == current['version'], 'initial installed version mismatch')
    require(current['version'][1].isdigit(), 'expected integer build number')
    dest = ROOT / 'project'
    # Keep the exact configured sources outside Documents for background builds.
    for name in ['App.plist', 'Widget.plist', 'Quota.xcconfig', 'Local.xcconfig',
                 'Quota.entitlements', 'Quota.swift', 'QuotaApp.swift', 'QuotaWidget.swift',
                 'Dashboard.swift', 'QuotaCheck.xcodeproj/project.pbxproj',
                 'QuotaCheck.xcodeproj/xcshareddata/xcschemes/QuotaCheck.xcscheme']:
        path = dest / name
        path.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(project / name, path)
        if name.endswith('.plist'):
            data = plistlib.loads(path.read_bytes())
            data['CFBundleVersion'] = '$(CURRENT_PROJECT_VERSION)'
            path.write_bytes(plistlib.dumps(data))
    preflight(cfg, current)
    script = ROOT / 'renew_ios.py'
    shutil.copyfile(__file__, script)
    write(ROOT / 'config.json', cfg)
    write(ROOT / 'state.json', current)
    PLIST.parent.mkdir(exist_ok=True, parents=True)
    PLIST.write_bytes(plistlib.dumps(dict(
        Label=LABEL, ProgramArguments=['/usr/bin/python3', '-B', str(script)],
        WorkingDirectory=str(ROOT), StartInterval=HOUR, RunAtLoad=True,
        EnvironmentVariables={'DEVELOPER_DIR': os.environ['DEVELOPER_DIR'],
                              'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'},
        StandardOutPath=str(ROOT / 'job.log'), StandardErrorPath=str(ROOT / 'error.log'))))
    try:
        run('/bin/launchctl', 'bootstrap', f'gui/{os.getuid()}', PLIST)
    except Exception:
        PLIST.unlink(missing_ok=True)
        (ROOT / 'config.json').unlink(missing_ok=True)
        raise
    log('enabled ' + LABEL)


def main():
    os.umask(0o077)
    os.environ.setdefault('DEVELOPER_DIR', '/Applications/Xcode.app/Contents/Developer')
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--preflight', action='store_true', help='Check device and sign a test build without installing')
    parser.add_argument('--project', type=Path)
    parser.add_argument('--app', type=Path)
    parser.add_argument('--device')
    mode.add_argument('--check', action='store_true', help='Check now, still respecting the 48-hour window')
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log('already running')
            return 0
        if args.preflight:
            preflight(read(ROOT / 'config.json'), read(ROOT / 'state.json'))
            return 0
        restore_profiles()
        if args.install:
            if not (args.project and args.app and args.device):
                parser.error('installation requires --project, --app and --device')
            setup(args)
            return 0
        return check(args.check)


if __name__ == '__main__':
    sys.exit(main())
