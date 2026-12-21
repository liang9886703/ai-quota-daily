"""Run offline with python3 -B -m unittest tests.test_render_quota."""
import json
import tempfile
import unittest
from pathlib import Path

from render_quota import MARKER, countdown, render, snapshot


TEMPLATE = Path(__file__).resolve().parents[1] / 'web/quota-widget.html'
STAMP = '2026-12-18T06:30:00+08:00'


def service(*windows):
    return dict(status='ok', stale=False, collected_at=STAMP, percent_kind='remaining',
                windows=[dict(label=label, remaining_percent=value) for label, value in windows])


class WidgetTest(unittest.TestCase):
    def setUp(self):
        self.results = {
            'codex': service(('每周', 0), ('5 小时', 100)),
            'antigravity': service(('Gemini · 5 小时', 75), ('Claude/GPT · 每周', 50)),
            'grok': service(('Premium · 每周', 59.8)),
            'gemini_web': service(('当前用量', 93), ('每周限额', 96)),
        }
        self.report = dict(schema_version=2, date=STAMP[:10], collected_at=STAMP, results=self.results)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / '每日 额度.json'
        self.output = self.path.parent / '组件.html'
        self.path.write_text(json.dumps(self.report), encoding='utf-8')

    def test_example_matches_template(self):
        examples = TEMPLATE.parents[1] / 'examples'
        render(TEMPLATE, examples / 'snapshot.json', self.output)
        self.assertEqual(self.output.read_bytes(), (examples / 'quota.html').read_bytes())

    def test_mapping_and_unknown_windows(self):
        codex, claude, grok, gemini, web = snapshot(self.report)['cards']
        self.assertEqual(codex['week']['left'], 0)
        self.assertEqual(codex['short']['left'], 100)
        self.assertEqual(claude['week']['left'], 50)
        self.assertIsNone(claude['short'])
        self.assertIsNone(gemini['week'])
        self.assertEqual(gemini['short']['left'], 75)
        self.assertEqual(grok['week']['left'], 59.8)
        self.assertTrue(web['current'])
        self.assertEqual(web['short']['left'], 93)

    def test_weekly_reset_order_uses_full_timestamps_and_ignores_short_windows(self):
        self.results['codex']['windows'][0]['reset_at'] = '2027-01-01T00:00:00+08:00'
        self.results['codex']['windows'][1]['reset_at'] = '2026-12-18T08:00:00+08:00'
        self.results['grok']['windows'][0]['reset_at'] = '2026-12-31T15:59:45Z'
        self.results['gemini_web']['windows'][1]['reset_at'] = '2026-12-31T23:59:10+08:00'
        self.results['antigravity']['windows'][0]['reset_at'] = '2026-12-18T07:00:00+08:00'
        cards = snapshot(self.report)['cards']
        self.assertEqual([c['id'] for c in cards], ['web', 'grok', 'codex', 'claude', 'gemini'])
        self.assertEqual(cards[2]['short']['left'], 100)

    def test_countdown_uses_snapshot_and_weekly_reset(self):
        self.results['codex']['windows'][0]['reset_at'] = '2026-12-21T02:35:00Z'
        self.results['codex']['windows'][1]['reset_at'] = '2026-12-18T08:00:00+08:00'
        self.results['grok']['windows'][0]['reset_at'] = '2026-12-18T10:00:00+08:00'
        self.results['grok']['stale'] = True
        cards = snapshot(self.report)['cards']
        self.assertEqual(cards[0]['countdown'], '3d 4h')
        self.assertTrue(all('countdown' not in card for card in cards[1:]))
        self.assertEqual([countdown(n) for n in (86400, 3600, 3599, 0, -1)],
                         ['1d', '1h', '<1h', '待刷新', '待刷新'])

    def test_tied_resets_keep_order_and_stale_values_sort_last(self):
        self.results['codex'].update(stale=True)
        self.results['codex']['windows'][0]['reset_at'] = '2026-12-19T00:00:00Z'
        self.results['grok']['windows'][0]['reset_at'] = '2026-12-20T00:00:00Z'
        self.results['gemini_web']['windows'][1]['reset_at'] = '2026-12-20T08:00:00+08:00'
        self.assertEqual([c['id'] for c in snapshot(self.report)['cards']],
                         ['grok', 'web', 'codex', 'claude', 'gemini'])

    def test_stale_and_failed_readings_are_not_live(self):
        self.results['codex'].update(stale=True, collected_at='2026-12-17T06:30:00+08:00')
        del self.results['grok']
        cards = snapshot(self.report)['cards']
        self.assertEqual(cards[0]['status'], '历史')
        self.assertEqual(cards[0]['time'], '12/17 06:30:00')
        self.assertIsNone(cards[0]['week'])
        self.assertEqual(cards[2]['status'], '不可用')

    def test_version_one_and_ambiguous_time(self):
        self.report['schema_version'] = 1
        self.results['gemini_web'] = dict(status='ok', percent_kind='used', windows=[
            dict(label='当前用量', percent=7, resets_at_text='14:09')])
        web = snapshot(self.report)['cards'][-1]
        self.assertEqual(web['short'], dict(left=93, reset='14:09'))

    def test_render_read_only_inputs_and_whitelisted_fields(self):
        row = self.results['codex']['windows'][0]
        row['reset_at'] = '2026-12-22T06:38:59Z'
        self.results['grok']['windows'][0]['resets_at_text'] = '</script><script>alert(1)</script>'
        self.report['private'] = 'not-for-html'
        self.path.write_text(json.dumps(self.report), encoding='utf-8')
        before = (self.path.read_bytes(), TEMPLATE.read_bytes())
        render(TEMPLATE, self.path, self.output, '2026-12-18')
        content = self.output.read_text(encoding='utf-8')
        self.assertIn('12/22 14:38', content)
        self.assertNotIn('id="reset"', content)
        self.assertIn("caption.textContent=r.week?.reset", content)
        self.assertNotIn('<time', content)
        for value in (MARKER, 'not-for-html', 'alert(1)'):
            self.assertNotIn(value, content)
        self.assertEqual(before, (self.path.read_bytes(), TEMPLATE.read_bytes()))

    def test_invalid_input_does_not_replace_output(self):
        self.output.write_text('keep', encoding='utf-8')
        with self.assertRaises(ValueError):
            render(TEMPLATE, self.path, self.output, '2026-12-17')
        with self.assertRaises(ValueError):
            render(self.output, self.path, self.output)
        with self.assertRaises(ValueError):
            render(TEMPLATE, self.path, TEMPLATE)
        self.results['codex']['windows'][0]['remaining_percent'] = 101
        self.path.write_text(json.dumps(self.report), encoding='utf-8')
        with self.assertRaises(ValueError):
            render(TEMPLATE, self.path, self.output)
        self.assertEqual(self.output.read_text(encoding='utf-8'), 'keep')


if __name__ == '__main__':
    unittest.main()
