"""Offline release checks against the rendered site and the local source records."""
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

from editorial_data import call_phase, iso_date, public_records, slug

ROOT = Path(__file__).resolve().parents[1]
HOST = 'pitchboard.soulbound.co.kr'
BASE = f'https://{HOST}'
NOINDEX = {'/404', '/signup/', '/account/'}


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = set()
        self.links = []
        self.canonicals = []
        self.noindex = False
        self.feed(path.read_text(encoding='utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.add(attrs['id'])
        self.links.extend(attrs[key] for key in ('href', 'src', 'action') if attrs.get(key))
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonicals.append(attrs.get('href'))
        if tag == 'meta' and attrs.get('name') == 'robots':
            self.noindex |= 'noindex' in (attrs.get('content') or '').lower()


def check_pages(output, outlets):
    # Resolve references in an inventory, never by opening paths from links.
    files = {'/' + p.relative_to(output).as_posix(): p for p in output.rglob('*') if p.is_file()}
    pages = {}
    for name, path in files.items():
        if not name.endswith('.html'):
            continue
        route = name.removesuffix('index.html').removesuffix('.html')
        page = Page(path)
        if page.canonicals != [BASE + route]:
            raise ValueError(f'{name}: expected one canonical URL {BASE + route}')
        if page.noindex != (route in NOINDEX):
            raise ValueError(f'{name}: incorrect noindex setting')
        pages[route] = page
    required = NOINDEX | {'/', '/outlets/', '/paid-criticism/', '/calls/'}
    required.update(f"/outlets/{slug(row['name'])}/" for row in outlets)
    if required - pages.keys():
        raise ValueError(f'Missing HTML pages: {sorted(required - pages.keys())}')
    for route, page in pages.items():
        for link in page.links:
            url = urlsplit(urljoin(BASE + route, link))
            if url.hostname != HOST:
                continue
            target = unquote(url.path) or '/'
            if target not in files and target not in pages:
                raise ValueError(f'{route}: broken link {link}')
            if url.fragment:
                destination = pages.get(target.removesuffix('index.html').removesuffix('.html'))
                if destination and unquote(url.fragment) not in destination.ids:
                    raise ValueError(f'{route}: broken anchor {link}')
    return pages


def check_indexing(output, pages):
    expected = {BASE + route for route, page in pages.items() if not page.noindex}
    try:
        tree = ElementTree.parse(output / 'sitemap.xml')
    except ElementTree.ParseError as exc:
        raise ValueError(f'sitemap.xml: {exc}') from exc
    ns = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    locations = [entry.text for entry in tree.findall(f'{ns}url/{ns}loc')]
    if tree.getroot().tag != ns + 'urlset' or len(locations) != len(expected) or set(locations) != expected:
        raise ValueError('sitemap.xml: expected each indexable canonical URL exactly once')
    robots = (output / 'robots.txt').read_text(encoding='utf-8').splitlines()
    required = {'User-agent: *', 'Allow: /', f'Sitemap: {BASE}/sitemap.xml'}
    if not required.issubset(robots) or 'Disallow: /' in robots:
        raise ValueError('robots.txt: expected public access and the canonical sitemap')
    return len(expected)


def check_calendar(path, calls):
    expected = {f"{c['id']}@{HOST}": iso_date(c['deadline']) for c in calls if c['deadline']}
    raw = path.read_bytes()
    if any(len(line) > 75 or b'\n' in line or b'\r' in line for line in raw.split(b'\r\n')):
        raise ValueError('deadlines.ics: invalid CRLF or line folding')
    lines = re.sub(r'\r\n[ \t]', '', raw.decode('utf-8')).split('\r\n')
    if (lines[:2] != ['BEGIN:VCALENDAR', 'VERSION:2.0'] or lines[-2:] != ['END:VCALENDAR', '']
            or not any(line.startswith('PRODID:') for line in lines)):
        raise ValueError('deadlines.ics: invalid calendar header or trailer')
    event = None
    for line in lines[2:-2]:
        key, _, value = line.partition(':')
        if line == 'BEGIN:VEVENT' and event is None:
            event = {}
        elif line == 'END:VEVENT' and event is not None:
            uid = event.get('UID')
            deadline = expected.pop(uid, None)
            if (not deadline or event.get('DTSTART;VALUE=DATE') != deadline.strftime('%Y%m%d')
                    or event.get('DTEND;VALUE=DATE') != (deadline + timedelta(days=1)).strftime('%Y%m%d')
                    or not event.get('SUMMARY')):
                raise ValueError(f'deadlines.ics: unexpected, duplicate or invalid event {uid}')
            try:
                datetime.strptime(event.get('DTSTAMP', ''), '%Y%m%dT%H%M%SZ')
            except ValueError as exc:
                raise ValueError(f'deadlines.ics: invalid DTSTAMP for {uid}') from exc
            event = None
        elif not value or key in ('BEGIN', 'END') or (event is not None and key in event):
            raise ValueError(f'deadlines.ics: invalid or duplicate property {key}')
        elif event is not None:
            event[key] = value
    if event is not None or expected:
        raise ValueError(f'deadlines.ics: incomplete calendar, missing {sorted(expected)}')
    return sum(bool(c['deadline']) for c in calls)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'{path.name}: invalid JSON: {exc}') from exc


def check_feeds(output, outlets, calls):
    if read_json(output / 'outlets.json') != outlets:
        raise ValueError('outlets.json: directory entries differ from public source records')
    feed = read_json(output / 'alerts-feed.json')
    try:
        if not all(isinstance(feed[key], list) for key in ('regions', 'genres', 'kinds', 'calls')):
            raise ValueError('alerts-feed.json: missing filter options or calls')
        if not isinstance(feed['outlets'], dict) or set(feed['outlets']) != {str(r['id']) for r in outlets}:
            raise ValueError('alerts-feed.json: outlet IDs differ from the directory')
        for rates in feed['outlets'].values():
            if 'pay_usd_max' not in rates or not isinstance(rates['pay_rates'], list):
                raise ValueError('alerts-feed.json: missing pay information')
        expected = {c['id']: (c['opens'], c['deadline']) for c in calls}
        actual = {c['id']: (c['opens'], c['deadline']) for c in feed['calls']}
        if len(feed['calls']) != len(expected) or expected != actual:
            raise ValueError('alerts-feed.json: expected active and upcoming calls with correct dates')
    except (TypeError, KeyError) as exc:
        raise ValueError(f'Invalid alerts-feed.json structure: {exc}') from exc


def smoke_test(output: Path, today: date) -> dict:
    outlets, records = public_records(
        read_json(ROOT / 'data/outlets.json'), read_json(ROOT / 'data/calls.json'), today,
    )
    calls = [c for c in records['calls'] if call_phase(c, today) != 'closed']
    if (output / '_worker.js').read_bytes() != (ROOT / 'worker/_worker.js').read_bytes():
        raise ValueError('_worker.js: missing or stale Worker code')
    check_feeds(output, outlets, calls)
    pages = check_pages(output, outlets)
    return {
        'html_pages': len(pages), 'sitemap_urls': check_indexing(output, pages),
        'outlets': len(outlets), 'calls': len(calls),
        'calendar_events': check_calendar(output / 'calls/deadlines.ics', calls),
    }
