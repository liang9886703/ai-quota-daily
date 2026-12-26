"""No account, network, Chrome, keychain, or live wrapper is used here."""
import io
import os
import socket
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import costs
import quotacheck as live_quota
import quota
from providers import quotacheck_gemini_web as gemini, quotacheck_openai_api as api_plugin
import quotacheck_engine as quota_snapshot
import render_quota
from quota_wire import valid_snapshot

ROOT = Path(__file__).resolve().parents[1]
APRIL = 1775001600
DAY = 86400
NOW = APRIL + DAY + 1000
SOURCE = ('openai_costs', 'spent')


def page(at, values, cursor=None):
    rows = [dict(object='organization.costs.result', amount=dict(value=v, currency='usd'),
                 list_amount=dict(value=9999, currency='usd'), project_id='private') for v in values]
    return dict(object='page', has_more=cursor is not None, next_page=cursor,
                data=[dict(object='bucket', start_time=at, end_time=at + DAY, results=rows)])


def amount(n='25.123456789', at=NOW):
    return dict(month=costs.month(at), asOf=at, spentUSD=n, budgetUSD=100)


class CostTests(unittest.TestCase):
    def test_paging_and_signed_decimal(self):
        calls = []
        def fetch(params):
            calls.append(params)
            if 'page' not in params:
                return page(APRIL, [Decimal('25.123456780'), Decimal('-0.5')], 'a+b')
            return page(APRIL + DAY, [Decimal('0.500000009')])
        result = costs.aggregate(NOW, fetch)
        self.assertEqual(result, amount())
        self.assertEqual(calls[0], dict(start_time=APRIL, end_time=NOW, bucket_width='1d', limit=31))
        self.assertEqual(calls[1], dict(calls[0], page='a+b'))
        self.assertNotIn('private', json.dumps(result))

    def test_month_boundary_and_empty(self):
        with self.assertRaisesRegex(costs.CostsError, 'costs_empty'):
            costs.aggregate(APRIL, lambda _: self.fail('empty interval'))
        for response in [page(APRIL, []), dict(object='page', data=[], has_more=False, next_page=None)]:
            with self.assertRaisesRegex(costs.CostsError, 'costs_empty'):
                costs.aggregate(NOW, lambda _: response)
        self.assertEqual(costs.aggregate(NOW, lambda _: page(APRIL, [0]))['spentUSD'], '0')
        self.assertEqual(costs.month(APRIL-1), '2026-03')
        self.assertEqual(costs.month(APRIL), '2026-04')
        with self.assertRaises(costs.CostsError):
            costs.aggregate(NOW, lambda _: page(APRIL-DAY, [1]))

    def test_bad_pages_fail_closed(self):
        foreign = page(APRIL, [2])
        foreign['data'][0]['results'][0]['amount']['currency'] = 'eur'
        for bad in [foreign, page(APRIL, ['1']), page(APRIL, [None]), page(APRIL, [True]),
                    dict(page(APRIL, [2]), has_more=True), page(APRIL, [1], 'loop')]:
            with self.assertRaises(costs.CostsError):
                costs.aggregate(NOW, lambda _: bad)
        with self.assertRaisesRegex(costs.CostsError, 'costs_network'):
            def broken(p):
                if 'page' in p:
                    raise costs.CostsError('costs_network')
                return page(APRIL, [2], 'next')
            costs.aggregate(NOW, broken)

    @patch('costs.HTTPSConnection')
    def test_transport(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        organizations = set()
        response.getheader.return_value = None
        response.read.return_value = b'{"value": 0.123456789123456789}'
        result = costs.get_page({'page':'a+b'}, 'fixture', organizations)
        self.assertEqual(result['value'], Decimal('0.123456789123456789'))
        connection.assert_called_once_with('api.openai.com', timeout=10)
        method, target = connection.return_value.request.call_args.args
        self.assertEqual((method, urlsplit(target).path), ('GET', '/v1/organization/costs'))
        self.assertEqual(parse_qs(urlsplit(target).query), {'page':['a+b']})
        headers = connection.return_value.request.call_args.kwargs['headers']
        self.assertNotIn('OpenAI-Organization', headers)
        self.assertEqual(headers['Authorization'], 'Bearer fixture')
        self.assertFalse(organizations)
        response.getheader.return_value = 'org-test'
        costs.get_page({}, 'fixture', organizations)
        response.getheader.return_value = 'org-wrong'
        with self.assertRaisesRegex(costs.CostsError, 'costs_org'):
            costs.get_page({}, 'fixture', organizations)
        for status in (401, 403, 429, 302, 500):
            response.status = status
            with self.assertRaises(costs.CostsError):
                costs.get_page({}, 'fixture', organizations)

    def test_worker_permission_and_no_ambient_fallback(self):
        with patch.object(costs, 'os') as system, patch.object(costs,'get_page') as fetch:
            system.environ = {'OPENAI_API_KEY':'fixture'}
            self.assertEqual(costs.worker(), {'error':'costs_unconfigured'})
            system.environ = {'OPENAI_ADMIN_KEY':'sk-proj-fixture'}
            self.assertEqual(costs.worker(), {'error':'costs_auth'})
            fetch.assert_not_called()
            system.environ = {'OPENAI_ADMIN_KEY':'fixture'}
            fetch.side_effect = costs.CostsError('costs_auth')
            self.assertEqual(costs.worker(), {'error':'costs_auth'})
            fetch.side_effect = None
            fetch.return_value = page(APRIL, [Decimal('23.7654321')])
            with patch.object(costs.time,'time',return_value=NOW):
                self.assertEqual(costs.worker(), amount('23.7654321'))
            fetch.return_value = dict(object='page',data=[None],has_more=False)
            self.assertEqual(costs.worker(), {'error':'costs_response'})

    def test_scli_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(costs, 'STATE', Path(tmp)), \
                patch.object(costs, 'SCLI', Path(tmp)/'bin-scli'), patch.object(costs.time,'time',return_value=NOW), \
                patch.object(costs.subprocess, 'run') as run, patch.object(costs, 'exchange') as legacy:
            costs.SCLI.touch()
            self.assertFalse(api_plugin.PROVIDER.enabled())
            marker = costs.STATE/'scli'
            marker.touch()
            self.assertTrue(api_plugin.PROVIDER.enabled())
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(page(APRIL, [1.234, -0.01])).encode())
            self.assertEqual(quota.query('openai_api')[0]['costs'], amount('1.224'))
            (costs.STATE/'budget-usd').write_text('60\n')
            summary = costs.read_costs()
            self.assertEqual(summary['budgetUSD'], 60)
            self.assertIn('预算剩余 $58.776', costs.describe(summary))
            self.assertEqual(render_quota.budget_row(summary)['percent'], 2.04)
            self.assertEqual(live_quota.snapshot({'openai_api': []}, NOW)['budgetUSD'], 60)
            (costs.STATE/'budget-usd').write_text('0')
            self.assertIsNone(costs.monthly_budget())
            (costs.STATE/'budget-usd').unlink()
            args = run.call_args.args[0]
            self.assertEqual(args[:4], [str(costs.SCLI), 'openai', 'admin', 'GET'])
            self.assertEqual(args[4], f'organization/costs?start_time={APRIL}&end_time={NOW}&bucket_width=1d&limit=31')
            self.assertEqual(set(run.call_args.kwargs['env']), {'HOME', 'PATH'})
            self.assertTrue(run.call_args.kwargs['capture_output'])
            run.return_value.stdout = json.dumps(page(APRIL, [0])).encode()
            self.assertEqual(costs.read_costs(), amount('0'))
            for data, code in [(page(APRIL, []), 'costs_empty'), (page(APRIL, [1], 'cursor'), 'costs_response'),
                               (dict(data=[]), 'costs_response')]:
                run.return_value.stdout = json.dumps(data).encode()
                with self.assertRaisesRegex(quota.QueryError, '^' + code + '$'):
                    quota.query('openai_api')
            for error, code in [(b'HTTP 403', 'costs_auth'), (b'HTTP 429', 'costs_rate_limit'),
                                (b'HTTP 502', 'costs_network'), (b'internal', 'costs_wrapper')]:
                run.return_value = subprocess.CompletedProcess([], 1, b'private', error+b'\nprivate')
                with self.assertRaisesRegex(quota.QueryError, '^' + code + '$'):
                    quota.query('openai_api')
            run.reset_mock()
            marker.write_text('unexpected')
            with self.assertRaisesRegex(costs.CostsError, 'costs_unconfigured'):
                costs.read_costs()
            marker.write_text('')
            (costs.STATE/'task').write_text('fixture-costs')
            with self.assertRaisesRegex(costs.CostsError, 'costs_unconfigured'):
                costs.read_costs()
            run.assert_not_called()
            legacy.assert_not_called()

    def test_real_cli_with_missing_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([str(ROOT/'collector/quota.command'), 'api'],
                                 env={'HOME':tmp,'PATH':'/usr/bin:/bin'}, capture_output=True, timeout=15)
            self.assertEqual(run.returncode, 1)
            self.assertIn('暂无（costs_unconfigured）',run.stdout.decode())

    def test_real_socket_and_isolated_worker(self):
        # A separate interpreter with no credentials, synthetic task and a different HOME.
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            path = str(Path(tmp)/'fixture.sock')
            wrapper = Path(tmp)/'scripts/run.py'
            wrapper.parent.mkdir()
            wrapper.write_text("import os,runpy,sys\nassert sys.argv[1:] == ['fixture-costs']\n"
                               "os.environ.clear()\nos.environ['HOME']='/var/empty'\n"
                               f"w = runpy.run_path({str(ROOT / 'collector/costs.py')!r})\n"
                               f"w['send_summary'].__globals__['socket_path'] = lambda uid: {path!r}\n"
                               "sys.exit(w['send_summary'](os.getuid()))\n")
            with patch.object(costs,'RUNNER',wrapper), patch.object(costs,'socket_path',return_value=path):
                self.assertEqual(costs.exchange('fixture-costs', os.getuid()), {'error':'costs_unconfigured'})
                self.assertFalse(Path(path).exists())
                with self.assertRaisesRegex(costs.CostsError, 'costs_wrapper'):
                    costs.exchange('fixture-costs', os.getuid()+1)
                self.assertFalse(Path(path).exists())
                Path(path).write_text('keep')
                with self.assertRaisesRegex(costs.CostsError, 'costs_wrapper'):
                    costs.exchange('fixture-costs', os.getuid())
                self.assertEqual(Path(path).read_text(), 'keep')

    def test_worker_denies_untrusted_caller_before_fetch(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener, \
                tempfile.TemporaryDirectory(dir='/tmp') as tmp, patch.object(costs,'worker') as fetch:
            path = str(Path(tmp)/'test.sock')
            listener.bind(path)
            listener.listen(1)
            with patch.object(costs, 'socket_path',return_value=path):
                self.assertEqual(costs.send_summary(os.getuid()+1), 1)
            with patch.object(sys,'argv',['costs.py',str(os.getuid())]):
                self.assertEqual(costs.run_worker(), 1)
            fetch.assert_not_called()

    def test_private_display_and_protocol(self):
        for n, over, delta in [('105.23',True,'$5.23'),('100',False,'$0.00'),('0.001',False,'$100.00'),
                               ('15.37',False,'$84.63'), ('100.0001',True,'<$0.01')]:
            view = render_quota.budget_row(amount(n))
            self.assertEqual((view['over'],view['difference']), (over,delta))
        data = live_quota.snapshot({'openai_api':[dict(costs=amount())]}, NOW)
        self.assertTrue(valid_snapshot(data))
        self.assertEqual(data['costs'], amount())
        self.assertFalse(valid_snapshot(dict(data, budgetUSD=55)))
        custom = dict(data, budgetUSD=60, costs=dict(data['costs'], budgetUSD=60))
        legacy = live_quota.legacy_payload(custom)
        self.assertNotIn('budgetUSD', legacy)
        self.assertEqual(legacy['costs'], data['costs'])
        self.assertEqual(custom['costs']['budgetUSD'], 60)
        for bad in [dict(extra=1), dict(spentUSD=2), dict(month='2026-03'), dict(budgetUSD=0),
                    dict(asOf=NOW+10), dict(spentUSD='nan')]:
            self.assertFalse(valid_snapshot(dict(data, costs=dict(amount(),**bad))))
        self.assertNotIn('costs', live_quota.snapshot({'openai_api':[dict(costs=amount())]},APRIL+30*DAY))

    def test_missing_config_no_browser_or_key_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(costs,'STATE', Path(tmp)), \
                patch.object(gemini,'chrome_page') as chrome, patch.object(costs,'subprocess') as runner:
            with self.assertRaisesRegex(quota.QueryError, 'costs_unconfigured'):
                quota.query('openai_api')
            chrome.assert_not_called()
            runner.run.assert_not_called()

    def test_failed_retry_drops_previous_costs_only(self):
        with patch.dict(quota.SOURCES,openai_api=SOURCE), \
                patch.object(quota_snapshot, 'query', side_effect=quota.QueryError('costs_auth')):
            old = dict(source='openai_costs',windows=[dict(costs=amount())],status='ok')
            for report in [{}, {'results':{'openai_api':old}}]:
                d = quota_snapshot.collect(now=datetime.fromtimestamp(APRIL+30*DAY,timezone.utc),
                                           providers=['openai_api'], report=report, fallback={'openai_api':old})
                api = d['results']['openai_api']
                self.assertEqual((api['windows'],api['status'],api['collected_at']),([], 'unavailable', None))
                self.assertNotIn('spentUSD',json.dumps(d))

    def test_live_entry_private_only(self):
        fixture = json.loads((ROOT/'examples/snapshot.json').read_text())
        def read(k):
            if k == 'openai_api':
                return api_plugin.openai_api()
            return fixture['results'][k]['windows']
        with tempfile.TemporaryDirectory() as tmp, patch.dict(quota.SOURCES,openai_api=SOURCE), \
                patch.object(quota_snapshot, 'query', side_effect=read) as queries, \
                patch.object(live_quota,'STATE',Path(tmp)), patch.object(live_quota,'publish_ssh') as send, \
                patch.object(live_quota.os,'access',return_value=True), \
                patch.object(sys,'argv',['live','--ssh','fixture','--once','--local-widget']), \
                patch.object(costs,'read_costs') as api:
            import time
            stamp = int(time.time())
            api.return_value = amount('105.23', stamp)
            self.assertEqual(live_quota.main(),0)
            first = send.call_args.args[-1]
            self.assertEqual(first['costs']['spentUSD'], '105.23')
            self.assertEqual(len(first['items']),5)
            html = Path(tmp)/'QuotaCheck.html'
            self.assertIn('"over":true',html.read_text())
            api.side_effect = costs.CostsError('costs_auth')
            self.assertEqual(live_quota.main(),0)
            last = send.call_args.args[-1]
            self.assertEqual(first['items'],last['items'])
            self.assertEqual(queries.call_count,10)
            self.assertNotIn('costs',last)
            self.assertIn('"budget":null',html.read_text())
            self.assertNotIn('105.23',html.read_text())
            fixture['results']['openai_api'] = dict(status='ok', windows=[dict(costs=amount())])
            self.assertNotIn('spentUSD',json.dumps(render_quota.snapshot(fixture)))

    def test_cli_wrapper_contract(self):
        def fake(action, **kwargs):
            self.assertEqual(action[1:], ['-IS','./scripts/run.py','fixture-costs'])
            with patch.object(costs,'worker',return_value=amount('102.50')):
                self.assertEqual(costs.send_summary(os.getuid()),0)
            return subprocess.CompletedProcess(action,0,stdout=b'OK\n')
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp, patch.object(costs,'STATE',Path(tmp)), \
                patch.object(costs,'socket_path',return_value=str(Path(tmp)/'cli.sock')), \
                patch.object(costs,'peer_uid',side_effect=[os.getuid(),os.getuid()+1]), \
                patch.object(costs,'RUNNER',Path(tmp)/'scripts/run.py'), patch.object(costs.time,'time',return_value=NOW), \
                patch.object(costs.subprocess,'run',side_effect=fake), patch.object(sys,'argv',['quota.command','api']), \
                redirect_stdout(io.StringIO()) as out:
            folder=Path(tmp)
            costs.RUNNER.parent.mkdir()
            costs.RUNNER.touch()
            (folder/'task').write_text('fixture-costs')
            (folder/'worker-uid').write_text(str(os.getuid()+1))
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(str(ROOT/'collector/quota.command'),run_name='__main__')
            self.assertEqual(result.exception.code,0)
            self.assertIn('已消费 $102.50 / 月预算 $100 · 超预算 $2.50',out.getvalue())
            self.assertFalse((folder/'cli.sock').exists())
