"""All amounts and page fragments are synthetic."""
import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

import live_quota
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

    def test_missing_page_does_not_supply_zero(self):
        with patch.object(quota, 'API_PROFILE'), patch.object(quota, 'chrome_page') as page:
            for text, error in [('Sign in', 'auth'), ('No credit grants found.', 'no_grant'),
                                ('Loading', 'page_incomplete')]:
                page.return_value = text
                with self.assertRaisesRegex(quota.QueryError, error):
                    quota.query('openai_api')
