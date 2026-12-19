"""Shared publication rules for the site, local validator and draft generator."""
import datetime as dt
import re

from sitecheck import BANNED


def slug(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def kst_today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()


def iso_date(value):
    """Only a JSON null can mean no specific date."""
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f'invalid ISO date {value!r}, expected YYYY-MM-DD')


def call_phase(call, today):
    try:
        opens = iso_date(call.get('opens'))
        deadline = iso_date(call.get('deadline'))
        if opens and deadline and opens > deadline:
            raise ValueError('opens after deadline')
    except ValueError as error:
        raise ValueError(f"call {call.get('id')}: {error}") from error
    if call.get('status') in ('expired', 'closed') or (deadline and deadline < today):
        return 'closed'
    if opens and opens > today:
        return 'upcoming'
    return 'open' if deadline else 'rolling'


# Strip policy clauses only in research notes. Unexpected editorial copy still
# reaches the final strict check, which has no allowlist.
POLICY = re.compile(
    r'^(?:no\b|(?:categorically )?rejects?\b|disclose\b|and bans\b)|'
    r'\b(?:prohibited|must be disclosed)\b', re.I,
)
BREAK = re.compile(r'((?<=[.!?])\s+|;\s+|,\s+(?=and bans\b))', re.I)


def public_note(text):
    if not text or not BANNED.search(text):
        return text
    parts = BREAK.split(text)
    kept = ''
    for i in range(0, len(parts), 2):
        clause = parts[i]
        if BANNED.search(clause) and POLICY.search(clause):
            if kept and clause.endswith('.') and not kept.endswith(('.', '!', '?')):
                kept += '.'
            continue
        kept += (parts[i - 1] if kept else '') + clause
    return kept.strip()


def ended_windows(calls, today):
    """Find dated reading windows with no current replacement at that outlet."""
    accepting = set()
    ended = {}
    for call in calls:
        phase = call_phase(call, today)
        name = call['outlet']
        if phase in ('open', 'rolling'):
            accepting.add(name)
        elif (phase == 'closed' and call.get('type') == 'Reading window'
              and call.get('opens') and call.get('deadline') and iso_date(call['deadline']) < today):
            if name not in ended or ended[name]['deadline'] < call['deadline']:
                ended[name] = call
    return {name: call for name, call in ended.items() if name not in accepting}


def public_records(outlets, calls, today=None):
    """Copy fields before rendering so the private research stays intact."""
    windows = ended_windows(calls['calls'], today) if today else {}
    rows = []
    for row in outlets:
        copy = dict(row)
        if 'notes' in row:
            copy['notes'] = public_note(row['notes'])
        # Keep later outlet checks and simultaneous openings authoritative.
        window = windows.get(row.get('name'))
        if (window and row.get('status') == 'open'
                and window['opens'] <= row['last_checked'] <= window['deadline']):
            copy['status'] = 'periodic-calls'
            if copy.get('notes'):
                copy['notes'] = re.sub(r'\bcurrently open until\b', 'the listed window ran until',
                                       copy['notes'], flags=re.I)
        # An optional research citation may itself spell out a restricted term.
        if BANNED.search(row.get('source_url') or ''):
            copy['source_url'] = None
        rows.append(copy)
    return rows, {
        **calls,
        'calls': [dict(c, details=public_note(c['details'])) for c in calls['calls']],
        'watch': [dict(w, note=public_note(w['note'])) for w in calls['watch']],
    }


def matching_rate(rates, piece):
    """The report form uses broad categories such as review and essay."""
    piece = (piece or '').strip().casefold()
    if not piece:
        return None
    return max((rate['usd'] for rate in rates
                if rate['piece'].strip().casefold() == piece
                or rate['piece'].strip().casefold().endswith(' ' + piece)), default=None)


CURRENT_PAY = {'verified', 'reported'}


def unpaid(text):
    return bool(re.search(
        r'\b(?:no pay(?:ment)?|no monetary compensation|(?:does|do) not pay|not paid|unpaid)\b',
        text or '', re.I,
    ))


def nbcc_date(row):
    for text in (row.get('nbcc_last_updated'), row.get('pays')):
        match = re.search(r'\b\d{1,2}/\d{1,2}/(?:\d{4}|\d{2})\b', text or '')
        if match:
            value = match.group()
            fmt = '%m/%d/%Y' if len(value.split('/')[-1]) == 4 else '%m/%d/%y'
            try:
                return dt.datetime.strptime(value, fmt).date()
            except ValueError:
                continue
    return None


def pay_status(row, today):
    if row.get('pay_status'):
        return row['pay_status']
    text = (row.get('pays') or '').strip().lower()
    if unpaid(text):
        return 'no_pay'
    if not text or text == 'unpublished' or row.get('verification') == 'third_party_only':
        return 'unknown'
    source = row.get('pays_source') or ''
    figure = row.get('pay_usd_max') is not None or row.get('pay_usd_per_word') is not None
    if not figure and not re.search(r'[$£€]\s*\d', text):
        return 'unknown'
    if source.startswith('nbcc'):
        date = nbcc_date(row)
        if not date or (date.year + 2, date.month, date.day) < (today.year, today.month, today.day):
            return 'historical'
        return 'reported'
    if source == 'outlet' and not text.startswith(('unpublished', 'not publicly listed')):
        return 'verified'
    return 'unknown'
