#!/usr/bin/env python3
"""Offline integrity checks and a read-only, date-specific freshness report."""
import argparse
from collections import Counter
import datetime as dt
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
from editorial_data import (call_phase, iso_date, kst_today, matching_rate,
                            pay_status, public_records, slug)
from sitecheck import json_errors

DATA_DIR = ROOT / 'data'
PAY_STATUSES = ('verified', 'reported', 'historical', 'unknown', 'no_pay')
OUTLET_STATUSES = ('open', 'closed', 'pitch-first', 'periodic-calls', 'no-public-guidelines')
CALL_STATUSES = ('open', 'upcoming', 'rolling', 'closed', 'expired')
VERIFICATION = ('outlet_page_fetched', 'outlet_page_search_excerpt', 'third_party_only', 'nbcc_only')


def load_data(data_dir=DATA_DIR):
    def unique_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f'duplicate key {key!r}')
            obj[key] = value
        return obj

    def load(filename):
        try:
            return json.loads((data_dir / filename).read_text(encoding='utf-8'),
                              object_pairs_hook=unique_keys)
        except ValueError as exc:
            raise ValueError(f'{filename}: {exc}') from exc

    return load('outlets.json'), load('calls.json'), load('sources.json')


def text(value):
    return isinstance(value, str) and bool(value.strip())


def url(value):
    if not text(value) or re.search(r'\s', value):
        return False
    try:
        parts = urlsplit(value)
        return (parts.scheme in ('https', 'http') and parts.hostname and
                parts.username is None and parts.port != 0)
    except ValueError:
        return False


def amount(value):
    return (type(value) is int and value >= 0 or
            type(value) is float and math.isfinite(value) and value >= 0)


