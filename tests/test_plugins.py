"""Test registry, projection, and migration without account or launchd access."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import quota
import quotacheck as app
import render_quota
from quota_wire import valid_snapshot
from quotacheck_interface import QuotaProvider, Subscription


class Plugins(unittest.TestCase):
    def test_extra_subscription_and_removed_builtins(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / 'providers.json'
            config.write_text('{"providers":["example"]}')
            extra = QuotaProvider('sample', 'remaining', lambda: [quota.window('每周', 72, 'remaining')],
                                  (Subscription('example', '测试订阅', '#112233'),))
            with patch.object(quota, 'import_module') as load:
                load.return_value.PROVIDER = extra
                registry = quota.load_providers(config)
                load.assert_called_once_with('providers.quotacheck_example')
            with patch.dict(quota.PROVIDERS, registry, clear=True),                     patch.dict(quota.SOURCES, {'example': ('sample', 'remaining')}, clear=True):
                payload = app.collect(root, local_widget=True)
                self.assertTrue(valid_snapshot(payload))
                report = json.loads((root / 'latest.json').read_bytes())
                cards = render_quota.snapshot(report)['cards']
                self.assertEqual([c['id'] for c in cards], ['example'])
                self.assertEqual(cards[0]['week']['left'], 72)
                self.assertEqual(payload['items'][0]['name'], '测试订阅')
                self.assertIn('测试订阅', (root / 'QuotaCheck.html').read_text())
                self.assertEqual(len(payload['items']), 1)
                payload['items'].append(payload['items'][0])
                self.assertFalse(valid_snapshot(payload))
                payload['items'].pop()
                payload['items'][0]['color'] = 'url(invalid)'
                self.assertFalse(valid_snapshot(payload))

    def test_plugin_failure_is_local(self):
        def fail():
            raise RuntimeError('private diagnostic')
        plugins = dict(broken=QuotaProvider('broken', 'remaining', fail, ()),
                       other=QuotaProvider('other', 'remaining',
                                           lambda: [quota.window('每周', 0, 'remaining')], ()))
        with patch.dict(quota.PROVIDERS, plugins, clear=True),                 patch.dict(quota.SOURCES, {k: (k, 'remaining') for k in plugins}, clear=True):
            report = app.quota_snapshot.collect()
            self.assertEqual(report['status'], 'partial')
            self.assertNotIn('private diagnostic', json.dumps(report))

    def test_registration_rollback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage = root / 'stage'
            stage.mkdir()
            old = [root / 'daily.plist', root / 'live.plist']
            for file in old:
                file.write_text('old')
            runtime = root / 'runtime'
            plist = root / 'local.quotacheck.plist'
            (stage / runtime.name).mkdir()
            (stage / plist.name).write_text('new')
            def ctl(args, **kwargs):
                if args[1] == 'bootstrap' and args[-1] == str(plist):
                    raise OSError('bootstrap failed')
                return subprocess.CompletedProcess(args, int(args[-1].endswith('local.quotacheck')))
            with patch.object(app.subprocess, 'run', side_effect=ctl) as run:
                with self.assertRaises(OSError):
                    app.register('gui/123/local.quotacheck', stage, runtime, plist, old)
                self.assertEqual([p.read_text() for p in old], ['old', 'old'])
                self.assertFalse(plist.exists())
                self.assertFalse(runtime.exists())
                self.assertEqual({c.args[0][-1] for c in run.call_args_list[-2:]}, set(map(str, old)))

    def test_staged_runtime_without_builtin_subscriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'Library/Application Support/QuotaCheck'
            config = root / 'providers.json'
            config.write_text('{"providers":[]}')
            with patch.object(Path, 'home', return_value=root), patch.object(app, 'STATE', state),                     patch.object(app.subprocess, 'run'), patch.object(quota, 'CONFIG', config),                     patch.dict(quota.SOURCES, {}, clear=True):
                app.main(['--install'])
            command = [sys.executable, '-B', str(state / 'runtime/quotacheck.py'), '--help']
            subprocess.run(command, env=dict(os.environ, HOME=tmp), check=True, capture_output=True)
