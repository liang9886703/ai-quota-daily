"""All amounts and page fragments are synthetic."""
import json
import unittest
import tempfile
from pathlib import Path
from datetime import date, datetime
from unittest.mock import patch

import live_quota
from billing_page import VerificationPending
import quota
import quota_snapshot
from grants import parse_grant
from quota_wire import valid_snapshot
from render_quota import snapshot

DAY = date(2026, 4, 9)
STAMP = '2026-04-09T09:15:00+08:00'
CREDIT = dict(received='2026-04-01', expires='2026-05-01', remainingCents=3250, totalCents=5000)
ROW = ('<tr><td>Apr 01, 2026</td><td><span>Available</span></td>'
       '<td><b>US$32.50</b> / US$50.00</td><td>May 01, 2026</td></tr>')
PAGE = '<p>US$17.50 / US$50.00</p><table>' + ROW + '</table>'


class GrantTests(unittest.TestCase):
    def test_balance_not_summary(self):
        self.assertEqual(parse_grant(PAGE, DAY), CREDIT)
        self.assertEqual(parse_grant(PAGE.replace('32.50', '0.00'), DAY)['remainingCents'], 0)
        self.assertIsNone(parse_grant(PAGE, date(2026, 5, 2)))
        self.assertIsNone(parse_grant(PAGE.replace('Available', 'Expired'), DAY))
        self.assertIsNone(parse_grant('US$17.50 / US$50.00', DAY))

    def test_ambiguous_and_invalid(self):
        for html in (PAGE + ROW, PAGE.replace('32.50', '55.00'), PAGE.replace('32.50', '32.005')):
            with self.assertRaises(ValueError):
                parse_grant(html, DAY)

    def test_localized(self):
        html = PAGE.replace('Apr 01, 2026', '2026年4月1日').replace('May 01, 2026', '2026年5月1日')
        self.assertEqual(parse_grant(html.replace('Available', '可用'), DAY), CREDIT)

    def test_pipeline(self):
        now = datetime.fromisoformat(STAMP)
        with patch.dict(quota.SOURCES, openai_api=('openai_credit_grants', 'remaining')), \
                patch.object(quota, 'chrome_page', return_value=PAGE), \
                patch.object(quota, 'API_PROFILE') as profile, \
                patch.object(quota, 'datetime') as clock, patch.object(quota_snapshot, 'datetime') as sc:
            profile.is_dir.return_value = True
            clock.now.return_value = sc.now.return_value = now
            report = quota_snapshot.collect(now=now, providers=['openai_api'])
        self.assertNotIn('table', json.dumps(report))
        self.assertEqual(snapshot(report)['grant'], CREDIT)
        service = report['results']['openai_api']
        payload = live_quota.snapshot({'openai_api': service['windows']}, int(now.timestamp()))
        self.assertEqual(payload['grant'], CREDIT)
        self.assertTrue(valid_snapshot(payload))
        for bad in ({'extra': 'secret'}, {'remainingCents': True}, {'remainingCents': -1},
                    {'totalCents': 0}, {'expires': '2025-10-05'}, {'received': 'invalid'}):
            self.assertFalse(valid_snapshot(dict(payload, grant={**CREDIT, **bad})))
        service['windows'][0]['grant']['unexpected'] = 'private'
        self.assertEqual(snapshot(report)['grant'], CREDIT)
        service['stale'] = True
        self.assertNotIn('grant', snapshot(report))
        self.assertEqual(snapshot(report)['grantStatus'], '历史')

    def test_widget_and_phone_share_one_grant_read(self):
        now = datetime.fromisoformat(STAMP)
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(quota.SOURCES, openai_api=('openai_credit_grants', 'remaining')), \
                patch.object(quota_snapshot, 'datetime') as clock, \
                patch.object(live_quota.time, 'time', return_value=now.timestamp()), \
                patch.object(quota_snapshot, 'query') as query:
            clock.now.return_value = now
            query.side_effect = lambda k: [dict(label='API 赠额', grant=CREDIT)] if k == 'openai_api' else []
            state = Path(directory)
            data = live_quota.collect(state, local_widget=True)
            self.assertEqual(query.call_count, len(quota.SOURCES))
            self.assertTrue(valid_snapshot(data))
            html = (state / 'Live/QuotaCheck.html').read_text()
            widget = json.JSONDecoder().raw_decode(html.split('const snapshot=', 1)[1])[0]
            self.assertEqual(widget['grant'], CREDIT)
            self.assertEqual(data['grant'], widget['grant'])
            self.assertFalse(list(state.rglob('*.json')))
            with patch('render_quota.render_report', side_effect=OSError):
                self.assertEqual(live_quota.collect(state, local_widget=True)['grant'], CREDIT)

    def test_api_waits_for_dedicated_billing_table(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(quota, 'API_PROFILE', Path(directory)), \
                patch('billing_page.billing_table', return_value=PAGE) as table, \
                patch.object(quota, 'datetime') as clock:
            clock.now.return_value = datetime.fromisoformat(STAMP)
            self.assertEqual(quota.query('openai_api')[0]['grant'], CREDIT)
            table.assert_called_once_with(quota.CHROME, Path(directory), quota.API_URL)
            table.side_effect = TimeoutError
            with self.assertRaisesRegex(quota.QueryError, 'timeout'):
                quota.query('openai_api')

    def test_verification_does_not_trigger_an_immediate_retry(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(quota, 'API_PROFILE', Path(directory)), \
                patch('billing_page.billing_table', side_effect=VerificationPending) as table:
            rows, attempts = quota_snapshot.check('openai_api')
            self.assertFalse(rows)
            self.assertEqual(attempts[-1]['error_code'], 'verification_pending')
            self.assertEqual(table.call_count, 1)

    def test_missing_page_does_not_supply_zero(self):
        with patch.object(quota, 'API_PROFILE'), patch.object(quota, 'chrome_page') as page:
            for text, error in [('Sign in', 'auth'), ('No credit grants found.', 'no_grant'),
                                ('Loading', 'page_incomplete')]:
                page.return_value = text
                with self.assertRaisesRegex(quota.QueryError, error):
                    quota.query('openai_api')
