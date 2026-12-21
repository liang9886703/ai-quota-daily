"""Exercise asynchronous billing-page loading without opening Chrome."""
import json
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from billing_page import billing_table
from grants import parse_grant


class BillingPageTests(unittest.TestCase):
    def test_waits_across_navigation_and_ignores_unrelated_events(self):
        def reply(ident, result):
            return json.dumps(dict(id=ident, result=result)).encode() + b'\0'

        row = ['Apr 01, 2026', 'Available', '$3.50 / $10.00', 'May 01, 2026']
        navigation = (reply(1, {'targetId': 'page'}) + reply(2, {'sessionId': 'tab'})
                      + reply(3, {}) + b'{"method":"Page.loadEventFired"}\0')
        loading = reply(4, {'result': {'value': ['loading']}})
        ready = reply(5, {'result': {'value': ['table', [row]]}})
        with patch('billing_page.subprocess.Popen') as launch, \
                patch('billing_page.select.select', return_value=([1], [], [])), \
                patch('billing_page.os.read', side_effect=[navigation, loading + ready[:5], ready[5:]]), \
                patch('billing_page.time.sleep') as wait:
            html = billing_table('chrome', Path('/tmp/example profile'), 'https://example.org/')
            wait.assert_called_once_with(1)
            self.assertEqual(parse_grant(html, date(2026, 4, 2))['remainingCents'], 350)
            self.assertIn('--remote-debugging-pipe', launch.call_args.args[0])
            self.assertIn('--user-data-dir=/tmp/example profile', launch.call_args.args[0])
            proc = launch.return_value
            self.assertIn(b'Browser.close', proc.stdin.write.call_args.args[0])
            proc.wait.assert_called_once()

    def test_timeout_closes_private_browser(self):
        with patch('billing_page.subprocess.Popen') as launch, \
                patch('billing_page.select.select', return_value=([], [], [])):
            with self.assertRaises(TimeoutError):
                billing_table('chrome', Path('/tmp/example'), 'https://example.org/')
            launch.return_value.wait.assert_called_once()