def timestamp(value, as_of):
    if not text(value) or not re.match(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T', value):
        return False
    try:
        parsed = dt.datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
        kst = dt.timezone(dt.timedelta(hours=9))
        return parsed.tzinfo is not None and parsed.astimezone(kst).date() <= as_of
    except (ValueError, OverflowError):
        return False


def nullable(check):
    return lambda v: v is None or check(v)


def identifier(value):
    return text(value) and slug(value) == value


def fields(row, path, schema, errors):
    """Check required members before looking up related fields."""
    if not isinstance(row, dict):
        errors.append(f'{path}: expected object')
        return False
    before = len(errors)
    for key, check in schema.items():
        if key not in row:
            errors.append(f'{path}.{key}: missing required field')
        elif not check(row[key]):
            errors.append(f'{path}.{key}: invalid value')
    return len(errors) == before


def rows(records, path, schema, errors):
    if not isinstance(records, list):
        errors.append(f'{path}: expected array')
        return []
    seen = set()
    valid = []
    for index, row in enumerate(records):
        location = f'{path}[{index}]'
        if not fields(row, location, schema, errors):
            continue
        if 'id' in schema:
            if row['id'] in seen:
                errors.append(f'{location}: duplicate id {row["id"]}')
            seen.add(row['id'])
        valid.append((location, row))
    return valid


def check_rates(outlet, path, errors):
    rates = outlet.get('pay_rates')
    if 'pay_rates' not in outlet:
        return
    if not isinstance(rates, list) or not rates:
        errors.append(f'{path}.pay_rates: expected a nonempty array')
        return
    seen = set()
    values = []
    for label, rate in rows(rates, path + '.pay_rates', {'piece': text, 'usd': amount}, errors):
        piece = rate['piece'].strip().casefold()
        if piece in seen:
            errors.append(f'{label}: duplicate piece type {piece}')
        seen.add(piece)
        values.append(rate['usd'])
        if 'amount' not in rate and 'currency' not in rate:
            continue
        if fields(rate, label, {'amount': amount, 'currency': text}, errors):
            if not re.fullmatch('[A-Z]{3}', rate['currency']):
                errors.append(f'{label}.currency: expected three uppercase letters')
            if rate['currency'] == 'USD' and rate['amount'] != rate['usd']:
                errors.append(f'{label}: USD amount differs from usd')
    if values and max(values) != outlet['pay_usd_max']:
        errors.append(f'{path}.pay_usd_max: must match the highest piece rate')


def validate_data(outlets, calls_dict, sources, as_of):
    errors = []

    def date(value):
        try:
            return iso_date(value) is not None
        except ValueError:
            return False

    def checked(value):
        return date(value) and iso_date(value) <= as_of

    def string_list(value):
        return (isinstance(value, list) and value and all(map(text, value))
                and len(set(value)) == len(value))

    def counts(value):
        return isinstance(value, dict) and value and all(type(v) is int and v >= 0 for v in value.values())

    def cadence(value):
        required = ('open_calls', 'closing_within_7_days', 'pre_recommendation_or_newsletter',
                    'standing_guidelines')
        return isinstance(value, dict) and all(text(value.get(k)) for k in required)

    if not fields(sources, 'sources', {
        'brand': text, 'updated_at': lambda v: timestamp(v, as_of), 'unit_definition': text,
        'target_inventory_100': counts, 'cadence_rules': cadence, 'pipeline_stages': string_list,
        'discovery_sources': lambda v: isinstance(v, list) and v,
    }, errors):
        return errors
    source_fields = {'id': identifier, 'name': text, 'url': url, 'role': text, 'method': text,
                     'robots_allowed': lambda v: type(v) is bool, 'cadence': text,
                     'last_success_at': lambda v: timestamp(v, as_of)}
    rows(sources['discovery_sources'], 'sources.discovery_sources', source_fields, errors)

    if not fields(calls_dict, 'calls', {
        'updated': checked, 'calls': lambda v: isinstance(v, list), 'watch': lambda v: isinstance(v, list),
    }, errors):
        return errors

    outlet_fields = {
        'id': lambda v: type(v) is int and v > 0, 'name': text, 'url': url,
        'pitch_guidelines_url': nullable(url), 'source_url': url,
        'status': lambda v: v in OUTLET_STATUSES, 'region': text, 'last_checked': checked,
        'notes': text, 'word_count': nullable(text), 'word_count_source': nullable(text),
        'pays': text, 'pays_source': lambda v: v in (None, 'outlet', 'nbcc'),
        'pay_usd_max': nullable(amount), 'pay_usd_per_word': nullable(amount),
        'nbcc_listed': lambda v: type(v) is bool, 'nbcc_last_updated': nullable(text),
        'verification': lambda v: v in VERIFICATION, 'bundle_verified': lambda v: type(v) is bool,
        'pipeline_stage': lambda v: v in sources['pipeline_stages'],
    }
    catalog = {}
    slugs = set()
    if not outlets:
        errors.append('outlets: empty directory')
    for path, outlet in rows(outlets, 'outlets', outlet_fields, errors):
        key = slug(outlet['name'])
        if not key or key != outlet.get('slug', key):
            errors.append(f'{path}: invalid slug')
        if key in slugs:
            errors.append(f'{path}: duplicate slug {key}')
        slugs.add(key)
        if outlet['nbcc_last_updated']:
            value = outlet['nbcc_last_updated']
            try:
                fmt = '%m/%d/%y' if len(value.split('/')[-1]) == 2 else '%m/%d/%Y'
                if dt.datetime.strptime(value, fmt).date() > as_of:
                    errors.append(f'{path}.nbcc_last_updated: future rate sheet date')
            except ValueError:
                errors.append(f'{path}.nbcc_last_updated: invalid rate sheet date')
        status = pay_status(outlet, as_of)
        if outlet.get('pay_status', status) not in PAY_STATUSES:
            errors.append(f'{path}.pay_status: expected one of {", ".join(PAY_STATUSES)}')
        if status == 'no_pay' and (outlet['pay_usd_max'] or outlet['pay_usd_per_word']):
            errors.append(f'{path}: no_pay conflicts with a positive payout')
        before = len(errors)
        check_rates(outlet, path, errors)
        if len(errors) == before:
            catalog[outlet['name']] = outlet

    call_fields = {
        'id': identifier, 'outlet': text, 'title': text, 'type': text, 'pay': text, 'pay_piece': text,
        'opens': nullable(date), 'deadline': nullable(date), 'last_checked': checked, 'details': text,
        'link': url,
    }
    for path, call in rows(calls_dict['calls'], 'calls', call_fields, errors):
        if 'status' in call and call['status'] not in CALL_STATUSES:
            errors.append(f'{path}.status: invalid status')
        if 'verification' in call and call['verification'] not in (*VERIFICATION, 'verified', 'unverified'):
            errors.append(f'{path}.verification: invalid verification')
        if 'verified' in call and type(call['verified']) is not bool:
            errors.append(f'{path}.verified: expected boolean')
        if call['opens'] and call['deadline'] and call['opens'] > call['deadline']:
            errors.append(f'{path}: opens after deadline')
        if not nullable(amount)(call.get('pay_usd')):
            errors.append(f'{path}.pay_usd: expected a nonnegative finite number or null')
        outlet = catalog.get(call['outlet'])
        if outlet is None:
            errors.append(f'{path}: unknown or invalid outlet {call["outlet"]}')
        elif outlet.get('pay_rates') and matching_rate(outlet['pay_rates'], call['pay_piece']) is None:
            errors.append(f'{path}.pay_piece: no matching outlet piece rate')

    # Watch captions also cover groups and historical competitions outside the directory.
    for path, watch in rows(calls_dict['watch'], 'watch', {'outlet': text, 'note': text, 'link': url}, errors):
        if 'last_checked' in watch and not checked(watch['last_checked']):
            errors.append(f'{path}.last_checked: invalid check date')

    if not errors:
        # The unit definition describes private research, outside the publication pipeline.
        plan = {key: value for key, value in sources.items() if key != 'unit_definition'}
        errors.extend(f'sources: prohibited wording: {snippet}' for snippet in json_errors(plan))
        public_outlets, public_calls = public_records(outlets, calls_dict, as_of)
        for part, records in [('outlets', public_outlets), ('calls', public_calls['calls']),
                              ('watch', public_calls['watch'])]:
            for index, record in enumerate(records):
                errors.extend(f'{part}[{index}]: prohibited wording: {snippet}'
                              for snippet in json_errors(record))
    return errors


def freshness_report(outlets, calls_dict, as_of):
    """Report expired records without rewriting source history or check dates."""
    catalog = {r['name']: r for r in outlets}
    phases = {c['id']: call_phase(c, as_of) for c in calls_dict['calls']}
    accepting = {c['outlet'] for c in calls_dict['calls'] if phases[c['id']] in ('open', 'rolling')}
    report = {
        'as_of': as_of.isoformat(), 'calls_by_phase': dict(Counter(phases.values())),
        'pay_statuses': dict(Counter(pay_status(o, as_of) for o in outlets)),
        'expired_calls': [], 'closing_soon': [], 'stale_30_days': [], 'stale_90_days': [],
        'status_conflicts': [],
    }
    for c in calls_dict['calls']:
        phase = phases[c['id']]
        status = catalog[c['outlet']]['status']
        item = {key: c[key] for key in ('id', 'outlet', 'deadline', 'last_checked')}
        if c['deadline'] and c['deadline'] < report['as_of'] and c.get('status') not in ('closed', 'expired'):
            report['expired_calls'].append(item)
        if phase == 'open' and (iso_date(c['deadline']) - as_of).days < 7:
            report['closing_soon'].append(item)
        if ((phase == 'closed' and status in ('open', 'pitch-first') and c['outlet'] not in accepting)
                or (phase in ('open', 'rolling') and status == 'closed')):
            report['status_conflicts'].append(dict(item, outlet_status=status, call_status=phase))
    report['closing_soon'].sort(key=lambda c: (c['deadline'], c['id']))
    for o in sorted(outlets, key=lambda r: r['last_checked']):
        age = (as_of - iso_date(o['last_checked'])).days
        for limit in (30, 90):
            if age > limit:
                report[f'stale_{limit}_days'].append({
                    'id': o['id'], 'outlet': o['name'], 'last_checked': o['last_checked'], 'age_days': age,
                })
    return report


def markdown(report):
    lines = [f"# Freshness report for {report['as_of']} (KST)"]
    for key, title in [('expired_calls', 'Expired calls still listed'),
                       ('closing_soon', 'Open calls closing in fewer than 7 days'),
                       ('stale_30_days', 'Outlet checks older than 30 days'),
                       ('stale_90_days', 'Outlet checks older than 90 days'),
                       ('status_conflicts', 'Outlet and call statuses to reconcile')]:
        lines.extend(['', f'## {title} ({len(report[key])})', ''])
        for entry in report[key]:
            line = f"- {entry['outlet']} (`{entry['id']}`) · checked {entry['last_checked']}"
            if entry.get('deadline'):
                line += f" · deadline {entry['deadline']}"
            if 'call_status' in entry:
                line += f" · outlet {entry['outlet_status']}, call {entry['call_status']}"
            lines.append(line)
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=DATA_DIR)
    parser.add_argument('--as-of', type=iso_date, default=kst_today(), metavar='YYYY-MM-DD')
    parser.add_argument('--freshness-report', action='store_true')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print report as JSON')
    output.add_argument('--md', action='store_true', help='print report as Markdown (default)')
    args = parser.parse_args(argv)
    if (args.md or args.json) and not args.freshness_report:
        parser.error('--json and --md require --freshness-report')
    try:
        outlets, calls, sources = load_data(args.data_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    errors = validate_data(outlets, calls, sources, args.as_of)
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    if args.freshness_report:
        report = freshness_report(outlets, calls, args.as_of)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else markdown(report))
    else:
        print(f"Validated {len(outlets)} outlets, {len(calls['calls'])} calls and "
              f"{len(sources['discovery_sources'])} discovery sources.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
