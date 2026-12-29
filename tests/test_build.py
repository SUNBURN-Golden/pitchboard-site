"""Check the feed and the public pages produced by the static build."""
import datetime as dt
import json
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from editorial_data import call_phase, iso_date, matching_rate, public_note, public_records
from sitecheck import check_html, check_site, violations


ROOT = Path(__file__).resolve().parents[1]


class PageHTML(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.text = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        if data.strip():
            self.text.append(data.strip())

    def attributes(self, tag):
        return [attrs for name, attrs in self.tags if name == tag]


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix='pitchboard-build-')
        cls.addClassCleanup(directory.cleanup)
        cls.output = Path(directory.name)
        cls.outlets = json.loads((ROOT / 'data/outlets.json').read_text())
        cls.calls = json.loads((ROOT / 'data/calls.json').read_text())
        cls.dated_call = min(
            (call for call in cls.calls['calls'] if call['deadline'] and
             call['outlet'] in {outlet['name'] for outlet in cls.outlets}),
            key=lambda call: (call['deadline'], call['id']),
        )
        subprocess.run(
            [sys.executable, str(ROOT / 'build.py'), '--out', str(cls.output),
             '--today', cls.dated_call['deadline']],
            check=True, capture_output=True, text=True,
        )

    def outlet_path(self, outlet_name):
        slug = re.sub(r'[^a-z0-9]+', '-', outlet_name.lower()).strip('-')
        return f'outlets/{slug}/index.html'

    def read(self, path):
        return (self.output / path).read_text(encoding='utf-8')

    def test_every_page_has_icons_and_social_metadata(self):
        origin = 'https://pitchboard.soulbound.co.kr'
        image = origin + '/static/og-image.png'
        icons = [
            {'rel': 'icon', 'href': '/static/favicon.svg', 'type': 'image/svg+xml'},
            {'rel': 'icon', 'href': '/static/favicon-32.png', 'type': 'image/png', 'sizes': '32x32'},
            {'rel': 'icon', 'href': '/static/favicon-16.png', 'type': 'image/png', 'sizes': '16x16'},
            {'rel': 'apple-touch-icon', 'href': '/static/apple-touch-icon.png', 'sizes': '180x180'},
        ]
        pages = sorted(self.output.rglob('*.html'))
        self.assertTrue(pages)
        for path in pages:
            relative = path.relative_to(self.output).as_posix()
            with self.subTest(path=relative):
                markup, _ = self.read(relative).split('</head>', 1)
                head = PageHTML(markup)
                links = head.attributes('link')
                self.assertCountEqual(
                    [attrs for attrs in links if attrs.get('rel') in ('icon', 'apple-touch-icon')], icons,
                )
                canonical = origin + '/' + relative.removesuffix('index.html').removesuffix('.html')
                self.assertIn({'rel': 'canonical', 'href': canonical}, links)
                meta = head.attributes('meta')
                title = head.text[0]
                description = next(attrs['content'] for attrs in meta if attrs.get('name') == 'description')
                expected = {
                    'og:type': 'website',
                    'og:site_name': 'The Pitchboard',
                    'og:title': title,
                    'og:description': description,
                    'og:url': canonical,
                    'og:image': image,
                    'og:image:width': '1200',
                    'og:image:height': '630',
                    'og:image:alt': 'The Pitchboard — Where to pitch, and what it pays.',
                    'twitter:card': 'summary_large_image',
                    'twitter:title': title,
                    'twitter:description': description,
                    'twitter:image': image,
                }
                for name, content in expected.items():
                    attribute = 'property' if name.startswith('og:') else 'name'
                    self.assertEqual([attrs['content'] for attrs in meta if attrs.get(attribute) == name],
                                     [content], name)
                    escaped = escape(content)
                    if escaped != content:
                        self.assertIn(f'<meta {attribute}="{name}" content="{escaped}">', markup)

    def test_brand_assets_are_copied_to_build_output(self):
        root_icons = ('favicon.svg', 'apple-touch-icon.png')
        for name in (*root_icons, 'favicon-16.png', 'favicon-32.png', 'og-image.png'):
            with self.subTest(asset=name):
                static_path = Path('static') / name
                content = (ROOT / static_path).read_bytes()
                self.assertEqual((self.output / static_path).read_bytes(), content)
                if name in root_icons:
                    self.assertEqual((self.output / name).read_bytes(), content)

    def test_alert_feed_keeps_source_ids_and_uses_normalized_filters(self):
        feed = json.loads(self.read('alerts-feed.json'))
        self.assertEqual([c['id'] for c in feed['calls']], [c['id'] for c in self.calls['calls']])
        self.assertTrue({c['type'] for c in self.calls['calls']}.issubset(feed['kinds']))
        self.assertEqual(set(feed['outlets']), {str(o['id']) for o in self.outlets})
        catalog = {outlet['name']: outlet for outlet in self.outlets}
        for call, source in zip(feed['calls'], self.calls['calls']):
            with self.subTest(call=call['id']):
                outlet = catalog.get(source['outlet'])
                self.assertEqual(call['url'], source['link'])
                self.assertEqual(call['kind'], source['type'])
                self.assertEqual(call['worldwide'], 'worldwide' in call['regions'])
                self.assertTrue(call['genres'])
                self.assertLessEqual(set(call['genres']), set(feed['genres']))
                self.assertLessEqual(set(call['regions']), set(feed['regions']))
                self.assertEqual(call['outlet_id'], outlet['id'] if outlet else None)
                self.assertEqual(call['outlet_url'],
                                 '/' + self.outlet_path(outlet['name']).removesuffix('index.html') if outlet
                                 else '/calls/#' + call['id'])
                self.assertTrue((self.output / (call['outlet_url'].split('#')[0].lstrip('/') + 'index.html')).exists())
                for field in ('deadline', 'opens'):
                    if call[field]:
                        self.assertEqual(dt.date.fromisoformat(call[field]).isoformat(), source[field])
                if outlet and 'global' in outlet['region'].lower():
                    self.assertTrue(call['worldwide'])
                if 'pay_usd' in source:
                    self.assertEqual(call['pay_usd'], source['pay_usd'])

    def test_call_specific_pay(self):
        feed = json.loads(self.read('alerts-feed.json'))
        calls = {call['id']: call for call in feed['calls']}
        self.assertEqual(calls['ex-puritan-winter-2027']['pay_usd'], 72)
        self.assertIsNone(calls['markaz-tyrant-2027']['pay_usd'])
        self.assertEqual(calls['markaz-tyrant-2027']['pay_status'], 'historical')

    def directory_rows(self):
        rows = re.findall(r'<tr role="row" data-status=.*?</tr>', self.read('outlets/index.html'), re.S)
        self.assertEqual(len(rows), len(self.outlets))
        return {PageHTML(row).text[0]: row for row in rows}

    def test_pay_status_and_current_figures(self):
        feed = json.loads(self.read('alerts-feed.json'))
        rows = self.directory_rows()
        for outlet in self.outlets:
            name = outlet['name']
            with self.subTest(outlet=name):
                attrs = PageHTML(rows[name]).attributes('tr')[0]
                status = attrs['data-paystatus']
                self.assertIn(status, {'verified', 'reported', 'historical', 'unknown', 'no_pay'})
                current = status in {'verified', 'reported'}
                maximum = outlet.get('pay_usd_max') if current else None
                self.assertEqual(attrs['data-paymax'], '' if maximum is None else str(maximum))
                rates = [{'piece': r['piece'], 'usd': r['usd']} for r in outlet.get('pay_rates', [])]
                self.assertEqual(feed['outlets'][str(outlet['id'])],
                                 {'pay_usd_max': maximum, 'pay_rates': rates if current else []})
                has_pay = current and (maximum is not None or outlet.get('pay_usd_per_word') is not None)
                self.assertEqual(attrs['data-pay'], '1' if has_pay else '0')
        for name in ('The Markaz Review', 'The New Republic'):
            self.assertIn('data-paystatus="historical"', rows[name])
            self.assertIn('data-paymax=""', rows[name])
            self.assertIn('Old rate sheet (NBCC 2022)', rows[name])
        self.assertIn('data-paystatus="reported"', rows['The Wall Street Journal'])
        self.assertIn('data-paystatus="unknown"', rows['Prospect (UK)'])
        self.assertIn('data-paystatus="verified"', rows['The Masters Review'])

    def test_unpaid_outlets_excluded_from_open_list(self):
        rows = self.directory_rows()
        section = self.read('index.html').split('Open or pitch-first now</h2>', 1)[1].split('</section>', 1)[0]
        self.assertIn('rate-tr', section)
        for name in ('Barrelhouse', 'Harvard Review'):
            self.assertIn('data-paystatus="no_pay"', rows[name])
            self.assertIn('data-pay="0"', rows[name])
            self.assertNotIn(name, section)

    def test_piece_rates(self):
        drift = next(r for r in self.outlets if r['name'] == 'The Drift')
        feed = json.loads(self.read('alerts-feed.json'))
        rates = feed['outlets'][str(drift['id'])]['pay_rates']
        self.assertIn({'piece': 'short review', 'usd': 25}, rates)
        self.assertEqual(matching_rate(rates, 'review'), 25)
        self.assertEqual(matching_rate(rates, 'Essay'), 2000)
        self.assertIsNone(matching_rate(rates, 'interview'))
        self.assertIn('$2,000 · essay', self.directory_rows()['The Drift'])
        home = self.read('index.html')
        self.assertIn('href="/outlets/the-drift/"><span class="pay-amt">$2,000 · essay</span>', home)
        self.assertIn('Essay: $2,000 · Short review: $25', self.read(self.outlet_path('The Drift')))
        page = self.read(self.outlet_path('The Ex-Puritan (formerly The Puritan)'))
        self.assertIn('Review: CAD 100 (~US$72)', page)

    def test_newsletter_has_weekly_archive_and_keeps_beehiiv(self):
        text = self.read('newsletter/index.html')
        self.assertIn('Issues go out weekly.', text)
        self.assertIn('href="https://pitchboard.beehiiv.com"', text)
        self.assertNotIn('The first issues have not been sent yet', text)
        self.assertIn(
            '<script async src="https://subscribe-forms.beehiiv.com/v3/loader.js" '
            'data-beehiiv-form="6644fe0d-dba8-4266-a8c5-25a8155c3783"></script>',
            text,
        )
        self.assertIn('data-beehiiv-form-id="6644fe0d-dba8-4266-a8c5-25a8155c3783"', text)

    def test_deadlines_have_dates_and_server_fallbacks(self):
        deadline = self.dated_call['deadline']
        for path in ('index.html', 'calls/index.html', self.outlet_path(self.dated_call['outlet'])):
            with self.subTest(path=path):
                page = PageHTML(self.read(path))
                deadlines = [attrs['datetime'] for attrs in page.attributes('time') if 'data-deadline' in attrs]
                self.assertIn(deadline, deadlines)
                self.assertTrue(any('data-call-status' in attrs for attrs in page.attributes('span')))
                self.assertIn('Closes today', page.text)
                self.assertTrue(any('data-checked-age' in attrs for attrs in page.attributes('span')))

    def test_outlet_forms_and_alerts_page_are_wired_into_the_site(self):
        outlet = self.outlets[0]
        page = PageHTML(self.read(self.outlet_path(outlet['name'])))
        form = next(attrs for attrs in page.attributes('form') if attrs.get('id') == 'pay-report')
        self.assertEqual(form['data-outlet'], str(outlet['id']))
        fields = {attrs.get('name') for tag in ('input', 'select') for attrs in page.attributes(tag)}
        self.assertTrue({'amount', 'currency', 'unit', 'piece_type', 'year', 'website'}.issubset(fields))
        self.assertTrue(fields.isdisjoint({'email', 'name', 'notes'}))
        self.assertTrue(any('hidden' in attrs for attrs in page.attributes('div')))
        self.assertLess(page.text.index('Pay (as published)'), page.text.index('Critic-reported pay (unverified)'))
        self.assertIn('id="critic-pay"', self.read('methodology/index.html'))
        self.assertIn('href="/alerts/"', self.read('index.html'))
        self.assertIn('Manage custom email alerts', self.read('account/index.html'))
        alerts = self.read('alerts/index.html')
        self.assertIn('id="alert-prefs"', alerts)
        self.assertIn('href="/signup/">Sign in to set up alerts', alerts)
        self.assertIn('Open to writers anywhere', alerts)

    def test_public_copy_is_clean_including_urls_search_and_feeds(self):
        self.assertEqual(list(check_site(self.output)), [])
        raw = {r['name']: r for r in self.outlets}
        public = {r['name']: r for r in json.loads(self.read('outlets.json'))}
        self.assertIn('GenAI', raw['Strange Horizons']['notes'])
        self.assertIn('Essay/roundtable rates', public['Strange Horizons']['notes'])
        self.assertIn('50% of commercial reprint fees.', public['In These Times']['notes'])
        self.assertIsNone(public['The Critic (UK)']['source_url'])
        self.assertEqual(public['The Critic (UK)']['url'], raw['The Critic (UK)']['url'])
        for path in self.output.rglob('*'):
            if path.suffix in ('.html', '.json', '.js', '.ics'):
                self.assertFalse(list(violations(path.read_text())), path)

    def test_hidden_rows_stay_hidden_with_mobile_grid(self):
        self.assertRegex(self.read('static/style.css'),
                         r'\.outlets\s+tr\[hidden\]\s*\{\s*display:\s*none\s*!important\s*;?\s*\}')


