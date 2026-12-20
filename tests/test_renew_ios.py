import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import renew_ios as r

NOW = 1800000000
OLD = {'expires': [NOW + 3600, NOW + 3610], 'version': ['1.0', '1']}
NEW = {'expires': [NOW + 604800, NOW + 604810], 'version': ['1.0', '2']}
CFG = {'udid': 'phone', 'team': 'TEAM', 'bundle': 'test.app'}


class RenewalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for obj, key, value in [(r, 'ROOT', self.root), (r, 'CACHE', [self.root / 'cache'])]:
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.state = self.root / 'state.json'
        r.write(self.root / 'config.json', CFG)
        r.write(self.state, OLD)
        for name in ('device', 'notify', 'build', 'inspect', 'installed'):
            p = patch.object(r, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.app = self.root / 'build/Build/Products/Debug-iphoneos/QuotaCheck.app'
        self.app.mkdir(parents=True)
        self.build.return_value = self.app
        self.inspect.return_value = NEW
        self.installed.return_value = OLD['version']

    def check(self, when=NOW):
        with patch.object(r.time, 'time', return_value=when):
            return r.check()

    def test_far_from_expiry(self):
        self.assertEqual(self.check(NOW - 3 * 86400), 0)
        self.assertEqual(r.read(self.state)['nextCheck'], NOW - 2 * 86400)
        self.installed.assert_not_called()
        self.device.assert_not_called()
        self.build.assert_not_called()

    def test_either_unchanged_or_short_profile_blocks_install(self):
        for pair in (OLD['expires'], [NEW['expires'][0], OLD['expires'][1]],
                     [OLD['expires'][0], NEW['expires'][1]], [NOW + 7200] * 2):
            with self.assertRaises(r.Retry):
                r.validate_update(OLD, dict(NEW, expires=pair), NOW)
        self.inspect.return_value = dict(NEW, expires=OLD['expires'])
        self.assertEqual(self.check(), 1)
        self.device.assert_not_called()
        self.assertEqual(r.read(self.state)['version'], OLD['version'])

    def test_offline_hourly_retry_and_warning_throttle(self):
        self.installed.side_effect = r.Retry('offline')
        self.assertEqual(self.check(NOW - 15 * r.HOUR), 1)
        self.notify.assert_not_called()
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.check(NOW + 300), 0)
        self.assertEqual(self.check(NOW + r.HOUR), 1)
        self.assertEqual(self.installed.call_count, 3)
        self.notify.assert_called_once()
        self.build.assert_not_called()

    def test_foreign_install_never_overwritten(self):
        self.installed.return_value = ['2.0', '5']
        self.assertEqual(self.check(), 1)
        self.device.assert_not_called()
        self.build.assert_not_called()

    def test_success_needs_readback(self):
        self.installed.side_effect = [OLD['version'], OLD['version'], NEW['version']]
        self.assertEqual(self.check(), 0)
        self.device.assert_called_once_with('phone', 'install', 'app', str(self.app), timeout=120)
        self.assertEqual(r.read(self.state), NEW)
        self.assertFalse((self.root / 'pending.json').exists())
        self.notify.assert_not_called()

    def test_disconnect_after_update_does_not_reinstall(self):
        self.installed.side_effect = [OLD['version'], OLD['version'], r.Retry('offline'), NEW['version']]
        self.assertEqual(self.check(), 1)
        self.assertEqual(r.read(self.state)['version'], OLD['version'])
        self.assertEqual(self.check(NOW + r.HOUR), 0)
        self.assertEqual(r.read(self.state), NEW)
        self.device.assert_called_once()
        self.build.assert_called_once()

    def test_retry_keeps_signed_candidate(self):
        self.installed.side_effect = [OLD['version']] * 4 + [NEW['version']]
        self.device.side_effect = [r.Retry('locked'), {}]
        self.assertEqual(self.check(), 1)
        self.assertEqual(self.check(NOW + r.HOUR), 0)
        self.assertEqual(self.device.call_count, 2)
        self.build.assert_called_once()

    def test_profile_selection_and_rollback(self):
        folder = r.CACHE[0]
        folder.mkdir()
        for name in ('app', 'widget', 'other', 'fresh'):
            (folder / (name + '.mobileprovision')).write_text(name)

        def fake(path):
            suffix = {'widget': '.widget', 'other': '.different'}.get(path.stem, '')
            return dict(Entitlements={'application-identifier': 'TEAM.test.app' + suffix},
                        ProvisionedDevices=['phone'],
                        ExpirationDate=datetime.utcfromtimestamp(NOW + (600000 if path.stem == 'fresh' else 3600)))

        with patch.object(r, 'profile', side_effect=fake):
            with self.assertRaises(r.Retry):
                with r.refresh_profiles(CFG, OLD):
                    self.assertEqual({p.stem for p in folder.iterdir()}, {'other', 'fresh'})
                    raise r.Retry('build aborted')
        self.assertEqual({p.stem for p in folder.iterdir()}, {'app', 'widget', 'other', 'fresh'})
