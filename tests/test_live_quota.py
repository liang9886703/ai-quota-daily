import json
import plistlib
import socket
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from unittest.mock import patch

import quotacheck as live
from quota import window
from quota_server import LocalWriter, Relay
from quota_wire import PATH, tail_ip, valid_snapshot


def example():
    return live.snapshot({
        'codex': [window('每周', 0, 'remaining', '2026-12-25T00:30:00+08:00')],
        'antigravity': [window('Gemini · 每周', 44, 'remaining'),
                        window('Claude/GPT · 5 小时', 76, 'remaining')],
        'grok': [],
        'gemini_web': [window('current usage', 7, 'used'), window('每周限额', 4, 'used')],
    }, 1797672000)


class LiveTests(unittest.TestCase):
    def test_only_tailnet_ip(self):
        self.assertEqual(tail_ip('100.64.0.1'), '100.64.0.1')
        for value in ('0.0.0.0', '127.0.0.1', '100.128.0.1', '100.100.100.100', 'example.com'):
            with self.assertRaises(ValueError):
                tail_ip(value)

    def test_cards(self):
        data = example()
        self.assertTrue(valid_snapshot(data))
        codex, claude, grok, ag, web = data['items']
        self.assertEqual(codex['week'], 0)
        self.assertIsNotNone(codex['resetAt'])
        self.assertEqual(claude['fiveHour'], 76)
        self.assertIsNone(grok['week'])
        self.assertEqual(ag['week'], 44)
        self.assertEqual((web['week'], web['current'], web['fiveHour']), (96, 93, None))

    def test_single_batch(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(live.quota_snapshot, 'query', return_value=[]) as check:
            state = Path(folder)
            self.assertTrue(valid_snapshot(live.collect(state)))
            self.assertEqual(check.call_count, len(live.quota.SOURCES))
            self.assertEqual(list(state.iterdir()), [state / 'latest.json'])
            self.assertEqual((state / 'latest.json').stat().st_mode & 0o777, 0o600)

    @patch('quotacheck.subprocess.run')
    def test_ssh_upload(self, run):
        run.return_value.stdout = b'204'
        with patch('quotacheck.os.access', return_value=True), patch('sys.argv', ['live', '--ssh', 'quota-host', '--identity', '/tmp/test key', '--once']), \
                tempfile.TemporaryDirectory() as folder, patch.object(live, 'STATE', Path(folder)), patch.object(live, 'collect', return_value=example()):
            self.assertEqual(live.main(), 0)
        args = run.call_args.args[0]
        self.assertIn('-oStrictHostKeyChecking=yes', args)
        self.assertEqual(args[-3:-1], ['--', 'quota-host'])
        self.assertNotIn('collectedAt', args[-1])
        self.assertEqual(json.loads(run.call_args.kwargs['input']), example())
        run.return_value.stdout = b'200'
        with self.assertRaises(HTTPException):
            live.publish_ssh('quota-host', None, example())
        with self.assertRaises(ValueError):
            live.publish_ssh('quota-host', None, {'secret': 'unexpected'})
        self.assertEqual(run.call_count, 2)

    def test_ssh_timeout(self):
        with patch('quotacheck.os.access', return_value=True), patch('sys.argv', ['live', '--ssh', 'quota-host', '--once']), \
                tempfile.TemporaryDirectory() as folder, patch.object(live, 'STATE', Path(folder)), patch.object(live, 'collect', return_value=example()), \
                patch.object(live, 'publish_ssh', side_effect=subprocess.TimeoutExpired('ssh', 25)):
            self.assertEqual(live.main(), 1)

    def test_reuse_only_the_matching_installed_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            agents = Path(tmp)
            for name in ('Live', 'Daily', 'Other'):
                label = 'local.quotacheck-' + name.lower()
                job = dict(Label=label, ProgramArguments=['python3', '-B',
                           str(agents / name / 'runtime' / (name.lower() + '_quota.py'))])
                (agents / (label + '.plist')).write_bytes(plistlib.dumps(job))
            self.assertEqual(len(live.installed_jobs(agents, agents)), 2)

    def test_standalone_install(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(live.subprocess, 'run') as run, \
                patch('sys.argv', ['live', '--ssh', 'quota-host', '--install', '--local-widget']), \
                patch.object(Path, 'home', return_value=Path(temp)), \
                patch.object(live.quota, 'find_codex', return_value='/test/codex'), \
                patch.object(live.quota, 'BIN', Path(temp) / 'tools'), \
                patch.object(live, 'STATE', Path(temp) / 'QuotaCheck'):
            live.quota.BIN.mkdir()
            for name in ('agy', 'grok'):
                (live.quota.BIN / name).touch(mode=0o700)
            self.assertEqual(live.main(), 0)
            agents = Path(temp) / 'Library/LaunchAgents'
            job = plistlib.loads((agents / 'local.quotacheck.plist').read_bytes())
            self.assertEqual(len(list(agents.iterdir())), 1)
            self.assertEqual(job['EnvironmentVariables']['QUOTACHECK_CODEX_CLI'], '/test/codex')
            self.assertEqual(job['StartInterval'], 300)
            self.assertTrue(job['RunAtLoad'])
            self.assertEqual(job['ProgramArguments'][-4:], ['--once', '--local-widget', '--ssh', 'quota-host'])
            path = Path(job['ProgramArguments'][2])
            self.assertTrue(path.is_file())
            for name in ('quota_snapshot.py', 'quota.py', 'quota.command', 'quota_wire.py',
                         'costs.py', 'render_quota.py', 'quota-widget.html'):
                self.assertTrue(path.with_name(name).is_file(), name)
            self.assertEqual(path.with_name('quota_wire.py').read_bytes(),
                             (live.SERVER / 'quota_wire.py').read_bytes())
            self.assertEqual(run.call_args.args[0][1], 'bootstrap')
            installed = path.parent / 'bin/scli'
            self.assertFalse(installed.exists())
            marker = live.STATE / 'Costs/scli'
            marker.parent.mkdir()
            marker.touch()
            with self.assertRaisesRegex(SystemExit, 'Install scli'):
                live.main()
            self.assertTrue(path.is_file())
            src = Path(temp) / 'frontend'
            src.write_text('#!/bin/sh\nexit 0\n')
            src.chmod(0o755)
            link = Path(temp) / '.local/bin/scli'
            link.parent.mkdir(parents=True)
            link.symlink_to(src)
            self.assertEqual(live.main(), 0)
            self.assertFalse(installed.is_symlink())
            self.assertEqual(installed.stat().st_mode & 0o777, 0o700)
            self.assertEqual(installed.read_bytes(), src.read_bytes())


class RelayTests(unittest.TestCase):
    def test_ssh_writer_shares_snapshot_without_public_writes(self):
        self.start(key=b'a' * 64)
        with tempfile.TemporaryDirectory(dir='/tmp') as folder:
            path = folder + '/upload.sock'
            with LocalWriter(path, self.server.state) as writer:
                for method, payload, status in [('PUT', example(), 204), ('GET', {}, 403), ('PUT', {}, 400)]:
                    with socket.socket(socket.AF_UNIX) as conn:
                        conn.settimeout(2)
                        conn.connect(path)
                        body = json.dumps(payload).encode()
                        conn.sendall(f'{method} {PATH} HTTP/1.0\r\nContent-Length: {len(body)}\r\n\r\n'.encode() + body)
                        writer.handle_request()
                        self.assertEqual(int(conn.recv(512).split()[1]), status)
        self.assertEqual(self.request('PUT', json.dumps(example()))[0], 405)
        self.assertEqual(json.loads(self.request(auth='Bearer ' + 'a' * 64)[1]), example())

    def start(self, **options):
        server = Relay(('127.0.0.1', 0), '127.0.0.1', '127.0.0.1', **options)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.server = server

    def request(self, method='GET', body=None, path=PATH, auth=''):
        c = HTTPConnection(*self.server.server_address, timeout=2)
        try:
            c.request(method, path, body, {'Authorization': auth, 'X-Forwarded-For': '100.64.0.2'})
            response = c.getresponse()
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            return response.status, response.read()
        finally:
            c.close()

    def test_month_rollover_drops_only_costs(self):
        self.start()
        data = example()
        data['budgetUSD'] = 60
        live.publish(*self.server.server_address, data)
        self.assertEqual(json.loads(self.request()[1]), data)
        data['budgetUSD'] = 100
        data.update(collectedAt=1775001610, costs=dict(month='2026-04', asOf=1775001605,
                                                      spentUSD='103.45', budgetUSD=100))
        live.publish(*self.server.server_address, data)
        with patch('quota_server.time.time', return_value=1775001640):
            self.assertEqual(json.loads(self.request()[1]), data)
        with patch('quota_server.time.time', return_value=1775001600 + 30*86400):
            result = json.loads(self.request()[1])
            self.assertNotIn('costs', result)
            self.assertEqual(result['budgetUSD'], 100)
            self.assertEqual(result['items'], data['items'])

    def test_upload_and_restart(self):
        self.start()
        empty = {'items': [], 'collectedAt': None}
        self.assertEqual(json.loads(self.request()[1]), empty)
        live.publish(*self.server.server_address, example())
        self.assertEqual(json.loads(self.request()[1]), example())
        self.server.shutdown()
        self.start()
        self.assertEqual(json.loads(self.request()[1]), empty)

    def test_roles_ignore_forwarded_headers(self):
        self.start()
        self.server.writer = '100.64.0.2'
        self.assertEqual(self.request('PUT', json.dumps(example()))[0], 403)
        self.assertEqual(json.loads(self.request()[1])['items'], [])
        self.server.reader = '100.64.0.2'
        self.assertEqual(self.request()[0], 403)
        self.assertEqual(self.request(path='/')[0], 404)

    def test_reject_invalid_keep_snapshot(self):
        self.start()
        live.publish(*self.server.server_address, example())
        data = example()
        data['items'][0]['week'] = 101
        for value in ('{', '[]', 'x' * 8200, json.dumps(data), '{"secret":"x"}'):
            self.assertEqual(self.request('PUT', value)[0], 400)
        self.assertEqual(json.loads(self.request()[1]), example())

    def test_public_listener_never_writes(self):
        self.start()
        writer = self.server
        self.start(key=b'a' * 64, state=writer.state)
        auth = 'Bearer ' + 'a' * 64
        self.assertEqual(self.request()[0], 403)
        self.assertEqual(self.request(auth='Bearer wrong')[0], 403)
        self.assertEqual(self.request(auth=auth, path='/v1/health')[0], 404)
        for method in ('PUT', 'POST', 'HEAD', 'PATCH', 'DELETE', 'OPTIONS', 'TRACE'):
            self.assertEqual(self.request(method, auth=auth)[0], 405)
        self.assertEqual(json.loads(self.request(auth=auth)[1])['items'], [])
        live.publish(*writer.server_address, example())
        self.assertEqual(json.loads(self.request(auth=auth)[1]), example())
