import fcntl
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import live_quota as live
from quota import window
from quota_server import Relay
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

    def test_daily_lock_and_no_archive(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(live, 'check', return_value=([], [])) as check:
            state = Path(folder)
            with (state / 'run.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertIsNone(live.collect(state))
                check.assert_not_called()
            self.assertTrue(valid_snapshot(live.collect(state)))
            self.assertEqual(check.call_count, 4)
            self.assertEqual(list(state.iterdir()), [state / 'run.lock'])

    def test_poll_interval(self):
        with patch('sys.argv', ['live', '--server', '100.64.0.1']), \
                patch.object(live, 'STATE'), patch.object(live, 'collect', return_value=example()), \
                patch.object(live, 'publish', side_effect=OSError), \
                patch.object(live.time, 'monotonic', side_effect=[0, 19]), \
                patch.object(live.time, 'sleep', side_effect=KeyboardInterrupt) as sleep:
            with self.assertRaises(KeyboardInterrupt):
                live.main()
            sleep.assert_called_once_with(281)


class RelayTests(unittest.TestCase):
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
