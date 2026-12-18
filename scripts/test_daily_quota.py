"""Offline regression tests. No accounts, browser or mounted Drive required."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import daily_quota as daily
import quota
from install_schedule import definition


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
        with patch.object(quota, 'read_codex_limits', return_value={'rateLimits': week}):
            self.assertEqual(quota.query('codex')[0]['remaining_percent'], 0)
        for limits in ({}, dict(week, limitId='other'), {'primary': {'usedPercent': 101}}):
            with patch.object(quota, 'read_codex_limits', return_value={'rateLimits': limits}):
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
            quota.read_codex_limits(self.cli, timeout=0.2)

    def test_previous_source_preserved_until_success(self):
        previous = {'source': 'legacy', 'windows': [quota.window('每周', 30, 'remaining')]}
        history = [{'error_code': 'auth', 'at': 't1'}]
        stale = daily.merge('codex', previous, [], history, 'scheduled')
        self.assertEqual(stale['source'], 'legacy')
        fixed = daily.merge('codex', stale, previous['windows'], [{'error_code': None, 'at': 't2'}], 'repair')
        self.assertEqual(fixed['source'], 'codex_cli')


class DailyCheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        self.drive = self.state / 'drive'
        self.drive.mkdir()
        self.config = {'hour': 6, 'minute': 30, 'drive_folder': str(self.drive)}
        self.now = datetime.now(quota.TZ).replace(hour=6, minute=30, second=0, microsecond=0)
        self.filename = f'quotacheck-{self.now.date()}.json'
        self.calls = []
        self.errors = {}
        mock = patch.object(daily, 'query', side_effect=self.query)
        mock.start()
        self.addCleanup(mock.stop)
        sleeper = patch.object(daily.time, 'sleep')
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def query(self, key):
        self.calls.append(key)
        if self.errors.get(key):
            raise quota.QueryError(self.errors[key].pop())
        return [quota.window('每周', 12, quota.SOURCES[key][1])]

    def tick(self, minutes=0):
        return daily.tick(self.config, self.state, self.now + timedelta(minutes=minutes))

    def read(self):
        return json.loads((self.drive / self.filename).read_bytes())

    def test_short_and_scheduled_retries(self):
        self.errors = {'codex': ['tls', 'network'], 'grok': ['timeout']}
        self.tick()
        report = self.read()
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['results']['codex']['attempts'], 2)
        self.assertEqual(report['results']['grok']['attempts'], 2)
        self.calls.clear()
        self.tick(7)
        self.assertFalse(self.calls)
        self.tick(15)
        self.tick(15)
        self.tick(30)
        self.tick(45)
        self.assertEqual(self.calls, ['codex'])
        self.assertEqual(self.read()['status'], 'complete')
        self.assertEqual(self.read()['results']['codex']['attempts'], 3)
        self.assertEqual(self.read()['results']['grok'], report['results']['grok'])

    def test_exhaustion_and_manual_repair(self):
        self.errors = {'antigravity': ['auth'] * 4}
        for minute in (0, 15, 30, 45, 60, 120):
            self.tick(minute)
        self.assertEqual(self.calls.count('antigravity'), 4)
        self.assertEqual(self.calls.count('codex'), 1)
        (self.state / 'retry-failed').touch()
        self.tick(121)
        self.assertEqual(self.read()['status'], 'complete')
        self.assertEqual(self.read()['results']['antigravity']['attempts'], 5)

    def test_gemini_unrendered_page(self):
        with self.assertRaisesRegex(quota.QueryError, 'page_incomplete'):
            quota.parse_gemini(['用量', '当前用量', '订阅优惠 50%'])
        with self.assertRaisesRegex(quota.QueryError, 'auth'):
            quota.parse_gemini(['登录'])
        self.errors = {'gemini_web': ['page_incomplete']}
        self.tick()
        self.assertEqual(self.calls.count('gemini_web'), 2)
        self.assertEqual(self.read()['status'], 'complete')

    def test_manual_success_survives_failed_schedule(self):
        (self.state / 'run-now').touch()
        self.tick(-30)
        self.assertEqual(self.read()['collection'], 'manual')
        old = self.read()['results']
        self.errors = {key: ['auth'] for key in quota.SOURCES}
        self.tick()
        self.assertEqual(self.read()['status'], 'unavailable')
        for key, result in self.read()['results'].items():
            self.assertTrue(result['stale'])
            self.assertEqual(result['windows'], old[key]['windows'])
            self.assertEqual(result['collected_at'], old[key]['collected_at'])
        self.tick(15)
        self.assertEqual(self.read()['status'], 'complete')
        (self.state / 'run-now').touch()
        self.tick(50)
        self.calls.clear()
        self.tick(60)
        self.assertFalse(self.calls)

    def test_late_wake_and_pending_delivery(self):
        self.tick(-1)
        self.assertFalse(self.calls)
        self.drive.rmdir()
        self.assertEqual(self.tick(120), 1)
        self.assertTrue((self.state / 'pending' / self.filename).exists())
        self.drive.mkdir()
        self.assertEqual(self.tick(136), 0)
        self.assertEqual(self.read()['status'], 'complete')
        self.assertEqual(len(self.calls), 4)
        self.assertFalse((self.state / 'pending' / self.filename).exists())

    def test_v1_partial_migration(self):
        self.tick(-1)
        report = {'date': str(self.now.date()), 'collected_at': quota.iso(self.now + timedelta(minutes=30)),
                  'collection': 'scheduled', 'schema_version': 1, 'status': 'partial', 'results': {}}
        for key, (source, kind) in quota.SOURCES.items():
            ok = key in ('grok', 'gemini_web')
            rows = [{'label': '每周', 'percent': 3, 'resets_at_text': '12月20日13:09'}] if ok else []
            report['results'][key] = dict(source=source, percent_kind=kind, windows=rows,
                                          status='ok' if ok else 'unavailable')
        (self.state / 'submitted-to-drive' / self.filename).write_text(json.dumps(report))
        (self.state / 'retry-failed').touch()
        self.tick(400)
        self.assertCountEqual(self.calls, ['codex', 'antigravity'])
        updated = self.read()
        self.assertEqual(updated['schema_version'], 2)
        self.assertEqual(updated['results']['gemini_web']['collected_at'], report['collected_at'])
        self.assertEqual(updated['results']['gemini_web']['windows'][0]['remaining_percent'], 97)
        self.assertEqual(updated['results']['grok']['windows'][0]['remaining_percent'], 3)

    def test_previous_day_fallback_and_retention(self):
        self.tick(-1)
        for age in (29, 30):
            day = self.now.date() - timedelta(days=age)
            (self.state / 'logs' / f'{day}.jsonl').touch()
        self.tick()
        self.errors = {'codex': ['auth']}
        self.tick(1440)
        tomorrow = self.now.date() + timedelta(days=1)
        results = json.loads((self.drive / f'quotacheck-{tomorrow}.json').read_bytes())['results']
        self.assertTrue(results['codex']['stale'])
        self.assertEqual(results['codex']['attempts'], 1)
        self.assertEqual(len(list((self.state / 'logs').glob('*.jsonl'))), 2)

    def test_schedule_and_formats(self):
        job = definition(6, 30, '/test path/codex')
        self.assertEqual(job['EnvironmentVariables']['QUOTACHECK_CODEX_CLI'], '/test path/codex')
        calendar = job['StartCalendarInterval']
        self.assertEqual([(v['Hour'], v['Minute']) for v in calendar],
                         [(6, 30), (6, 45), (7, 0), (7, 15)])
        self.assertEqual(quota.classify('Post: EOF'), 'network')
        self.assertEqual(quota.classify('TLS handshake failed -1200'), 'tls')
        self.assertEqual(quota.classify('not signed in'), 'auth')
        rows = quota.parse_gemini(['当前用量', '已使用 0%', '重置时间：8:09',
                                    '每周限额', '重置时间：12月20日13:09', '已使用 3%'])
        self.assertEqual([row['remaining_percent'] for row in rows], [100, 97])
        self.assertIsNone(rows[0]['reset_at'])
        dec = datetime(2026, 12, 31, 23, 0, tzinfo=quota.TZ)
        self.assertEqual(quota.parse_reset('01-02 15:00', dec), '2027-01-02T15:00:00+08:00')
        self.assertEqual(quota.parse_reset('2026-12-20T05:09:00Z', dec), '2026-12-20T13:09:00+08:00')


if __name__ == '__main__':
    unittest.main()