class EditorialTest(unittest.TestCase):
    def test_no_exemptions_for_policy_text_or_attributes(self):
        for copy in ('Curated with AI help', 'AI-generated', 'gen-AI', 'GenAI', 'A.I.', 'gen_ai',
                     'assistant', 'LLMs', 'Artificial Intelligence', 'machine learning',
                     'machine\nlearning', 'chatbot', 'GPT', 'ChatGPT', 'OpenAI', 'A&#73;',
                     'artificial <em>intelligence</em>', 'Gen\u200bAI'):
            with self.subTest(copy=copy):
                self.assertTrue(check_html(f'<p data-policy-source>No {copy}.</p>'))
        for html in ('<title>No generative AI.</title>', '<tr data-text="No GenAI.">',
                     '<meta property="og:description" content="No generative AI.">',
                     '<a href="https://example.org/no-ai/">Source</a>'):
            self.assertTrue(check_html(html))
        self.assertFalse(check_html('<p>Paid essays by email. Grain magazine.</p>'))
        self.assertEqual(public_note('No AI. Curated with AI help.'), 'Curated with AI help.')

    def test_cli_detects_every_artifact_and_rejects_empty_or_invalid_input(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'dist'
            cmd = [sys.executable, str(ROOT / 'sitecheck.py')]
            def check(*args):
                return subprocess.run([*cmd, *args], cwd=directory, text=True, capture_output=True)

            self.assertNotEqual(check().returncode, 0)
            output.mkdir()
            self.assertNotEqual(check().returncode, 0)
            (output / 'index.html').write_text('<p>Pitch here.</p>')
            self.assertEqual(check().returncode, 0)
            files = {'page.html': '<tr data-text="No GenAI.">',
                     'app.js': 'const label = "GPT help"',
                     'outlets.json': r'[{"notes":"No \u0041I."}]',
                     'duplicate.json': '{"copy":"GenAI", "copy":"ok"}',
                     'bad.json': '{"notes":',
                     'calendar.ics': 'DESCRIPTION:Details: No Gen\r\n AI.\r\n'}
            for name, content in files.items():
                (output / name).write_text(content)
            result = check('--out', str(output))
            self.assertEqual(result.returncode, 1)
            for name in files:
                self.assertIn(name + ':', result.stderr)
            self.assertIn('prohibited wording', result.stderr)
            self.assertIn('cannot check file', result.stderr)


class RebuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'dist'
        for name in ('build.py', 'sitecheck.py', 'editorial_data.py', 'staging.py'):
            shutil.copy(ROOT / name, self.root)
        for name in ('static', 'worker', 'data'):
            shutil.copytree(ROOT / name, self.root / name)
        self.data = self.root / 'data/calls.json'
        self.calls = json.loads(self.data.read_text())

    def build(self, day='2026-12-20', **options):
        self.data.write_text(json.dumps(self.calls))
        return subprocess.run([sys.executable, 'build.py', '--today', day], cwd=self.root,
                              capture_output=True, text=True, **options)

    def use_outlets(self, *records):
        self.calls = {'updated': '2026-12-29', 'calls': [], 'watch': []}
        outlets = [{
            'id': i, 'region': 'US', 'status': 'open', 'last_checked': '2026-12-29',
            'url': f'https://example.org/{i}', 'pitch_guidelines_url': f'https://example.org/{i}/pitch',
            'verification': 'outlet_page_fetched', 'bundle_verified': True,
            'pays_source': 'outlet', 'pays': '$100 per review', 'pay_usd_max': 100,
            'pay_usd_per_word': None, **record,
        } for i, record in enumerate(records, 1)]
        (self.root / 'data/outlets.json').write_text(json.dumps(outlets))

    def paid_cells(self):
        self.build('2026-12-29', check=True)
        markup = (self.out / 'paid-criticism/index.html').read_text()
        rows = re.findall(r'<tr role="row" data-status=.*?</tr>', markup, re.S)
        return {PageHTML(row).text[0]: row.split('data-label="Pay (as published)">', 1)[1].split('</td>', 1)[0]
                for row in rows}

    def test_reported_high_pay_is_qualified_on_homepage(self):
        # Keep a reported figure in the top four regardless of real directory rankings.
        self.use_outlets(dict(name='Weekly', pays_source='nbcc', nbcc_last_updated='8/15/25'))
        self.build('2026-12-29', check=True)
        home = (self.out / 'index.html').read_text()
        cards = home.split('class="pay-strip">', 1)[1].split('</section>', 1)[0]
        self.assertRegex(cards, r'Weekly</b>[^<]*<span[^>]+>NBCC rate-sheet figure from 15 Aug 2025')

    def test_paid_criticism_eligibility_and_freshness(self):
        self.use_outlets(
            dict(name='Review Journal', last_checked='2026-11-29', pay_status='verified',
                 pays='$100 per essay and $25 per review; interviews unpaid; $50 for profiles (NBCC sheet)',
                 pay_rates=[{'piece': 'essay', 'usd': 100}, {'piece': 'review', 'usd': 25},
                            {'piece': 'interview', 'usd': 0}]),
            dict(name='By Word', status='pitch-first', pay_usd_max=None,
                 pay_usd_per_word=0.25, pays='$0.25 per word'),
            dict(name='Too old', last_checked='2026-11-28'),
            dict(name='Future', last_checked='2026-12-30'),
            dict(name='Closed', status='closed'),
            dict(name='Window ended', last_checked='2026-12-10'),
            dict(name='Reported', pays_source='nbcc', nbcc_last_updated='8/15/25'),
            dict(name='Historical', pay_status='historical'),
            dict(name='Wrong source', pay_status='verified', pays_source='nbcc'),
            dict(name='Unknown', pay_status='unknown'),
            dict(name='Unpaid', pays='No pay', pay_usd_max=None),
            dict(name='Zero', pay_usd_max=0, pay_usd_per_word=0),
            dict(name='No figure', pay_usd_max=None),
            dict(name='Excerpt', verification='outlet_page_search_excerpt'),
            dict(name='Unverified', bundle_verified=False),
            dict(name='No guidelines', pitch_guidelines_url=None),
        )
        # public_records changes the open status after this reading window closes.
        self.calls['calls'] = [dict(id='past', type='Reading window', outlet='Window ended',
                                    title='Past window', opens='2026-12-01', deadline='2026-12-15',
                                    details='Send a review.')]
        self.build('2026-12-29', check=True)
        markup = (self.out / 'paid-criticism/index.html').read_text()
        tables = re.findall(r'<table .*?</table>', markup, re.S)
        self.assertEqual(len(tables), 2)
        self.assertNotIn('$50 for profiles', tables[0])
        self.assertNotIn('Interview: $0', tables[0])
        self.assertNotIn('data-paymax', markup)
        for i, (status, name, slug, checked, pay) in enumerate([
            ('open', 'Review Journal', 'review-journal', '2026-11-29',
             '$100 per essay and $25 per review; interviews unpaid'),
            ('pitch-first', 'By Word', 'by-word', '2026-12-29', '$0.25 per word'),
        ], 1):
            with self.subTest(status=status):
                table = PageHTML(tables[i - 1])
                rows = [row for row in table.attributes('tr') if 'data-status' in row]
                self.assertEqual([row['data-status'] for row in rows], [status])
                self.assertEqual(rows[0]['data-paystatus'], 'verified')
                self.assertIn(name, table.text)
                self.assertIn(pay, table.text)
                self.assertIn({'datetime': checked}, table.attributes('time'))
                links = [a['href'] for a in table.attributes('a')]
                self.assertIn(f'/outlets/{slug}/', links)
                self.assertIn(f'https://example.org/{i}/pitch', links)

    def test_paid_criticism_follows_rate_changes_and_reopenings(self):
        self.use_outlets(
            dict(name='Monthly', pays='$100 per essay; NBCC lists $40 for reviews'),
            dict(name='Quarterly', status='closed'),
        )
        self.assertEqual(self.paid_cells(), {'Monthly': '$100 per essay'})

        terms = 'CAD $125–$350 for essays & reviews depending on length; CAD $80 minimum for interviews'
        self.use_outlets(
            dict(name='Monthly', pays='$125 per essay; paid on acceptance; NBCC lists $40 for reviews',
                 pay_usd_max=125, pay_rates=[{'piece': 'essay', 'usd': 125}]),
            dict(name='Quarterly', status='open', pays=terms, pay_usd_max=252),
        )
        self.assertEqual(self.paid_cells(), {
            'Monthly': '$125 per essay; paid on acceptance',
            'Quarterly': escape(terms),
        })

    def test_paid_criticism_removes_only_nbcc_segments(self):
        self.use_outlets(
            dict(name='By Word', pay_usd_max=None, pay_usd_per_word=0.125,
                 pays='nBcC lists $25; $0.125 per word; $60 per essay (nbcc); print only'),
        )
        self.assertEqual(self.paid_cells(), {'By Word': '$0.125 per word; print only'})

    def test_paid_criticism_links_to_source_or_guidelines_without_current_terms(self):
        source = 'https://example.org/rates?type=review&year=2026'
        self.use_outlets(
            dict(name='Inline', pays='$100 per essay (NBCC sheet)', source_url=source),
            dict(name='Sheet', pays='NBCC lists $100; $25 per review per nbcc'),
            dict(name='Old', pays='Historical rate of $100 per essay'),
        )
        cells = self.paid_cells()
        for name, url in [('Inline', source), ('Sheet', 'https://example.org/2/pitch'),
                          ('Old', 'https://example.org/3/pitch')]:
            with self.subTest(name=name):
                cell = PageHTML(cells[name])
                self.assertEqual(cell.text, ['Check pay at the outlet'])
                self.assertEqual([a['href'] for a in cell.attributes('a')], [url])

    def test_paid_criticism_omits_nbcc_word_counts(self):
        self.use_outlets(
            dict(name='Prose', word_count='750-900 words', word_count_source='nbcc'),
            dict(name='Features', word_count='1,500 words', word_count_source='outlet'),
        )
        self.build('2026-12-29', check=True)
        markup = (self.out / 'paid-criticism/index.html').read_text()
        self.assertNotIn('750-900', markup)
        self.assertIn('1,500 words', markup)
        self.assertIn('750-900 words', (self.out / 'outlets/index.html').read_text())

    def test_paid_criticism_canonical_links_and_friday_signup(self):
        self.use_outlets(dict(name='Review Journal'))
        self.build('2026-12-29', check=True)
        markup = (self.out / 'paid-criticism/index.html').read_text()
        page = PageHTML(markup)
        title = 'Where to Pitch Book Reviews and Cultural Criticism for Pay'
        self.assertIn(f'<h1>{title}</h1>', markup)
        self.assertEqual(page.text[0], title + ' · The Pitchboard')
        url = 'https://pitchboard.soulbound.co.kr/paid-criticism/'
        self.assertEqual([a['href'] for a in page.attributes('link') if a.get('rel') == 'canonical'], [url])
        self.assertEqual((self.out / 'sitemap.xml').read_text().count(f'<loc>{url}</loc>'), 1)
        for source in ('index.html', 'outlets/index.html'):
            self.assertRegex((self.out / source).read_text(), r'href="/paid-criticism/">[^<]*book reviews')
        forms = page.attributes('form')
        self.assertEqual(len(forms), 1)
        self.assertEqual(forms[0]['method'], 'post')
        self.assertEqual(forms[0]['action'], 'https://pitchboard.beehiiv.com/create')
        self.assertEqual(forms[0]['data-beehiiv-form-id'], '6644fe0d-dba8-4266-a8c5-25a8155c3783')
        self.assertEqual([a.get('name') for a in page.attributes('input') if a.get('type') == 'email'], ['email'])
        self.assertIn('Every Friday', page.text)
        self.assertNotIn('Thursday', markup)

    def test_paid_criticism_empty_state(self):
        self.use_outlets(dict(name='Old Review'))
        self.build('2028-06-01', check=True)
        markup = (self.out / 'paid-criticism/index.html').read_text()
        self.assertNotIn('<table', markup)
        self.assertNotIn('Old Review', markup)
        self.assertIn('past 30 days', markup)
        self.assertIn('href="/outlets/">Browse the full directory', markup)
        self.assertEqual(len(PageHTML(markup).attributes('form')), 1)
        self.assertEqual(check_html(markup), [])

    def test_invalid_calendar_dates_are_never_rolling(self):
        self.assertIsNone(iso_date(None))
        for value in ('2026-11-31', '20260203', '2026-W51-1', '2026-1-1', '', 0, False):
            with self.subTest(value=value), self.assertRaises(ValueError):
                iso_date(value)
        self.calls['calls'][0]['deadline'] = '2026-11-31'
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('2026-11-31', result.stderr)
        self.assertIn(self.calls['calls'][0]['id'], result.stderr)
        self.assertFalse(self.out.exists())

    def test_newer_verification_or_another_call_can_supersede_an_ended_window(self):
        today = dt.date(2026, 12, 20)
        row = {'name': 'Journal', 'last_checked': '2026-12-10', 'status': 'open'}
        window = {'type': 'Reading window', 'outlet': 'Journal', 'opens': '2026-12-01',
                  'deadline': '2026-12-15', 'details': 'Read the guidelines.'}

        def status(outlet, *calls):
            rows, _ = public_records([outlet], {'calls': list(calls), 'watch': []}, today)
            return rows[0]['status']

        self.assertEqual(status(row, window), 'periodic-calls')
        self.assertEqual(row['status'], 'open')
        self.assertEqual(status(dict(row, last_checked='2026-12-16'), window), 'open')
        self.assertEqual(status(row, window, dict(window, deadline='2026-12-24')), 'open')

    def test_expired_and_explicitly_closed_calls_are_history_only(self):
        self.calls['calls'].append(dict(self.calls['calls'][0], id='cancelled', status='closed',
                                        deadline='2026-12-31'))
        self.build(check=True)
        calendar = (self.out / 'calls/deadlines.ics').read_text()
        history = (self.out / 'calls/index.html').read_text().split('<h2>Closed calls</h2>')
        feed = json.loads((self.out / 'alerts-feed.json').read_text())
        for call_id in ('agni-fall-2026', 'cancelled'):
            self.assertIn(f'id="{call_id}"', history[1])
            self.assertNotIn(call_id, history[0])
            self.assertNotIn(call_id, calendar)
            self.assertNotIn(call_id, {c['id'] for c in feed['calls']})
            for path in ('index.html', 'outlets/agni/index.html'):
                self.assertNotIn(call_id, (self.out / path).read_text())
        public = json.loads((self.out / 'outlets.json').read_text())
        agni = next(r for r in public if r['name'] == 'AGNI')
        self.assertEqual(agni['status'], 'periodic-calls')
        self.assertNotIn('currently open', agni['notes'])
        self.assertIn('UID:threepenny-2027@', calendar)  # future windows stay on the calendar
        due = sorted((c['deadline'], c['id']) for c in self.calls['calls']
                     if call_phase(c, dt.date(2026, 12, 20)) == 'open')
        home = (self.out / 'index.html').read_text()
        self.assertEqual(home.count('class="call due-card"'), min(len(due), 4))
        self.assertEqual(re.findall(r'href="/calls/#([^"]+)"', home), [identifier for _, identifier in due[:4]])

    def test_inclusive_deadline_and_rebuild_remove_stale_artifacts(self):
        self.build('2026-12-25', check=True)
        ics = self.out / 'calls/deadlines.ics'
        self.assertIn('UID:ex-puritan-winter-2027@', ics.read_text())
        stale = self.out / 'outlets/removed/index.html'
        stale.parent.mkdir()
        stale.write_text('Old page')
        self.build('2026-12-26', check=True)
        self.assertFalse(stale.exists())
        self.assertNotIn('UID:ex-puritan-winter-2027@', ics.read_text())
        self.assertNotIn('ex-puritan-winter-2027', (self.out / 'alerts-feed.json').read_text())
        call = {'opens': '2027-01-01', 'deadline': None}
        self.assertEqual(call_phase(call, dt.date(2026, 12, 31)), 'upcoming')
        self.assertEqual(call_phase(call, dt.date(2027, 1, 1)), 'rolling')

    def test_failed_editorial_gate_preserves_previous_site(self):
        self.build(check=True)
        home = (self.out / 'index.html').read_bytes()
        self.calls['calls'][1]['details'] = 'Curated with AI help.'
        result = self.build('2027-01-01')
        self.assertEqual(result.returncode, 1)
        self.assertIn('prohibited wording', result.stderr)
        self.assertIn('deadlines.ics', result.stderr)
        self.assertEqual(home, (self.out / 'index.html').read_bytes())
        self.assertFalse(list(self.root.glob('.pitchboard-build-*')))


if __name__ == '__main__':
    unittest.main()
