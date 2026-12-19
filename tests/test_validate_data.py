"""Exercise data gates with isolated records and an explicit KST calendar date."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.validate_data import PAY_STATUSES, freshness_report, validate_data


ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 20)


def day(offset):
    return (TODAY + dt.timedelta(days=offset)).isoformat()


def outlet(number=1, **updates):
    return {
        'id': number, 'name': f'Press {number}', 'url': 'https://example.org/',
        'pitch_guidelines_url': None, 'source_url': 'https://example.org/submit',
        'status': 'open', 'region': 'Canada', 'last_checked': day(-1),
        'notes': 'Reviews. No GenAI.', 'word_count': None, 'word_count_source': None,
        'pays': '$100 per review', 'pays_source': 'outlet', 'pay_usd_max': 100,
        'pay_usd_per_word': None, 'nbcc_listed': False, 'nbcc_last_updated': None,
        'verification': 'outlet_page_fetched', 'bundle_verified': True, 'pipeline_stage': 'ready',
        **updates,
    }


def call(identifier='review', **updates):
    return {
        'id': identifier, 'outlet': 'Press 1', 'title': 'Winter reviews', 'type': 'Reading window',
        'opens': None, 'deadline': day(6), 'pay': '$100', 'pay_piece': 'review',
        'details': 'Pitch first. No AI-generated work.', 'link': 'https://example.org/submit',
        'last_checked': day(-3), **updates,
    }


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.outlets = [outlet()]
        self.calls = {'updated': day(-1), 'calls': [call()], 'watch': [
            {'outlet': 'Winter competition', 'note': 'Closed.', 'link': 'https://example.org/event'}]}
        self.sources = {
            'brand': 'pitchboard', 'updated_at': day(-3) + 'T12:00:00+09:00',
            'unit_definition': 'Research includes AI policies.',
            'target_inventory_100': {'outlets': 100}, 'pipeline_stages': ['ready'],
            'cadence_rules': {'open_calls': 'twice_weekly', 'closing_within_7_days': 'daily',
                              'pre_recommendation_or_newsletter': 'within_24_hours',
                              'standing_guidelines': 'monthly_and_before_recommendation'},
            'discovery_sources': [{
                'id': 'list', 'name': 'List', 'url': 'https://example.org/list',
                'role': 'discovery_only', 'method': 'html_fetch', 'robots_allowed': True,
                'cadence': 'monthly', 'last_success_at': day(-3) + 'T11:00:00+09:00',
            }],
        }

    def errors(self):
        return '\n'.join(validate_data(self.outlets, self.calls, self.sources, TODAY))

    def test_required_fields_and_types(self):
        for record, key in ((self.outlets[0], 'name'), (self.calls['calls'][0], 'deadline'),
                            (self.calls['watch'][0], 'note'), (self.sources, 'cadence_rules'),
                            (self.sources['discovery_sources'][0], 'robots_allowed')):
            with self.subTest(key=key):
                previous = record.pop(key)
                self.assertIn(key, self.errors())
                record[key] = previous
        self.calls['calls'][0]['link'] = 'javascript:alert(1)'
        self.outlets[0]['status'] = 'maybe'
        self.sources['discovery_sources'][0]['robots_allowed'] = 'false'
        errors = self.errors()
        for key in ('link', 'status', 'robots_allowed'):
            self.assertIn(key, errors)

    def test_duplicate_identifiers_and_slugs_and_orphan_call(self):
        self.outlets.extend([outlet(1, name='Different'), outlet(2, name='Press-1!')])
        self.calls['calls'].append(call(outlet='Absent outlet'))
        self.sources['discovery_sources'] *= 2
        errors = self.errors()
        self.assertEqual(errors.count('duplicate id'), 3)
        self.assertIn('duplicate slug press-1', errors)
        self.assertIn('Absent outlet', errors)

    def test_dates_and_ordering(self):
        for value in ('2026-11-31', '20261220', '2026-12-1', '', 12, False, []):
            with self.subTest(value=value):
                self.calls['calls'] = [call(deadline=value, opens=value)]
                errors = self.errors()
                self.assertIn('deadline', errors)
                self.assertIn('opens', errors)
        self.calls['calls'] = [call(deadline=None), call('same-day', opens=day(0), deadline=day(0))]
        self.assertEqual(self.errors(), '')
        self.calls['calls'] = [call(opens=day(7), deadline=day(6), last_checked=day(1))]
        self.assertIn('last_checked', self.errors())
        self.calls['calls'][0]['last_checked'] = day(0)
        self.sources['discovery_sources'][0]['last_success_at'] = '2026-02-29T12:00:00Z'
        errors = self.errors()
        self.assertIn('opens after deadline', errors)
        self.assertIn('last_success_at', errors)

    def test_timestamps_observe_the_kst_day_boundary(self):
        self.sources['updated_at'] = day(0) + 'T14:59:59Z'
        self.assertEqual(self.errors(), '')
        self.sources['updated_at'] = day(0) + 'T15:00:00Z'
        self.assertIn('updated_at', self.errors())
        self.sources['updated_at'] = day(0) + 'T12:00:00'
        self.assertIn('updated_at', self.errors())

    def test_pay_statuses_and_zero_null_fallback(self):
        self.outlets.extend([
            outlet(2, pays_source='nbcc', nbcc_last_updated='12/20/24'),
            outlet(3, pays_source='nbcc', nbcc_last_updated='12/19/24'),
            outlet(4, pay_usd_max=None, pays='unpublished'),
            outlet(5, pay_usd_max=None, pays='No pay'),
        ])
        self.calls['calls'].extend([call('unpaid', pay_usd=0, pay='No pay'),
                                    call('unspecified', pay_usd=None, pay='Unpublished')])
        self.assertEqual(self.errors(), '')
        counts = freshness_report(self.outlets, self.calls, TODAY)['pay_statuses']
        self.assertEqual(counts, dict.fromkeys(PAY_STATUSES, 1))
        for status in ('wrong', None, 3, '', []):
            self.outlets[0]['pay_status'] = status
            self.assertIn('pay_status', self.errors())
        self.outlets[0]['pay_status'] = 'no_pay'
        self.assertIn('positive payout', self.errors())

    def test_nonfinite_negative_and_nonnumeric_pay(self):
        for value in (True, -0.01, float('inf'), float('nan'), '50', {}):
            with self.subTest(value=value):
                self.outlets = [outlet(pay_usd_max=value, pay_usd_per_word=value)]
                self.calls['calls'] = [call(pay_usd=value)]
                errors = self.errors()
                for field in ('pay_usd_max', 'pay_usd_per_word', '.pay_usd:'):
                    self.assertIn(field, errors)

    def test_piece_types_maxima_and_foreign_rates(self):
        rates = [{'piece': 'short review', 'usd': 25}, {'piece': 'essay', 'usd': 100}]
        self.outlets[0]['pay_rates'] = rates
        self.assertEqual(self.errors(), '')
        self.calls['calls'][0]['pay_piece'] = 'interview'
        self.assertIn('pay_piece', self.errors())
        for extra, expected in [
            ({'piece': ' ESSAY ', 'usd': 100}, 'duplicate piece'),
            ({'piece': 'interview', 'usd': 101}, 'pay_usd_max'),
            ({'piece': 'interview', 'usd': float('nan')}, '.usd'),
            ({'piece': 'interview', 'usd': 10, 'currency': 'GBP'}, '.amount'),
            ({'piece': 'interview', 'usd': 10, 'amount': 5}, '.currency'),
            ({'piece': 'interview', 'usd': 10, 'currency': 'CAD', 'amount': -1}, '.amount'),
        ]:
            with self.subTest(extra=extra):
                self.outlets[0]['pay_rates'] = [*rates, extra]
                self.assertIn(expected, self.errors())

    def test_editorial_gate_uses_public_copy_without_editing_sources(self):
        original = json.dumps([self.outlets, self.calls])
        self.assertEqual(self.errors(), '')
        self.assertEqual(json.dumps([self.outlets, self.calls]), original)
        self.outlets[0]['notes'] += ' Curated by ChatGPT.'
        self.calls['calls'][0]['title'] = 'GenAI pitches'
        self.calls['watch'][0]['note'] = 'Try our chatbot'
        self.sources['discovery_sources'][0]['name'] = 'AI'
        self.assertEqual(self.errors().count('prohibited wording'), 4)

    def test_expiry_soon_conflicts_and_stale_boundaries(self):
        self.outlets = [outlet(i, last_checked=day(-age)) for i, age in enumerate((30, 31, 90, 91), 1)]
        self.outlets[1]['status'] = 'closed'
        self.calls['calls'] = [
            call('expired', deadline=day(-1)), call('archived', status='closed', deadline=day(-2), outlet='Press 4'),
            call('six', deadline=day(6), outlet='Press 2'), call('today', deadline=day(0), outlet='Press 3'),
            call('seven', deadline=day(7), outlet='Press 3'), call('soon', opens=day(1), deadline=day(3)),
            call('standing', deadline=None, outlet='Press 4'),
        ]
        report = freshness_report(self.outlets, self.calls, TODAY)
        self.assertEqual([r['id'] for r in report['expired_calls']], ['expired'])
        self.assertEqual([r['id'] for r in report['closing_soon']], ['today', 'six'])
        self.assertEqual([r['id'] for r in report['status_conflicts']], ['expired', 'six'])
        self.assertEqual([r['age_days'] for r in report['stale_30_days']], [91, 90, 31])
        self.assertEqual([r['age_days'] for r in report['stale_90_days']], [91])

    def test_cli_json_markdown_and_error_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, data in [('outlets', self.outlets), ('calls', self.calls), ('sources', self.sources)]:
                (Path(directory) / f'{name}.json').write_text(json.dumps(data))
            cmd = [sys.executable, str(ROOT / 'scripts/validate_data.py'), '--data-dir', directory,
                   '--freshness-report', '--as-of', day(0)]
            result = subprocess.run([*cmd, '--json'], text=True, capture_output=True, check=True)
            self.assertEqual(json.loads(result.stdout)['closing_soon'][0]['id'], 'review')
            result = subprocess.run([*cmd, '--md'], text=True, capture_output=True, check=True)
            self.assertIn('Press 1', result.stdout)
            self.assertIn(day(6), result.stdout)
            (Path(directory) / 'outlets.json').write_text('[{}]')
            result = subprocess.run(cmd, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('outlets[0].id', result.stderr)
            self.assertEqual(result.stdout, '')
            (Path(directory) / 'outlets.json').write_text('[{"id":1,"id":2}]')
            result = subprocess.run(cmd, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('outlets.json: duplicate key', result.stderr)


if __name__ == '__main__':
    unittest.main()
