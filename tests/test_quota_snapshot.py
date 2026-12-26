"""Offline regression tests. No accounts, browser required."""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import quotacheck_engine as snapshot
import quota
from providers import quotacheck_codex as codex, quotacheck_gemini_web as gemini


class CodexCheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cli = Path(folder.name) / 'official cli'
        env = patch.dict(os.environ, QUOTACHECK_CODEX_CLI=str(self.cli))
        env.start()
        self.addCleanup(env.stop)

    def server(self, reply):
        self.cli.write_text("""#!/usr/bin/python3
import json, sys, time
assert sys.argv[1:] == ['app-server', '--stdio']
assert json.loads(input())['method'] == 'initialize'
print(json.dumps({'method': 'notice'}), flush=True)
print(json.dumps({'id': 1, 'result': {}}), flush=True)
assert json.loads(input()) == {'method': 'initialized'}
assert json.loads(input()) == {'method': 'account/rateLimits/read', 'id': 2}
""" + reply)
        self.cli.chmod(0o700)

    def test_protocol_and_codex_bucket(self):
        limits = {'primary': {'usedPercent': 0, 'windowDurationMins': 300},
                  'secondary': {'usedPercent': 52, 'windowDurationMins': 10080, 'resetsAt': 3600}}
        result = {'rateLimitsByLimitId': {'codex': limits}, 'rateLimits': {'limitId': 'other'}}
        self.server(f"print(json.dumps({{'id': 2, 'result': {result!r}}}), flush=True)")
        rows = quota.query('codex')
        self.assertEqual([(r['label'], r['remaining_percent']) for r in rows], [('5 小时', 100), ('每周', 48)])
        self.assertIsNone(rows[0]['reset_at'])
        self.assertEqual(rows[1]['reset_at'], '1970-01-01T09:00:00+08:00')

    def test_week_only_and_missing_limits(self):
        self.cli.touch(mode=0o700)
        week = {'secondary': {'windowDurationMins': 10080, 'usedPercent': 100}}
        with patch.object(codex, 'read_codex_limits', return_value={'rateLimits': week}):
            self.assertEqual(quota.query('codex')[0]['remaining_percent'], 0)
        for limits in ({}, dict(week, limitId='other'), {'primary': {'usedPercent': 101}}):
            with patch.object(codex, 'read_codex_limits', return_value={'rateLimits': limits}):
                with self.assertRaisesRegex(quota.QueryError, '^parse_error$'):
                    quota.query('codex')

    def test_missing_executable_and_private_errors(self):
        with self.assertRaisesRegex(quota.QueryError, '^command_failed$'):
            quota.query('codex')
        self.server("print(json.dumps({'id': 2, 'error': {'message': '401 secret'}}), flush=True)")
        with self.assertRaisesRegex(quota.QueryError, '^auth$'):
            quota.query('codex')

    def test_timeout(self):
        self.server('time.sleep(5)')
        with self.assertRaisesRegex(quota.QueryError, '^timeout$'):
            codex.read_codex_limits(self.cli, timeout=0.2)

    def test_previous_source_preserved_until_success(self):
        previous = {'source': 'legacy', 'windows': [quota.window('每周', 30, 'remaining')]}
        history = [{'error_code': 'auth', 'at': 't1'}]
        stale = snapshot.merge('codex', previous, [], history, 'scheduled')
        self.assertEqual(stale['source'], 'legacy')
        fixed = snapshot.merge('codex', stale, previous['windows'], [{'error_code': None, 'at': 't2'}], 'repair')
        self.assertEqual(fixed['source'], 'codex_cli')


class SourceTests(unittest.TestCase):
    def test_unrendered_page(self):
        with self.assertRaisesRegex(quota.QueryError, 'page_incomplete'):
            gemini.parse_gemini(['用量', '当前用量', '订阅优惠 50%'])
        with self.assertRaisesRegex(quota.QueryError, 'auth'):
            gemini.parse_gemini(['登录'])

    def test_error_codes_and_window_formats(self):
        self.assertEqual(quota.classify('Post: EOF'), 'network')
        self.assertEqual(quota.classify('TLS handshake failed -1200'), 'tls')
        self.assertEqual(quota.classify('not signed in'), 'auth')
        rows = gemini.parse_gemini(['当前用量', '已使用 0%', '重置时间：8:09',
                                    '每周限额', '重置时间：12月20日13:09', '已使用 3%'])
        self.assertEqual([row['remaining_percent'] for row in rows], [100, 97])
        self.assertIsNone(rows[0]['reset_at'])
        dec = datetime(2026, 12, 31, 23, 0, tzinfo=quota.TZ)
        self.assertEqual(quota.parse_reset('01-02 15:00', dec), '2027-01-02T15:00:00+08:00')
        self.assertEqual(quota.parse_reset('2026-12-20T05:09:00Z', dec), '2026-12-20T13:09:00+08:00')


class SnapshotTests(unittest.TestCase):
    def test_snapshot_without_external_state(self):
        now = datetime(2026, 12, 20, 9, tzinfo=quota.TZ)
        def fixture(key):
            if key == 'openai_api':
                return [dict(costs=dict(month='2026-12', asOf=int(now.timestamp()),
                                        spentUSD='1.25', budgetUSD=100))]
            return [quota.window('每周', 0, 'remaining')]

        with patch.dict(quota.SOURCES, openai_api=('openai_costs', 'spent')), \
                patch.object(snapshot, 'query', side_effect=fixture):
            data = json.loads(snapshot.encode(snapshot.collect(now=now)))
        self.assertEqual(data['date'], '2026-12-20')
        self.assertEqual(data['schema_version'], 2)
        self.assertEqual(data['status'], 'complete')
        self.assertEqual(data['results']['codex']['windows'][0]['remaining_percent'], 0)
        self.assertEqual(set(data['results']), set(quota.SOURCES) | {'openai_api'})
        self.assertTrue(data['results']['openai_api']['private'])


if __name__ == '__main__':
    unittest.main()
