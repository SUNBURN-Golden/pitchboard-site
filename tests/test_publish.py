"""Offline verification, release gating and smoke regressions."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import publish
from scripts.smoke import smoke_test
from staging import promote


ROOT = Path(__file__).resolve().parents[1]
DAY = dt.date(2026, 12, 20)


class PublishTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dist = self.root / 'dist'
        self.dist.mkdir()
        for name in ('index.html', 'outlets.json', '_worker.js', 'removed.html'):
            (self.dist / name).write_text('previous')
        self.commands = []
        self.fail_at = None
        for replacement in (patch.object(publish, 'ROOT', self.root),
                            patch.object(publish.subprocess, 'run', side_effect=self.run_gate),
                            patch.object(publish, 'smoke_test', side_effect=self.smoke),
                            patch('sys.stdout'), patch('sys.stderr')):
            replacement.start()
            self.addCleanup(replacement.stop)

    def run_gate(self, command, *, cwd, env, check):
        # Never launch nested test suites from inside tests.
        self.commands.append(command)
        self.assertTrue(check)
        self.assertEqual(cwd, self.root)
        self.assertEqual(env, {})
        self.assertEqual((self.dist / 'index.html').read_text(), 'previous')
        if len(self.commands) == self.fail_at:
            raise subprocess.CalledProcessError(1, command)
        if command[1] == 'build.py':
            self.output = Path(command[command.index('--out') + 1])
            self.assertFalse(self.output.exists())
            self.output.mkdir()
            (self.output / 'index.html').write_text('verified')

    def smoke(self, output, today):
        self.assertEqual(today, DAY)
        self.assertEqual(output, self.output)
        self.assertEqual((self.dist / 'index.html').read_text(), 'previous')
        if self.fail_at == 6:
            raise ValueError('broken link')
        return {'html_pages': 1}

    def summary(self):
        return json.loads((self.root / 'verification-summary.json').read_text())

    def test_default_dry_run_only_uses_offline_tools_and_a_fresh_tree(self):
        with patch.object(publish, 'kst_today', return_value=DAY):
            self.assertEqual(publish.main([]), 0)
        self.assertEqual([c[1] for c in self.commands],
                         ['scripts/validate_data.py', 'build.py', 'sitecheck.py', '-m', '--test'])
        self.assertEqual(self.commands[0][2:], ['--as-of', DAY.isoformat()])
        self.assertEqual(self.commands[1][2:4], ['--today', DAY.isoformat()])
        self.assertEqual(self.commands[2][2:], ['--out', str(self.output)])
        self.assertEqual(self.commands[3][2:], ['unittest', 'discover', '-s', 'tests', '-p', 'test_*.py'])
        self.assertEqual(self.commands[4][2:], ['tests/'])
        self.assertFalse(self.output.exists())
        self.assertEqual((self.dist / 'index.html').read_text(), 'previous')
        self.assertEqual(self.summary()['mode'], 'dry-run')
        self.assertFalse(self.summary()['dist_updated'])
        self.assertEqual(self.summary()['artifact']['files'], 1)
        self.assertEqual(self.summary()['smoke'], {'html_pages': 1})

    def test_build_dist_only_promotes_the_verified_files(self):
        self.assertEqual(publish.main(['--build-dist', '--today', DAY.isoformat()]), 0)
        self.assertTrue(self.summary()['dist_updated'])
        self.assertEqual(publish.inventory(self.dist), self.summary()['artifact'])
        self.assertEqual((self.dist / 'index.html').read_text(), 'verified')
        self.assertFalse((self.dist / 'removed.html').exists())
        self.assertFalse(self.output.exists())

    def test_each_failed_gate_stops_promotion_and_records_diagnostics(self):
        for n, gate in enumerate(('validate', 'build', 'editorial', 'python', 'node', 'smoke'), 1):
            with self.subTest(gate=gate):
                self.commands.clear()
                self.fail_at = n
                self.assertEqual(publish.main(['--build-dist', '--today', DAY.isoformat()]), 1)
                self.assertEqual(len(self.commands), min(n, 5))
                self.assertEqual(self.summary()['failed'], gate)
                self.assertFalse(self.summary()['dist_updated'])
                self.assertEqual((self.dist / 'index.html').read_text(), 'previous')
                self.assertFalse(list(self.root.glob('.pitchboard-verify-*')))

    def test_no_deploy_or_ambiguous_flags(self):
        for args in (['--deploy'], ['--build'], ['--dry-run', '--build-dist'], ['--today', '2026-11-31']):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                publish.main(args)
        self.assertEqual(self.commands, [])

    def test_promotion_rejects_unrelated_data_and_rolls_back_on_rename_failure(self):
        private = self.root / 'unrelated'
        private.mkdir()
        (private / 'important').write_text('keep')
        with self.assertRaisesRegex(ValueError, 'non-site'):
            promote(self.dist, private)
        self.assertEqual((private / 'important').read_text(), 'keep')
        with patch('staging._exchange', return_value=False), self.assertRaises(OSError):
            promote(self.root / 'missing', self.dist)
        self.assertEqual((self.dist / 'index.html').read_text(), 'previous')


class SmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.output = Path(tmp.name) / 'stage'
        subprocess.run([sys.executable, str(ROOT / 'build.py'), '--out', str(cls.output),
                        '--today', DAY.isoformat()], check=True, capture_output=True, text=True)

    def test_real_build_and_external_links_checked_without_network(self):
        with patch('socket.socket.connect', side_effect=AssertionError('network access')):
            stats = smoke_test(self.output, DAY)
        self.assertEqual(stats['sitemap_urls'], stats['html_pages'] - 3)
        self.assertEqual(stats['outlets'], len(json.loads((self.output / 'outlets.json').read_text())))
        calls = json.loads((ROOT / 'data/calls.json').read_text())['calls']
        expected = [c for c in calls if c['deadline'] and c['deadline'] >= DAY.isoformat()
                    and c.get('status') not in ('closed', 'expired')]
        self.assertEqual(stats['calendar_events'], len(expected))

    def test_paid_criticism_page_is_required(self):
        page = self.output / 'paid-criticism/index.html'
        saved = page.rename(self.output.parent / 'omitted.html')
        self.addCleanup(saved.rename, page)
        with self.assertRaisesRegex(ValueError, 'Missing HTML pages: .*/paid-criticism/'):
            smoke_test(self.output, DAY)

    def test_corruption_is_detected_offline(self):
        cases = [
            ('index.html', b'href="/about/"', b'href="/absent/"', 'broken link'),
            ('index.html', b'href="#main"', b'href="#absent"', 'broken anchor'),
            ('index.html', b'rel="canonical"', b'rel="alternate"', 'canonical'),
            ('signup/index.html', b'noindex', b'index', 'noindex'),
            ('sitemap.xml', b'/calls/</loc>', b'/404</loc>', 'sitemap.xml'),
            ('robots.txt', b'Allow: /', b'Disallow: /', 'robots.txt'),
            ('calls/deadlines.ics', b'20261225', b'20261232', 'deadlines.ics'),
            ('calls/deadlines.ics', b'\r\n', b'\n', 'deadlines.ics'),
            ('outlets.json', b'[', b'{', 'outlets.json'),
            ('alerts-feed.json', b'ex-puritan-winter-2027', b'wrong', 'alerts-feed.json'),
            ('_worker.js', b'function', b'broken', '_worker.js'),
        ]
        for name, find, replacement, message in cases:
            with self.subTest(name=name, error=message):
                path = self.output / name
                original = path.read_bytes()
                self.assertIn(find, original)
                try:
                    path.write_bytes(original.replace(find, replacement, 1))
                    with self.assertRaisesRegex(ValueError, message):
                        smoke_test(self.output, DAY)
                finally:
                    path.write_bytes(original)


if __name__ == '__main__':
    unittest.main()
